"""In-memory representation of a prompttest suite."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ProviderConfig:
    name: str = "mock"
    responses: dict[str, str] = field(default_factory=dict)
    default_response: str | None = None
    model: str | None = None
    base_url: str | None = None
    temperature: float = 0.0
    timeout: float = 30.0
    api_key_env: str = "OPENAI_API_KEY"


@dataclass(frozen=True)
class Case:
    name: str
    vars: dict[str, Any] = field(default_factory=dict)
    expect: list[dict[str, Any]] = field(default_factory=list)
    response: str | None = None
    skip: bool = False
    skip_reason: str | None = None
    timeout: float | None = None
    tags: tuple[str, ...] = ()
    repeat: int = 1
    pass_threshold: float = 1.0


@dataclass(frozen=True)
class Suite:
    name: str
    path: Path
    prompt_template: str
    provider: ProviderConfig
    cases: list[Case]
