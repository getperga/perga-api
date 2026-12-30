import datetime as dt

from pydantic import BaseModel, ConfigDict


class NotesImportResponseSchema(BaseModel):
    imported_count: int
    error_count: int


class NotesImportErrorSchema(BaseModel):
    path: str
    message: str


class NotesImportHistorySchema(NotesImportResponseSchema):
    model_config = ConfigDict(from_attributes=True)

    id: int
    created_dt: dt.datetime
    filename: str
    file_count: int
    errors: list[NotesImportErrorSchema]
