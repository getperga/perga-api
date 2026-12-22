import smtplib
import ssl
import traceback
from email import policy
from email.parser import BytesParser
from pathlib import Path
from unittest.mock import Mock, call

import pytest
from pydantic import HttpUrl, ValidationError

from app.core.config import Settings
from app.core.email import (
    EmailDeliveryUnknownError,
    EmailDisabledError,
    EmailPermanentError,
    EmailTemporaryError,
    SMTPEmailTransport,
)


def make_settings(**changes):
    values = {
        'SECRET_KEY': 'test-only-signing-key-32-bytes-long',
        'CORS_ORIGINS': [],
        'IS_EMAIL_ENABLED': True,
        'EMAIL_FROM': 'notifications@example.test',
        'SMTP_HOST': 'smtp.example.test',
        'SMTP_PORT': 587,
        'SMTP_USERNAME': None,
        'SMTP_PASSWORD': None,
        'SMTP_TIMEOUT_SECONDS': 4,
    }
    values.update(changes)
    return Settings(_env_file=None, **values)


@pytest.fixture
def smtp_clients(monkeypatch):
    monkeypatch.setattr('app.core.email.settings', make_settings())
    client = Mock(spec=smtplib.SMTP)
    client.send_message.return_value = {}
    smtp = Mock(return_value=client)
    monkeypatch.setattr('app.core.email.smtplib.SMTP', smtp)
    return client, smtp


def test_send_multipart_email(smtp_clients, monkeypatch):
    client, smtp = smtp_clients
    config = make_settings(
        SMTP_USERNAME='smtp-user', SMTP_PASSWORD='smtp-password',
    )
    monkeypatch.setattr('app.core.email.settings', config)

    SMTPEmailTransport().send(
        recipient='user@example.test', subject='План дня', text='Список дел', html='<p>Список дел</p>',
    )

    connection_options = smtp.call_args.kwargs
    assert connection_options['host'] == 'smtp.example.test'
    assert connection_options['port'] == 587
    assert connection_options['timeout'] == 4
    context = client.starttls.call_args.kwargs['context']
    assert client.method_calls[0] == call.starttls(context=context)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True
    client.login.assert_called_once_with('smtp-user', 'smtp-password')
    message = client.send_message.call_args.args[0]
    assert message['From'] == f'Perga <{config.EMAIL_FROM}>'
    assert 'Reply-To' not in message
    assert message['To'] == 'user@example.test'
    assert message['Subject'] == 'План дня'
    assert message['Date']
    assert message['Message-ID']
    assert message.get_body(preferencelist=('plain',)).get_content().strip() == 'Список дел'
    assert message.get_body(preferencelist=('html',)).get_content().strip() == '<p>Список дел</p>'
    assert client.send_message.call_args.kwargs == {
        'from_addr': config.EMAIL_FROM, 'to_addrs': ['user@example.test'],
    }
    client.quit.assert_called_once()
    client.close.assert_called_once()


@pytest.mark.parametrize('sender_name', ['Планер, команда Perga', ''])
def test_sender_name_in_email_header_only(sender_name, smtp_clients, monkeypatch):
    client, _ = smtp_clients
    config = make_settings(EMAIL_FROM_NAME=sender_name)
    monkeypatch.setattr('app.core.email.settings', config)

    SMTPEmailTransport().send(recipient='user@example.test', subject='Plan', text='Tasks')

    message = client.send_message.call_args.args[0]
    parsed_message = BytesParser(policy=policy.default).parsebytes(message.as_bytes(policy=policy.SMTP))
    sender, = parsed_message['From'].addresses
    assert sender.display_name == sender_name
    assert sender.addr_spec == config.EMAIL_FROM
    assert client.send_message.call_args.kwargs['from_addr'] == config.EMAIL_FROM


def test_plain_text_without_authentication(smtp_clients, monkeypatch):
    client, _ = smtp_clients
    monkeypatch.setattr('app.core.email.settings', make_settings(SMTP_USERNAME='', SMTP_PASSWORD=''))
    SMTPEmailTransport().send(
        recipient='user@example.test', subject='Plan', text='No tasks today',
    )
    client.login.assert_not_called()
    message = client.send_message.call_args.args[0]
    assert message.get_content_type() == 'text/plain'
    assert message.get_content().strip() == 'No tasks today'


def test_disabled_email_does_not_connect(smtp_clients, monkeypatch):
    _, smtp = smtp_clients
    config = make_settings(IS_EMAIL_ENABLED=False, SMTP_HOST='', EMAIL_FROM='')
    monkeypatch.setattr('app.core.email.settings', config)
    with pytest.raises(EmailDisabledError):
        SMTPEmailTransport().send(recipient='user@example.test', subject='Plan', text='Tasks')
    smtp.assert_not_called()


def test_env_example_starts_with_email_disabled():
    config = Settings(_env_file=Path(__file__).resolve().parents[2] / '.env.example')
    assert config.IS_EMAIL_ENABLED is False
    assert config.EMAIL_FROM is None
    assert config.EMAIL_REPLY_TO is None
    assert config.SMTP_HOST is None
    assert config.SMTP_USERNAME is None
    assert config.SMTP_PASSWORD is None


@pytest.mark.parametrize('changes', [
    {'SMTP_HOST': None}, {'SMTP_HOST': ''}, {'SMTP_HOST': ' '},
    {'EMAIL_FROM': None}, {'EMAIL_FROM': ''}, {'EMAIL_FROM': '@'},
    {'EMAIL_FROM_NAME': 'Perga\r\nBcc: other@example.test'},
    {'EMAIL_REPLY_TO': 'support'},
    {'EMAIL_REPLY_TO': 'a@example.test, b@example.test'},
    {'EMAIL_REPLY_TO': 'support@example.test\r\nBcc: other@example.test'},
    {'EMAIL_FROM': 'a@example.test, b@example.test'}, {'SMTP_USERNAME': 'user'},
    {'SMTP_PASSWORD': 'password'}, {'SMTP_PORT': 0}, {'SMTP_PORT': 65536},
    {'SMTP_TIMEOUT_SECONDS': 0}, {'SMTP_TIMEOUT_SECONDS': float('inf')},
])
def test_invalid_email_configuration(changes):
    with pytest.raises(ValidationError):
        make_settings(**changes)


@pytest.mark.parametrize('recipient, subject', [
    ('', 'Plan'), (' ', 'Plan'), ('\t', 'Plan'), ('@', 'Plan'), ('invalid', 'Plan'),
    ('a@example.test, b@example.test', 'Plan'),
    ('user@example.test\r\nBcc: other@example.test', 'Plan'),
    ('user@example.test', 'Plan\r\nBcc: other@example.test'),
])
def test_invalid_headers_do_not_connect(recipient, subject, smtp_clients):
    _, smtp = smtp_clients
    with pytest.raises(EmailPermanentError):
        SMTPEmailTransport().send(recipient=recipient, subject=subject, text='Tasks')
    smtp.assert_not_called()


@pytest.mark.parametrize('stage, error, expected_error, smtp_code', [
    ('connect', TimeoutError('private server response'), EmailTemporaryError, None),
    ('connect', smtplib.SMTPServerDisconnected('private server response'), EmailTemporaryError, None),
    ('starttls', smtplib.SMTPNotSupportedError('private server response'), EmailPermanentError, None),
    ('starttls', ssl.SSLCertVerificationError('private server response'), EmailPermanentError, None),
    ('login', smtplib.SMTPAuthenticationError(535, b'private server response'), EmailPermanentError, 535),
    ('login', smtplib.SMTPAuthenticationError(454, b'private server response'), EmailTemporaryError, 454),
    ('login', smtplib.SMTPException('private server response'), EmailPermanentError, None),
    ('send_message', smtplib.SMTPDataError(451, b'private server response'), EmailTemporaryError, 451),
    ('send_message', smtplib.SMTPDataError(550, b'private server response'), EmailPermanentError, 550),
    ('send_message', smtplib.SMTPRecipientsRefused({'user@example.test': (450, b'private server response')}),
     EmailTemporaryError, 450),
    ('send_message', smtplib.SMTPRecipientsRefused({'user@example.test': (550, b'private server response')}),
     EmailPermanentError, 550),
    ('send_message', smtplib.SMTPServerDisconnected('private server response'), EmailDeliveryUnknownError, None),
    ('send_message', TimeoutError('private server response'), EmailDeliveryUnknownError, None),
    ('send_message', ConnectionResetError('private server response'), EmailDeliveryUnknownError, None),
    ('send_message', smtplib.SMTPNotSupportedError('private server response'), EmailPermanentError, None),
    ('send_message', ValueError('private server response'), EmailPermanentError, None),
    ('send_message', smtplib.SMTPException('private server response'), EmailDeliveryUnknownError, None),
])
def test_delivery_errors(stage, error, expected_error, smtp_code, smtp_clients, monkeypatch):
    client, smtp = smtp_clients
    if stage == 'connect':
        smtp.side_effect = error
    else:
        getattr(client, stage).side_effect = error

    config = make_settings(SMTP_USERNAME='smtp-user', SMTP_PASSWORD='smtp-password')
    monkeypatch.setattr('app.core.email.settings', config)
    with pytest.raises(expected_error) as captured:
        SMTPEmailTransport().send(recipient='user@example.test', subject='Plan', text='Tasks')

    assert captured.value.smtp_code == smtp_code
    formatted_error = ''.join(traceback.format_exception(captured.value))
    assert 'private server response' not in formatted_error
    assert 'smtp-password' not in formatted_error
    assert client.send_message.call_count == (1 if stage == 'send_message' else 0)
    if stage != 'connect':
        client.close.assert_called_once()
    if stage == 'starttls':
        client.login.assert_not_called()
        client.send_message.assert_not_called()


def test_quit_failure_does_not_undo_accepted_email(smtp_clients):
    client, _ = smtp_clients
    client.quit.side_effect = smtplib.SMTPServerDisconnected('Connection closed after acceptance')
    SMTPEmailTransport().send(recipient='user@example.test', subject='Plan', text='Tasks')
    client.send_message.assert_called_once()
    client.close.assert_called_once()


@pytest.mark.parametrize('url', [
    'javascript:alert(1)', 'https://user:password@example.test',
    'https://example.test?next=other', 'https://example.test/#fragment',
    'https://example.test:bad', 'https://example.test:65536', 'https://example.test:-1',
    'https://example.test/app/', 'https://example.test/\npath',
])
def test_invalid_web_base_url(url):
    with pytest.raises(ValidationError) as captured:
        make_settings(WEB_BASE_URL=url)
    assert captured.value.errors()[0]['loc'] == ('WEB_BASE_URL',)
    assert captured.value.errors()[0]['type'] != 'extra_forbidden'


def test_web_base_url_normalizes_trailing_slash():
    url = make_settings(WEB_BASE_URL='https://example.test').WEB_BASE_URL
    assert isinstance(url, HttpUrl)
    assert str(url) == 'https://example.test/'
    assert make_settings(WEB_BASE_URL='').WEB_BASE_URL is None


@pytest.mark.parametrize('url', [
    'http://localhost:5173', 'https://example.test:8443/', 'http://[::1]:5173/',
])
def test_web_base_url_accepts_explicit_ports(url):
    config = make_settings(WEB_BASE_URL=url)
    assert isinstance(config.WEB_BASE_URL, HttpUrl)
    assert str(config.WEB_BASE_URL).rstrip('/') == url.rstrip('/')
