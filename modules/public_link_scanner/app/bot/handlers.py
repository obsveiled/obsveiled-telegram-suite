from aiogram import Router
from aiogram.filters import CommandStart, Command
from aiogram.types import Message

router = Router()


@router.message(CommandStart())
async def start_handler(message: Message) -> None:
    await message.answer(
        "🔎 <b>Telegram Public Link Scanner</b>\n\n"
        "Fondasi bot berhasil dijalankan.\n"
        "Fitur pemindaian akan ditambahkan setelah tahap autentikasi dan scanner selesai.\n\n"
        "Gunakan /help untuk melihat perintah."
    )


@router.message(Command("help"))
async def help_handler(message: Message) -> None:
    await message.answer(
        "<b>Perintah tersedia</b>\n"
        "/start — Memulai bot\n"
        "/help — Bantuan\n"
        "/status — Status bot"
    )


@router.message(Command("status"))
async def status_handler(message: Message) -> None:
    await message.answer("🟢 Bot aktif dan webhook berjalan.")
