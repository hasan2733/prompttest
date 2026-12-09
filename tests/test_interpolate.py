import pytest

from prompttest.errors import EnvVarError, InterpolateError
from prompttest.interpolate import (
    expand_env,
    expand_env_value,
    find_placeholders,
    interpolate,
    interpolate_value,
)


def test_replaces_placeholders():
    result = interpolate("Hello {{name}}, you have {{count}}.", {"name": "Ada", "count": 3})
    assert result == "Hello Ada, you have 3."


def test_allows_whitespace_inside_braces():
    assert interpolate("{{ name }}", {"name": "ok"}) == "ok"


def test_missing_variable_raises():
    with pytest.raises(InterpolateError, match="Missing template variable: title"):
        interpolate("Title: {{title}}", {"other": "x"})


def test_missing_variables_are_listed_once_in_order():
    with pytest.raises(InterpolateError, match="Missing template variables: a, b"):
        interpolate("{{a}} {{b}} {{a}}", {})


def test_unused_variables_are_ignored():
    assert interpolate("static", {"extra": "nope"}) == "static"


def test_find_placeholders_dedupes_and_preserves_order():
    assert find_placeholders("{{b}} then {{a}} and {{b}}") == ["b", "a"]


def test_interpolates_nested_dictionary():
    value = {"equals": "{{expected}}"}
    result = interpolate_value(value, {"expected": "bug"})
    assert result == {"equals": "bug"}


def test_interpolates_nested_list():
    value = [
        {"equals": "{{expected}}"},
        {"contains": "{{keyword}}"},
    ]
    result = interpolate_value(
        value,
        {"expected": "bug", "keyword": "login"},
    )
    assert result == [
        {"equals": "bug"},
        {"contains": "login"},
    ]


def test_preserves_non_string_values():
    value = {"min_chars": 5, "enabled": True}
    assert interpolate_value(value, {}) == value


def test_expands_environment_variable():
    assert expand_env("GET ${BASE_URL}/v1", {"BASE_URL": "https://api.test"}) == (
        "GET https://api.test/v1"
    )


def test_expands_every_reference_and_keeps_surrounding_text():
    text = "${HOST}:${PORT} is ${HOST}"
    assert expand_env(text, {"HOST": "example.test", "PORT": "8080"}) == (
        "example.test:8080 is example.test"
    )


def test_uses_default_when_variable_is_unset():
    assert expand_env("${MODEL:-mock-small}", {}) == "mock-small"


def test_uses_default_when_variable_is_empty():
    assert expand_env("${MODEL:-mock-small}", {"MODEL": ""}) == "mock-small"


def test_environment_value_wins_over_default():
    assert expand_env("${MODEL:-mock-small}", {"MODEL": "gpt-4.1"}) == "gpt-4.1"


def test_missing_environment_variable_raises_with_name():
    with pytest.raises(EnvVarError, match="Missing environment variable: API_URL"):
        expand_env("POST ${API_URL}", {})


def test_missing_environment_variables_are_listed_once_in_order():
    with pytest.raises(
        EnvVarError, match="Missing environment variables: A, B"
    ):
        expand_env("${A} ${B} ${A}", {})


def test_environment_error_never_echoes_a_value():
    with pytest.raises(EnvVarError) as excinfo:
        expand_env("${MISSING} after ${SECRET}", {"SECRET": "s3cr3t-value"})
    assert "s3cr3t-value" not in str(excinfo.value)


def test_text_without_references_is_unchanged():
    assert expand_env("plain $ and {braces}", {}) == "plain $ and {braces}"


def test_expand_env_value_walks_nested_structures():
    value = {"url": "${URL}", "items": ["${NAME}"], "count": 2}
    assert expand_env_value(value, {"URL": "https://x.test", "NAME": "n"}) == {
        "url": "https://x.test",
        "items": ["n"],
        "count": 2,
    }
