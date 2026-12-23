from __future__ import annotations

import uuid

from pydantic import BaseModel, Field, field_validator

MAX_ITEMS = 40


class Difference(BaseModel):
    topic: str
    in_first: str
    in_second: str


class Conflict(BaseModel):
    topic: str
    first_says: str
    second_says: str


class ComparisonResult(BaseModel):
    overview: str = ""
    similarities: list[str] = Field(default_factory=list)
    differences: list[Difference] = Field(default_factory=list)
    conflicts: list[Conflict] = Field(default_factory=list)
    only_in_first: list[str] = Field(default_factory=list)
    only_in_second: list[str] = Field(default_factory=list)

    @field_validator(
        "similarities", "differences", "conflicts", "only_in_first", "only_in_second"
    )
    @classmethod
    def _cap_length(cls, value):
        return value[:MAX_ITEMS]


class CompareRequest(BaseModel):
    document_ids: list[uuid.UUID] = Field(min_length=2, max_length=2)