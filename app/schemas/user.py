from pydantic import BaseModel, ConfigDict, computed_field, Field


class UserSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str
    google_id: str | None = None
    hashed_password: str | None = Field(None, exclude=True)

    @computed_field
    @property
    def has_password(self) -> bool:
        return bool(self.hashed_password)


class UserCreateSchema(BaseModel):
    username: str
    email: str
    password: str


class UserUpdateSchema(BaseModel):
    model_config = ConfigDict(extra='forbid')

    username: str | None = None
    email: str | None = None


class PasswordChangeSchema(BaseModel):
    current_password: str | None = None  # can be None in case of google auth signup
    new_password: str
