"""Profile data and validation."""

from dataclasses import dataclass, field

from .errors import ResponseDecodeError


@dataclass(repr=False)
class Profile:
    """Toshl profile. Attributes expose personal data; repr does not."""

    id: str
    email: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    modified: str | None = None
    extra: dict[str, object] = field(default_factory=dict)


def _optional_string(data: dict[str, object], key: str) -> str | None:
    value = data.get(key)
    if value is not None and not isinstance(value, str):
        raise ResponseDecodeError("Invalid profile field type.")
    return value


def _parse_profile(data: object) -> Profile:
    if not isinstance(data, dict) or not isinstance(data.get("id"), str):
        raise ResponseDecodeError("Expected a profile object with a string id.")
    known = {"id", "email", "first_name", "last_name", "modified"}
    return Profile(
        id=data["id"],
        email=_optional_string(data, "email"),
        first_name=_optional_string(data, "first_name"),
        last_name=_optional_string(data, "last_name"),
        modified=_optional_string(data, "modified"),
        extra={key: value for key, value in data.items() if key not in known},
    )
