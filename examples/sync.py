"""Keep an in-memory copy of tags up to date with checkpointed incremental reads.

The SDK yields every changed and deleted record in server order and keeps
duplicates. The application owns storage: it applies upserts and tombstone
removals to a staging copy and commits the store and the checkpoint only after
the run was exhausted. A run that fails or stops early leaves both unchanged,
and replaying it with the old checkpoint is safe because records are keyed by id.

Running the file uses synthetic tags and a stored checkpoint; it needs no token
and makes no network call.
"""

from collections.abc import Iterable, Iterator
from typing import Protocol

from toshl_sdk import SyncCheckpoint, Tag, ToshlClient


class Store:
    """Tags by id and the checkpoint that goes with them. No database."""

    def __init__(self) -> None:
        self.tags: dict[str, Tag] = {}
        self.checkpoint_json: str | None = None


def apply_changes(tags: dict[str, Tag], changes: Iterable[Tag]) -> None:
    """Upsert by id and drop tombstones. Duplicates are harmless."""
    for tag in changes:
        if tag.id is None:
            continue
        if tag.deleted is True:
            tags.pop(tag.id, None)
        else:
            tags[tag.id] = tag


class Run(Protocol):
    """What ``commit`` needs from a ``SyncRun[Tag]``."""

    def __iter__(self) -> Iterator[Tag]: ...

    @property
    def checkpoint(self) -> SyncCheckpoint: ...


def commit(store: Store, run: Run) -> None:
    """Apply a run to a staging copy; commit only after it was exhausted."""
    staging = dict(store.tags)
    apply_changes(staging, run)
    # Reaching here means the run was exhausted; any error skipped this point.
    store.tags = staging
    store.checkpoint_json = run.checkpoint.to_json()


def sync_tags(token: str, store: Store) -> None:
    """Read tag changes since the stored checkpoint, or everything on a first run."""
    checkpoint = (
        None
        if store.checkpoint_json is None
        else SyncCheckpoint.from_json(store.checkpoint_json)
    )
    with ToshlClient(token=token) as client:
        commit(store, client.tags.sync(checkpoint=checkpoint))


class _SyntheticRun:
    """Stands in for a SyncRun without any request."""

    def __init__(self, changes: list[Tag], value: str, fail_at: int | None = None):
        self._changes = changes
        self._value = value
        self._fail_at = fail_at
        self._done = False

    def __iter__(self) -> Iterator[Tag]:
        for index, tag in enumerate(self._changes):
            if index == self._fail_at:
                raise ConnectionError("simulated interruption")
            yield tag
        self._done = True

    @property
    def checkpoint(self) -> SyncCheckpoint:
        if not self._done:
            raise RuntimeError("Sync run has no checkpoint.")
        return SyncCheckpoint(resource="tags", scope=(), value=self._value)


def _main() -> None:
    first = [
        Tag(id="a", name="rent"),
        Tag(id="b", name="food"),
        Tag(id="a", name="rent"),
    ]
    second = [Tag(id="b", deleted=True), Tag(id="c", name="travel")]
    store = Store()
    commit(store, _SyntheticRun(first, "1000"))
    print("after first run:", sorted(store.tags))
    before = (dict(store.tags), store.checkpoint_json)
    try:
        commit(store, _SyntheticRun(second, "2000", fail_at=1))
    except ConnectionError:
        print(
            "interrupted, store unchanged:",
            (store.tags, store.checkpoint_json) == before,
        )
    commit(store, _SyntheticRun(second, "2000"))
    print("after replay:", sorted(store.tags))
    commit(store, _SyntheticRun(second, "2000"))
    print("replayed again, same result:", sorted(store.tags))


if __name__ == "__main__":
    _main()
