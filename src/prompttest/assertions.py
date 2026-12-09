"""Assertions that score a model response against a case's expect list."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

_FENCED_JSON = re.compile(
    r"^```(?:json)?\s*\n(.*)\n```\s*$",
    re.DOTALL | re.IGNORECASE,
)


@dataclass(frozen=True)
class AssertionResult:
    name: str
    passed: bool
    message: str


def run_assertions(output: str, expect: list[dict[str, Any]]) -> list[AssertionResult]:
    """Run every assertion in *expect* against *output*."""
    results: list[AssertionResult] = []
    if not isinstance(expect, list):
        return [
            AssertionResult(
                name="expect",
                passed=False,
                message="`expect` must be a list of assertion mappings",
            )
        ]
    if not expect:
        return [
            AssertionResult(
                name="expect",
                passed=False,
                message="`expect` must contain at least one assertion",
            )
        ]

    for index, item in enumerate(expect):
        if not isinstance(item, dict) or not item:
            results.append(
                AssertionResult(
                    name=f"expect[{index}]",
                    passed=False,
                    message="each `expect` item must be a non-empty mapping, "
                    "e.g. `{contains: bug}`",
                )
            )
            continue
        for key, value in item.items():
            checker = _ASSERTIONS.get(key)
            if checker is None:
                known = ", ".join(sorted(_ASSERTIONS))
                results.append(
                    AssertionResult(
                        name=key,
                        passed=False,
                        message=f"unknown assertion '{key}' (known: {known})",
                    )
                )
            else:
                results.append(checker(output, value))
    return results


def _as_str(value: Any) -> str:
    return value if isinstance(value, str) else str(value)


def _preview(text: str, limit: int = 200) -> str:
    text = text.replace("\n", "\\n")
    if len(text) > limit:
        return text[:limit] + "..."
    return text


def _contains(output: str, value: Any) -> AssertionResult:
    if isinstance(value, list):
        return AssertionResult(
            "contains",
            False,
            "contains expects a string; use contains_all or contains_any for lists",
        )
    needle = _as_str(value)
    if needle in output:
        return AssertionResult("contains", True, f"found {needle!r}")
    return AssertionResult(
        "contains",
        False,
        f"expected {needle!r} to appear in output: {_preview(output)!r}",
    )


def _contains_ignore_case(output: str, value: Any) -> AssertionResult:
    if isinstance(value, list):
        return AssertionResult(
            "contains_ignore_case",
            False,
            "contains_ignore_case expects a string; use contains_all or contains_any for lists",
        )
    needle = _as_str(value)
    if needle.lower() in output.lower():
        return AssertionResult("contains_ignore_case", True, f"found {needle!r}")
    return AssertionResult(
        "contains_ignore_case",
        False,
        f"expected {needle!r} (ignore case) to appear in output: {_preview(output)!r}",
    )


def _not_contains(output: str, value: Any) -> AssertionResult:
    if isinstance(value, list):
        return AssertionResult(
            "not_contains",
            False,
            "not_contains expects a string; list items are not checked individually",
        )
    needle = _as_str(value)
    if needle not in output:
        return AssertionResult("not_contains", True, f"did not find {needle!r}")
    return AssertionResult(
        "not_contains",
        False,
        f"expected {needle!r} not to appear in output: {_preview(output)!r}",
    )


def _contains_all(output: str, value: Any) -> AssertionResult:
    if not isinstance(value, list) or not value:
        return AssertionResult(
            "contains_all", False, "contains_all expects a non-empty list of strings"
        )
    missing = [item for item in value if _as_str(item) not in output]
    if not missing:
        return AssertionResult("contains_all", True, "found all expected substrings")
    shown = ", ".join(repr(_as_str(item)) for item in missing)
    return AssertionResult(
        "contains_all",
        False,
        f"missing {shown} in output: {_preview(output)!r}",
    )


def _contains_any(output: str, value: Any) -> AssertionResult:
    if not isinstance(value, list) or not value:
        return AssertionResult(
            "contains_any", False, "contains_any expects a non-empty list of strings"
        )
    for item in value:
        if _as_str(item) in output:
            return AssertionResult(
                "contains_any", True, f"found {_as_str(item)!r}"
            )
    options = ", ".join(repr(_as_str(item)) for item in value)
    return AssertionResult(
        "contains_any",
        False,
        f"expected one of {options} in output: {_preview(output)!r}",
    )


def _regex(output: str, value: Any) -> AssertionResult:
    pattern = _as_str(value)
    try:
        compiled = re.compile(pattern, re.MULTILINE)
    except re.error as exc:
        return AssertionResult("regex", False, f"invalid regex {pattern!r}: {exc}")
    if compiled.search(output):
        return AssertionResult("regex", True, f"matched {pattern!r}")
    return AssertionResult(
        "regex",
        False,
        f"regex {pattern!r} did not match output: {_preview(output)!r}",
    )


def _not_regex(output: str, value: Any) -> AssertionResult:
    pattern = _as_str(value)
    try:
        compiled = re.compile(pattern, re.MULTILINE)
    except re.error as exc:
        return AssertionResult("not_regex", False, f"invalid regex {pattern!r}: {exc}")
    if compiled.search(output):
        return AssertionResult(
            "not_regex",
            False,
            f"not_regex {pattern!r} matched output: {_preview(output)!r}",
        )
    return AssertionResult("not_regex", True, f"did not match {pattern!r}")


def _equals(output: str, value: Any) -> AssertionResult:
    expected = _as_str(value).strip()
    actual = output.strip()
    if actual == expected:
        return AssertionResult("equals", True, "output matched")
    return AssertionResult(
        "equals",
        False,
        f"expected {expected!r}, got {actual!r}",
    )


def _equals_exact(output: str, value: Any) -> AssertionResult:
    expected = _as_str(value)
    if output == expected:
        return AssertionResult("equals_exact", True, "output matched exactly")
    return AssertionResult(
        "equals_exact",
        False,
        f"expected {expected!r}, got {output!r}",
    )


def _equals_ignore_case(output: str, value: Any) -> AssertionResult:
    expected = _as_str(value).strip()
    actual = output.strip()
    if actual.lower() == expected.lower():
        return AssertionResult("equals_ignore_case", True, "output matched")
    return AssertionResult(
        "equals_ignore_case",
        False,
        f"expected {expected!r} (ignore case), got {actual!r}",
    )


def _starts_with(output: str, value: Any) -> AssertionResult:
    prefix = _as_str(value)
    if output.startswith(prefix) or output.lstrip().startswith(prefix):
        return AssertionResult("starts_with", True, f"starts with {prefix!r}")
    return AssertionResult(
        "starts_with",
        False,
        f"expected output to start with {prefix!r}: {_preview(output)!r}",
    )


def _ends_with(output: str, value: Any) -> AssertionResult:
    suffix = _as_str(value)
    if output.endswith(suffix) or output.rstrip().endswith(suffix):
        return AssertionResult("ends_with", True, f"ends with {suffix!r}")
    return AssertionResult(
        "ends_with",
        False,
        f"expected output to end with {suffix!r}: {_preview(output)!r}",
    )


def _min_chars(output: str, value: Any) -> AssertionResult:
    try:
        minimum = int(value)
    except (TypeError, ValueError):
        return AssertionResult("min_chars", False, "min_chars expects an integer")
    length = len(output)
    if length >= minimum:
        return AssertionResult("min_chars", True, f"length {length} >= {minimum}")
    return AssertionResult(
        "min_chars",
        False,
        f"output is {length} character(s); expected at least {minimum}",
    )


def _max_chars(output: str, value: Any) -> AssertionResult:
    try:
        maximum = int(value)
    except (TypeError, ValueError):
        return AssertionResult("max_chars", False, "max_chars expects an integer")
    length = len(output)
    if length <= maximum:
        return AssertionResult("max_chars", True, f"length {length} <= {maximum}")
    return AssertionResult(
        "max_chars",
        False,
        f"output is {length} character(s); expected at most {maximum}",
    )


def _min_words(output: str, value: Any) -> AssertionResult:
    try:
        minimum = int(value)
    except (TypeError, ValueError):
        return AssertionResult("min_words", False, "min_words expects an integer")
    count = len(output.split())
    if count >= minimum:
        return AssertionResult("min_words", True, f"{count} word(s) >= {minimum}")
    return AssertionResult(
        "min_words",
        False,
        f"output has {count} word(s); expected at least {minimum}",
    )


def _max_words(output: str, value: Any) -> AssertionResult:
    try:
        maximum = int(value)
    except (TypeError, ValueError):
        return AssertionResult("max_words", False, "max_words expects an integer")
    count = len(output.split())
    if count <= maximum:
        return AssertionResult("max_words", True, f"{count} word(s) <= {maximum}")
    return AssertionResult(
        "max_words",
        False,
        f"output has {count} word(s); expected at most {maximum}",
    )


def _not_empty(output: str, value: Any) -> AssertionResult:
    should_be_nonempty = bool(value)
    empty = output.strip() == ""
    if should_be_nonempty and empty:
        return AssertionResult("not_empty", False, "output was empty")
    if not should_be_nonempty and not empty:
        return AssertionResult(
            "not_empty",
            False,
            f"expected empty output, got {_preview(output)!r}",
        )
    return AssertionResult("not_empty", True, "ok")


def _one_of(output: str, value: Any) -> AssertionResult:
    if not isinstance(value, list) or not value:
        return AssertionResult("one_of", False, "one_of expects a non-empty list")
    actual = output.strip()
    options = [_as_str(item) for item in value]
    if actual in options:
        return AssertionResult("one_of", True, f"output was {actual!r}")
    shown = ", ".join(repr(item) for item in options)
    return AssertionResult(
        "one_of",
        False,
        f"expected one of {shown}, got {actual!r}",
    )


def _strip_json_candidate(output: str) -> str:
    text = output.strip()
    match = _FENCED_JSON.match(text)
    if match:
        return match.group(1).strip()
    return text


def _parse_json(output: str) -> Any:
    candidates = [_strip_json_candidate(output)]
    raw = output.strip()
    if raw not in candidates:
        candidates.append(raw)
    last_error: json.JSONDecodeError | None = None
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError as exc:
            last_error = exc
    assert last_error is not None
    raise last_error


def _is_json(output: str, value: Any) -> AssertionResult:
    should_be_json = bool(value)
    try:
        _parse_json(output)
        is_json = True
        error = ""
    except json.JSONDecodeError as exc:
        is_json = False
        error = str(exc)
    if should_be_json and not is_json:
        return AssertionResult(
            "is_json",
            False,
            f"output is not valid JSON ({error}): {_preview(output)!r}",
        )
    if not should_be_json and is_json:
        return AssertionResult("is_json", False, "expected output not to be valid JSON")
    return AssertionResult("is_json", True, "ok")


def _json_has(output: str, value: Any) -> AssertionResult:
    if not isinstance(value, dict) or not value:
        return AssertionResult(
            "json_has",
            False,
            "json_has expects a mapping of keys to expected values",
        )
    try:
        parsed = _parse_json(output)
    except json.JSONDecodeError as exc:
        return AssertionResult(
            "json_has",
            False,
            f"output is not valid JSON ({exc}): {_preview(output)!r}",
        )
    if not isinstance(parsed, dict):
        return AssertionResult(
            "json_has",
            False,
            f"expected a JSON object, got {type(parsed).__name__}",
        )
    missing = [key for key in value if key not in parsed]
    mismatches = [
        key
        for key, expected in value.items()
        if key in parsed and parsed[key] != expected
    ]
    if missing or mismatches:
        parts: list[str] = []
        if missing:
            parts.append("missing keys: " + ", ".join(repr(k) for k in missing))
        if mismatches:
            detail = ", ".join(
                f"{key!r}: expected {value[key]!r}, got {parsed[key]!r}"
                for key in mismatches
            )
            parts.append(detail)
        return AssertionResult("json_has", False, "; ".join(parts))
    return AssertionResult("json_has", True, "JSON object had the expected values")


def _json_schema_type(value: Any, kind: str) -> bool:
    if kind == "integer":
        return type(value) is int or (type(value) is float and value.is_integer())
    if kind == "number":
        return type(value) in (int, float)
    return isinstance(value, {"object": dict, "array": list, "string": str,
                              "boolean": bool, "null": type(None)}[kind])


def _json_equal(left: Any, right: Any) -> bool:
    if type(left) in (int, float) and type(right) in (int, float):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_json_equal(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(_json_equal(a, b) for a, b in zip(left, right))
    return left == right


def _check_schema(schema: Any, path: str = "$") -> None:
    if not isinstance(schema, dict):
        raise TypeError(f"{path}: expected a schema object")
    supported = {"type", "required", "properties", "enum", "$schema", "$comment", "title", "description"}
    unknown = schema.keys() - supported
    if unknown:
        raise ValueError(f"{path}: unsupported keyword(s): {', '.join(map(str, unknown))}")
    if "type" in schema:
        kinds = schema["type"]
        kinds = kinds if isinstance(kinds, list) else [kinds]
        known = {"object", "array", "string", "integer", "number", "boolean", "null"}
        if not kinds or any(not isinstance(kind, str) or kind not in known for kind in kinds):
            raise ValueError(f"{path}: type must name supported JSON types")
    if "required" in schema:
        required = schema["required"]
        if not isinstance(required, list) or any(not isinstance(key, str) for key in required):
            raise ValueError(f"{path}: required must be a list of strings")
    if "properties" in schema:
        properties = schema["properties"]
        if not isinstance(properties, dict) or any(not isinstance(key, str) for key in properties):
            raise ValueError(f"{path}: properties must map string names to schema objects")
        for key, child in properties.items():
            _check_schema(child, f"{path}.{key}")
    if "enum" in schema:
        if not isinstance(schema["enum"], list) or not schema["enum"]:
            raise ValueError(f"{path}: enum must be a non-empty list")
        json.dumps(schema["enum"], allow_nan=False)


def _schema_mismatch(value: Any, schema: dict[str, Any], path: str = "$") -> str | None:
    if "type" in schema:
        kinds = schema["type"]
        kinds = kinds if isinstance(kinds, list) else [kinds]
        if not any(_json_schema_type(value, kind) for kind in kinds):
            return f"{path}: expected type {' or '.join(kinds)}"
    if "enum" in schema and not any(_json_equal(value, option) for option in schema["enum"]):
        return f"{path}: value is not in enum"
    if isinstance(value, dict):
        missing = [key for key in schema.get("required", []) if key not in value]
        if missing:
            return f"{path}: missing required key(s): {', '.join(missing)}"
        for key, child in schema.get("properties", {}).items():
            if key in value:
                error = _schema_mismatch(value[key], child, f"{path}.{key}")
                if error:
                    return error
    return None


def _refuse_json_constant(name: str) -> None:
    raise ValueError(f"nonstandard JSON constant {name}")


def _json_schema(output: str, value: Any) -> AssertionResult:
    try:
        schema = json.loads(value, parse_constant=_refuse_json_constant) if isinstance(value, str) else value
        _check_schema(schema)
    except (ValueError, TypeError, RecursionError) as exc:
        return AssertionResult("json_schema", False, f"invalid schema: {exc}")
    try:
        if not isinstance(output, str):
            raise TypeError("expected a string")
        parsed = json.loads(_strip_json_candidate(output), parse_constant=_refuse_json_constant)
    except (ValueError, TypeError, RecursionError) as exc:
        return AssertionResult("json_schema", False, f"output is not valid JSON: {exc}")
    try:
        error = _schema_mismatch(parsed, schema)
    except RecursionError:
        return AssertionResult("json_schema", False, "JSON/schema nesting is too deep")
    return AssertionResult("json_schema", error is None, error or "JSON matched the schema")


def _parse_json_path(path: Any) -> list[str | int]:
    if not isinstance(path, str) or not path:
        raise ValueError("expected a non-empty path such as 'user.roles[0]'")
    segments: list[str | int] = []
    for chunk in path.split("."):
        if not chunk:
            raise ValueError("empty segment")
        rest = chunk
        if not chunk.startswith("["):
            end = 0
            while end < len(chunk) and chunk[end] not in "[]":
                end += 1
            if end == 0:
                raise ValueError(f"empty segment in {chunk!r}")
            segments.append(chunk[:end])
            rest = chunk[end:]
        while rest:
            if rest[0] != "[":
                raise ValueError(f"unexpected {rest[0]!r} after a key in {chunk!r}")
            close = rest.find("]")
            if close < 0:
                raise ValueError(f"unclosed '[' in {chunk!r}")
            digits = rest[1:close]
            if not digits.isdigit():
                raise ValueError(
                    f"index {digits!r} is not a non-negative integer in {chunk!r}"
                )
            segments.append(int(digits))
            rest = rest[close + 1:]
    return segments


def _resolve_json_path(parsed: Any, segments: list[str | int]) -> tuple[bool, Any]:
    current = parsed
    for segment in segments:
        if isinstance(segment, int):
            if not isinstance(current, list) or segment >= len(current):
                return False, None
            current = current[segment]
        else:
            if not isinstance(current, dict) or segment not in current:
                return False, None
            current = current[segment]
    return True, current


def _json_path(output: str, value: Any) -> AssertionResult:
    if not isinstance(value, dict) or "path" not in value or "equals" not in value:
        return AssertionResult(
            "json_path",
            False,
            "json_path expects a mapping with `path` and `equals`, "
            "e.g. `{path: user.roles[0], equals: admin}`",
        )
    path = value["path"]
    try:
        segments = _parse_json_path(path)
    except ValueError as exc:
        return AssertionResult("json_path", False, f"invalid json_path {path!r}: {exc}")
    try:
        parsed = _parse_json(output)
    except (json.JSONDecodeError, RecursionError) as exc:
        return AssertionResult(
            "json_path",
            False,
            f"output is not valid JSON ({exc}): {_preview(output)!r}",
        )
    found, actual = _resolve_json_path(parsed, segments)
    if not found:
        return AssertionResult(
            "json_path",
            False,
            f"path {path!r} not found in output: {_preview(output)!r}",
        )
    expected = value["equals"]
    if _json_equal(actual, expected):
        return AssertionResult("json_path", True, f"{path!r} resolved to {actual!r}")
    return AssertionResult(
        "json_path",
        False,
        f"{path!r}: expected {expected!r}, got {actual!r}",
    )


_ASSERTIONS: dict[str, Callable[[str, Any], AssertionResult]] = {
    "contains": _contains,
    "contains_ignore_case": _contains_ignore_case,
    "not_contains": _not_contains,
    "contains_all": _contains_all,
    "contains_any": _contains_any,
    "regex": _regex,
    "not_regex": _not_regex,
    "equals": _equals,
    "equals_exact": _equals_exact,
    "equals_ignore_case": _equals_ignore_case,
    "starts_with": _starts_with,
    "ends_with": _ends_with,
    "min_chars": _min_chars,
    "max_chars": _max_chars,
    "min_words": _min_words,
    "max_words": _max_words,
    "not_empty": _not_empty,
    "one_of": _one_of,
    "is_json": _is_json,
    "json_has": _json_has,
    "json_schema": _json_schema,
    "json_path": _json_path,
}

KNOWN_ASSERTIONS = frozenset(_ASSERTIONS)
