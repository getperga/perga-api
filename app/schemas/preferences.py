import datetime as dt
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.const.preferences import WeekStartDay
from app.core.config import settings


class PreferencesSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    is_email_available: bool = Field(default_factory=lambda: settings.IS_EMAIL_ENABLED and bool(settings.WEB_BASE_URL))
    timezone: str | None
    week_start_day: WeekStartDay
    merge_weekends: bool

    is_planner_digest_enabled: bool
    planner_digest_time: dt.time


class PreferencesUpdateSchema(BaseModel):
    model_config = ConfigDict(extra='forbid')

    timezone: str | None = Field(default=None, max_length=64)
    week_start_day: WeekStartDay | None = None
    merge_weekends: bool | None = None

    is_planner_digest_enabled: bool | None = None
    planner_digest_time: dt.time | None = None

    @field_validator('week_start_day', 'merge_weekends', 'is_planner_digest_enabled')
    @classmethod
    def validate_non_nullable_preference(cls, value):
        if value is None:
            raise ValueError('This preference cannot be null')
        return value

    @field_validator('planner_digest_time')
    @classmethod
    def validate_planner_digest_time(cls, value: dt.time | None) -> dt.time:
        if value is None or value.tzinfo is not None or value.second or value.microsecond:
            raise ValueError('Use a local time with minute precision, without a UTC offset')
        return value

    @field_validator('timezone')
    @classmethod
    def validate_timezone(cls, value: str | None) -> str | None:
        if value is None:
            return None

        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError('Use a valid timezone')

        return value
