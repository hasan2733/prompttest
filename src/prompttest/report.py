"""Pretty, JSON, JUnit, and HTML reporters."""

from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from html import escape
from typing import TextIO

from prompttest import __version__
from prompttest.runner import CaseResult, RunResult

GREEN = "\033[32m"
RED = "\033[31m"
YELLOW = "\033[33m"
DIM = "\033[2m"
RESET = "\033[0m"


def _use_color(stream: TextIO) -> bool:
    return hasattr(stream, "isatty") and stream.isatty()


def summary_line(result: RunResult) -> str:
    """Closing summary used by the pretty report and by the terminal when --output is set."""
    parts = [f"{result.passed} passed"]
    if result.failed:
        parts.append(f"{result.failed} failed")
    if result.errors:
        parts.append(f"{result.errors} error{'s' if result.errors != 1 else ''}")
    if result.skipped:
        parts.append(f"{result.skipped} skipped")
    return f"{', '.join(parts)} in {result.duration_s:.2f}s"


def render_pretty(result: RunResult, *, stream: TextIO | None = None, verbose: bool = False, quiet: bool = False) -> None:
    stream = stream or sys.stdout
    color = _use_color(stream)
    quiet = quiet and not verbose

    def _c(code: str, text: str) -> str:
        return f"{code}{text}{RESET}" if color else text

    if not quiet:
        stream.write(f"prompttest {__version__}\n")
    grouped: dict[str, list[CaseResult]] = defaultdict(list)
    order: list[str] = []
    for item in result.results:
        if item.suite not in grouped:
            order.append(item.suite)
        grouped[item.suite].append(item)

    status_label = {
        "pass": _c(GREEN, "PASS"),
        "fail": _c(RED, "FAIL"),
        "error": _c(RED, "ERROR"),
        "skip": _c(YELLOW, "SKIP"),
    }

    for suite_name in order:
        cases = grouped[suite_name]
        shown = [item for item in cases if item.status in {"fail", "error"}] if quiet else cases
        if not shown:
            continue
        stream.write(f"\n{suite_name}  ({len(cases)} case{'s' if len(cases) != 1 else ''})\n")
        for item in shown:
            line = f"  {status_label[item.status]}  {item.case}"
            if item.attempts > 1:
                line += f"  ({item.passed_attempts}/{item.attempts} passed)"
            if item.status == "skip" and item.skip_reason:
                line += f" — {item.skip_reason}"
            stream.write(line + "\n")
            if item.status == "error" and item.error:
                stream.write(f"        {item.error}\n")
            if item.status == "fail":
                for assertion in item.assertions:
                    if not assertion.passed:
                        stream.write(f"        {assertion.name}: {assertion.message}\n")
            if verbose and item.prompt is not None:
                stream.write(_c(DIM, "        prompt:\n"))
                for line in item.prompt.splitlines() or [""]:
                    stream.write(f"          {line}\n")
            if verbose and item.output is not None:
                stream.write(_c(DIM, "        output:\n"))
                for line in item.output.splitlines() or [""]:
                    stream.write(f"          {line}\n")

    stream.write(f"\n{summary_line(result)}\n")


def _json_case(item: CaseResult) -> dict:
    """One JSON case row. A case without `repeat` keeps the shape it had before repeats existed."""
    row = {
        "suite": item.suite,
        "case": item.case,
        "status": item.status,
        "path": item.path,
        "duration_s": round(item.duration_s, 6),
        "output": item.output,
        "error": item.error,
        "skip_reason": item.skip_reason,
        "assertions": [
            {
                "name": assertion.name,
                "passed": assertion.passed,
                "message": assertion.message,
            }
            for assertion in item.assertions
        ],
    }
    if item.attempts > 1:
        row["attempts"] = item.attempts
        row["passed_attempts"] = item.passed_attempts
    return row


def render_json(result: RunResult, *, stream: TextIO | None = None) -> None:
    stream = stream or sys.stdout
    payload = {
        "version": __version__,
        "summary": {
            "total": result.total,
            "passed": result.passed,
            "failed": result.failed,
            "errors": result.errors,
            "skipped": result.skipped,
            "duration_s": round(result.duration_s, 6),
            "exit_code": result.exit_code,
        },
        "results": [_json_case(item) for item in result.results],
    }
    stream.write(json.dumps(payload, indent=2, ensure_ascii=False))
    stream.write("\n")


def render_junit(result: RunResult, *, stream: TextIO | None = None) -> None:
    stream = stream or sys.stdout
    testsuites = ET.Element(
        "testsuites",
        {
            "name": "prompttest",
            "tests": str(result.total),
            "failures": str(result.failed),
            "errors": str(result.errors),
            "skipped": str(result.skipped),
            "time": f"{result.duration_s:.6f}",
        },
    )
    grouped: dict[str, list[CaseResult]] = defaultdict(list)
    order: list[str] = []
    for item in result.results:
        if item.suite not in grouped:
            order.append(item.suite)
        grouped[item.suite].append(item)

    for suite_name in order:
        cases = grouped[suite_name]
        suite_el = ET.SubElement(
            testsuites,
            "testsuite",
            {
                "name": suite_name,
                "tests": str(len(cases)),
                "failures": str(sum(1 for c in cases if c.status == "fail")),
                "errors": str(sum(1 for c in cases if c.status == "error")),
                "skipped": str(sum(1 for c in cases if c.status == "skip")),
                "time": f"{sum(c.duration_s for c in cases):.6f}",
            },
        )
        for item in cases:
            case_el = ET.SubElement(
                suite_el,
                "testcase",
                {
                    "name": item.case,
                    "classname": item.suite,
                    "time": f"{item.duration_s:.6f}",
                },
            )
            if item.attempts > 1:
                ET.SubElement(case_el, "system-out").text = (
                    f"{item.passed_attempts}/{item.attempts} attempts passed"
                )
            if item.status == "fail":
                messages = [
                    f"{assertion.name}: {assertion.message}"
                    for assertion in item.assertions
                    if not assertion.passed
                ]
                failure = ET.SubElement(
                    case_el,
                    "failure",
                    {"message": messages[0] if messages else "assertion failed"},
                )
                body = "\n".join(messages)
                if item.output is not None:
                    body += f"\n\noutput:\n{item.output}"
                failure.text = body
            elif item.status == "error":
                error = ET.SubElement(
                    case_el,
                    "error",
                    {"message": item.error or "error"},
                )
                error.text = item.error or "error"
            elif item.status == "skip":
                attrs = {"message": item.skip_reason} if item.skip_reason else {}
                ET.SubElement(case_el, "skipped", attrs)

    tree = ET.ElementTree(testsuites)
    ET.indent(tree, space="  ")
    tree.write(stream, encoding="unicode", xml_declaration=True)
    if not str(getattr(stream, "name", "")).endswith(".xml"):
        # ElementTree.write with unicode does not add a trailing newline.
        if hasattr(stream, "write"):
            stream.write("\n")


def render_html(result: RunResult, *, stream: TextIO | None = None) -> None:
    stream = stream or sys.stdout
    stream.write(
        """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>prompttest report</title>
  <style>
    body { font-family: system-ui, sans-serif; margin: 2rem auto; max-width: 60rem; padding: 0 1rem; color: #1f2937; }
    .summary { color: #4b5563; }
    .case { border: 1px solid #e5e7eb; border-radius: .5rem; margin: .75rem 0; padding: .75rem 1rem; }
    .case h3 { margin: 0 0 .25rem; font-size: 1rem; }
    .status { font-size: .75rem; font-weight: 700; letter-spacing: .05em; }
    .fail .status, .error .status { color: #b91c1c; }
    .pass .status { color: #047857; }
    .skip .status { color: #a16207; }
    .duration { color: #6b7280; font-size: .875rem; margin: .25rem 0; }
    li, pre { font-size: .875rem; }
    pre { background: #f3f4f6; border-radius: .375rem; overflow-x: auto; padding: .75rem; white-space: pre-wrap; }
  </style>
</head>
<body>
<h1>prompttest report</h1>
"""
    )
    stream.write(
        f'<p class="summary">{result.passed} passed, {result.failed} failed, '
        f"{result.errors} errors, {result.skipped} skipped in {result.duration_s:.2f}s</p>\n"
    )

    grouped: dict[str, list[CaseResult]] = defaultdict(list)
    order: list[str] = []
    for item in result.results:
        if item.suite not in grouped:
            order.append(item.suite)
        grouped[item.suite].append(item)

    for suite_name in order:
        stream.write(f"<section><h2>{escape(suite_name)}</h2>\n")
        for item in grouped[suite_name]:
            status = escape(item.status)
            stream.write(f'<article class="case {status}">\n')
            ratio = f" ({item.passed_attempts}/{item.attempts} passed)" if item.attempts > 1 else ""
            stream.write(
                f'<h3><span class="status">{status.upper()}</span> {escape(item.case)}{ratio}</h3>\n'
            )
            stream.write(f'<p class="duration">{item.duration_s:.3f}s</p>\n')
            if item.status == "skip" and item.skip_reason:
                stream.write(f'<p class="skip-reason">{escape(item.skip_reason)}</p>\n')
            if item.status == "fail":
                messages = [
                    f"{assertion.name}: {assertion.message}"
                    for assertion in item.assertions
                    if not assertion.passed
                ]
                if messages:
                    stream.write('<ul class="failures">\n')
                    for message in messages:
                        stream.write(f"<li>{escape(message)}</li>\n")
                    stream.write("</ul>\n")
            if item.status == "error" and item.error:
                stream.write(f"<pre>{escape(item.error)}</pre>\n")
            if item.status in {"fail", "error"} and item.output is not None:
                stream.write(f"<pre>{escape(item.output)}</pre>\n")
            stream.write("</article>\n")
        stream.write("</section>\n")
    stream.write("</body>\n</html>\n")


def _md_escape(text: str) -> str:
    """Escape characters that can break Markdown formatting or inject raw HTML."""
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("|", "\\|")
        .replace("`", "\\`")
    )


def _md_fence_body(text: str) -> str:
    """Neutralize triple backticks so payload cannot close a Markdown code fence early."""
    return text.replace("```", "'''")


def render_markdown(result: RunResult, *, stream: TextIO | None = None) -> None:
    stream = stream or sys.stdout
    stream.write("# prompttest report\n\n")
    stream.write(
        f"{result.passed} passed, {result.failed} failed, "
        f"{result.errors} errors, {result.skipped} skipped in {result.duration_s:.2f}s\n"
    )

    grouped: dict[str, list[CaseResult]] = defaultdict(list)
    order: list[str] = []
    for item in result.results:
        if item.suite not in grouped:
            order.append(item.suite)
        grouped[item.suite].append(item)

    for suite_name in order:
        stream.write(f"\n## {_md_escape(suite_name)}\n\n")
        stream.write("| Case | Status | Duration |\n")
        stream.write("| --- | --- | --- |\n")
        for item in grouped[suite_name]:
            case_name = _md_escape(item.case.replace("\n", " "))
            if item.attempts > 1:
                case_name += _md_escape(f" ({item.passed_attempts}/{item.attempts} passed)")
            status = _md_escape(item.status.upper())
            stream.write(f"| {case_name} | {status} | {item.duration_s:.3f}s |\n")

        for item in grouped[suite_name]:
            if item.status == "fail":
                messages = [
                    f"{assertion.name}: {assertion.message}"
                    for assertion in item.assertions
                    if not assertion.passed
                ]
                if messages:
                    stream.write(f"\n### {_md_escape(item.case)} ({_md_escape(item.status.upper())})\n\n")
                    for message in messages:
                        stream.write(f"- {_md_escape(message)}\n")
                if item.output is not None:
                    stream.write(f"\n```text\n{_md_fence_body(item.output)}\n```\n")
            elif item.status == "error":
                stream.write(f"\n### {_md_escape(item.case)} ({_md_escape(item.status.upper())})\n\n")
                if item.error:
                    stream.write(f"- {_md_escape(item.error)}\n")
                if item.output is not None:
                    stream.write(f"\n```text\n{_md_fence_body(item.output)}\n```\n")
            elif item.status == "skip" and item.skip_reason:
                stream.write(
                    f"\n### {_md_escape(item.case)} (SKIP)\n\n"
                    f"{_md_escape(item.skip_reason)}\n"
                )


def render(result: RunResult, reporter: str, *, stream: TextIO | None = None, verbose: bool = False, quiet: bool = False) -> None:
    if reporter == "pretty":
        render_pretty(result, stream=stream, verbose=verbose, quiet=quiet)
    elif reporter == "json":
        render_json(result, stream=stream)
    elif reporter == "junit":
        render_junit(result, stream=stream)
    elif reporter == "html":
        render_html(result, stream=stream)
    elif reporter in {"markdown", "md"}:
        render_markdown(result, stream=stream)
    else:
        raise ValueError(f"Unknown reporter: {reporter}")
