"""Pydantic v2 request/response schemas (``extra="forbid"``)."""

from __future__ import annotations

import json
from typing import Annotated, Any

from fastapi import Path
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.bus import is_valid_event_type

MAX_ID = 2**63 - 1
LIST_MAX_VALUES = 5000
LIST_NAME_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,31}$"
# Path ids: only the upper bound (-> 422 instead of an OverflowError 500). 0 and negatives stay a 404.
PathId = Annotated[int, Path(le=MAX_ID)]
ListName = Annotated[str, Path(pattern=LIST_NAME_PATTERN)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PairRequest(Strict):
    code: str = Field(max_length=64)
    device_name: str | None = Field(default=None, min_length=1, max_length=64)


class PairedDevice(Strict):
    id: int
    name: str
    created_at: str


class PairResponse(Strict):
    device: PairedDevice
    token: str


EVENT_DATA_MAX_BYTES = 16 * 1024
EVENT_DATA_MAX_DEPTH = 8


def _depth(value: object, level: int = 1) -> int:
    """Nesting depth of JSON containers; stops descending past the limit."""
    if level > EVENT_DATA_MAX_DEPTH:
        return level
    children = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    return max((_depth(c, level + 1) for c in children), default=level)


class EventRequest(Strict):
    type: str
    ts: AwareDatetime | None = None
    data: dict[str, Any] = Field(default_factory=dict)

    @field_validator("type")
    @classmethod
    def _type(cls, v: str) -> str:
        if not is_valid_event_type(v):
            raise ValueError("tipo de evento no válido (p. ej. 'context.wifi_connected')")
        return v

    @field_validator("data")
    @classmethod
    def _data(cls, v: dict[str, Any]) -> dict[str, Any]:
        if len(json.dumps(v, separators=(",", ":"), ensure_ascii=False).encode()) > EVENT_DATA_MAX_BYTES:
            raise ValueError("data supera 16 KB")
        if _depth(v) > EVENT_DATA_MAX_DEPTH:
            raise ValueError("data tiene más de 8 niveles de anidación")
        return v


ListValue = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]
LIST_CHANGE_MAX = 100


class ListValues(Strict):
    values: list[ListValue] = Field(max_length=LIST_MAX_VALUES)


class ListChange(Strict):
    add: list[ListValue] = Field(default_factory=list, max_length=LIST_CHANGE_MAX)
    remove: list[ListValue] = Field(default_factory=list, max_length=LIST_CHANGE_MAX)
