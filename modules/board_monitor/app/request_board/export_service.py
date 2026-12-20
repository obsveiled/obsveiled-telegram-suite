"""Excel (.xlsx) export and text recap builders for Request Boards (WIB / Asia/Jakarta)."""
from __future__ import annotations

import html
import io
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import RequestBoard, RequestEntry

WIB = ZoneInfo("Asia/Jakarta")
_INVALID_SHEET_CHARS = re.compile(r"[\\/*?:\[\]]")


def _safe_sheet_title(raw: str | None, fallback: str, used: set[str]) -> str:
    cleaned = _INVALID_SHEET_CHARS.sub(" ", (raw or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip() or fallback
    base = cleaned[:28].rstrip() or fallback
    candidate = base
    n = 2
    while candidate.lower() in used:
        suffix = f" ({n})"
        candidate = base[: 31 - len(suffix)].rstrip() + suffix
        n += 1
    used.add(candidate.lower())
    return candidate


def _to_wib(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(WIB)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(WIB)


def _populate_board_sheet(ws, entries: list[RequestEntry]) -> None:
    headers = ["Tanggal (WIB)", "Jam (WIB)", "Request", "Status"]
    header_fill = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")

    ws.append(headers)
    for col_idx in range(1, 5):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for entry in entries:
        wib_dt = _to_wib(entry.captured_at)
        status = "Hilang dari board" if getattr(entry, "is_deleted", False) else "Aktif"
        ws.append([
            wib_dt.strftime("%Y-%m-%d"),
            wib_dt.strftime("%H:%M:%S"),
            entry.entry_text,
            status,
        ])
        row_idx = ws.max_row
        ws.cell(row=row_idx, column=3).alignment = Alignment(wrap_text=True, vertical="top")
        ws.cell(row=row_idx, column=4).alignment = Alignment(horizontal="center", vertical="top")

    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 12
    ws.column_dimensions["C"].width = 68
    ws.column_dimensions["D"].width = 18
    ws.freeze_panes = "A2"


async def build_master_excel_bytes(session: AsyncSession, owner_id: int | None = None) -> bytes:
    """Build ONE multi-tab .xlsx workbook: each board gets its own sheet tab.

    Includes ALL historical entries (never truncated by chat_reset_cutoff).
    """
    stmt = select(RequestBoard).order_by(RequestBoard.id)
    if owner_id is not None:
        stmt = stmt.where(RequestBoard.owner_id == owner_id)
    boards = list((await session.scalars(stmt)).all())

    wb = Workbook()
    default_ws = wb.active
    used_titles: set[str] = set()

    if not boards:
        default_ws.title = "Rekap"
        default_ws.append(["Tanggal (WIB)", "Jam (WIB)", "Request", "Status"])
    else:
        for idx, board in enumerate(boards):
            title = _safe_sheet_title(board.source_name, f"Board {board.id}", used_titles)
            ws = default_ws if idx == 0 else wb.create_sheet(title=title)
            ws.title = title
            entries = list((await session.scalars(
                select(RequestEntry)
                .where(RequestEntry.board_id == board.id)
                .order_by(RequestEntry.captured_at.desc(), RequestEntry.id.desc())
            )).all())
            _populate_board_sheet(ws, entries)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


async def build_board_excel_bytes(
    session: AsyncSession,
    board: RequestBoard,
    *,
    since: datetime | None = None,
) -> tuple[bytes, int]:
    """Build a standalone .xlsx file for ONE board (used for weekly/monthly/manual export)."""
    stmt = select(RequestEntry).where(RequestEntry.board_id == board.id)
    if since is not None:
        stmt = stmt.where(RequestEntry.captured_at >= since)
    entries = list((await session.scalars(
        stmt.order_by(RequestEntry.captured_at.desc(), RequestEntry.id.desc())
    )).all())

    wb = Workbook()
    ws = wb.active
    used: set[str] = set()
    ws.title = _safe_sheet_title(board.source_name, f"Board {board.id}", used)
    _populate_board_sheet(ws, entries)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), len(entries)


def safe_excel_filename(raw_name: str | None, suffix: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (raw_name or "board").strip()).strip("_")
    if not cleaned:
        cleaned = "board"
    return f"{cleaned[:32]}_{suffix}.xlsx"


async def build_group_recap_text(
    session: AsyncSession,
    board: RequestBoard,
    page: int = 1,
    page_size: int = 5,
) -> tuple[str, int, int]:
    """Build paginated text-only recap for groups/members, honoring chat_reset_cutoff."""
    page = max(1, page)
    conditions = [RequestEntry.board_id == board.id]
    if board.chat_reset_cutoff is not None:
        conditions.append(RequestEntry.captured_at >= board.chat_reset_cutoff)

    total = await session.scalar(select(func.count()).select_from(RequestEntry).where(*conditions)) or 0
    total_pages = max(1, (total + page_size - 1) // page_size)
    if page > total_pages:
        page = total_pages

    entries = list((await session.scalars(
        select(RequestEntry)
        .where(*conditions)
        .order_by(RequestEntry.captured_at.desc(), RequestEntry.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )).all())

    name = html.escape(board.source_name or "Request Board")
    if not entries:
        return (
            f"<b>📚 Rekap {name}</b>\n\n"
            "<i>Belum ada request pada periode chat saat ini.</i>",
            1,
            1,
        )

    lines = [
        f"<b>📚 Rekap {name}</b> — Hal {page}/{total_pages}",
        f"Total tampil di chat: <b>{total} request</b>\n",
    ]
    start_num = (page - 1) * page_size + 1
    for i, entry in enumerate(entries, start=start_num):
        wib_dt = _to_wib(entry.captured_at)
        badge = " · ⚠️ <i>Hilang</i>" if getattr(entry, "is_deleted", False) else ""
        snippet = entry.entry_text[:450]
        if len(entry.entry_text) > 450:
            snippet += "…"
        lines.append(
            f"<b>{i}.</b> {wib_dt.strftime('%d/%m %H:%M WIB')}{badge}\n"
            f"<blockquote>{html.escape(snippet)}</blockquote>"
        )
    return "\n\n".join(lines), page, total_pages


async def build_daily_recap_text(
    session: AsyncSession,
    board: RequestBoard,
    target_date_wib: str,
) -> tuple[str, int]:
    """Build daily text summary of requests captured on target_date_wib (YYYY-MM-DD)."""
    y, m, d = (int(x) for x in target_date_wib.split("-"))
    start_wib = datetime(y, m, d, 0, 0, 0, tzinfo=WIB)
    end_wib = start_wib + timedelta(days=1)

    conditions = [
        RequestEntry.board_id == board.id,
        RequestEntry.captured_at >= start_wib.astimezone(timezone.utc),
        RequestEntry.captured_at < end_wib.astimezone(timezone.utc),
    ]
    if board.chat_reset_cutoff is not None:
        conditions.append(RequestEntry.captured_at >= board.chat_reset_cutoff)

    entries = list((await session.scalars(
        select(RequestEntry).where(*conditions).order_by(RequestEntry.captured_at.asc(), RequestEntry.id.asc())
    )).all())

    name = html.escape(board.source_name or "Request Board")
    if not entries:
        return (
            f"<b>🗓 Rekap Harian — {name}</b>\n"
            f"Tanggal: <b>{start_wib.strftime('%d-%m-%Y')}</b>\n\n"
            "<i>Tidak ada request baru hari ini.</i>",
            0,
        )

    lines = [
        f"<b>🗓 Rekap Harian — {name}</b>",
        f"Tanggal: <b>{start_wib.strftime('%d-%m-%Y')}</b> · Total: <b>{len(entries)} request</b>\n",
    ]
    for idx, entry in enumerate(entries[:25], start=1):
        wib_dt = _to_wib(entry.captured_at)
        badge = " ⚠️" if getattr(entry, "is_deleted", False) else ""
        snippet = entry.entry_text.replace("\n", " ")[:180]
        if len(entry.entry_text) > 180:
            snippet += "…"
        lines.append(f"{idx}. [{wib_dt.strftime('%H:%M')}{badge}] {html.escape(snippet)}")
    if len(entries) > 25:
        lines.append(f"\n<i>…dan {len(entries) - 25} request lainnya. Tekan 📚 Lihat Rekap untuk semua.</i>")
    return "\n".join(lines), len(entries)
