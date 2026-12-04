from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.const.preferences import WeekStartDay


class PreferencesSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    timezone: str | None
    week_start_day: WeekStartDay
    merge_weekends: bool


class PreferencesUpdateSchema(BaseModel):
    model_config = ConfigDict(extra='forbid')

    timezone: str | None = Field(default=None, max_length=64)
    week_start_day: WeekStartDay | None = None
    merge_weekends: bool | None = None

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
