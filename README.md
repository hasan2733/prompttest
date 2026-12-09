# prompttest

**A small CLI for regression-testing LLM prompts.** Write a YAML suite, describe what a good reply looks like, and run it on every change.

[![CI](https://github.com/metraflaxtech-png/prompttest/actions/workflows/ci.yml/badge.svg)](https://github.com/metraflaxtech-png/prompttest/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](CONTRIBUTING.md)

Prompts drift. A wording change that looks harmless can break a classifier, drop a required JSON key, or make a system prompt start hedging. prompttest treats a prompt like any other unit of code: fixtures in, assertions out. A built-in **mock provider** returns canned replies so the same suite runs in CI without an API key. When you want to hit a model, point the suite at any OpenAI-compatible Chat Completions endpoint, or at Anthropic's Messages API.

This is intentionally small: YAML suites, a fixed set of assertions, mock / OpenAI-compatible / Anthropic providers, and a handful of reporters. It is not a hosted evaluation platform.

## Install

Python 3.10 or newer:

```bash
git clone https://github.com/metraflaxtech-png/prompttest.git
cd prompttest
pip install -e .
```

Or without cloning:

```bash
pip install git+https://github.com/metraflaxtech-png/prompttest.git
```

## Quick start

```bash
prompttest init
prompttest run
```

That writes `prompttest.yaml` and `prompt.md`, then runs the starter suite with the mock provider.

This repository also ships ready-made examples:

```bash
prompttest run examples
prompttest lint examples
```

## Write a suite

A suite is a YAML file (`prompttest.yaml`, `tests.yaml`, or `*.prompttest.yaml`) plus an optional prompt file. Placeholders use `{{variable}}` and are filled from each case's `vars`.

```yaml
name: classify
prompt_file: prompt.md

provider:
  name: mock
  responses:
    login-broken: "bug"
    dark-mode: "feature"

cases:
  - name: login-broken
    vars:
      message: "The login button does nothing when I click it."
    expect:
      - equals: "bug"
      - one_of: ["bug", "feature", "question"]
      - max_chars: 10

  - name: dark-mode
    vars:
      message: "Please add a dark mode."
    expect:
      - equals: "feature"
      - not_contains: "bug"
```

`prompt.md`:

```markdown
You label a short software-feedback message as one of: bug, feature, question.
Reply with only that one label, in lowercase, and nothing else.

Message: {{message}}
```

You can also put the template inline with `prompt: |` instead of `prompt_file`.

### Environment variables

Suites can read values from the environment with `${NAME}`, so a base URL,
fixture path or model name lives in the shell instead of the file:

```yaml
provider:
  name: openai
  base_url: ${PROMPTTEST_BASE_URL}
  model: ${PROMPTTEST_MODEL:-gpt-4.1-mini}

cases:
  - name: smoke
    vars:
      message: ${PROMPTTEST_MESSAGE:-hello}
    expect:
      - max_chars: 20
```

`${NAME:-default}` uses `default` when `NAME` is unset or empty. A reference
with no default that is not set fails the load and names the variable; it is
never replaced with an empty string, and the error never prints a value.
References are expanded in the prompt (inline or `prompt_file`), each case's
`vars`, and the provider's `model`, `base_url` and `api_key_env`.

Add an optional list such as `tags: [smoke, json]` to a case to group it
without changing its name. Run `prompttest run examples --tag smoke` to
select cases. Repeated options (for example, `--tag smoke --tag json`)
require all listed tags. Matching is case-sensitive; other cases are
reported as skipped without calling the provider. If nothing matches,
the command reports an error and exits with code 2. Omit `--tag` to run
without tag filtering.

`--filter PATTERN` (alias `-k`) selects cases by name, not by suite. A
pattern with `*` or `?` is matched as a glob, anything else as a
substring; matching is case-sensitive. Unmatched cases are reported as
skipped and the provider is never called for them. If nothing matches,
the command prints the pattern in an error and exits with code 2. Combine
`--tag` and `--filter` to run only cases that satisfy both.

Each case can set `timeout: 2.5` to limit its model call in seconds. This
overrides `prompttest run --timeout 30` for that case only; cases without a
`timeout` use the CLI value, or no limit when neither is set. Values must be
positive, finite YAML numbers (not quoted strings, booleans, or null), checked
by both loading and `prompttest lint`. A `timeout` beside `from` applies to
every case expanded from that JSONL or CSV file.

### Data-driven cases

When many cases share the same assertions and only differ in variables (or a mock reply), load rows from a JSONL or CSV file. Paths are relative to the suite file.

```yaml
cases:
  - name: labels-{id}
    from: cases.jsonl
    expect:
      - equals: "{{expected}}"
```

- JSONL: each line is an object. Keys become `vars`.
- CSV: a header row is required; values are strings.
- If a row has `name`, that name is used; otherwise the case `name` is expanded with `{row}` and column values (for example `labels-{id}`).
- A row-level `response` works as a mock fixture, just like `response` on a YAML case.
- Placeholders in `expect` values (`{{expected}}`) are filled from the row, plus any `vars` on the case (case `vars` win if both set a key).

### Mock responses

The mock provider looks up a reply in this order:

1. `response` on the case
2. `provider.responses.<case name>`
3. `provider.responses."*"` or `provider.default_response`

If none of those is set, the case errors. That is deliberate: a silent fallback would hide a typo in the case name.

### Skip a case

Keep a case in the suite without calling the provider by setting `skip: true`. Add a short reason as a string to show why it is skipped:

```yaml
cases:
  - name: flaky-provider-check
    skip: "waiting for the provider issue to be fixed"
    expect:
      - equals: "ok"
```

Skipped cases appear as `SKIP` in reports and do not make an otherwise passing run fail.

### Repeat a flaky case

A model call can pass once and fail the next time. Set `repeat` to call the case several times and `pass_threshold` to the fraction of attempts that must pass:

```yaml
repeat: 3            # suite default: every case runs three times
pass_threshold: 0.8  # suite default: at least 80% of the attempts must pass
cases:
  - name: classifier-is-stable
    vars:
      text: "The login button does nothing."
    repeat: 5
    pass_threshold: 0.6
    expect:
      - equals: bug
```

`repeat` is an integer from 1 to 100 (default 1) and `pass_threshold` is a fraction above 0 and up to 1 (default 1, so every attempt must pass). Both can be set on a case or at the top of the suite; a case value wins, and `pass_threshold` needs a `repeat` above 1. A case passes when its passing attempts meet the threshold; a run where every attempt errored is reported as an error instead. Reports show the ratio as `3/5 passed` in the pretty output, as `attempts` and `passed_attempts` in JSON, and in one JUnit `testcase` whose `system-out` and failure message carry the ratio. A case without `repeat` keeps exactly the JSON shape it had before.

### Call a real model

```yaml
provider:
  name: openai
  model: gpt-4o-mini
  temperature: 0
  # base_url: https://api.example.com/v1   # any OpenAI-compatible endpoint
  # api_key_env: OPENAI_API_KEY            # default
```

Set `OPENAI_API_KEY` or `PROMPTTEST_API_KEY` in the environment. Override a suite's provider at the command line:

```bash
prompttest run examples --provider openai --model gpt-4o-mini
```

To call Anthropic's Messages API directly (no compatibility proxy):

```yaml
provider:
  name: anthropic
  model: claude-sonnet-4-5
  temperature: 0
  # base_url: https://api.anthropic.com    # default
  # api_key_env: ANTHROPIC_API_KEY         # default
```

Set `ANTHROPIC_API_KEY` in the environment, or run `prompttest run --provider anthropic --model claude-sonnet-4-5`.

Neither client needs a third-party SDK; both use the Python standard library.

## Assertions

Each item in `expect` is a mapping of assertion name to value. You can put several assertions in one item, or list them one per line.

| Assertion | Passes when |
|---|---|
| `contains` | the string appears in the output |
| `contains_ignore_case` | like `contains`, case-insensitive |
| `not_contains` | the string does not appear |
| `contains_all` | every string in the list appears |
| `contains_any` | at least one string in the list appears |
| `regex` | the pattern matches (multiline) |
| `not_regex` | the pattern does not match (multiline) |
| `equals` | the output equals the value, ignoring leading and trailing whitespace |
| `equals_exact` | the output equals the value with no stripping |
| `equals_ignore_case` | like `equals`, case-insensitive |
| `starts_with` / `ends_with` | the output starts or ends with the value (leading/trailing whitespace allowed) |
| `min_chars` / `max_chars` | character-length bounds |
| `min_words` / `max_words` | whitespace-separated word-count bounds |
| `not_empty` | `true` requires a non-empty stripped output; `false` requires empty |
| `one_of` | the stripped output is exactly one of the listed strings |
| `is_json` | the output (or a fenced `json` code block) is valid JSON |
| `json_has` | the output is a JSON object and contains the given key/value pairs |
| `json_schema` | JSON output matches the supported schema subset: `type`, `required`, nested `properties`, and `enum` |
| `json_path` | the value at a dotted/indexed path equals the given value |

`json_schema` takes a schema object or a JSON string containing one:

```yaml
expect:
  - json_schema:
      type: object
      required: [status]
      properties:
        status: {type: string, enum: [ok, error]}
```

Output may be plain JSON or a fenced `json` block. Supported types are `object`,
`array`, `string`, `integer`, `number`, `boolean` and `null`; a list of type names
allows alternatives. Properties are optional unless named in `required`, and
additional object keys are allowed. Nested property schemas use the same subset.
Enums compare JSON values (so `true` is not `1`). This is not a full JSON Schema
draft implementation: other validation keywords, such as `items`, `$ref` and
`additionalProperties`, fail with an unsupported-keyword message. `$schema`,
`$comment`, `title` and `description` are accepted as annotations; they do not
select a dialect or add validation. Invalid output/schema fails the assertion
with a diagnostic, rather than erroring the case. No dependency is added.

`json_path` checks one nested value instead of the whole object. The path is a
dotted key list with non-negative `[index]` groups:

```yaml
expect:
  - json_path: {path: "user.roles[0]", equals: "admin"}
```

Keys may follow an index (`[0].id`) and indexes may follow each other
(`rows[0][1]`). Values compare as JSON, so `true` is not `1`. A path that is
malformed, missing from the output, or resolves to a different value fails the
assertion with a diagnostic; so does output that is not JSON.

## Commands

```bash
prompttest run [paths...]          # files or directories; default: current directory
prompttest run --timeout 30        # fail a case if the model call exceeds 30 seconds
prompttest run --reporter pretty   # default
prompttest run --reporter json
prompttest run --reporter junit
prompttest run --reporter html > report.html  # self-contained page for CI artifacts
prompttest run --reporter markdown > report.md  # Markdown summary for PRs or $GITHUB_STEP_SUMMARY (alias: md)
prompttest run --reporter junit --output out/report.xml  # write the report to a file; the summary stays on the terminal
prompttest run -v                  # include prompt and output in the pretty report
prompttest run --quiet             # pretty: failures/errors and summary only (--verbose wins)
prompttest run --fail-fast         # stop after the first failing case
prompttest run --filter login      # only cases whose name contains "login" (alias: -k)
prompttest run -k "login-*"        # glob with * and ? instead of a substring
prompttest lint --filter login     # check only the selected cases
prompttest lint [paths...]         # validate suites without calling a model
prompttest list [paths...]         # list discovered suites and cases without calling a model
prompttest list --reporter json    # machine-readable JSON array of {suite, path, cases}
prompttest init [dir]              # write a starter suite
prompttest --version
```

`--quiet` hides passing and skipped case lines, the version banner, and suites
with no failures or errors in the pretty reporter. An all-passing run prints
only the summary. `--verbose` takes precedence when both are passed. JSON,
JUnit, HTML, and Markdown output are unchanged by `--quiet`.

`--output FILE` writes the reporter's output to `FILE` as UTF-8 instead of
stdout, creating parent directories when needed, and prints only the summary
line to the terminal. The file receives exactly what the same command would
have printed, so `--quiet` and `--verbose` affect it the same way. If the path
cannot be written (a directory in the way, permissions), the command exits `2`
with `prompttest: Cannot write FILE: ...` on stderr. Exit codes are unchanged.

When you pass a directory, prompttest searches it (skipping `.git`, virtualenvs, and similar) for `prompttest.yaml`, `tests.yaml`, and `*.prompttest.yaml`.

Exit codes: `0` all cases passed (skipped cases are allowed), `1` one or more assertions failed, `2` a suite failed to load or a case errored (missing variable, missing mock response, API error).

`prompttest lint` also checks that every `{{variable}}` is present in each case's `vars`, and warns if a mock case has no canned response.

## Use it in CI

A GitHub Actions job that stays hermetic:

```yaml
- name: Run prompt tests
  run: |
    pip install .
    prompttest lint examples
    prompttest run examples --reporter junit --output prompttest-junit.xml

- name: Upload the report
  if: always()
  uses: actions/upload-artifact@v4
  with:
    name: prompttest-report
    path: prompttest-junit.xml
```

This repository's [CI workflow](.github/workflows/ci.yml) runs the unit tests and the example suites on Python 3.10–3.13.

## Library usage

```python
from pathlib import Path
from prompttest.loader import load_suites
from prompttest.runner import run_suites

result = run_suites(load_suites([Path("examples")]))
print(result.passed, result.failed, result.exit_code)
```

## Contributing

Bug reports, new assertions, extra providers, and tighter docs are all welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) and the [good first issues](https://github.com/metraflaxtech-png/prompttest/labels/good%20first%20issue). Please follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Contributors

Thanks to everyone who has contributed:

- [@NginxL](https://github.com/NginxL) — HTML reporter
- [@Akashsinghiiitb](https://github.com/Akashsinghiiitb) — JSONL and CSV data-driven test cases
- [@s1reyash](https://github.com/s1reyash) — Markdown reporter and `prompttest list`
- [@hedigrrr1](https://github.com/hedigrrr1) — `--fail-fast` and per-case `--timeout`
- [@mangeshraut712](https://github.com/mangeshraut712) — per-case YAML `timeout`, `--quiet` pretty reports and the `json_schema` assertion
- [@Abdulrehman1978](https://github.com/Abdulrehman1978) — skip reasons for cases
- [@dongheun89](https://github.com/dongheun89) — tag cases and select them with `--tag`, `--filter` by case name, `${ENV}` interpolation in suites, and `repeat` with `pass_threshold`
- [@juanjopolo25](https://github.com/juanjopolo25) — the `not_regex` and `json_path` assertions and the `--output FILE` option

## License

[MIT](LICENSE) © 2026 Sangram More

## More from metraflaxtech-png

- [mcp-server-test-runner](https://github.com/metraflaxtech-png/mcp-server-test-runner): MCP server that lets AI coding agents run your tests (pytest, go test, cargo, Jest, Vitest) and get structured failures
- [agent-toolbelt](https://github.com/metraflaxtech-png/agent-toolbelt): ready-to-use skills, rules, and prompts for AI coding agents (Claude Code, Cursor, AGENTS.md)
- [mcp-server-repo-context](https://github.com/metraflaxtech-png/mcp-server-repo-context): MCP server giving Claude Code and Cursor token-budgeted repo context
- [agents-md-sync](https://github.com/metraflaxtech-png/agents-md-sync): one source for AGENTS.md, CLAUDE.md, Cursor rules, and Copilot instructions
- [mcp-server-docs-search](https://github.com/metraflaxtech-png/mcp-server-docs-search): MCP server that lets AI agents search your local Markdown docs
- [llm-tool-schema-lint](https://github.com/metraflaxtech-png/llm-tool-schema-lint): lint LLM function-calling and MCP tool schemas before your model sees them
- [mcp-server-git-history](https://github.com/metraflaxtech-png/mcp-server-git-history): MCP server giving AI coding agents read-only git history (blame, line history, churn)
