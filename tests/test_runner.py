import threading
from pathlib import Path

import pytest

from prompttest.loader import load_suite
from prompttest.providers.mock import MockProvider
from prompttest.runner import run_suites


def _write_suite(tmp_path: Path, body: str, name: str = "tests.yaml") -> Path:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


def test_mock_cases_pass_and_fail(tmp_path: Path):
    path = _write_suite(
        tmp_path,
        """
name: demo
prompt: "Label: {{text}}"
provider:
  name: mock
  responses:
    ok: "bug"
    bad: "feature"
cases:
  - name: ok
    vars:
      text: "it crashes"
    expect:
      - equals: bug
  - name: bad
    vars:
      text: "it crashes"
    expect:
      - equals: bug
  - name: later
    skip: "waiting for the provider to recover"
    vars:
      text: "x"
    expect:
      - equals: nope
  - name: always-skip
    skip: true
    expect:
      - equals: nope
""",
    )
    result = run_suites([load_suite(path)])
    assert [item.status for item in result.results] == ["pass", "fail", "skip", "skip"]
    assert result.passed == 1
    assert result.failed == 1
    assert result.skipped == 2
    assert result.results[2].skip_reason == "waiting for the provider to recover"
    assert result.exit_code == 1
    assert result.results[1].output == "feature"


def test_missing_var_and_missing_mock_are_errors(tmp_path: Path):
    path = _write_suite(
        tmp_path,
        """
name: demo
prompt: "{{need}}"
provider:
  name: mock
cases:
  - name: missing-var
    vars: {}
    expect:
      - contains: x
  - name: missing-mock
    vars:
      need: hi
    expect:
      - contains: x
""",
    )
    result = run_suites([load_suite(path)])
    assert result.errors == 2
    assert result.exit_code == 2
    assert "Missing template variable: need" in (result.results[0].error or "")
    assert "No mock response" in (result.results[1].error or "")


def test_case_level_response_overrides_map(tmp_path: Path):
    path = _write_suite(
        tmp_path,
        """
prompt: "go"
provider:
  name: mock
  responses:
    one: "from-map"
cases:
  - name: one
    response: "from-case"
    expect:
      - equals: from-case
""",
    )
    result = run_suites([load_suite(path)])
    assert result.exit_code == 0
    assert result.results[0].output == "from-case"


def test_fail_fast_stops_on_first_failure_and_default_runs_all(tmp_path: Path):
    first = _write_suite(
        tmp_path,
        """
name: suite-one
prompt: "go"
provider:
  name: mock
  responses:
    pass-one: "ok"
    fail-two: "nope"
    not-run-three: "ok"
cases:
  - name: pass-one
    expect:
      - equals: ok
  - name: fail-two
    expect:
      - equals: ok
  - name: not-run-three
    expect:
      - equals: ok
""",
        name="a.prompttest.yaml",
    )
    second = _write_suite(
        tmp_path,
        """
name: suite-two
prompt: "go"
provider:
  name: mock
  default_response: "ok"
cases:
  - name: not-run-four
    expect:
      - equals: ok
""",
        name="b.prompttest.yaml",
    )
    suites = [load_suite(first), load_suite(second)]

    default_result = run_suites(suites)
    assert [item.case for item in default_result.results] == [
        "pass-one",
        "fail-two",
        "not-run-three",
        "not-run-four",
    ]
    assert default_result.passed == 3
    assert default_result.failed == 1
    assert default_result.exit_code == 1

    fast_result = run_suites(suites, fail_fast=True)
    assert [item.case for item in fast_result.results] == ["pass-one", "fail-two"]
    assert fast_result.passed == 1
    assert fast_result.failed == 1
    assert fast_result.exit_code == 1


def test_fail_fast_stops_on_error(tmp_path: Path):
    path = _write_suite(
        tmp_path,
        """
name: errors
prompt: "{{need}}"
provider:
  name: mock
  default_response: "ok"
cases:
  - name: err-one
    vars: {}
    expect:
      - equals: ok
  - name: pass-two
    vars:
      need: hi
    expect:
      - equals: ok
""",
    )
    result = run_suites([load_suite(path)], fail_fast=True)
    assert [item.case for item in result.results] == ["err-one"]
    assert result.errors == 1
    assert result.exit_code == 2

def test_per_case_timeout_marks_case_failed_and_continues(tmp_path: Path, monkeypatch):
    path = _write_suite(
        tmp_path,
        """
name: timeout-demo
prompt: "go"
provider:
  name: mock
  responses:
    slow: "too late"
    fast: "ok"
cases:
  - name: slow
    expect:
      - equals: "too late"
  - name: fast
    expect:
      - equals: "ok"
""",
    )
    release = threading.Event()
    orig_complete = MockProvider.complete

    def fake_complete(self, prompt: str, case):
        if case.name == "slow":
            release.wait(0.5)
        return orig_complete(self, prompt, case)

    monkeypatch.setattr(MockProvider, "complete", fake_complete)
    try:
        result = run_suites([load_suite(path)], timeout=0.05)
    finally:
        release.set()

    assert [item.status for item in result.results] == ["fail", "pass"]
    assert result.failed == 1
    assert result.passed == 1
    assert result.exit_code == 1
    assert result.results[0].assertions[0].name == "timeout"
    assert "Timed out after 0.05s" in result.results[0].assertions[0].message
    assert result.results[1].output == "ok"


def test_default_waits_without_timeout(tmp_path: Path, monkeypatch):
    path = _write_suite(
        tmp_path,
        """
name: wait-demo
prompt: "go"
provider:
  name: mock
  responses:
    delayed: "ok"
cases:
  - name: delayed
    expect:
      - equals: "ok"
""",
    )
    orig_complete = MockProvider.complete

    def fake_complete(self, prompt: str, case):
        threading.Event().wait(0.05)
        return orig_complete(self, prompt, case)

    monkeypatch.setattr(MockProvider, "complete", fake_complete)
    result = run_suites([load_suite(path)])
    assert result.exit_code == 0
    assert result.passed == 1
    assert result.results[0].output == "ok"


def test_timeout_non_positive_raises_value_error(tmp_path: Path):
    path = _write_suite(
        tmp_path,
        """
name: invalid-timeout
prompt: "go"
provider:
  name: mock
  default_response: "ok"
cases:
  - name: one
    expect:
      - equals: "ok"
""",
    )
    suite = load_suite(path)
    for bad in (0, -1.5, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="positive"):
            run_suites([suite], timeout=bad)


def test_case_timeout_overrides_cli_fallback_only_for_that_case(tmp_path, monkeypatch):
    from prompttest import runner

    path = _write_suite(tmp_path, """
prompt: go
provider:
  name: mock
  default_response: ok
cases:
  - name: override
    timeout: 0.25
    expect: [{equals: ok}]
  - name: fallback
    expect: [{equals: ok}]
""")
    used = []

    def complete(provider, prompt, case, timeout):
        used.append((case.name, timeout))
        return provider.complete(prompt, case)

    monkeypatch.setattr(runner, "_complete_with_timeout", complete)
    assert run_suites([load_suite(path)], timeout=5).passed == 2
    assert used == [("override", 0.25), ("fallback", 5)]
    used.clear()
    assert run_suites([load_suite(path)]).passed == 2
    assert used == [("override", 0.25)]


def test_case_timeout_fails_and_continues_without_cli_timeout(tmp_path, monkeypatch):
    path = _write_suite(tmp_path, """
prompt: go
provider:
  name: mock
  default_response: ok
cases:
  - name: delayed
    timeout: 0.01
    expect: [{equals: ok}]
  - name: next
    expect: [{equals: ok}]
""")
    release = threading.Event()
    original = MockProvider.complete

    def complete(self, prompt, case):
        if case.name == "delayed":
            release.wait(1)
        return original(self, prompt, case)

    monkeypatch.setattr(MockProvider, "complete", complete)
    try:
        result = run_suites([load_suite(path)])
    finally:
        release.set()
    assert [item.status for item in result.results] == ["fail", "pass"]
    assert result.results[0].assertions[0].name == "timeout"
    assert "0.01s" in result.results[0].assertions[0].message


def test_name_filter_skips_unmatched_without_calling_provider(tmp_path, monkeypatch):
    path = _write_suite(
        tmp_path,
        """
prompt: go
provider:
  name: mock
  default_response: ok
cases:
  - name: login-broken
    expect: [{equals: ok}]
  - name: dark-mode
    expect: [{equals: ok}]
""",
    )
    calls = []

    def complete(self, prompt, case):
        calls.append(case.name)
        return "ok"

    monkeypatch.setattr(MockProvider, "complete", complete)
    result = run_suites([load_suite(path)], name_filter="login")
    assert calls == ["login-broken"]
    assert [item.status for item in result.results] == ["pass", "skip"]
    assert result.skipped == 1
    assert result.exit_code == 0
    assert result.results[1].skip_reason == "filtered out by --filter 'login'"


def test_name_filter_glob_and_case_sensitivity(tmp_path):
    path = _write_suite(
        tmp_path,
        """
prompt: go
provider:
  name: mock
  default_response: ok
cases:
  - name: Login-broken
    expect: [{equals: ok}]
  - name: login-slow
    expect: [{equals: ok}]
""",
    )
    suite = load_suite(path)
    glob_result = run_suites([suite], name_filter="login-*")
    assert {item.case for item in glob_result.results if item.status == "pass"} == {
        "login-slow"
    }
    assert run_suites([suite], name_filter="login").passed == 1
    with pytest.raises(Exception, match="No cases match filter: 'LOGIN'"):
        run_suites([suite], name_filter="LOGIN")


def test_name_filter_combination_with_tags_needs_one_case_to_match(tmp_path):
    path = _write_suite(
        tmp_path,
        """
prompt: go
provider:
  name: mock
  default_response: ok
cases:
  - name: login-smoke
    tags: [smoke]
    expect: [{equals: ok}]
  - name: login-slow
    tags: [slow]
    expect: [{equals: ok}]
""",
    )
    suite = load_suite(path)
    result = run_suites([suite], name_filter="login", tags=["slow"])
    assert [item.status for item in result.results] == ["skip", "pass"]
    with pytest.raises(Exception, match=r"No cases match filter: 'login' \(tags: missing\)"):
        run_suites([suite], name_filter="login", tags=["missing"])
