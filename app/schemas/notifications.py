import datetime as dt
from dataclasses import dataclass

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.const.planner import PlannerItemState


class PlannerDigestItem(BaseModel):
    text: str
    state: PlannerItemState

    @property
    def label(self) -> str:
        return self.state.value.capitalize()


class PlannerDigestContext(BaseModel):
    model_config = ConfigDict(extra='forbid')

    day: dt.date
    today_items: list[str] = Field(validation_alias=AliasChoices('today_items', 'items'))
    yesterday_items: list[PlannerDigestItem] = Field(default_factory=list)


@dataclass(frozen=True)
class PlannerDigestEmail:
    subject: str
    text: str
    html: str
    inline_pngs: dict[str, bytes]
