"""Lightweight optional Google Sheets API v4 auto-sync (uses aiohttp + cryptography, zero extra deps).

Enable by setting environment variables:
- GOOGLE_SERVICE_ACCOUNT_JSON: path to service account JSON file OR raw JSON string
- MASTER_GSHEET_ID: target Google Spreadsheet ID (shared with service account email as Editor)
"""
from __future__ import annotations

import base64
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import aiohttp
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

logger = logging.getLogger(__name__)
WIB = ZoneInfo("Asia/Jakarta")
_INVALID_TAB_RE = re.compile(r"[\\/*?:\[\]]")

_cached_token: str | None = None
_cached_token_exp: float = 0.0
_known_tabs: set[str] = set()


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _load_service_account() -> dict[str, Any] | None:
    raw = (os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON") or "").strip()
    if not raw:
        return None
    try:
        if raw.startswith("{"):
            return json.loads(raw)
        p = Path(raw)
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("Could not load GOOGLE_SERVICE_ACCOUNT_JSON: %s", type(exc).__name__)
    return None


def _get_sheet_id() -> str | None:
    sid = (os.getenv("MASTER_GSHEET_ID") or "").strip()
    return sid or None


def is_gsheet_configured() -> bool:
    return bool(_get_sheet_id() and _load_service_account())


def _safe_tab_name(raw: str | None, fallback: str) -> str:
    cleaned = _INVALID_TAB_RE.sub(" ", (raw or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip() or fallback
    return cleaned[:90].rstrip() or fallback


async def _get_access_token(session: aiohttp.ClientSession, creds: dict[str, Any]) -> str | None:
    global _cached_token, _cached_token_exp
    now = time.time()
    if _cached_token and now < _cached_token_exp - 60:
        return _cached_token
    try:
        header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}).encode("utf-8"))
        claim = _b64url(json.dumps({
            "iss": creds["client_email"],
            "scope": "https://www.googleapis.com/auth/spreadsheets",
            "aud": "https://oauth2.googleapis.com/token",
            "exp": int(now) + 3600,
            "iat": int(now),
        }).encode("utf-8"))
        signing_input = f"{header}.{claim}".encode("ascii")
        private_key = serialization.load_pem_private_key(
            creds["private_key"].encode("utf-8"), password=None
        )
        signature = private_key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
        assertion = f"{header}.{claim}.{_b64url(signature)}"
        async with session.post(
            "https://oauth2.googleapis.com/token",
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            },
        ) as resp:
            if resp.status != 200:
                logger.warning("Google token exchange failed: HTTP %s", resp.status)
                return None
            payload = await resp.json()
            _cached_token = payload.get("access_token")
            _cached_token_exp = now + int(payload.get("expires_in", 3600))
            return _cached_token
    except Exception as exc:
        logger.warning("Google Sheets auth error: %s", type(exc).__name__)
        return None


async def _ensure_tab(
    session: aiohttp.ClientSession, token: str, sheet_id: str, tab_name: str
) -> bool:
    if tab_name in _known_tabs:
        return True
    headers = {"Authorization": f"Bearer {token}"}
    meta_url = f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}?fields=sheets.properties.title"
    async with session.get(meta_url, headers=headers) as resp:
        if resp.status != 200:
            return False
        meta = await resp.json()
    existing = {s["properties"]["title"] for s in meta.get("sheets", [])}
    _known_tabs.update(existing)
    if tab_name in existing:
        return True

    batch_url = f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}:batchUpdate"
    async with session.post(
        batch_url,
        headers=headers,
        json={"requests": [{"addSheet": {"properties": {"title": tab_name}}}]},
    ) as resp:
        if resp.status != 200:
            return False
    _known_tabs.add(tab_name)

    # Write header row
    rng = quote(f"'{tab_name}'!A1:D1", safe="")
    val_url = f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values/{rng}?valueInputOption=RAW"
    async with session.put(
        val_url,
        headers=headers,
        json={"values": [["Tanggal (WIB)", "Jam (WIB)", "Request", "Status"]]},
    ) as resp:
        return resp.status == 200


async def append_board_entries_to_gsheet(
    board_name: str | None,
    board_id: int,
    entries: list[str],
    *,
    observed_at: datetime | None = None,
    status: str = "Aktif",
) -> bool:
    """Append new board entries to the board's dedicated tab. No-op when not configured."""
    if not entries:
        return False
    sheet_id = _get_sheet_id()
    creds = _load_service_account()
    if not sheet_id or not creds:
        return False

    dt = observed_at or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    wib_dt = dt.astimezone(WIB)
    date_str = wib_dt.strftime("%Y-%m-%d")
    time_str = wib_dt.strftime("%H:%M:%S")
    tab_name = _safe_tab_name(board_name, f"Board {board_id}")
    rows = [[date_str, time_str, text, status] for text in entries]

    timeout = aiohttp.ClientTimeout(total=8)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            token = await _get_access_token(session, creds)
            if not token:
                return False
            if not await _ensure_tab(session, token, sheet_id, tab_name):
                return False
            rng = quote(f"'{tab_name}'!A:D", safe="")
            url = f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values/{rng}:append?valueInputOption=USER_ENTERED&insertDataOption=INSERT_ROWS"
            async with session.post(
                url,
                headers={"Authorization": f"Bearer {token}"},
                json={"values": rows},
            ) as resp:
                if resp.status != 200:
                    logger.warning("Google Sheets append failed: HTTP %s", resp.status)
                    return False
                return True
    except Exception as exc:
        logger.warning("Google Sheets sync skipped (%s)", type(exc).__name__)
        return False
