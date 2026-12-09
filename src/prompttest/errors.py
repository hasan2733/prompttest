"""Errors raised by prompttest."""


class PromptTestError(Exception):
    """Base class for expected, user-facing failures."""


class SuiteLoadError(PromptTestError):
    """A suite file is missing, invalid, or fails validation."""


class InterpolateError(PromptTestError):
    """A prompt template refers to a variable that was not provided."""


class EnvVarError(PromptTestError):
    """A suite refers to an environment variable that is not set."""


class ProviderError(PromptTestError):
    """A model provider could not return a completion."""
