"""Expected service errors (docs/spec/quality.md).

Each carries a one-line message saying what failed and, where one exists,
the exact command or setting that fixes it. Front ends render both and
never paraphrase them. :class:`UsageError` marks a problem with the request
itself (exit 2 in the CLI); every other :class:`ServiceError` is a runtime
failure (exit 1).
"""


class ServiceError(Exception):
    """An expected failure. ``fix`` is the command or setting that resolves it."""

    def __init__(self, message: str, fix: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.fix = fix


class UsageError(ServiceError):
    """The request is malformed: a missing input, an unknown name, a bad value."""


class NotFoundError(ServiceError):
    """A named camera, manufacturer, change, or run does not exist."""


class ConflictError(ServiceError):
    """The request collides with existing data (a duplicate, a later change)."""
