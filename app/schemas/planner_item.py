from pydantic import BaseModel, Field, model_validator

from app.const.planner import PLANNER_ITEM_TEXT_LIMIT, PlannerItemState


class PlannerNoteLink(BaseModel):
    note_id: int = Field(gt=0, strict=True)
    offset: int = Field(ge=0, strict=True)


class PlannerItemContent(BaseModel):
    text: str = Field(max_length=PLANNER_ITEM_TEXT_LIMIT)
    note_links: list[PlannerNoteLink] = Field(default_factory=list, max_length=PLANNER_ITEM_TEXT_LIMIT)

    @model_validator(mode='after')
    def validate_note_link_offsets(self):
        previous_link_offset = -1
        for link in self.note_links:
            if not self.text or link.offset <= previous_link_offset or self.text[link.offset:link.offset + 1] != '@':
                raise ValueError('Note links must point to distinct @ characters in text order')
            previous_link_offset = link.offset
        return self


class PlannerItemUpdate(PlannerItemContent):
    text: str | None = Field(default=None, max_length=PLANNER_ITEM_TEXT_LIMIT)
    state: PlannerItemState | None = None

    @model_validator(mode='after')
    def validate_text_and_note_links_update(self):
        if 'text' in self.model_fields_set:
            if self.text is None:
                raise ValueError('Item text cannot be null')
            # replacing the text also replaces the offsets, even for plain text clients
            self.model_fields_set.add('note_links')
        elif 'note_links' in self.model_fields_set:
            raise ValueError('Send text together with note links')
        return self
