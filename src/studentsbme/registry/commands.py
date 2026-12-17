from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, TypeAdapter, field_validator


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True, frozen=True)
    revision: int = Field(ge=0)


class Provider(Command):
    action: Literal["provider"]
    name: str = Field(pattern=r"^[\p{L}\p{N}][\p{L}\p{N} ._-]{0,59}$")
    kind: Literal["openai", "gemini", "anthropic"]


class Existing(Command):
    provider: str = Field(pattern="^[a-f0-9]{32}$")


class Model(Existing):
    action: Literal["model"]
    model: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,119}$")
    route: Literal["general", "quiz", "jozve", "vision", "audio"]
    priority: int = Field(ge=1, le=999)
    timeout: int = Field(ge=1, le=300)
    cap: int = Field(ge=1, le=65536)


class Stage(Existing):
    action: Literal["stage"]
    secret: SecretStr

    @field_validator("secret")
    @classmethod
    def validate_token(cls, value):
        raw = value.get_secret_value()
        if not 1 <= len(raw) <= 4096 or not raw.isascii() or not raw.isprintable() or " " in raw:
            raise ValueError("invalid credential")
        return value


class Discard(Existing):
    action: Literal["discard", "remove_provider", "revoke"]


class Remove(Existing):
    action: Literal["remove_model"]
    model_id: str = Field(pattern="^[a-f0-9]{32}$")
    route: Literal["general", "quiz", "jozve", "vision", "audio"]


class Control(Existing):
    action: Literal["probe", "enable", "disable"]
    model_id: str = Field(pattern="^[a-f0-9]{32}$")
    route: Literal["general", "quiz", "jozve"]


class Priority(Existing):
    action: Literal["priority"]
    model_id: str = Field(pattern="^[a-f0-9]{32}$")
    route: Literal["general", "quiz", "jozve"]
    priority: int = Field(ge=1, le=999)


class Fallback(Command):
    action: Literal["fallback"]
    route: Literal["general", "quiz", "jozve"]
    legacy: bool


COMMAND = TypeAdapter(
    Annotated[
        Provider | Model | Stage | Discard | Remove | Control | Priority | Fallback,
        Field(discriminator="action"),
    ]
)
