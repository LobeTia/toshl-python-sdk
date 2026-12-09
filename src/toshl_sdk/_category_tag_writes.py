"""Full category and tag writes, preserving fields from a read snapshot."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Self

from . import errors
from ._entry_writes import _KEEP, _Missing
from ._models import Category, Tag
from ._resources import _segment
from ._write_core import _body, _custom, _tree, _Update


def _name(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("Name must be a string.")
    if not value.strip() or len(value) > 255:
        raise ValueError("Name must be nonblank and at most 255 characters.")
    return value


def _type(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("Type must be a string.")
    if value not in ("expense", "income"):
        raise ValueError("Invalid resource type.")
    return value


def _category(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("Category must be a string.")
    if not value.strip():
        raise ValueError("Category must not be blank.")
    return value


@dataclass(frozen=True, kw_only=True, repr=False)
class CategoryCreate:
    """New category fields; requires ``categories:rw`` to send."""

    name: str
    type: str
    custom: Mapping[str, object] | None = None

    def __post_init__(self) -> None:
        _name(self.name)
        _type(self.type)
        object.__setattr__(self, "custom", _custom(self.custom))

    def _wire(self) -> bytes:
        fields: dict[str, object] = {"name": self.name, "type": self.type}
        if self.custom is not None:
            fields["extra"] = dict(self.custom)
        return _body(fields)


@dataclass(frozen=True, kw_only=True, repr=False)
class TagCreate:
    """New tag fields; requires ``tags:rw`` to send."""

    name: str
    type: str
    category: str | None = None
    custom: Mapping[str, object] | None = None

    def __post_init__(self) -> None:
        _name(self.name)
        _type(self.type)
        _category(self.category)
        object.__setattr__(self, "custom", _custom(self.custom))

    def _wire(self) -> bytes:
        fields: dict[str, object] = {"name": self.name, "type": self.type}
        if self.category is not None:
            fields["category"] = self.category
        if self.custom is not None:
            fields["extra"] = dict(self.custom)
        return _body(fields)


@dataclass(frozen=True, repr=False)
class CategoryCreated:
    """New ID and optional category returned by the server."""

    id: str
    category: Category | None = None


@dataclass(frozen=True, repr=False)
class TagCreated:
    """New ID and optional tag returned by the server."""

    id: str
    tag: Tag | None = None


def _eligible(record: Category | Tag) -> None:
    if record.deleted or record.type not in ("expense", "income"):
        raise errors.UnsupportedResourceError("Resource cannot be written.") from None
    if isinstance(record, Tag):
        meta = record.extra.get("meta_tag")
        if meta is not None and meta is not False and meta != 0:
            raise errors.UnsupportedResourceError(
                "Meta tags cannot be written."
            ) from None


class _CategoryTagUpdate(_Update):
    """Shared builder of category and tag updates."""

    __slots__ = ()

    @classmethod
    def _from_read(
        cls,
        record: Category | Tag,
        name: str | None | _Missing,
        type: str | None | _Missing,
        category: str | None | _Missing = _KEEP,
    ) -> Self:
        _segment(record.id)
        _eligible(record)
        if not isinstance(record.modified, str) or not record.modified.strip():
            raise errors.UnsupportedResourceError("Resource lacks modified.") from None
        allowed = {"name_override", "extra", "counts"}
        if isinstance(record, Tag):
            allowed.update(("count", "meta_tag"))
        if any(key not in allowed for key in record.extra):
            raise errors.UnsupportedResourceError(
                "Resource has unknown fields."
            ) from None
        if name is None or type is None:
            raise ValueError("Required fields must not be None.")
        picked_name = record.name if isinstance(name, _Missing) else _name(name)
        if picked_name is None:
            raise errors.UnsupportedResourceError("Resource lacks name.") from None
        fields: dict[str, object] = {
            "id": record.id,
            "modified": record.modified,
            "name": picked_name,
            "type": record.type if isinstance(type, _Missing) else _type(type),
        }
        if isinstance(record, Tag):
            picked_category = (
                record.category
                if isinstance(category, _Missing)
                else _category(category)
            )
            if picked_category is not None:
                fields["category"] = picked_category
        for key in ("name_override", "extra"):
            value = record.extra.get(key)
            if value is not None:
                fields[key] = _tree(value)
        result = object.__new__(cls)
        object.__setattr__(result, "_fields", fields)
        _body(fields)
        return result


class CategoryUpdate(_CategoryTagUpdate):
    """Full category update; requires ``categories:rw`` to send."""

    __slots__ = ()

    @classmethod
    def from_category(
        cls,
        category: Category,
        *,
        name: str | None | _Missing = _KEEP,
        type: str | None | _Missing = _KEEP,
    ) -> Self:
        """Keep omitted fields verbatim; refuse unsupported read snapshots."""
        if not isinstance(category, Category):
            raise TypeError("Category required.")
        return cls._from_read(category, name, type)


class TagUpdate(_CategoryTagUpdate):
    """Full tag update; requires ``tags:rw`` to send."""

    __slots__ = ()

    @classmethod
    def from_tag(
        cls,
        tag: Tag,
        *,
        name: str | None | _Missing = _KEEP,
        type: str | None | _Missing = _KEEP,
        category: str | None | _Missing = _KEEP,
    ) -> Self:
        """Keep omitted fields verbatim; None clears the category link."""
        if not isinstance(tag, Tag):
            raise TypeError("Tag required.")
        return cls._from_read(tag, name, type, category)
