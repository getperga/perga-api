from pydantic import BaseModel

from app.const.planner import PlannerAgendaType, PlannerItemState, PlannerAgendaAction
from app.schemas.planner_item import PlannerItemContent, PlannerItemUpdate


class PlannerAgendaCreateSchema(BaseModel):
    agenda_type: PlannerAgendaType
    name: str
    index: int | None = None


class PlannerAgendaUpdateSchema(BaseModel):
    name: str | None = None
    index: int | None = None
    agenda_type: PlannerAgendaType | None = None


class PlannerAgendaSchema(BaseModel):
    id: int
    agenda_type: str
    name: str
    index: int
    todo_items_cnt: int = 0
    completed_items_cnt: int = 0

    class Config:
        from_attributes = True


# Agenda Item schemas
class PlannerAgendaItemCreateSchema(PlannerItemContent):
    agenda_id: int


class PlannerAgendaItemUpdateSchema(PlannerItemUpdate):
    agenda_id: int | None = None


class PlannerAgendaItemSchema(PlannerItemContent):
    id: int
    agenda_id: int
    index: int
    state: PlannerItemState


class PlannerAgendasWithItemsSchema(BaseModel):
    agendas: list[PlannerAgendaSchema]
    items: dict[int, list[PlannerAgendaItemSchema]]


class ReorderAgendaItemsSchema(BaseModel):
    ordered_item_ids: list[int]


class ReorderAgendasSchema(BaseModel):
    ordered_agenda_ids: list[int]


class CopyAgendaItemSchema(BaseModel):
    agenda_id: int


class MoveAgendaItemSchema(BaseModel):
    agenda_id: int


class PlannerAgendaActionSchema(BaseModel):
    action: PlannerAgendaAction
