"""Configuration models for calendar-sync."""

from __future__ import annotations

import tomllib
from enum import StrEnum
from pathlib import Path
from typing import Annotated

from pydantic import (
    AfterValidator,
    AnyHttpUrl,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
)

DEFAULT_IDENTITY_FIELDS: list[str] = ["DTSTART", "DTEND", "SUMMARY"]
DEFAULT_IGNORE_FIELDS: list[str] = ["DTSTAMP", "SEQUENCE"]
TARGET_PATTERN = r"^[A-Za-z0-9._-]{1,64}$"


def _normalize_fields(fields: list[str]) -> list[str]:
    return [field.upper() for field in fields]


NormalizedFields = Annotated[list[str], AfterValidator(_normalize_fields)]

_MODEL_CONFIG = ConfigDict(
    extra="forbid",
    frozen=True,
    hide_input_in_errors=True,
)


class Identity(StrEnum):
    UID = "uid"
    CONTENT = "content"


class ConfigError(Exception):
    """Raised when a configuration file cannot be loaded or validated."""


class CalDavConfig(BaseModel):
    model_config = _MODEL_CONFIG

    url: AnyHttpUrl
    user: Annotated[str, Field(min_length=1)]
    password: Annotated[SecretStr, Field(min_length=1)]


class Entry(BaseModel):
    model_config = _MODEL_CONFIG

    name: Annotated[str, Field(min_length=1)]
    target: Annotated[str, Field(pattern=TARGET_PATTERN)]
    url: Annotated[SecretStr, Field(min_length=1)]
    identity: Identity = Identity.UID
    identity_fields: NormalizedFields = DEFAULT_IDENTITY_FIELDS
    ignore_fields: NormalizedFields = DEFAULT_IGNORE_FIELDS
    timeout: Annotated[float, Field(gt=0)] = 60.0


def _unique_names(entries: list[Entry]) -> list[Entry]:
    seen: set[str] = set()
    for entry in entries:
        if entry.name in seen:
            raise ValueError(f"duplicate sync entry {entry.name!r}")
        seen.add(entry.name)
    return entries


class Config(BaseModel):
    model_config = _MODEL_CONFIG

    caldav: CalDavConfig
    sync: Annotated[list[Entry], Field(min_length=1), AfterValidator(_unique_names)]


def load_config(path: Path) -> Config:
    """Load and validate the TOML configuration file."""
    try:
        raw = tomllib.loads(path.read_text())
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ConfigError(f"{path}: {error}") from error

    try:
        return Config.model_validate(raw)
    except ValidationError as error:
        raise ConfigError(f"{path}: {error}") from error
