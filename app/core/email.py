import smtplib
import ssl
from contextlib import suppress
from email.errors import MessageError
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from app.core.config import settings


SMTP_TEMPORARY_ERROR_CODE_MIN = 400
SMTP_TEMPORARY_ERROR_CODE_LIMIT = 500


class EmailError(Exception):
    def __init__(self, message: str, smtp_code: int | None = None):
        super().__init__(message)
        self.smtp_code = smtp_code


class EmailDisabledError(EmailError):
    pass


class EmailTemporaryError(EmailError):
    pass


class EmailPermanentError(EmailError):
    pass


class EmailDeliveryUnknownError(EmailError):
    pass


class SMTPEmailTransport:
    @staticmethod
    def _get_email_error_from_code(code: int) -> EmailError:
        if SMTP_TEMPORARY_ERROR_CODE_MIN <= code < SMTP_TEMPORARY_ERROR_CODE_LIMIT:
            return EmailTemporaryError('SMTP server temporarily rejected email', smtp_code=code)
        return EmailPermanentError('SMTP server rejected email', smtp_code=code)

    @classmethod
    def _get_smtp_error(cls, error: OSError | ValueError, *, is_delivery_in_progress: bool) -> EmailError:
        if isinstance(error, smtplib.SMTPRecipientsRefused):
            code, _ = next(iter(error.recipients.values()))
            return cls._get_email_error_from_code(code)
        if isinstance(error, smtplib.SMTPResponseException):
            return cls._get_email_error_from_code(error.smtp_code)
        if isinstance(error, (smtplib.SMTPNotSupportedError, ssl.SSLCertVerificationError, ValueError)):
            return EmailPermanentError('Invalid email message or SMTP configuration')
        if is_delivery_in_progress:
            return EmailDeliveryUnknownError('SMTP delivery outcome is unknown')
        if isinstance(error, smtplib.SMTPException) and not isinstance(error, smtplib.SMTPServerDisconnected):
            return EmailPermanentError('SMTP session setup failed')
        return EmailTemporaryError('Cannot establish SMTP connection')

    def _build_message(
        self, recipient: str, subject: str, text: str, html: str | None,
        inline_pngs: dict[str, bytes] | None = None, *, reply_to: str | None = None,
    ) -> tuple[EmailMessage, str]:
        if not recipient.strip():
            raise EmailPermanentError('Invalid email address or message headers')

        try:
            address = Address(addr_spec=recipient)
            if not address.username or not address.domain:
                raise ValueError('Recipient must be a single email address')

            message = EmailMessage()
            message['From'] = Address(display_name=settings.EMAIL_FROM_NAME, addr_spec=settings.EMAIL_FROM)
            if reply_to:
                message['Reply-To'] = Address(addr_spec=reply_to)
            message['To'] = address
            message['Subject'] = subject
            message['Date'] = formatdate(localtime=False)
            message['Message-ID'] = make_msgid()
            message.set_content(text)
            if html is not None:
                message.add_alternative(html, subtype='html')
                html_part = message.get_payload()[-1]
                for content_id, data in (inline_pngs or {}).items():
                    html_part.add_related(
                        data, maintype='image', subtype='png', cid=f'<{content_id}>', disposition='inline',
                    )
        except (ValueError, MessageError):
            raise EmailPermanentError('Invalid email address or message headers') from None

        return message, address.addr_spec

    def send(
        self, *, recipient: str, subject: str, text: str, html: str | None = None,
        inline_pngs: dict[str, bytes] | None = None, reply_to: str | None = None,
    ) -> None:
        if not settings.IS_EMAIL_ENABLED:
            raise EmailDisabledError('Email is disabled')

        message, recipient = self._build_message(recipient, subject, text, html, inline_pngs, reply_to=reply_to)
        client = None
        is_delivery_in_progress = False

        try:
            client = smtplib.SMTP(
                host=settings.SMTP_HOST,
                port=settings.SMTP_PORT,
                timeout=settings.SMTP_TIMEOUT_SECONDS,
            )
            client.starttls(context=ssl.create_default_context())

            if settings.SMTP_USERNAME:
                client.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD.get_secret_value())

            is_delivery_in_progress = True
            refused = client.send_message(
                message, from_addr=settings.EMAIL_FROM, to_addrs=[recipient],
            )
            if refused:
                code, _ = next(iter(refused.values()))
                raise self._get_email_error_from_code(code)
        except (OSError, ValueError) as exc:
            raise self._get_smtp_error(exc, is_delivery_in_progress=is_delivery_in_progress) from None
        finally:
            if client is not None:
                # cleanup must not turn an accepted email into a failed delivery
                with suppress(OSError):
                    client.quit()
                with suppress(OSError):
                    client.close()
