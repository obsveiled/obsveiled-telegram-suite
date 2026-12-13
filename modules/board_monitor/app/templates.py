"""Editable Telegram HTML message templates and safe placeholder rendering.

Templates are stored in the database by the persistence layer; this module defines
the built-in catalogue and validates/renders template bodies.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any, Mapping
from urllib.parse import quote

PLACEHOLDER_RE = re.compile(r"\{([A-Z][A-Z0-9_]*)\}")

COMMON_PLACEHOLDERS = {
    "ID", "NAME", "SURNAME", "NAMESURNAME", "LANG", "DATE", "TIME",
    "WEEKDAY", "MENTION", "USERNAME", "GROUPNAME", "PLAN",
}

@dataclass(frozen=True)
class TemplateSpec:
    key: str
    title: str
    description: str
    default: str
    placeholders: frozenset[str]

def _spec(key: str, title: str, description: str, default: str, extra=()):
    return TemplateSpec(
        key=key,
        title=title,
        description=description,
        default=default,
        placeholders=frozenset(COMMON_PLACEHOLDERS | set(extra)),
    )

TEMPLATE_SPECS: dict[str, TemplateSpec] = {
    item.key: item for item in (
        _spec("start", "Pesan /start", "Pesan pertama saat pengguna membuka bot.",
              "Halo <b>{NAME}</b>! 👋\n\nSelamat datang di <b>Obsveiled Telegram Suite</b>.\nAkses Public Link Scanner dan Board Monitor dari satu tempat."),
        _spec("start_returning", "Pesan /start pengguna lama", "Pesan saat pengguna membuka bot kembali.",
              "Hai <b>{NAME}</b>! 👋\nSenang melihatmu kembali. Pilih layanan yang ingin kamu gunakan."),
        _spec("main_menu", "Menu utama", "Teks pengantar menu utama.",
              "Pilih layanan yang ingin kamu gunakan, <b>{NAME}</b>."),
        _spec("help", "Bantuan", "Petunjuk penggunaan bot.",
              "<b>Pusat Bantuan</b>\nGunakan menu untuk mengelola Request Board dan Keyword Alert."),
        _spec("basic_plan", "Informasi Basic", "Deskripsi paket Basic.",
              "<b>PAKET BASIC</b>\nMaksimal {BOARD_LIMIT} board aktif. Notifikasi melalui DM.",
              {"BOARD_LIMIT"}),
        _spec("vip_plan", "Informasi VIP", "Deskripsi paket VIP.",
              "<b>PAKET VIP</b> 💎\nMaksimal {BOARD_LIMIT} board aktif. Notifikasi DM, grup, dan channel.",
              {"BOARD_LIMIT"}),
        _spec("board_added", "Board ditambahkan", "Konfirmasi board berhasil ditambahkan.",
              "✅ <b>Request Board berhasil ditambahkan!</b>\\n"
              "Board: <b>{BOARD_NAME}</b>\\n"
              "ID: <code>{BOARD_ID}</code>\\n"
              "Akun pemantau: <b>{MONITORING_ACCOUNT}</b>\\n"
              "Pesan sumber: <code>{MESSAGE_ID}</code>",
              {"BOARD_NAME", "BOARD_ID", "MONITORING_ACCOUNT", "MESSAGE_ID"}),
        _spec("board_new_request", "Request baru", "Notifikasi entri baru pada Request Board.",
              "📥 <b>Request baru</b>\nBoard: {BOARD_NAME}\n\n<blockquote>{REQUEST_TEXT}</blockquote>\nWaktu: {EVENT_TIME}",
              {"BOARD_NAME", "REQUEST_TEXT", "EVENT_TIME"}),
        _spec("keyword_alert", "Notifikasi Keyword Alert", "Notifikasi pesan yang cocok dengan keyword.",
              "🔔 <b>Keyword ditemukan!</b>\nKata kunci: <b>{KEYWORD}</b>\nSumber: {SOURCE_NAME}\nWaktu: {MESSAGE_TIME}\n\n{MESSAGE_TEXT}",
              {"KEYWORD", "SOURCE_NAME", "MESSAGE_TIME", "MESSAGE_TEXT"}),
        _spec("daily_digest", "Ringkasan harian", "Ringkasan aktivitas harian.",
              "📊 <b>Ringkasan harian</b>\nBoard baru: {NEW_REQUEST_COUNT}\nAlert keyword: {ALERT_COUNT}",
              {"NEW_REQUEST_COUNT", "ALERT_COUNT"}),
        _spec("vip_activated", "VIP aktif", "Pesan saat VIP diaktifkan.",
              "💎 VIP kamu sudah aktif sampai {VIP_EXPIRED_DATE}. Selamat menikmati fiturnya!",
              {"VIP_EXPIRED_DATE"}),
        _spec("vip_expired", "VIP berakhir", "Pesan saat masa VIP berakhir.",
              "Masa VIP kamu telah berakhir. Akun kembali menggunakan paket Basic."),
        _spec("usage_limit", "Batas penggunaan", "Pesan saat batas paket tercapai.",
              "⚠️ Batas penggunaan paket {PLAN} sudah tercapai ({CURRENT_COUNT}/{USAGE_LIMIT}).",
              {"CURRENT_COUNT", "USAGE_LIMIT"}),
        _spec("generic_error", "Pesan kesalahan", "Pesan kesalahan umum.",
              "Maaf, terjadi kesalahan. Silakan coba lagi beberapa saat."),
    )
}

class _TelegramHTMLValidator(HTMLParser):
    ALLOWED_TAGS = {
        "b", "strong", "i", "em", "u", "ins", "s", "strike", "del",
        "code", "pre", "a", "blockquote", "tg-spoiler", "span",
    }
    VOID_TAGS: set[str] = set()

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag: str, attrs):
        if tag not in self.ALLOWED_TAGS:
            self.errors.append(f"Tag HTML tidak didukung: <{tag}>")
            return
        attr_names = {name for name, _ in attrs}
        allowed_attrs = {"href"} if tag == "a" else ({"class"} if tag == "span" else set())
        if attr_names - allowed_attrs:
            self.errors.append(f"Atribut tidak didukung pada <{tag}>.")
        if tag == "a":
            href = dict(attrs).get("href", "")
            if not href.startswith(("https://", "http://", "tg://")):
                self.errors.append("Tautan <a> harus menggunakan https://, http://, atau tg://.")
        if tag == "span" and dict(attrs).get("class") not in {"tg-spoiler"}:
            self.errors.append("Tag <span> hanya mendukung class=\"tg-spoiler\".")
        self.stack.append(tag)

    def handle_endtag(self, tag: str):
        if not self.stack:
            self.errors.append(f"Tag penutup </{tag}> tidak memiliki pasangan.")
            return
        if self.stack[-1] != tag:
            self.errors.append(f"Urutan tag HTML tidak cocok pada </{tag}>.")
            return
        self.stack.pop()

    def handle_startendtag(self, tag: str, attrs):
        self.errors.append(f"Tag mandiri <{tag}/> tidak didukung.")

    def close(self):
        super().close()
        if self.stack:
            self.errors.append("Ada tag HTML yang belum ditutup: " + ", ".join(self.stack))

def validate_template(key: str, body: str) -> list[str]:
    """Return validation errors; an empty list means the template is valid."""
    spec = TEMPLATE_SPECS.get(key)
    if spec is None:
        return ["Jenis template tidak dikenal."]
    if not body or not body.strip():
        return ["Pesan tidak boleh kosong."]
    if len(body) > 4000:
        return ["Panjang template maksimal 4.000 karakter."]
    errors: list[str] = []
    parser = _TelegramHTMLValidator()
    try:
        parser.feed(body)
        parser.close()
    except Exception:
        errors.append("Format HTML tidak valid.")
    errors.extend(parser.errors)
    used = set(PLACEHOLDER_RE.findall(body))
    unknown = used - spec.placeholders
    if unknown:
        errors.append("Placeholder tidak tersedia untuk pesan ini: " + ", ".join(sorted(unknown)))
    malformed = re.findall(r"\{[^{}]*\}", PLACEHOLDER_RE.sub("", body))
    if malformed:
        errors.append("Ada format placeholder yang tidak dikenal.")
    return errors

def render_template(key: str, body: str, context: Mapping[str, Any]) -> str:
    """Render a validated template, escaping values to prevent HTML injection."""
    spec = TEMPLATE_SPECS.get(key)
    if spec is None:
        raise KeyError(f"Unknown message template: {key}")
    errors = validate_template(key, body)
    if errors:
        raise ValueError("; ".join(errors))

    values = {name: "" for name in spec.placeholders}
    values.update({str(k): "" if v is None else str(v) for k, v in context.items()})
    if "MENTION" in spec.placeholders:
        user_id = context.get("ID")
        display_name = context.get("NAMESURNAME") or context.get("NAME") or "pengguna"
        values["MENTION"] = (
            f'<a href="tg://user?id={quote(str(user_id))}">{html.escape(str(display_name))}</a>'
            if user_id else html.escape(str(display_name))
        )

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        value = values.get(name, "")
        if name == "MENTION" and isinstance(value, str) and value.startswith("<a href="):
            return value
        return html.escape(str(value))

    return PLACEHOLDER_RE.sub(replace, body)

def get_default_template(key: str) -> str:
    return TEMPLATE_SPECS[key].default

def list_templates() -> list[TemplateSpec]:
    return list(TEMPLATE_SPECS.values())
