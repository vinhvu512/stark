"""What a payload that breaks its schema raises, with error text that is safe to log."""

from pydantic import TypeAdapter, ValidationError

from arf.schemas.base import SchemaModel

# Error text quotes worker input, so it is bounded and escaped before anyone logs it.
MAX_ERRORS = 50
MAX_ERROR_LENGTH = 300


class SchemaViolation(ValueError):
    """A payload that breaks its schema; each of `errors` is one printable, short line."""

    def __init__(self, errors: tuple[str, ...]) -> None:
        self.errors = tuple(to_log_line(error) for error in errors[:MAX_ERRORS])
        super().__init__("\n".join(self.errors))


def to_log_line(error: str) -> str:
    """Return `error` with every non-printable character escaped, cut to the length limit."""
    escaped = "".join(
        char if char.isprintable() else char.encode("unicode_escape").decode()
        for char in error[:MAX_ERROR_LENGTH]
    )
    return escaped[:MAX_ERROR_LENGTH]


def to_validated_json[PayloadT](adapter: TypeAdapter[PayloadT], raw_json: str | bytes) -> PayloadT:
    """Return the payload `raw_json` holds; raise SchemaViolation when it breaks its schema."""
    try:
        return adapter.validate_json(raw_json)
    except ValidationError as error:
        error_lines = to_error_lines(error)
    # Raised outside `except`: a chained pydantic error would print raw worker text in tracebacks.
    raise SchemaViolation(error_lines)


def to_validated_model[ModelT: SchemaModel](model: type[ModelT], raw_json: str | bytes) -> ModelT:
    """Return the model `raw_json` holds; raise SchemaViolation when it breaks its schema."""
    return to_validated_json(TypeAdapter(model), raw_json)


def to_error_lines(error: ValidationError) -> tuple[str, ...]:
    """Return one line per error: where it is and what is wrong, without the input."""
    return tuple(
        _to_error_line(detail["loc"], detail["msg"])
        for detail in error.errors(include_url=False, include_input=False)
    )


def _to_error_line(location: tuple[int | str, ...], message: str) -> str:
    """A rule on a whole model names its field in the message itself."""
    if not location:
        return message.removeprefix("Value error, ")
    return f"{'.'.join(str(part) for part in location)}: {message}"
