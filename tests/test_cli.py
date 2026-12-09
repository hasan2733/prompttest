import json
import threading
from pathlib import Path

import pytest

from prompttest import cli as cli_module
from prompttest.cli import main
from prompttest.providers.mock import MockProvider
from prompttest.runner import CaseResult, RunResult


def test_run_examples_passes():
    assert main(["run", "examples"]) == 0


def test_lint_examples_passes(capsys):
    assert main(["lint", "examples"]) == 0
    assert "2 file(s)" in capsys.readouterr().out


def test_quiet_examples_print_summary_only(capsys):
    assert main(["run", "examples", "--quiet"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("5 passed in ")


def test_skip_reason_is_reported_without_failing_the_run(tmp_path, capsys):
    path = tmp_path / "prompttest.yaml"
    path.write_text(
        """
prompt: go
provider:
  name: mock
  default_response: ok
cases:
  - name: healthy
    expect: [{equals: ok}]
  - name: waiting
    skip: "provider is flaky"
    expect: [{equals: never}]
""",
        encoding="utf-8",
    )

    assert main(["run", str(path)]) == 0
    output = capsys.readouterr().out
    assert "SKIP  waiting — provider is flaky" in output
    assert "1 passed, 1 skipped" in output


def test_cli_verbose_wins_over_quiet(capsys):
    assert main(["run", "examples", "--quiet", "--verbose"]) == 0
    text = capsys.readouterr().out
    assert "PASS" in text and "prompt:" in text and "output:" in text


def test_quiet_cli_keeps_failures_and_errors(tmp_path, capsys):
    path = tmp_path / "prompttest.yaml"
    path.write_text("""
name: mixed
prompt: go
provider:
  name: mock
  responses: {passing-only: ok, bad-answer: wrong}
cases:
  - name: passing-only
    expect: [{equals: ok}]
  - name: bad-answer
    expect: [{equals: ok}]
  - name: bad-provider
    expect: [{equals: ok}]
""")
    assert main(["run", str(path), "--quiet"]) == 2
    text = capsys.readouterr().out
    assert "passing-only" not in text
    assert "FAIL  bad-answer" in text and "ERROR  bad-provider" in text
    assert "1 passed, 1 failed, 1 error" in text


def test_lint_rejects_non_positive_case_timeout(tmp_path, capsys):
    path = tmp_path / "prompttest.yaml"
    path.write_text("prompt: go\ncases:\n  - name: one\n    timeout: 0\n    expect: []\n")
    assert main(["lint", str(path)]) == 2
    error = capsys.readouterr().err
    assert "cases[0]" in error and "timeout" in error and "positive" in error


def test_run_json_reporter_examples():
    # Capture via running pretty first to ensure examples stay green, then json to stdout
    # is checked in a more isolated suite below.
    assert main(["run", "examples", "--reporter", "pretty"]) == 0


def test_init_and_run(tmp_path: Path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0
    out = capsys.readouterr().out
    assert "prompttest.yaml" in out
    assert (tmp_path / "prompttest.yaml").is_file()
    assert main(["run", str(tmp_path)]) == 0
    assert main(["init"]) == 2
    err = capsys.readouterr().err
    assert "already exists" in err
    assert main(["init", "--force"]) == 0


def test_run_failure_json(tmp_path: Path, capsys):
    suite = tmp_path / "tests.yaml"
    suite.write_text(
        """
name: broken
prompt: "x"
provider:
  name: mock
  default_response: "nope"
cases:
  - name: should-match
    expect:
      - equals: yes
""",
        encoding="utf-8",
    )
    assert main(["run", str(tmp_path), "--reporter", "json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["summary"]["failed"] == 1
    assert payload["summary"]["exit_code"] == 1
    assert payload["results"][0]["output"] == "nope"


def test_run_junit_contains_failure(tmp_path: Path, capsys):
    suite = tmp_path / "tests.yaml"
    suite.write_text(
        """
name: broken
prompt: "x"
provider:
  name: mock
  default_response: "nope"
cases:
  - name: should-match
    expect:
      - equals: yes
""",
        encoding="utf-8",
    )
    assert main(["run", str(tmp_path), "--reporter", "junit"]) == 1
    xml = capsys.readouterr().out
    assert "<failure" in xml
    assert "should-match" in xml
    assert "broken" in xml


def test_run_html_escapes_failures_and_output(tmp_path: Path, capsys):
    suite = tmp_path / "tests.yaml"
    suite.write_text(
        """
name: "broken & <suite>"
prompt: "x"
provider:
  name: mock
  default_response: "nope & <bad>"
cases:
  - name: "should-match <&>"
    expect:
      - equals: yes
""",
        encoding="utf-8",
    )
    assert main(["run", str(tmp_path), "--reporter", "html"]) == 1
    html = capsys.readouterr().out
    assert "<!doctype html>" in html
    assert "should-match &lt;&amp;&gt;" in html
    assert "broken &amp; &lt;suite&gt;" in html
    assert "nope &amp; &lt;bad&gt;" in html
    assert "equals:" in html
    assert "expected" in html
    assert "<script>" not in html


def test_run_markdown_escapes_failures_and_output(tmp_path: Path, capsys):
    suite = tmp_path / "tests.yaml"
    suite.write_text(
        """
name: "broken | <suite> & `ticks`"
prompt: "x"
provider:
  name: mock
  default_response: "bad | <tag> & ```fence```"
cases:
  - name: "case | <name> & `code`"
    expect:
      - equals: "yes"
""",
        encoding="utf-8",
    )
    assert main(["run", str(tmp_path), "--reporter", "markdown"]) == 1
    md = capsys.readouterr().out
    assert "# prompttest report" in md
    assert "0 passed, 1 failed, 0 errors, 0 skipped" in md
    assert "broken \\| &lt;suite&gt; &amp; \\`ticks\\`" in md
    assert "case \\| &lt;name&gt; &amp; \\`code\\`" in md
    assert "equals:" in md
    assert "```fence```" not in md

    assert main(["run", str(tmp_path), "--reporter", "md"]) == 1
    assert "# prompttest report" in capsys.readouterr().out


def test_lint_catches_missing_vars(tmp_path: Path, capsys):
    (tmp_path / "prompttest.yaml").write_text(
        """
prompt: "Hello {{name}}"
provider:
  name: mock
  default_response: "ok"
cases:
  - name: no-vars
    expect:
      - contains: ok
""",
        encoding="utf-8",
    )
    assert main(["lint", str(tmp_path)]) == 2
    err = capsys.readouterr().err
    assert "missing template variable: name" in err


def test_version(capsys):
    try:
        main(["--version"])
    except SystemExit as exc:
        assert exc.code == 0
    assert "prompttest" in capsys.readouterr().out


def test_list_suites_and_skips_ignored_dirs(tmp_path: Path, capsys):
    alpha = tmp_path / "a.prompttest.yaml"
    alpha.write_text(
        """
name: alpha
prompt: "x"
provider:
  name: mock
cases:
  - name: first-case
    expect:
      - not_empty: true
  - name: second-case
    expect:
      - not_empty: true
""",
        encoding="utf-8",
    )
    sub = tmp_path / "nested"
    sub.mkdir()
    (sub / "prompttest.yaml").write_text(
        """
name: beta
prompt: "y"
provider:
  name: mock
cases:
  - name: beta-case
    expect:
      - not_empty: true
""",
        encoding="utf-8",
    )
    venv_dir = tmp_path / ".venv"
    venv_dir.mkdir()
    (venv_dir / "prompttest.yaml").write_text(
        """
name: ignored
prompt: "z"
provider:
  name: mock
cases:
  - name: should-not-appear
    expect:
      - not_empty: true
""",
        encoding="utf-8",
    )

    assert main(["list", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "alpha" in out
    assert "first-case" in out
    assert "second-case" in out
    assert "beta" in out
    assert "beta-case" in out
    assert "should-not-appear" not in out

    assert main(["list", str(tmp_path), "--reporter", "json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert [item["suite"] for item in payload] == ["alpha", "beta"]
    assert payload[0]["cases"] == ["first-case", "second-case"]
    assert payload[1]["cases"] == ["beta-case"]
    assert all(item["path"].endswith(".yaml") for item in payload)


def test_list_malformed_suite_exits_2(tmp_path: Path, capsys):
    (tmp_path / "prompttest.yaml").write_text("name: [broken", encoding="utf-8")
    assert main(["list", str(tmp_path)]) == 2
    assert "prompttest:" in capsys.readouterr().err


def test_run_fail_fast_stops_on_first_failure(tmp_path: Path, capsys):
    (tmp_path / "prompttest.yaml").write_text(
        """
name: fail-fast-suite
prompt: "x"
provider:
  name: mock
  responses:
    first-pass: "ok"
    second-fail: "nope"
    third-pass: "ok"
cases:
  - name: first-pass
    expect:
      - equals: "ok"
  - name: second-fail
    expect:
      - equals: "ok"
  - name: third-pass
    expect:
      - equals: "ok"
""",
        encoding="utf-8",
    )
    assert main(["run", str(tmp_path), "--fail-fast", "--reporter", "json"]) == 1
    fast_payload = json.loads(capsys.readouterr().out)
    assert [item["case"] for item in fast_payload["results"]] == [
        "first-pass",
        "second-fail",
    ]
    assert fast_payload["summary"]["passed"] == 1
    assert fast_payload["summary"]["failed"] == 1
    assert fast_payload["summary"]["exit_code"] == 1

    assert main(["run", str(tmp_path), "--reporter", "json"]) == 1
    full_payload = json.loads(capsys.readouterr().out)
    assert [item["case"] for item in full_payload["results"]] == [
        "first-pass",
        "second-fail",
        "third-pass",
    ]
    assert full_payload["summary"]["passed"] == 2
    assert full_payload["summary"]["failed"] == 1

@pytest.mark.parametrize("bad_value", ["0", "-1", "-0.5", "nan", "inf", "abc"])
def test_run_timeout_non_positive_is_usage_error(tmp_path: Path, capsys, bad_value: str):
    with pytest.raises(SystemExit) as exc:
        main(["run", str(tmp_path), "--timeout", bad_value])
    assert exc.value.code == 2
    assert "error:" in capsys.readouterr().err


def test_run_timeout_cli_records_failure_and_continues(tmp_path: Path, capsys, monkeypatch):
    (tmp_path / "prompttest.yaml").write_text(
        """
name: cli-timeout
prompt: "x"
provider:
  name: mock
  responses:
    slow: "late"
    fast: "ok"
cases:
  - name: slow
    expect:
      - equals: late
  - name: fast
    expect:
      - equals: ok
""",
        encoding="utf-8",
    )
    release = threading.Event()
    orig_complete = MockProvider.complete

    def fake_complete(self, prompt: str, case):
        if case.name == "slow":
            release.wait(0.5)
        return orig_complete(self, prompt, case)

    monkeypatch.setattr(MockProvider, "complete", fake_complete)
    try:
        exit_code = main(["run", str(tmp_path), "--timeout", "0.05", "--reporter", "json"])
    finally:
        release.set()

    assert exit_code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["summary"]["failed"] == 1
    assert payload["summary"]["passed"] == 1
    assert payload["results"][0]["status"] == "fail"
    assert "Timed out after 0.05s" in payload["results"][0]["assertions"][0]["message"]
    assert payload["results"][1]["status"] == "pass"


def test_json_schema_runs_through_yaml_and_json_report(tmp_path, capsys):
    path = tmp_path / 'prompttest.yaml'
    path.write_text('''
prompt: Return a status object.
provider: mock
cases:
  - name: object-schema
    response: '{"status":"ok"}'
    expect:
      - json_schema:
          type: object
          required: [status]
          properties:
            status: {type: string, enum: [ok, error]}
  - name: string-schema
    response: '{"status":"ok"}'
    expect:
      - json_schema: '{"type":"object","required":["status"]}'
  - name: missing-required
    response: '{}'
    expect:
      - json_schema: {type: object, required: [status]}
  - name: invalid-output
    response: nope
    expect:
      - json_schema: {type: object}
''', encoding='utf-8')
    assert main(['lint', str(path)]) == 0
    capsys.readouterr()
    assert main(['run', str(path), '--reporter', 'json']) == 1
    report = json.loads(capsys.readouterr().out)
    assert report['summary']['passed'] == 2
    assert report['summary']['failed'] == 2
    assert report['summary']['errors'] == 0
    assert [row['status'] for row in report['results']] == ['pass', 'pass', 'fail', 'fail']
    assert 'missing required' in report['results'][2]['assertions'][0]['message']
    assert 'not valid JSON' in report['results'][3]['assertions'][0]['message']

@pytest.fixture
def tagged_suite(tmp_path):
    path = tmp_path / "tests.yaml"
    path.write_text(
        """prompt: go
provider:
  name: mock
  default_response: ok
cases:
  - name: both
    tags: [smoke, json]
    expect: [{equals: ok}]
  - name: smoke-only
    tags: [smoke]
    expect: [{equals: ok}]
  - name: untagged
    expect: [{equals: ok}]
""",
        encoding="utf-8",
    )
    return path


@pytest.mark.parametrize(
    ("tags", "called", "skipped"),
    [(["smoke"], ["both", "smoke-only"], 1), (["smoke", "json"], ["both"], 2)],
)
def test_run_tags(tagged_suite, capsys, monkeypatch, tags, called, skipped):
    calls = []

    def complete(self, prompt, case):
        calls.append(case.name)
        return "ok"

    monkeypatch.setattr(MockProvider, "complete", complete)
    args = ["run", str(tagged_suite), "--reporter", "json"]
    for tag in tags:
        args.extend(["--tag", tag])
    assert main(args) == 0
    assert calls == called
    assert json.loads(capsys.readouterr().out)["summary"]["skipped"] == skipped


def test_run_unknown_tag_does_not_build_provider(tagged_suite, capsys, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("no provider should be initialized when no cases match")

    monkeypatch.setattr("prompttest.runner.build_provider", unexpected)
    assert main(["run", str(tagged_suite), "--tag", "missing"]) == 2
    assert "No cases match tags: missing" in capsys.readouterr().err


@pytest.mark.parametrize("tags", ["smoke", "[smoke, 2]", "[' ']", "null"])
def test_lint_rejects_invalid_tags(tmp_path, capsys, tags):
    path = tmp_path / "tests.yaml"
    path.write_text(
        f"prompt: go\ncases:\n  - name: one\n    tags: {tags}\n    expect: []\n",
        encoding="utf-8",
    )
    assert main(["lint", str(path)]) == 2
    assert "tags must be a list of non-empty strings" in capsys.readouterr().err


@pytest.fixture
def filter_suite(tmp_path):
    path = tmp_path / "tests.yaml"
    path.write_text(
        """prompt: go
provider:
  name: mock
  default_response: ok
cases:
  - name: login-broken
    expect: [{equals: ok}]
  - name: dark-mode
    expect: [{equals: ok}]
  - name: login-slow
    expect: [{equals: ok}]
""",
        encoding="utf-8",
    )
    return path


@pytest.mark.parametrize(
    ("pattern", "called", "skipped"),
    [
        ("dark", ["dark-mode"], 2),
        ("login", ["login-broken", "login-slow"], 1),
        ("login-*", ["login-broken", "login-slow"], 1),
        ("*-mode", ["dark-mode"], 2),
        ("?ark-mode", ["dark-mode"], 2),
    ],
)
def test_run_filter_selects_cases_by_name(
    filter_suite, capsys, monkeypatch, pattern, called, skipped
):
    calls = []

    def complete(self, prompt, case):
        calls.append(case.name)
        return "ok"

    monkeypatch.setattr(MockProvider, "complete", complete)
    assert main(["run", str(filter_suite), "--filter", pattern, "--reporter", "json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert calls == called
    assert payload["summary"]["skipped"] == skipped
    assert payload["summary"]["passed"] == len(called)
    statuses = {row["case"]: row["status"] for row in payload["results"]}
    assert {name for name, status in statuses.items() if status == "pass"} == set(called)
    for row in payload["results"]:
        if row["status"] == "skip":
            assert pattern in (row["skip_reason"] or "")


def test_run_filter_is_case_sensitive(filter_suite, capsys):
    assert main(["run", str(filter_suite), "--filter", "LOGIN"]) == 2
    assert "No cases match filter: 'LOGIN'" in capsys.readouterr().err


def test_run_filter_short_alias_matches_substring(filter_suite, capsys, monkeypatch):
    calls = []

    def complete(self, prompt, case):
        calls.append(case.name)
        return "ok"

    monkeypatch.setattr(MockProvider, "complete", complete)
    assert main(["run", str(filter_suite), "-k", "dark", "--reporter", "pretty"]) == 0
    output = capsys.readouterr().out
    assert calls == ["dark-mode"]
    assert "SKIP  login-broken — filtered out by --filter 'dark'" in output
    assert "1 passed, 2 skipped" in output


def test_run_filter_with_no_match_does_not_build_provider(filter_suite, capsys, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("no provider should be initialized when no cases match")

    monkeypatch.setattr("prompttest.runner.build_provider", unexpected)
    assert main(["run", str(filter_suite), "--filter", "nope"]) == 2
    assert "No cases match filter: 'nope'" in capsys.readouterr().err


def test_run_filter_combines_with_tags_as_and(tmp_path, capsys, monkeypatch):
    path = tmp_path / "tests.yaml"
    path.write_text(
        """prompt: go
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
  - name: dark-smoke
    tags: [smoke]
    expect: [{equals: ok}]
""",
        encoding="utf-8",
    )
    calls = []

    def complete(self, prompt, case):
        calls.append(case.name)
        return "ok"

    monkeypatch.setattr(MockProvider, "complete", complete)
    assert (
        main(
            [
                "run",
                str(path),
                "--filter",
                "login",
                "--tag",
                "smoke",
                "--reporter",
                "json",
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert calls == ["login-smoke"]
    assert payload["summary"]["passed"] == 1
    assert payload["summary"]["skipped"] == 2

    assert main(["run", str(path), "--filter", "login", "--tag", "missing"]) == 2
    err = capsys.readouterr().err
    assert "No cases match filter: 'login' (tags: missing)" in err


def test_run_filter_on_data_driven_case_names(tmp_path, capsys, monkeypatch):
    (tmp_path / "cases.jsonl").write_text(
        '{"id": "a", "text": "first"}\n{"id": "b", "text": "second"}\n',
        encoding="utf-8",
    )
    (tmp_path / "prompttest.yaml").write_text(
        """prompt: "Classify {{text}}"
provider:
  name: mock
  default_response: ok
cases:
  - name: label-{id}
    from: cases.jsonl
    expect: [{equals: ok}]
""",
        encoding="utf-8",
    )
    calls = []

    def complete(self, prompt, case):
        calls.append(case.name)
        return "ok"

    monkeypatch.setattr(MockProvider, "complete", complete)
    assert main(["run", str(tmp_path), "-k", "label-b", "--reporter", "json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert calls == ["label-b"]
    assert [row["case"] for row in payload["results"]] == ["label-a", "label-b"]


def test_lint_filter_checks_only_selected_cases(tmp_path, capsys):
    path = tmp_path / "prompttest.yaml"
    path.write_text(
        """prompt: "Hello {{name}}"
provider:
  name: mock
  default_response: ok
cases:
  - name: complete
    vars: {name: Ada}
    expect: [{contains: ok}]
  - name: missing-var
    expect: [{contains: ok}]
""",
        encoding="utf-8",
    )
    assert main(["lint", str(path), "--filter", "complete"]) == 0
    assert "1 case(s) ok" in capsys.readouterr().out
    assert main(["lint", str(path)]) == 2
    assert "missing template variable: name" in capsys.readouterr().err
    assert main(["lint", str(path), "--filter", "missing-var"]) == 2
    assert "missing template variable: name" in capsys.readouterr().err
    assert main(["lint", str(path), "--filter", "absent"]) == 2
    assert "No cases match filter: 'absent'" in capsys.readouterr().err


def _fixed_run_result() -> RunResult:
    """Two cases with fixed durations, so file content can be compared byte for byte."""
    return RunResult(
        [
            CaseResult(
                suite="d\u00e9m\u00f6",
                case="greets",
                status="pass",
                path="suite.yaml",
                output="h\u00e9llo \u2713",
                duration_s=0.25,
            ),
            CaseResult(
                suite="d\u00e9m\u00f6",
                case="classifies",
                status="fail",
                path="suite.yaml",
                output="nope",
                duration_s=0.5,
            ),
        ]
    )


@pytest.fixture
def fixed_run(monkeypatch):
    result = _fixed_run_result()
    monkeypatch.setattr(cli_module, "load_suites", lambda paths: [])
    monkeypatch.setattr(cli_module, "run_suites", lambda *args, **kwargs: result)
    return result


@pytest.mark.parametrize("reporter", ["pretty", "json", "junit", "html", "markdown"])
def test_run_output_file_matches_stdout(fixed_run, tmp_path: Path, capsys, reporter):
    assert main(["run", "suite.yaml", "--reporter", reporter]) == 1
    expected = capsys.readouterr().out
    assert expected

    target = tmp_path / "artifacts" / "nested" / f"report.{reporter}"
    assert main(["run", "suite.yaml", "--reporter", reporter, "--output", str(target)]) == 1
    captured = capsys.readouterr()
    assert target.is_file()
    actual = target.read_text(encoding="utf-8")
    if reporter == "junit":
        # ElementTree stamps the stream's encoding label into the XML declaration:
        # pytest's captured stdout reports "UTF-8", an in-memory buffer "utf-8".
        assert actual.replace("encoding='utf-8'", "encoding='UTF-8'") == expected
    else:
        assert actual == expected
    assert "d\u00e9m\u00f6".encode("utf-8") in target.read_bytes()
    assert captured.out == "1 passed, 1 failed in 0.75s\n"
    assert captured.err == ""


def test_run_output_rejects_directory_target(fixed_run, tmp_path: Path, capsys):
    assert main(["run", "suite.yaml", "--output", str(tmp_path)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("prompttest: Cannot write ")
    assert str(tmp_path) in err


def test_run_output_rejects_parent_that_is_a_file(fixed_run, tmp_path: Path, capsys):
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    target = blocker / "report.json"
    assert main(["run", "suite.yaml", "--reporter", "json", "--output", str(target)]) == 2
    err = capsys.readouterr().err
    assert "prompttest: Cannot write " in err
    assert str(target) in err
    assert not target.exists()
