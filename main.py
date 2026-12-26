import hashlib
import hmac
import logging
import os
import random
import string

from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    Update,
)

BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise RuntimeError("Set BOT_TOKEN in environment variables.")

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("username_hunter")

bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()
rng = random.SystemRandom()
ALLOWED = string.ascii_lowercase + string.digits + "_"


class Setup(StatesGroup):
    length = State()
    prefix = State()
    contains = State()
    suffix = State()
    exclude = State()
    alphabet = State()
    amount = State()


def get_webhook_secret() -> str:
    """Convert Render's secret to Telegram's allowed ASCII token format."""
    raw = os.getenv("WEBHOOK_SECRET", "")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest() if raw else ""


def menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✦ Сгенерировать username", callback_data="new")],
        [InlineKeyboardButton(text="Как проверить доступность", callback_data="help")],
    ])


def clean(value: str) -> str:
    return value.strip().lower().removeprefix("@").strip()


def valid_fragment(value: str) -> bool:
    return all(ch in ALLOWED for ch in value)


def generate_candidates(
    *,
    length: int,
    prefix: str = "",
    contains: str = "",
    suffix: str = "",
    exclude: str = "",
    alphabet: str = string.ascii_lowercase + string.digits,
    amount: int = 10,
) -> list[str]:
    """Generate unique Telegram username candidates; does not check availability."""
    if not 5 <= length <= 32:
        raise ValueError("length must be between 5 and 32")
    if not 1 <= amount <= 30:
        raise ValueError("amount must be between 1 and 30")
    for fragment in (prefix, contains, suffix, exclude):
        if not valid_fragment(fragment):
            raise ValueError("fragments may contain only a-z, 0-9 and underscore")
    if len(prefix) + len(suffix) > length or len(contains) > length:
        raise ValueError("filters do not fit the selected length")

    alphabet = "".join(dict.fromkeys(alphabet))
    if not alphabet or any(ch not in ALLOWED for ch in alphabet):
        raise ValueError("invalid alphabet")

    if prefix and not prefix[0].isalpha():
        raise ValueError("username must start with a letter")
    if prefix:
        first_choices = prefix[0]
    else:
        first_choices = "".join(ch for ch in string.ascii_lowercase if ch in alphabet)
    if not first_choices:
        raise ValueError("alphabet must contain at least one Latin letter")

    middle_length = length - len(prefix) - len(suffix)
    middle_alphabet = alphabet
    found: set[str] = set()
    attempts = 0
    max_attempts = max(25000, amount * 5000)

    while len(found) < amount and attempts < max_attempts:
        attempts += 1
        if prefix:
            middle = "".join(rng.choice(middle_alphabet) for _ in range(middle_length))
            candidate = prefix + middle + suffix
        else:
            first = rng.choice(first_choices)
            remaining = length - 1 - len(suffix)
            middle = "".join(rng.choice(middle_alphabet) for _ in range(remaining))
            candidate = first + middle + suffix

        if len(candidate) != length:
            continue
        if contains and contains not in candidate:
            continue
        if exclude and exclude in candidate:
            continue
        found.add(candidate)

    return sorted(found)


@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "<b>USERNAME HUNTER</b>\n"
        "<i>Генератор Telegram username</i>\n\n"
        "Подбери короткий username с нужными буквами, цифрами и условиями. "
        "Без регистрации и базы данных.",
        reply_markup=menu(),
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
        "Telegram Bot API не умеет достоверно проверять, можно ли занять "
        "произвольный личный username. Отсутствие профиля по ссылке не означает, "
        "что имя свободно: оно может быть зарезервировано или недоступно.\n\n"
        "Бот генерирует кандидаты и открывает их ссылки для ручной проверки. "
        "Он не выдаёт непроверенные имена за свободные."
    )


@dp.callback_query(F.data == "new")
async def new_generation(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.clear()
    await state.set_state(Setup.length)
    await callback.message.answer(
        "<b>Настройка · 1/7</b>\n"
        "Укажи длину username от 5 до 32 символов. Например: <code>5</code>"
    )


@dp.message(Setup.length)
async def set_length(message: Message, state: FSMContext):
    try:
        value = int((message.text or "").strip())
        if not 5 <= value <= 32:
            raise ValueError
    except ValueError:
        await message.answer("Введи целое число от 5 до 32.")
        return
    await state.update_data(length=value)
    await state.set_state(Setup.prefix)
    await message.answer("<b>2/7 · Начинается с</b>\nФрагмент или <code>-</code>, чтобы пропустить.")


async def get_fragment(message: Message, state: FSMContext, field: str, next_state, prompt: str):
    value = clean(message.text or "")
    if value == "-":
        value = ""
    if value and not valid_fragment(value):
        await message.answer("Только латинские буквы, цифры и _. Или введи <code>-</code>.")
        return
    data = await state.get_data()
    if field in ("prefix", "suffix") and len(value) > data.get("length", 32):
        await message.answer("Фрагмент длиннее username. Введи другой или <code>-</code>.")
        return
    if field == "prefix" and value and not value[0].isalpha():
        await message.answer("Username должен начинаться с латинской буквы. Попробуй ещё раз.")
        return
    await state.update_data(**{field: value})
    await state.set_state(next_state)
    await message.answer(prompt)


@dp.message(Setup.prefix)
async def set_prefix(message: Message, state: FSMContext):
    await get_fragment(message, state, "prefix", Setup.contains,
        "<b>3/7 · Содержит</b>\nНужный фрагмент внутри или <code>-</code>.")


@dp.message(Setup.contains)
async def set_contains(message: Message, state: FSMContext):
    await get_fragment(message, state, "contains", Setup.suffix,
        "<b>4/7 · Заканчивается на</b>\nОкончание или <code>-</code>.")


@dp.message(Setup.suffix)
async def set_suffix(message: Message, state: FSMContext):
    await get_fragment(message, state, "suffix", Setup.exclude,
        "<b>5/7 · Исключить</b>\nФрагмент, которого не должно быть, или <code>-</code>.")


@dp.message(Setup.exclude)
async def set_exclude(message: Message, state: FSMContext):
    await get_fragment(message, state, "exclude", Setup.alphabet,
        "<b>6/7 · Символы</b>\nНабор допустимых символов, например <code>abcxyz0123456789</code>, "
        "или <code>-</code> для стандартного набора.")


@dp.message(Setup.alphabet)
async def set_alphabet(message: Message, state: FSMContext):
    value = clean(message.text or "")
    if value == "-":
        value = string.ascii_lowercase + string.digits
    if not value or any(ch not in ALLOWED for ch in value):
        await message.answer("Только латинские буквы, цифры и _. Попробуй ещё раз.")
        return
    value = "".join(dict.fromkeys(value))
    if not any(ch in string.ascii_lowercase for ch in value):
        await message.answer("Добавь хотя бы одну латинскую букву: username должен начинаться с неё.")
        return
    await state.update_data(alphabet=value)
    await state.set_state(Setup.amount)
    await message.answer("<b>7/7 · Количество</b>\nСколько вариантов создать? От 1 до 30.")


@dp.message(Setup.amount)
async def set_amount(message: Message, state: FSMContext):
    try:
        amount = int((message.text or "").strip())
        if not 1 <= amount <= 30:
            raise ValueError
    except ValueError:
        await message.answer("Введи целое число от 1 до 30.")
        return

    data = await state.get_data()
    try:
        found = generate_candidates(
            length=data["length"],
            prefix=data.get("prefix", ""),
            contains=data.get("contains", ""),
            suffix=data.get("suffix", ""),
            exclude=data.get("exclude", ""),
            alphabet=data.get("alphabet", string.ascii_lowercase + string.digits),
            amount=amount,
        )
    except ValueError as exc:
        await state.clear()
        await message.answer(f"Не удалось применить фильтры: {exc}. Начни заново: /start")
        return

    await state.clear()
    if not found:
        await message.answer("Не получилось подобрать варианты. Ослабь фильтры и попробуй снова.")
        return

    rows = [[InlineKeyboardButton(text="@" + username, url="https://t.me/" + username)]
            for username in found]
    rows.append([InlineKeyboardButton(text="Сгенерировать ещё", callback_data="new")])
    await message.answer(
        f"<b>Подходящие варианты: {len(found)}</b>\n"
        "<i>Это кандидаты, а не подтверждённые свободные username.</i>\n\n"
        "Нажми на вариант, чтобы открыть ссылку в Telegram.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


async def health(request: web.Request):
    return web.json_response({"status": "ok", "service": "username-hunter"})


async def telegram_webhook(request: web.Request):
    secret = get_webhook_secret()
    supplied = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
    if not secret or not hmac.compare_digest(secret, supplied):
        raise web.HTTPForbidden(text="Invalid webhook secret")
    try:
        update_data = await request.json()
        update = Update.model_validate(update_data, context={"bot": bot})
        await dp.feed_update(bot, update)
    except Exception:
        log.exception("Failed to process Telegram update")
        raise web.HTTPBadRequest(text="Invalid update")
    return web.Response(text="OK")


async def on_startup(app: web.Application):
    external_url = os.getenv("RENDER_EXTERNAL_URL", "").rstrip("/")
    secret = get_webhook_secret()
    if not external_url or not secret:
        raise RuntimeError("RENDER_EXTERNAL_URL and WEBHOOK_SECRET must be set.")
    await bot.set_webhook(
        f"{external_url}/telegram-webhook",
        secret_token=secret,
        allowed_updates=dp.resolve_used_update_types(),
    )
    log.info("Telegram webhook configured.")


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
    web.run_app(create_app(), host="0.0.0.0", port=int(os.getenv("PORT", "10000")))
