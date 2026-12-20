"""Parser and snapshot differ for MasterPoll request-board messages."""
from __future__ import annotations

import re
from dataclasses import dataclass

ENTRY_SEPARATOR = "👤"
_WHITESPACE = re.compile(r"\s+")
_FOOTER_RE = re.compile(
    r"\n+\s*(?:👥\s*\d+\s*people\s+have\s+voted.*|📖\s*Anonymous\s+Board.*)\Z",
    re.IGNORECASE | re.DOTALL,
)


def normalize_entry(value: str) -> str:
    return _WHITESPACE.sub(" ", value).strip()


def _strip_footer(text: str) -> str:
    cleaned = text.strip()
    while True:
        updated = _FOOTER_RE.sub("", cleaned).strip()
        if updated == cleaned:
            break
        cleaned = updated
    return cleaned


def parse_masterpoll_entries(message_text: str | None) -> list[str]:
    """Split MasterPoll bubble into anonymous entries, skipping header and footer."""
    if not message_text or ENTRY_SEPARATOR not in message_text:
        return []
    parts = message_text.split(ENTRY_SEPARATOR)[1:]
    entries: list[str] = []
    for idx, part in enumerate(parts):
        cleaned = part.strip()
        if idx == len(parts) - 1:
            cleaned = _strip_footer(cleaned)
        if cleaned:
            entries.append(cleaned)
    return entries


@dataclass(frozen=True)
class SnapshotDiff:
    new_entries: tuple[str, ...]
    overlap_count: int
    continuous: bool


def diff_masterpoll_snapshots(
    previous_entries: list[str], current_entries: list[str]
) -> SnapshotDiff:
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


def find_middle_removed_entries(
    previous_entries: list[str], current_entries: list[str]
) -> list[str]:
    """Return entries missing from the MIDDLE of the board (exclude bottom scroll-off)."""
    if not previous_entries or not current_entries:
        return []
    current_norm = {normalize_entry(item) for item in current_entries}
    last_visible_idx = -1
    for idx, item in enumerate(previous_entries):
        if normalize_entry(item) in current_norm:
            last_visible_idx = idx
    if last_visible_idx <= 0:
        return []
    return [
        item for item in previous_entries[:last_visible_idx]
        if normalize_entry(item) not in current_norm
    ]
