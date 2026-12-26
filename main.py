import asyncio
import logging
import os
import random
import string
import hmac

from aiohttp import web

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
)

BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise RuntimeError("Set BOT_TOKEN in environment variables.")

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("username_hunter")

bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()
rng = random.SystemRandom()


class Setup(StatesGroup):
    length = State()
    prefix = State()
    contains = State()
    suffix = State()
    exclude = State()
    alphabet = State()
    amount = State()


def menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✦ Сгенерировать username", callback_data="new")],
        [InlineKeyboardButton(text="Как проверить доступность", callback_data="help")],
    ])


def clean(value: str) -> str:
    return value.strip().lower().replace("@", "")


def valid_fragment(value: str) -> bool:
    return all(ch in string.ascii_lowercase + string.digits + "_" for ch in value)


@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "<b>USERNAME HUNTER</b>\n"
        "<i>Генератор Telegram username</i>\n\n"
        "Подбери короткий username с нужными буквами, цифрами и условиями. "
        "Никакой регистрации и базы данных — настройки хранятся только во время диалога.",
        reply_markup=menu()
    )


@dp.message(Command("cancel"))
async def cancel(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Настройка отменена.", reply_markup=menu())


@dp.callback_query(F.data == "help")
async def help_callback(callback: CallbackQuery):
    await callback.answer()
    await callback.message.answer(
        "<b>О проверке доступности</b>\n\n"
        "Telegram Bot API не предоставляет метод, который достоверно проверяет, "
        "можно ли занять произвольный личный username. Отсутствие профиля по ссылке "
        "не означает, что имя свободно: оно может быть зарезервировано или недоступно.\n\n"
        "Поэтому бот генерирует подходящие варианты и открывает их ссылки "
        "для ручной проверки в Telegram. Он не помечает непроверенные имена как свободные."
    )


@dp.callback_query(F.data == "new")
async def new_generation(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.clear()
    await state.set_state(Setup.length)
    await callback.message.answer(
        "<b>Настройка поиска · 1/7</b>\n"
        "Укажи длину username от 5 до 32 символов. Например: <code>5</code>"
    )


@dp.message(Setup.length)
async def set_length(message: Message, state: FSMContext):
    try:
        value = int(message.text.strip())
        if not 5 <= value <= 32:
            raise ValueError
    except (ValueError, AttributeError):
        await message.answer("Нужно число от 5 до 32. Попробуй ещё раз.")
        return
    await state.update_data(length=value)
    await state.set_state(Setup.prefix)
    await message.answer(" <b>2/7 · Начинается с</b>\nВведи фрагмент или <code>-</code>, чтобы пропустить.")


async def get_fragment(message: Message, state: FSMContext, field: str, next_state, prompt: str):
    value = clean(message.text or "")
    if value == "-":
        value = ""
    if value and (not valid_fragment(value) or len(value) > 32):
        await message.answer("Используй только латинские буквы, цифры и _. Или введи <code>-</code>.")
        return
    data = await state.get_data()
    if field in ("prefix", "suffix") and len(value) > data.get("length", 32):
        await message.answer("Этот фрагмент длиннее самого username. Введи другой или <code>-</code>.")
        return
    await state.update_data(**{field: value})
    await state.set_state(next_state)
    await message.answer(prompt)


@dp.message(Setup.prefix)
async def set_prefix(message: Message, state: FSMContext):
    await get_fragment(message, state, "prefix", Setup.contains,
        "<b>3/7 · Содержит</b>\nКакой фрагмент должен быть внутри? Или <code>-</code>.")


@dp.message(Setup.contains)
async def set_contains(message: Message, state: FSMContext):
    await get_fragment(message, state, "contains", Setup.suffix,
        "<b>4/7 · Заканчивается на</b>\nВведи окончание или <code>-</code>.")


@dp.message(Setup.suffix)
async def set_suffix(message: Message, state: FSMContext):
    await get_fragment(message, state, "suffix", Setup.exclude,
        "<b>5/7 · Исключить</b>\nФрагмент, которого не должно быть, или <code>-</code>.")


@dp.message(Setup.exclude)
async def set_exclude(message: Message, state: FSMContext):
    await get_fragment(message, state, "exclude", Setup.alphabet,
        "<b>6/7 · Символы</b>\nОтправь набор допустимых символов (например <code>abcxyz0123456789</code>) или <code>-</code> для латиницы и цифр.")


@dp.message(Setup.alphabet)
async def set_alphabet(message: Message, state: FSMContext):
    value = clean(message.text or "")
    if value == "-":
        value = string.ascii_lowercase + string.digits
    if not value or any(ch not in string.ascii_lowercase + string.digits + "_" for ch in value):
        await message.answer("Только латинские буквы, цифры и _. Попробуй ещё раз.")
        return
    value = "".join(dict.fromkeys(value))
    await state.update_data(alphabet=value)
    await state.set_state(Setup.amount)
    await message.answer("<b>7/7 · Количество</b>\nСколько вариантов создать? От 1 до 30.")


@dp.message(Setup.amount)
async def set_amount(message: Message, state: FSMContext):
    try:
        amount = int(message.text.strip())
        if not 1 <= amount <= 30:
            raise ValueError
    except (ValueError, AttributeError):
        await message.answer("Введи число от 1 до 30.")
        return

    data = await state.get_data()
    data["amount"] = amount
    length = data["length"]
    prefix = data.get("prefix", "")
    contains = data.get("contains", "")
    suffix = data.get("suffix", "")
    exclude = data.get("exclude", "")
    alphabet = data.get("alphabet", string.ascii_lowercase + string.digits)

    if len(prefix) + len(suffix) > length or len(contains) > length:
        await state.clear()
        await message.answer("Условия не помещаются в выбранную длину. Начни заново: /start")
        return

    found = set()
    attempts = 0
    middle_length = length - len(prefix) - len(suffix)
    if middle_length < 0:
        await state.clear()
        await message.answer("Начальный и конечный фрагменты не помещаются в выбранную длину.")
        return

    while len(found) < amount and attempts < 25000:
        attempts += 1
        middle = "".join(rng.choice(alphabet) for _ in range(middle_length))
        candidate = prefix + middle + suffix
        if not candidate or not candidate[0].isalpha():
            continue
        if contains and contains not in candidate:
            continue
        if exclude and exclude in candidate:
            continue
        found.add(candidate)

    await state.clear()
    if not found:
        await message.answer("Не получилось подобрать варианты. Попробуй ослабить фильтры.")
        return

    rows = []
    for username in sorted(found):
        rows.append([InlineKeyboardButton(
            text="@" + username,
            url="https://t.me/" + username
        )])

    markup = InlineKeyboardMarkup(inline_keyboard=rows + [
        [InlineKeyboardButton(text="Сгенерировать ещё", callback_data="new")]
    ])
    await message.answer(
        f"<b>Подходящие варианты: {len(found)}</b>\n"
        "<i>Это сгенерированные кандидаты, а не подтверждённые свободные username.</i>\n\n"
        "Нажми на вариант, чтобы открыть его ссылку в Telegram.",
        reply_markup=markup
    )


async def health(request: web.Request):
    return web.json_response({"status": "ok", "service": "username-hunter"})


async def telegram_webhook(request: web.Request):
    secret = os.getenv("WEBHOOK_SECRET", "")
    supplied = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not secret or not hmac.compare_digest(secret, supplied):
        raise web.HTTPForbidden(text="Invalid webhook secret")

    try:
        data = await request.json()
        update = __import__("aiogram").types.Update.model_validate(
            data, context={"bot": bot}
        )
        await dp.feed_update(bot, update)
    except Exception:
        log.exception("Failed to process Telegram update")
        raise web.HTTPBadRequest(text="Invalid update")
    return web.Response(text="OK")


async def on_startup(app: web.Application):
    external_url = os.getenv("RENDER_EXTERNAL_URL", "").rstrip("/")
    secret = os.getenv("WEBHOOK_SECRET", "")
    if not external_url or not secret:
        raise RuntimeError("RENDER_EXTERNAL_URL and WEBHOOK_SECRET must be set.")
    webhook_url = f"{external_url}/telegram-webhook"
    await bot.set_webhook(
        webhook_url,
        secret_token=secret,
        allowed_updates=dp.resolve_used_update_types()
    )
    log.info("Webhook configured: %s", webhook_url)


async def on_cleanup(app: web.Application):
    await bot.session.close()


def create_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/", health)
    app.router.add_post("/telegram-webhook", telegram_webhook)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


if __name__ == "__main__":
    app = create_app()
    web.run_app(app, host="0.0.0.0", port=int(os.getenv("PORT", "10000")))
