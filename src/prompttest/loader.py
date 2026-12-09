"""Load and validate YAML prompttest suites."""

from __future__ import annotations

import csv
import json
import math
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml

from prompttest.errors import EnvVarError, InterpolateError, SuiteLoadError
from prompttest.interpolate import expand_env, expand_env_value, interpolate_value
from prompttest.model import Case, ProviderConfig, Suite


def _expand_env(text: str, path: Path, field: str) -> str:
    """Expand ``${NAME}`` references, naming the suite and field on failure."""
    try:
        return expand_env(text)
    except EnvVarError as exc:
        raise SuiteLoadError(f"{path}: {field}: {exc}") from exc


def _expand_env_in(value: Any, path: Path, field: str) -> Any:
    """Recursively expand ``${NAME}`` references in a parsed YAML value."""
    try:
        return expand_env_value(value)
    except EnvVarError as exc:
        raise SuiteLoadError(f"{path}: {field}: {exc}") from exc

SUITE_FILENAMES = frozenset(
    {
        "prompttest.yaml",
        "prompttest.yml",
        "tests.yaml",
        "tests.yml",
    }
)
SKIP_DIR_NAMES = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        ".mypy_cache",
        ".pytest_cache",
        "dist",
        "build",
        ".eggs",
    }
)


def discover_suite_files(paths: Iterable[Path]) -> list[Path]:
    """Expand files and directories into a de-duplicated list of suite files."""
    found: list[Path] = []
    seen: set[Path] = set()

    def _add(path: Path) -> None:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            found.append(path)

    for raw in paths:
        path = Path(raw)
        if not path.exists():
            raise SuiteLoadError(f"Path does not exist: {path}")
        if path.is_file():
            _add(path)
            continue
        if not path.is_dir():
            raise SuiteLoadError(f"Not a file or directory: {path}")
        for candidate in sorted(path.rglob("*")):
            if not candidate.is_file():
                continue
            if any(part in SKIP_DIR_NAMES for part in candidate.parts):
                continue
            name = candidate.name
            if (
                name in SUITE_FILENAMES
                or name.endswith((".prompttest.yaml", ".prompttest.yml"))
            ):
                _add(candidate)

    if not found:
        searched = ", ".join(str(p) for p in paths) or "."
        raise SuiteLoadError(
            "No suite files found under "
            f"{searched}. Looked for prompttest.yaml, tests.yaml, "
            "or *.prompttest.yaml."
        )
    return found


def load_suites(paths: Iterable[Path]) -> list[Suite]:
    """Load every suite file discovered under *paths*."""
    files = discover_suite_files(paths)
    return [load_suite(path) for path in files]


def load_suite(path: Path) -> Suite:
    """Parse one YAML suite file."""
    path = Path(path)
    try:
        raw_text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SuiteLoadError(f"Cannot read {path}: {exc}") from exc

    try:
        data = yaml.safe_load(raw_text)
    except yaml.YAMLError as exc:
        raise SuiteLoadError(f"Invalid YAML in {path}: {exc}") from exc

    if data is None:
        raise SuiteLoadError(f"{path} is empty")
    if not isinstance(data, dict):
        raise SuiteLoadError(
            f"{path}: suite file must be a YAML mapping at the top level"
        )

    name = data.get("name") or path.parent.name or path.stem
    if not isinstance(name, str) or not name.strip():
        raise SuiteLoadError(f"{path}: `name` must be a non-empty string when set")
    name = name.strip()

    prompt_template = _load_prompt(data, path)
    provider = _load_provider(data.get("provider"), path)
    default_repeat, default_threshold = _suite_repeat(data, path)
    cases = _load_cases(data.get("cases"), path, default_repeat=default_repeat,
                        default_threshold=default_threshold)
    return Suite(
        name=name,
        path=path,
        prompt_template=prompt_template,
        provider=provider,
        cases=cases,
    )


def _suite_repeat(data: dict[str, Any], path: Path) -> tuple[int, float]:
    """A suite-wide repeat and threshold that cases inherit, so a flaky suite is set in one place."""
    repeat = _load_repeat(data["repeat"], f"{path}: repeat") if "repeat" in data else 1
    threshold = (_load_pass_threshold(data["pass_threshold"], f"{path}: pass_threshold")
                 if "pass_threshold" in data else 1.0)
    if repeat == 1 and threshold != 1.0:
        raise SuiteLoadError(f"{path}: pass_threshold needs repeat greater than 1")
    return repeat, threshold


def _load_prompt(data: dict[str, Any], path: Path) -> str:
    has_prompt = "prompt" in data and data["prompt"] is not None
    has_file = "prompt_file" in data and data["prompt_file"] is not None
    if has_prompt and has_file:
        raise SuiteLoadError(f"{path}: set either `prompt` or `prompt_file`, not both")
    if not has_prompt and not has_file:
        raise SuiteLoadError(f"{path}: suite must set `prompt` or `prompt_file`")

    if has_file:
        if not isinstance(data["prompt_file"], str) or not data["prompt_file"].strip():
            raise SuiteLoadError(f"{path}: `prompt_file` must be a path string")
        prompt_path = (path.parent / data["prompt_file"]).resolve()
        if not prompt_path.is_file():
            raise SuiteLoadError(
                f"{path}: prompt file not found: {data['prompt_file']}"
            )
        try:
            return _expand_env(
                prompt_path.read_text(encoding="utf-8"), path, "prompt_file"
            )
        except OSError as exc:
            raise SuiteLoadError(f"{path}: cannot read prompt file: {exc}") from exc

    prompt = data["prompt"]
    if not isinstance(prompt, str) or not prompt.strip():
        raise SuiteLoadError(f"{path}: `prompt` must be a non-empty string")
    return _expand_env(prompt, path, "prompt")


def _load_provider(raw: Any, path: Path) -> ProviderConfig:
    if raw is None:
        return ProviderConfig()
    if isinstance(raw, str):
        name = raw.strip()
        default_env = (
            "ANTHROPIC_API_KEY" if name.lower() in {"anthropic", "claude"} else "OPENAI_API_KEY"
        )
        return ProviderConfig(name=name, api_key_env=default_env)
    if not isinstance(raw, dict):
        raise SuiteLoadError(f"{path}: `provider` must be a string or a mapping")

    name = raw.get("name", "mock")
    if not isinstance(name, str) or not name.strip():
        raise SuiteLoadError(f"{path}: `provider.name` must be a non-empty string")

    responses: dict[str, str] = {}
    raw_responses = raw.get("responses") or {}
    if not isinstance(raw_responses, dict):
        raise SuiteLoadError(
            f"{path}: `provider.responses` must be a mapping of case name to output"
        )
    for key, value in raw_responses.items():
        if not isinstance(key, str):
            raise SuiteLoadError(f"{path}: response keys must be case name strings")
        if value is None:
            raise SuiteLoadError(f"{path}: mock response for {key!r} is empty")
        responses[key] = value if isinstance(value, str) else str(value)

    default_response = raw.get("default_response")
    if default_response is not None and not isinstance(default_response, str):
        default_response = str(default_response)

    model = raw.get("model")
    if model is not None and not isinstance(model, str):
        raise SuiteLoadError(f"{path}: `provider.model` must be a string")
    if isinstance(model, str):
        model = _expand_env(model, path, "provider.model")

    base_url = raw.get("base_url")
    if base_url is not None and not isinstance(base_url, str):
        raise SuiteLoadError(f"{path}: `provider.base_url` must be a string")
    if isinstance(base_url, str):
        base_url = _expand_env(base_url, path, "provider.base_url")

    temperature = raw.get("temperature", 0.0)
    try:
        temperature = float(temperature)
    except (TypeError, ValueError) as exc:
        raise SuiteLoadError(
            f"{path}: `provider.temperature` must be a number"
        ) from exc

    timeout = raw.get("timeout", 30.0)
    try:
        timeout = float(timeout)
    except (TypeError, ValueError) as exc:
        raise SuiteLoadError(f"{path}: `provider.timeout` must be a number") from exc

    default_env = (
        "ANTHROPIC_API_KEY" if name.strip().lower() in {"anthropic", "claude"} else "OPENAI_API_KEY"
    )
    api_key_env = raw.get("api_key_env", default_env)
    if not isinstance(api_key_env, str) or not api_key_env.strip():
        raise SuiteLoadError(
            f"{path}: `provider.api_key_env` must be a non-empty string"
        )
    api_key_env = _expand_env(api_key_env, path, "provider.api_key_env")

    return ProviderConfig(
        name=name.strip(),
        responses=responses,
        default_response=default_response,
        model=model.strip() if isinstance(model, str) and model.strip() else model,
        base_url=base_url.strip()
        if isinstance(base_url, str) and base_url.strip()
        else base_url,
        temperature=temperature,
        timeout=timeout,
        api_key_env=api_key_env.strip(),
    )


def _load_external_rows(source: Path, suite_path: Path) -> list[dict[str, Any]]:
    """Load external test case rows from a JSONL or CSV file."""
    if not source.is_file():
        raise SuiteLoadError(f"{suite_path}: external cases file not found: {source}")

    try:
        if source.suffix.lower() == ".jsonl":
            rows = []
            with source.open(encoding="utf-8") as file:
                for line_number, line in enumerate(file, start=1):
                    if not line.strip():
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError as exc:
                        raise SuiteLoadError(
                            f"{source}:{line_number}: invalid JSON: {exc}"
                        ) from exc

                    if not isinstance(row, dict):
                        raise SuiteLoadError(
                            f"{source}:{line_number}: each JSONL row must be an object"
                        )
                    rows.append(row)

        elif source.suffix.lower() == ".csv":
            with source.open(encoding="utf-8", newline="") as file:
                reader = csv.DictReader(file, strict=True)

                if not reader.fieldnames or any(
                    not field or not field.strip() for field in reader.fieldnames
                ):
                    raise SuiteLoadError(
                        f"{source}: CSV file must contain valid column headers"
                    )

                if len(reader.fieldnames) != len(set(reader.fieldnames)):
                    raise SuiteLoadError(
                        f"{source}: CSV file contains duplicate column headers"
                    )

                rows = []
                for row_number, row in enumerate(reader, start=2):
                    if None in row:
                        raise SuiteLoadError(
                            f"{source}:{row_number}: too many values in CSV row"
                        )
                    if any(value is None for value in row.values()):
                        raise SuiteLoadError(
                            f"{source}:{row_number}: missing values in CSV row"
                        )
                    rows.append(row)

        else:
            raise SuiteLoadError(
                f"{suite_path}: unsupported external cases format: {source.suffix}"
            )

    except (OSError, UnicodeError, csv.Error) as exc:
        raise SuiteLoadError(
            f"Cannot read external cases file {source}: {exc}"
        ) from exc

    if not rows:
        raise SuiteLoadError(f"{source}: external cases file contains no rows")

    return rows


def _expand_case_name(
    pattern: str,
    variables: dict[str, Any],
    row_number: int,
    suite_path: Path,
) -> str:
    """Expand a case name using row variables."""
    values = {**variables, "row": row_number}

    try:
        name = pattern.format_map(values)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
        raise SuiteLoadError(
            f"{suite_path}: cannot expand case name {pattern!r}: {exc}"
        ) from exc

    if not name.strip():
        raise SuiteLoadError(f"{suite_path}: expanded case name cannot be empty")

    return name.strip()


MAX_REPEAT = 100


def _load_repeat(value: Any, loc: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise SuiteLoadError(f"{loc}: repeat must be an integer")
    if not 1 <= value <= MAX_REPEAT:
        raise SuiteLoadError(f"{loc}: repeat must be between 1 and {MAX_REPEAT}")
    return value


def _load_pass_threshold(value: Any, loc: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SuiteLoadError(f"{loc}: pass_threshold must be a fraction above 0 and up to 1")
    threshold = float(value)
    if not math.isfinite(threshold) or not 0 < threshold <= 1:
        raise SuiteLoadError(f"{loc}: pass_threshold must be a fraction above 0 and up to 1")
    return threshold


def _repeat_pair(item: dict[str, Any], loc: str, default_repeat: int, default_threshold: float) -> tuple[int, float]:
    """A case's repeat and threshold, falling back to the suite default and validating the pair."""
    repeat = _load_repeat(item["repeat"], f"{loc}: repeat") if "repeat" in item else default_repeat
    threshold = (_load_pass_threshold(item["pass_threshold"], f"{loc}: pass_threshold")
                 if "pass_threshold" in item else default_threshold)
    if repeat == 1 and threshold != 1.0:
        raise SuiteLoadError(f"{loc}: pass_threshold needs repeat greater than 1")
    return repeat, threshold


def _load_case_timeout(value: Any, loc: str) -> float:
    try:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError
        timeout = float(value)
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError
    except (ValueError, OverflowError) as exc:
        raise SuiteLoadError(f"{loc}: timeout must be a positive finite number of seconds") from exc
    return timeout


def _load_cases(raw: Any, path: Path, *, default_repeat: int = 1,
                default_threshold: float = 1.0) -> list[Case]:
    """Load YAML cases and expand external JSONL/CSV cases."""
    if raw is None:
        raise SuiteLoadError(f"{path}: suite must include a non-empty cases list")
    if not isinstance(raw, list) or not raw:
        raise SuiteLoadError(f"{path}: cases must be a non-empty list")

    cases: list[Case] = []
    seen: set[str] = set()

    for index, item in enumerate(raw):
        loc = f"{path}: cases[{index}]"

        if not isinstance(item, dict):
            raise SuiteLoadError(f"{loc} must be a mapping")

        timeout = _load_case_timeout(item["timeout"], loc) if "timeout" in item else None
        repeat, pass_threshold = _repeat_pair(item, loc, default_repeat, default_threshold)
        skip_value = item.get("skip", False)
        if isinstance(skip_value, bool):
            skip = skip_value
            skip_reason = None
        elif isinstance(skip_value, str) and skip_value.strip():
            skip = True
            skip_reason = skip_value.strip()
        else:
            raise SuiteLoadError(f"{loc}: skip must be a boolean or a non-empty string reason")

        raw_tags = item.get("tags", [])
        if not isinstance(raw_tags, list) or any(
            not isinstance(tag, str) or not tag.strip() for tag in raw_tags
        ):
            raise SuiteLoadError(f"{loc}: tags must be a list of non-empty strings")
        tags = tuple(tag.strip() for tag in raw_tags)

        if "from" not in item:
            rows = [None]
        else:
            source_value = item["from"]
            if not isinstance(source_value, str) or not source_value.strip():
                raise SuiteLoadError(f"{loc}: from must be a non-empty path string")

            source = (path.parent / source_value).resolve()
            rows = _load_external_rows(source, path)

        pattern = item.get("name")
        if not isinstance(pattern, str) or not pattern.strip():
            raise SuiteLoadError(f"{loc}: name is required")

        base_variables = item.get("vars") or {}
        if not isinstance(base_variables, dict):
            raise SuiteLoadError(f"{loc}: vars must be a mapping")
        base_variables = _expand_env_in(base_variables, path, f"{loc}: vars")

        expect = item.get("expect")
        if expect is None:
            raise SuiteLoadError(f"{loc}: expect is required")
        if not isinstance(expect, list):
            raise SuiteLoadError(f"{loc}: expect must be a list")

        for row_index, row in enumerate(rows, start=1):
            variables = dict(row or {})
            variables.update(base_variables)
            variables = _expand_env_in(variables, path, f"{loc}: vars")

            if (
                row is not None
                and isinstance(row.get("name"), str)
                and row["name"].strip()
            ):
                name = row["name"].strip()
            elif row is None:
                name = pattern.strip()
            else:
                name = _expand_case_name(pattern, variables, row_index, path)

            if name in seen:
                raise SuiteLoadError(f"{path}: duplicate case name {name!r}")
            seen.add(name)

            try:
                interpolated_expect = interpolate_value(expect, variables)
            except InterpolateError as exc:
                raise SuiteLoadError(
                    f"{loc} ({name}): expectation interpolation failed: {exc}"
                ) from exc

            response = (
                row.get("response")
                if row is not None and row.get("response") is not None
                else item.get("response")
            )

            if response is not None and not isinstance(response, str):
                response = str(response)

            cases.append(
                Case(
                    name=name,
                    vars=variables,
                    expect=interpolated_expect,
                    response=response,
                    skip=skip,
                    skip_reason=skip_reason,
                    timeout=timeout,
                    tags=tags,
                    repeat=repeat,
                    pass_threshold=pass_threshold,
                )
            )

    return cases
