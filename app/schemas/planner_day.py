from datetime import date
from pydantic import BaseModel

from app.const.planner import PlannerItemState
from app.schemas.planner_item import PlannerItemContent, PlannerItemUpdate


class PlannerDayItemCreateSchema(PlannerItemContent):
    day: date


class PlannerDayItemUpdateSchema(PlannerItemUpdate):
    day: date | None = None


class PlannerDayItemSchema(PlannerItemContent):
    id: int
    day: date
    state: PlannerItemState


class ReorderDayItemsSchema(BaseModel):
    ordered_item_ids: list[int]


class CopyDayItemSchema(BaseModel):
    day: date


class SnoozeDayItemSchema(BaseModel):
    day: date
