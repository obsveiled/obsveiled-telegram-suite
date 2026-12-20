"""Persistence service for MasterPoll board snapshots."""
from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import RequestBoard, RequestEntry
from app.request_board.parser import (
    diff_masterpoll_snapshots,
    find_middle_removed_entries,
    normalize_entry,
    parse_masterpoll_entries,
)


@dataclass(frozen=True)
class SnapshotProcessResult:
    archived_count: int
    total_visible_entries: int
    continuity_confirmed: bool
    gap_detected: bool
    new_entries: tuple[str, ...] = ()
    deleted_entries: tuple[str, ...] = ()


def _find_added_entries(previous_entries: list[str], current_entries: list[str]) -> list[str]:
    """Return only entries not already present in the previous snapshot."""
    remaining = Counter(normalize_entry(item) for item in previous_entries)
    added: list[str] = []
    for item in current_entries:
        key = normalize_entry(item)
        if remaining[key] > 0:
            remaining[key] -= 1
        else:
            added.append(item)
    return added


async def process_board_snapshot(
    session: AsyncSession,
    board_id: int,
    message_text: str | None,
    source_message_id: int,
    observed_at: datetime | None = None,
) -> SnapshotProcessResult:
    board = await session.scalar(
        select(RequestBoard).where(RequestBoard.id == board_id).with_for_update()
    )
    if board is None:
        raise LookupError(f"Request Board {board_id} tidak ditemukan.")
    if not board.is_active:
        raise ValueError("Request Board sedang dinonaktifkan.")

    current_entries = parse_masterpoll_entries(message_text)
    try:
        previous_entries = json.loads(board.last_snapshot_json or "[]")
    except (TypeError, json.JSONDecodeError):
        previous_entries = []
    if not isinstance(previous_entries, list) or not all(
        isinstance(item, str) for item in previous_entries
    ):
        previous_entries = []

    if current_entries == previous_entries:
        board.last_snapshot_at = observed_at or datetime.now(timezone.utc)
        await session.commit()
        return SnapshotProcessResult(
            archived_count=0,
            total_visible_entries=len(current_entries),
            continuity_confirmed=True,
            gap_detected=False,
            new_entries=(),
            deleted_entries=(),
        )

    diff = diff_masterpoll_snapshots(previous_entries, current_entries)
    if not previous_entries:
        # Full initial scan or manual "Scan Ulang": import every entry on the board
        # that isn't already in the non-deleted archive (multiset-aware, zero dupes).
        existing_texts = list((await session.scalars(
            select(RequestEntry.entry_text).where(
                RequestEntry.board_id == board.id,
                RequestEntry.is_deleted.is_(False),
            )
        )).all())
        added_entries = _find_added_entries(existing_texts, current_entries)
    else:
        added_entries = list(diff.new_entries) if diff.continuous else _find_added_entries(previous_entries, current_entries)
    # Only flag genuine mid-board disappearances; bottom scroll-off ("tenggelam") is ignored.
    deleted_texts = find_middle_removed_entries(previous_entries, current_entries)
    timestamp = observed_at or datetime.now(timezone.utc)

    for entry_text in added_entries:
        session.add(RequestEntry(
            board_id=board.id,
            entry_text=entry_text,
            captured_at=timestamp,
            source_message_id=source_message_id,
            continuity_confirmed=diff.continuous,
        ))

    for deleted_text in deleted_texts:
        existing_entry = await session.scalar(
            select(RequestEntry)
            .where(
                RequestEntry.board_id == board.id,
                RequestEntry.entry_text == deleted_text,
                RequestEntry.is_deleted.is_(False),
            )
            .order_by(RequestEntry.captured_at.desc(), RequestEntry.id.desc())
            .limit(1)
        )
        if existing_entry is not None:
            existing_entry.is_deleted = True
            existing_entry.deleted_at = timestamp

    board.last_snapshot_json = json.dumps(current_entries, ensure_ascii=False)
    board.last_snapshot_at = timestamp
    board.last_gap_detected = not diff.continuous
    await session.commit()

    return SnapshotProcessResult(
        archived_count=len(added_entries),
        total_visible_entries=len(current_entries),
        continuity_confirmed=diff.continuous,
        gap_detected=not diff.continuous,
        new_entries=tuple(added_entries),
        deleted_entries=tuple(deleted_texts),
    )
