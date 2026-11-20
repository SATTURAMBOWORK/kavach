from typing import Literal

from pydantic import BaseModel, Field

from app.models.verdict import Language


class Entities(BaseModel):
    urls: list[str] = Field(default_factory=list)
    domains: list[str] = Field(default_factory=list)
    phone_numbers: list[str] = Field(default_factory=list)
    upi_ids: list[str] = Field(default_factory=list)
    amounts: list[str] = Field(default_factory=list)
    organisations: list[str] = Field(default_factory=list)


class NormalisedInput(BaseModel):
    """What the agent works on. `text` is already redacted."""

    source: Literal["text", "image", "audio"]
    text: str
    language: Language
    entities: Entities
    redactions: dict[str, int] = Field(default_factory=dict)
