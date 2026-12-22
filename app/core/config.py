import logging
from email.errors import MessageError
from email.headerregistry import Address
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, HttpUrl, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings
from sqlalchemy.engine import URL, make_url


# takes values from env or .env or uses defaults below
class Settings(BaseSettings):
    PROJECT_NAME: str = 'Perga API'
    VERSION: str = '1.0.0'
    API_V1_STR: str = '/api/v1'
    WEB_BASE_URL: HttpUrl | None = None

    SECRET_KEY: str
    CORS_ORIGINS: list[str]
    IS_DEV: bool = True
    LOGGING_LEVEL: int = logging.INFO

    POSTGRES_HOST: str | None = None
    POSTGRES_USER: str | None = None
    POSTGRES_PASSWORD: str | None = None
    POSTGRES_DB: str | None = None

    SQLALCHEMY_POOL_SIZE: int = Field(default=5, ge=1)
    SQLALCHEMY_MAX_OVERFLOW: int = Field(default=10, ge=0)
    SQLALCHEMY_POOL_TIMEOUT: int = Field(default=30, ge=1)
    SQLALCHEMY_POOL_RECYCLE: int = Field(default=1800, ge=1)

    CELERY_BROKER_URL: str = 'redis://localhost:6379/1'

    IS_EMAIL_ENABLED: bool = False
    EMAIL_FROM: str | None = None
    EMAIL_FROM_NAME: str = 'Perga'
    EMAIL_REPLY_TO: str | None = None
    SMTP_HOST: str | None = None
    SMTP_PORT: int = Field(default=587, ge=1, le=65535)
    SMTP_USERNAME: str | None = None
    SMTP_PASSWORD: SecretStr | None = None
    SMTP_TIMEOUT_SECONDS: float = Field(default=10, gt=0, allow_inf_nan=False)

    GOOGLE_CLIENT_ID: str | None = None
    GOOGLE_CLIENT_SECRET: str | None = None

    IS_SIGNUP_DISABLED: bool = False
    ROOT_URL_REDIRECT: str | None = None

    ATTACHMENTS_STORAGE: Literal['local', 's3'] = 'local'
    ATTACHMENTS_LOCAL_ROOT: str = './data/attachments'
    ATTACHMENTS_MAX_FILE_SIZE_MB: int = Field(default=10, ge=1, le=100)
    ATTACHMENTS_MAX_IMAGE_PIXELS: int = Field(default=25000000, ge=1)
    ATTACHMENTS_MAX_USER_STORAGE_MB: int = Field(default=1024, ge=1)
    ATTACHMENTS_MAX_PER_NOTE: int = Field(default=100, ge=1)
    ATTACHMENTS_UNUSED_TTL_DAYS: int = Field(default=7, ge=1)
    ATTACHMENTS_S3_BUCKET: str | None = None
    ATTACHMENTS_S3_ENDPOINT_URL: str | None = None
    ATTACHMENTS_S3_REGION: str = 'us-east-1'
    ATTACHMENTS_S3_ADDRESSING_STYLE: Literal['auto', 'path', 'virtual'] = 'auto'

    @property
    def sqlalchemy_database_uri(self) -> URL:
        return make_url(f'postgresql://{self.POSTGRES_HOST}').set(
            username=self.POSTGRES_USER or '',
            password=self.POSTGRES_PASSWORD or '',
            database=self.POSTGRES_DB or '',
        )

    @field_validator('WEB_BASE_URL', mode='before')
    @classmethod
    def normalize_web_base_url(cls, value):
        if value in (None, ''):
            return None

        if isinstance(value, str) and any(character.isspace() for character in value):
            raise ValueError('WEB_BASE_URL must not contain whitespace')

        return value

    @field_validator('WEB_BASE_URL')
    @classmethod
    def validate_web_base_url(cls, value: HttpUrl | None) -> HttpUrl | None:
        if value is None:
            return None

        if (
            value.username is not None or value.password is not None
            or value.path not in (None, '', '/') or value.query is not None or value.fragment is not None
        ):
            raise ValueError('WEB_BASE_URL must be an HTTP(S) origin without credentials, path, query or fragment')

        return value

    @model_validator(mode='after')
    def validate_attachment_storage(self):
        if self.ATTACHMENTS_STORAGE == 's3' and not self.ATTACHMENTS_S3_BUCKET:
            raise ValueError('ATTACHMENTS_S3_BUCKET is required for S3 storage')

        if not self.ATTACHMENTS_LOCAL_ROOT.strip():
            raise ValueError('ATTACHMENTS_LOCAL_ROOT must not be empty')

        if self.ATTACHMENTS_S3_ENDPOINT_URL:
            url = urlsplit(self.ATTACHMENTS_S3_ENDPOINT_URL)
            if url.scheme not in ('http', 'https') or not url.netloc or url.username or url.password:
                raise ValueError('ATTACHMENTS_S3_ENDPOINT_URL must be an HTTP(S) endpoint without credentials')

        return self

    @field_validator(
        'EMAIL_FROM', 'EMAIL_REPLY_TO', 'SMTP_HOST', 'SMTP_USERNAME', 'SMTP_PASSWORD', mode='before',
    )
    @classmethod
    def normalize_empty_email_setting(cls, value):
        if value == '':
            return None
        return value

    @field_validator('EMAIL_FROM_NAME')
    @classmethod
    def validate_email_from_name(cls, sender_name: str) -> str:
        if '\r' in sender_name or '\n' in sender_name:
            raise ValueError('EMAIL_FROM_NAME must be a single line')
        return sender_name.strip()

    @model_validator(mode='after')
    def validate_email_config(self):
        if not self.IS_EMAIL_ENABLED:
            return self

        if not self.SMTP_HOST or not self.SMTP_HOST.strip():
            raise ValueError('SMTP_HOST is required when email is enabled')
        if not self.EMAIL_FROM:
            raise ValueError('EMAIL_FROM is required when email is enabled')

        self._validate_email_address('EMAIL_FROM', self.EMAIL_FROM)
        if self.EMAIL_REPLY_TO is not None:
            self._validate_email_address('EMAIL_REPLY_TO', self.EMAIL_REPLY_TO)

        password = self.SMTP_PASSWORD.get_secret_value() if self.SMTP_PASSWORD else None
        if bool(self.SMTP_USERNAME) != bool(password):
            raise ValueError('SMTP_USERNAME and SMTP_PASSWORD must be configured together')

        return self

    @staticmethod
    def _validate_email_address(setting_name: str, email_address: str) -> None:
        try:
            address = Address(addr_spec=email_address)
        except (ValueError, MessageError):
            raise ValueError(f'{setting_name} must be a single email address') from None

        if not address.username or not address.domain:
            raise ValueError(f'{setting_name} must be a single email address')

    class Config:
        env_file = '.env'
        case_sensitive = True
        cache_enabled = False

settings = Settings()
