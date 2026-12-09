"""Replace {{variable}} placeholders in a prompt template."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Any

from prompttest.errors import EnvVarError, InterpolateError

_PLACEHOLDER = re.compile(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}")

# ${NAME} or ${NAME:-default}. The variable name follows shell rules, and the
# default may contain any character except a closing brace.
_ENV_PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def find_placeholders(template: str) -> list[str]:
    """Return placeholder names in the order they first appear."""
    seen: set[str] = set()
    names: list[str] = []
    for match in _PLACEHOLDER.finditer(template):
        name = match.group(1)
        if name not in seen:
            seen.add(name)
            names.append(name)
    return names


def interpolate(template: str, variables: dict[str, Any] | None) -> str:
    """Replace ``{{name}}`` with ``str(variables[name])``.

    Missing names raise :class:`InterpolateError`. Values are converted with
    ``str(...)``. Unused variables are ignored.
    """
    variables = variables or {}
    missing: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in variables:
            missing.append(name)
            return match.group(0)
        return str(variables[name])

    rendered = _PLACEHOLDER.sub(_replace, template)
    if missing:
        # Preserve order, drop duplicates.
        unique = list(dict.fromkeys(missing))
        names = ", ".join(unique)
        raise InterpolateError(
            f"Missing template variable{'s' if len(unique) != 1 else ''}: {names}"
        )
    return rendered


def expand_env(text: str, environ: Mapping[str, str] | None = None) -> str:
    """Replace ``${NAME}`` with the environment variable ``NAME``.

    ``${NAME:-default}`` falls back to *default* when ``NAME`` is unset or
    empty, like the shell's ``:-`` expansion. A reference without a default
    that cannot be resolved raises :class:`EnvVarError`, and the message names
    only the variable: values are never echoed back.
    """
    environ = os.environ if environ is None else environ
    missing: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1)
        default = match.group(2)
        value = environ.get(name)
        if value:
            return value
        if default is not None:
            return default
        missing.append(name)
        return match.group(0)

    rendered = _ENV_PLACEHOLDER.sub(_replace, text)
    if missing:
        unique = list(dict.fromkeys(missing))
        names = ", ".join(unique)
        raise EnvVarError(
            f"Missing environment variable{'s' if len(unique) != 1 else ''}: {names}. "
            "Set it in the environment or give a default with ${NAME:-default}."
        )
    return rendered


def expand_env_value(value: Any, environ: Mapping[str, str] | None = None) -> Any:
    """Recursively expand ``${NAME}`` references in strings, lists and mappings."""
    if isinstance(value, str):
        return expand_env(value, environ)

    if isinstance(value, list):
        return [expand_env_value(item, environ) for item in value]

    if isinstance(value, dict):
        return {
            key: expand_env_value(item, environ) for key, item in value.items()
        }

    return value


def interpolate_value(value: Any, variables: dict[str, Any]) -> Any:
    """Recursively interpolate placeholders in strings, lists and mappings."""
    if isinstance(value, str):
        return interpolate(value, variables)

    if isinstance(value, list):
        return [interpolate_value(item, variables) for item in value]

    if isinstance(value, dict):
        return {
            key: interpolate_value(item, variables)
            for key, item in value.items()
        }

    return value
