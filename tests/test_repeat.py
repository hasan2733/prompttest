"""repeat + pass_threshold: a flaky model call is judged on how often it passes."""
import json
import xml.etree.ElementTree as ET
from io import StringIO
from pathlib import Path
from unittest import mock

import pytest

from prompttest.errors import ProviderError
from prompttest.loader import load_suite
from prompttest.report import render, render_junit, render_json, render_pretty
from prompttest.runner import run_suites


def _write_suite(tmp_path: Path, body: str, name: str = "tests.yaml") -> Path:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


def _suite_case(case_block: str, suite_block: str = "") -> str:
    return f"""
name: demo
prompt: "Label: {{{{text}}}}"
provider:
  name: mock
{suite_block}cases:
  - name: classifier-is-stable
    vars:
      text: "the login button does nothing"
{case_block}
    expect:
      - equals: bug
"""


class ScriptedProvider:
    """A provider that returns canned answers in order, so repeats differ the way a real model does."""

    name = "mock"

    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = 0

    def complete(self, prompt, case):
        del prompt, case
        answer = self.answers[min(self.calls, len(self.answers) - 1)]
        self.calls += 1
        if isinstance(answer, Exception):
            raise answer
        return answer


def _run(tmp_path: Path, body: str, answers):
    provider = ScriptedProvider(answers)
    suite = load_suite(_write_suite(tmp_path, body))
    with mock.patch("prompttest.runner.build_provider", return_value=provider):
        result = run_suites([suite])
    return result, provider


def test_repeat_one_keeps_the_json_row_unchanged(tmp_path: Path):
    result, _ = _run(tmp_path, _suite_case(""), ["bug"])
    stream = StringIO()
    render_json(result, stream=stream)
    row = json.loads(stream.getvalue())["results"][0]
    assert row == {
        "suite": "demo",
        "case": "classifier-is-stable",
        "status": "pass",
        "path": str(tmp_path / "tests.yaml"),
        "duration_s": row["duration_s"],
        "output": "bug",
        "error": None,
        "skip_reason": None,
        "assertions": [{"name": "equals", "passed": True, "message": "output matched"}],
    }
    assert "attempts" not in row and "passed_attempts" not in row


def test_repeat_two_runs_the_case_twice_and_reports_the_ratio(tmp_path: Path):
    result, provider = _run(tmp_path, _suite_case("    repeat: 2"), ["bug", "bug"])
    case = result.results[0]
    assert provider.calls == 2
    assert (case.status, case.attempts, case.passed_attempts) == ("pass", 2, 2)
    stream = StringIO()
    render_pretty(result, stream=stream)
    assert "(2/2 passed)" in stream.getvalue()


def test_threshold_met_by_a_flaky_case(tmp_path: Path):
    result, provider = _run(tmp_path, _suite_case("    repeat: 5\n    pass_threshold: 0.6"),
                            ["bug", "bug", "bug", "feature", "feature"])
    case = result.results[0]
    assert provider.calls == 5
    assert (case.status, case.attempts, case.passed_attempts) == ("pass", 5, 3)
    summary = case.assertions[0]
    assert (summary.name, summary.passed) == ("pass_threshold", True)
    assert "3/5 attempts passed" in summary.message
    assert result.exit_code == 0


def test_threshold_missed_fails_the_case_with_the_ratio(tmp_path: Path):
    result, _ = _run(tmp_path, _suite_case("    repeat: 3\n    pass_threshold: 0.8"),
                     ["bug", "feature", "feature"])
    case = result.results[0]
    assert (case.status, case.passed_attempts, case.attempts) == ("fail", 1, 3)
    assert result.exit_code == 1
    failed = [assertion for assertion in case.assertions if not assertion.passed]
    assert failed[0].name == "pass_threshold"
    assert failed[0].message == "1/3 attempts passed; threshold 0.8"
    stream = StringIO()
    render_junit(result, stream=stream)
    suite_el = ET.fromstring(stream.getvalue())
    case_el = suite_el.find(".//testcase")
    assert case_el.find("system-out").text == "1/3 attempts passed"
    assert "1/3 attempts passed" in case_el.find("failure").attrib["message"]


def test_every_attempt_erroring_is_an_error_not_a_fail(tmp_path: Path):
    result, _ = _run(tmp_path, _suite_case("    repeat: 2"),
                     [ProviderError("provider down"), ProviderError("provider down")])
    case = result.results[0]
    assert (case.status, case.attempts) == ("error", 2)
    assert "provider down" in case.error
    assert result.exit_code == 2


def test_errors_count_as_failed_attempts_when_the_threshold_is_met(tmp_path: Path):
    result, _ = _run(tmp_path, _suite_case("    repeat: 3\n    pass_threshold: 0.6"),
                     ["bug", ProviderError("blip"), "bug"])
    case = result.results[0]
    assert (case.status, case.passed_attempts, case.attempts) == ("pass", 2, 3)


def test_suite_default_repeat_and_case_override(tmp_path: Path):
    body = """
name: demo
prompt: "Label: {{text}}"
provider:
  name: mock
repeat: 2
pass_threshold: 0.5
cases:
  - name: inherited
    vars:
      text: "a"
    expect:
      - equals: bug
  - name: own
    repeat: 3
    pass_threshold: 1.0
    vars:
      text: "b"
    expect:
      - equals: bug
"""
    suite = load_suite(_write_suite(tmp_path, body))
    assert [(case.repeat, case.pass_threshold) for case in suite.cases] == [(2, 0.5), (3, 1.0)]


def test_skipped_case_does_not_call_the_provider(tmp_path: Path):
    result, provider = _run(tmp_path, _suite_case("    repeat: 4\n    skip: true"), ["bug"])
    assert result.results[0].status == "skip"
    assert provider.calls == 0


@pytest.mark.parametrize("block, message", [
    ("    repeat: 0", "repeat must be between 1 and"),
    ("    repeat: 101", "repeat must be between 1 and"),
    ("    repeat: '3'", "repeat must be an integer"),
    ("    repeat: true", "repeat must be an integer"),
    ("    pass_threshold: 0", "pass_threshold must be a fraction"),
    ("    pass_threshold: 1.5", "pass_threshold must be a fraction"),
    ("    pass_threshold: 'half'", "pass_threshold must be a fraction"),
    ("    pass_threshold: 0.5", "pass_threshold needs repeat greater than 1"),
])
def test_invalid_repeat_settings_are_refused(tmp_path: Path, block: str, message: str):
    from prompttest.errors import SuiteLoadError

    with pytest.raises(SuiteLoadError, match=message):
        load_suite(_write_suite(tmp_path, _suite_case(block)))


def test_suite_level_threshold_needs_repeat(tmp_path: Path):
    from prompttest.errors import SuiteLoadError

    body = _suite_case("", "repeat: 1\npass_threshold: 0.5\n")
    with pytest.raises(SuiteLoadError, match="pass_threshold needs repeat greater than 1"):
        load_suite(_write_suite(tmp_path, body))
