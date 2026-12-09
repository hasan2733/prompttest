"""Run loaded suites and collect per-case results."""

from __future__ import annotations

import fnmatch
import math
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Literal

from prompttest.assertions import AssertionResult, run_assertions
from prompttest.errors import InterpolateError, PromptTestError, ProviderError
from prompttest.interpolate import interpolate
from prompttest.model import Suite
from prompttest.providers import Provider, build_provider

Status = Literal["pass", "fail", "error", "skip"]


@dataclass
class CaseResult:
    suite: str
    case: str
    status: Status
    path: str
    output: str | None = None
    prompt: str | None = None
    assertions: list[AssertionResult] = field(default_factory=list)
    error: str | None = None
    skip_reason: str | None = None
    duration_s: float = 0.0
    attempts: int = 1
    passed_attempts: int = 1


@dataclass
class RunResult:
    results: list[CaseResult]

    @property
    def passed(self) -> int:
        return sum(1 for item in self.results if item.status == "pass")

    @property
    def failed(self) -> int:
        return sum(1 for item in self.results if item.status == "fail")

    @property
    def errors(self) -> int:
        return sum(1 for item in self.results if item.status == "error")

    @property
    def skipped(self) -> int:
        return sum(1 for item in self.results if item.status == "skip")

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def duration_s(self) -> float:
        return sum(item.duration_s for item in self.results)

    @property
    def exit_code(self) -> int:
        if self.errors:
            return 2
        if self.failed:
            return 1
        return 0

    def failed_or_errored(self) -> list[CaseResult]:
        return [item for item in self.results if item.status in {"fail", "error"}]


class _CaseTimeoutError(Exception):
    """Internal signal raised when a provider call exceeds the per-case timeout."""


def case_matches_filter(name: str, pattern: str) -> bool:
    """Return whether a case *name* matches a ``--filter`` pattern.

    A pattern containing ``*`` or ``?`` is matched as a glob; any other pattern
    is matched as a substring. Both are case-sensitive.
    """
    if "*" in pattern or "?" in pattern:
        return fnmatch.fnmatchcase(name, pattern)
    return pattern in name


def run_suites(
    suites: list[Suite],
    *,
    provider_override: str | None = None,
    model_override: str | None = None,
    fail_fast: bool = False,
    timeout: float | None = None,
    tags: list[str] | None = None,
    name_filter: str | None = None,
) -> RunResult:
    """Run every case in *suites* and return a structured result."""
    if timeout is not None and (not math.isfinite(timeout) or timeout <= 0):
        raise ValueError("timeout must be a positive number")
    required = set(tags or ())
    pattern = name_filter or None

    def _selected(case: Any) -> bool:
        if not required.issubset(case.tags):
            return False
        return pattern is None or case_matches_filter(case.name, pattern)

    if required and pattern is None and not any(
        required.issubset(case.tags) for suite in suites for case in suite.cases
    ):
        raise PromptTestError(f"No cases match tags: {', '.join(sorted(required))}")
    if pattern is not None and not any(
        _selected(case) for suite in suites for case in suite.cases
    ):
        tag_suffix = f" (tags: {', '.join(sorted(required))})" if required else ""
        raise PromptTestError(f"No cases match filter: {pattern!r}{tag_suffix}")

    results: list[CaseResult] = []
    for suite in suites:
        provider = None
        if not required and pattern is None:
            provider = build_provider(
                suite.provider, override=provider_override, model_override=model_override
            )
        for case in suite.cases:
            if not required.issubset(case.tags):
                results.append(CaseResult(suite.name, case.name, "skip", str(suite.path)))
                continue
            if pattern is not None and not case_matches_filter(case.name, pattern):
                results.append(
                    CaseResult(
                        suite.name,
                        case.name,
                        "skip",
                        str(suite.path),
                        skip_reason=f"filtered out by --filter {pattern!r}",
                    )
                )
                continue
            if provider is None:
                provider = build_provider(
                    suite.provider, override=provider_override, model_override=model_override
                )
            case_timeout = case.timeout if case.timeout is not None else timeout
            case_result = _run_case(suite, case, provider, timeout=case_timeout)
            results.append(case_result)
            if fail_fast and case_result.status in {"fail", "error"}:
                return RunResult(results)
    return RunResult(results)


def _complete_with_timeout(
    provider: Provider,
    prompt: str,
    case: Any,
    timeout: float,
) -> str:
    outcome: dict[str, Any] = {}

    def _target() -> None:
        try:
            outcome["output"] = provider.complete(prompt, case)
        except BaseException as exc:  # noqa: BLE001 - re-raise in caller thread
            outcome["error"] = exc

    thread = threading.Thread(target=_target, daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise _CaseTimeoutError(f"Timed out after {timeout:g}s")
    if "error" in outcome:
        raise outcome["error"]
    return outcome["output"]


def _run_case(
    suite: Suite,
    case: Any,
    provider: Provider,
    *,
    timeout: float | None = None,
) -> CaseResult:
    started = time.perf_counter()
    path = str(suite.path)
    if case.skip:
        return CaseResult(
            suite=suite.name,
            case=case.name,
            status="skip",
            path=path,
            skip_reason=case.skip_reason,
            duration_s=time.perf_counter() - started,
        )

    try:
        prompt = interpolate(suite.prompt_template, case.vars)
    except InterpolateError as exc:
        return CaseResult(
            suite=suite.name,
            case=case.name,
            status="error",
            path=path,
            error=str(exc),
            duration_s=time.perf_counter() - started,
        )

    attempts = max(1, case.repeat)
    outcomes = [_run_attempt(provider, prompt, case, timeout) for _ in range(attempts)]
    passed_attempts = sum(1 for outcome in outcomes if outcome[0] == "pass")
    if attempts == 1:
        status, output, assertions, error = outcomes[0]
        return CaseResult(
            suite=suite.name,
            case=case.name,
            status=status,
            path=path,
            output=output,
            prompt=prompt,
            assertions=assertions,
            error=error,
            duration_s=time.perf_counter() - started,
            attempts=1,
            passed_attempts=passed_attempts,
        )

    if all(outcome[0] == "error" for outcome in outcomes):
        # Every attempt failed the same way: the provider, not the model's answer, needs attention.
        return CaseResult(
            suite=suite.name,
            case=case.name,
            status="error",
            path=path,
            prompt=prompt,
            error=outcomes[-1][3],
            duration_s=time.perf_counter() - started,
            attempts=attempts,
            passed_attempts=0,
        )

    met = passed_attempts / attempts >= case.pass_threshold
    # The ratio leads, so a CI failure shows how often the case passed before any one attempt's diff.
    assertions = [AssertionResult(
        name="pass_threshold",
        passed=met,
        message=f"{passed_attempts}/{attempts} attempts passed; threshold {case.pass_threshold:g}",
    )]
    assertions.extend(_failed_assertions(outcomes))
    output = next((outcome[1] for outcome in reversed(outcomes) if outcome[1] is not None), None)
    return CaseResult(
        suite=suite.name,
        case=case.name,
        status="pass" if met else "fail",
        path=path,
        output=output,
        prompt=prompt,
        assertions=assertions,
        duration_s=time.perf_counter() - started,
        attempts=attempts,
        passed_attempts=passed_attempts,
    )


def _run_attempt(
    provider: Provider,
    prompt: str,
    case: Any,
    timeout: float | None,
) -> tuple[Status, str | None, list[AssertionResult], str | None]:
    """One provider call and its assertions: status, output, assertions and error."""
    try:
        if timeout is None:
            output = provider.complete(prompt, case)
        else:
            output = _complete_with_timeout(provider, prompt, case, timeout)
    except _CaseTimeoutError as exc:
        return "fail", None, [AssertionResult(name="timeout", passed=False, message=str(exc))], None
    except ProviderError as exc:
        return "error", None, [], str(exc)
    except Exception as exc:  # noqa: BLE001 - surface unexpected provider bugs
        return "error", None, [], f"Provider raised {type(exc).__name__}: {exc}"

    assertions = run_assertions(output, case.expect)
    failed = [item for item in assertions if not item.passed]
    return ("fail" if failed else "pass"), output, assertions, None


def _failed_assertions(
    outcomes: list[tuple[Status, str | None, list[AssertionResult], str | None]],
) -> list[AssertionResult]:
    """One row per distinct failing assertion across the attempts, in first-seen order."""
    seen: set[tuple[str, str]] = set()
    rows: list[AssertionResult] = []
    for _, _, assertions, _ in outcomes:
        for assertion in assertions:
            key = (assertion.name, assertion.message)
            if not assertion.passed and key not in seen:
                seen.add(key)
                rows.append(assertion)
    return rows
