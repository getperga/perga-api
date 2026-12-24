import datetime as dt

from pydantic import BaseModel, Field, field_validator

from app.const.notifications import NotificationStatus
from app.const.planner import PlannerItemState
from app.schemas.planner_item import PlannerItemContent, PlannerItemUpdate


class PlannerDayItemCreateSchema(PlannerItemContent):
    day: dt.date


class PlannerDayItemUpdateSchema(PlannerItemUpdate):
    day: dt.date | None = None
    reminder_time: str | None = Field(default=None, pattern=r'^([01][0-9]|2[0-3]):[0-5][0-9]$')

    @field_validator('day', 'state')
    @classmethod
    def validate_required_values(cls, value):
        if value is None:
            raise ValueError('Day and state cannot be null')
        return value


class PlannerDayItemSchema(PlannerItemContent):
    id: int
    day: dt.date
    state: PlannerItemState

    reminder_time: str | None = None
    reminder_status: NotificationStatus | None = None
    reminder_error: str | None = None
    reminder_send_dt: dt.datetime | None = None


class ReorderDayItemsSchema(BaseModel):
    ordered_item_ids: list[int]


class CopyDayItemSchema(BaseModel):
    day: dt.date


class SnoozeDayItemSchema(BaseModel):
    day: dt.date
