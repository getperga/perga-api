import datetime as dt
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict


class PlannerDigestContext(BaseModel):
    model_config = ConfigDict(extra='forbid')

    day: dt.date
    items: list[str]


@dataclass(frozen=True)
class PlannerDigestEmail:
    subject: str
    text: str
    html: str
