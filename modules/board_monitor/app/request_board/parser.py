"""Parser and snapshot differ for MasterPoll request-board messages.

MasterPoll uses the fixed 👤 marker between anonymous request entries.
Anything before the first 👤 marker (board title / intro text) is ignored.
The parser stores only entry text; it never tries to infer who submitted a request.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

ENTRY_SEPARATOR = "👤"
_WHITESPACE = re.compile(r"\s+")


def normalize_entry(value: str) -> str:
    """Normalize whitespace for comparison without changing visible stored text."""
    return _WHITESPACE.sub(" ", value).strip()


def parse_masterpoll_entries(message_text: str | None) -> list[str]:
    """Split a MasterPoll bubble into non-empty anonymous request entries.

    Header/title lines appearing before the first 👤 marker are skipped so they
    are never archived or notified as a request.
    """
    if not message_text or ENTRY_SEPARATOR not in message_text:
        return []
    entries = []
    for part in message_text.split(ENTRY_SEPARATOR)[1:]:
        cleaned = part.strip()
        if cleaned:
            entries.append(cleaned)
    return entries


@dataclass(frozen=True)
class SnapshotDiff:
    """New leading entries plus whether an overlap proved snapshot continuity."""

    new_entries: tuple[str, ...]
    overlap_count: int
    continuous: bool


def diff_masterpoll_snapshots(
    previous_entries: list[str], current_entries: list[str]
) -> SnapshotDiff:
    """Find newly inserted leading entries using the longest suffix/prefix overlap.

    Board order is newest first. If current=[new..., old[0], old[1]...], the
    overlap is the longest suffix of current matching a prefix of previous.
    If there is no overlap, all current entries are returned with continuous=False:
    callers should flag this as a possible monitoring gap rather than claim certainty.
    """
    if not current_entries:
        return SnapshotDiff((), 0, bool(not previous_entries))
    if not previous_entries:
        return SnapshotDiff(tuple(current_entries), 0, True)

    previous = [normalize_entry(item) for item in previous_entries]
    current = [normalize_entry(item) for item in current_entries]
    max_overlap = min(len(previous), len(current))
    overlap = 0
    for size in range(max_overlap, 0, -1):
        if current[-size:] == previous[:size]:
            overlap = size
            break

    if overlap == 0:
        return SnapshotDiff(tuple(current_entries), 0, False)
    return SnapshotDiff(tuple(current_entries[:-overlap]), overlap, True)
