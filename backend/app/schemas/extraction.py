from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

MAX_ITEMS = 100

class ExtractedTask(BaseModel):
    title: str
    due_date: str | None = None
    owner: str | None = None


class ExtractedDate(BaseModel):
    date: str
    description: str


class ExtractedEntity(BaseModel):
    name: str
    type: Literal[
        "person", "organization", "location", "amount", "technology", "regulation", "other"
    ] = "other"
    context: str | None = None


class ExtractionResult(BaseModel):
    tasks: list[ExtractedTask] = Field(default_factory=list)
    requirements: list[str] = Field(default_factory=list)
    key_dates: list[ExtractedDate] = Field(default_factory=list)
    entities: list[ExtractedEntity] = Field(default_factory=list)
    @field_validator("tasks", "requirements", "key_dates", "entities")
    @classmethod
    def _cap_length(cls, value):
        return value[:MAX_ITEMS]

class ExtractionOut(ExtractionResult):
    markdown: str          # ready-to-save note content
    truncated: bool = False  # True if only the first part of a long document was analysed
    analysed_chars: int = 0
    total_chars: int = 0
    sections_total: int = 1
    sections_failed: int = 0
    items_truncated: bool = False

class JobStarted(BaseModel):
    job_id: str