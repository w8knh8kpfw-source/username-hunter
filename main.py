import hashlib
import hmac
import logging
import os
import random
import string
import asyncio

from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl.functions.account import CheckUsernameRequest
from telethon.errors import UsernameOccupiedError, UsernameInvalidError, FloodWaitError, RPCError

from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, Update

BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise RuntimeError("Set BOT_TOKEN in environment variables.")

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("username_hunter")
bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()
rng = random.SystemRandom()
user_client = None
username_checker_ready = False

# Curated words: meaningful, readable, brand-like handles. Digits are never generated.
WORDS = {
    "luxury": [
        "maison", "velvet", "ivory", "sable", "pearl", "cashmere", "silk",
        "satin", "opal", "aurelia", "aurum", "allure", "couture", "atelier",
        "monogram", "celeste", "solenne", "louvre", "valora", "noelle",
        "marais", "bijou", "amour", "muse", "essence", "elite", "royale",
    ],
    "minimal": [
        "form", "still", "pure", "mono", "line", "muse", "frame", "shape",
        "space", "origin", "object", "studio", "method", "modern", "simple",
        "essence", "theory", "edition", "archive", "volume", "neutral",
    ],
    "french": [
        "maison", "marais", "lumiere", "amour", "bijou", "beau", "belle",
        "etoile", "cherie", "noir", "blanc", "fleur", "soleil", "reve",
        "atelier", "couture", "paris", "muse", "monet", "louvre",
    ],
    "dark": [
        "noir", "nocturne", "raven", "onyx", "shadow", "obsidian", "eclipse",
        "midnight", "velour", "mystic", "phantom", "umbra", "moon", "dusk",
        "silence", "void", "afterdark", "black", "rune",
    ],
    "soft": [
        "serene", "cloud", "lilac", "petal", "bloom", "angel", "dove",
        "sunday", "honey", "dream", "mellow", "blush", "vanilla", "peony",
        "floral", "amora", "alma", "solace", "muse", "grace", "eden",
    ],
}
STYLE_LABELS = {
    "luxury": "Quiet luxury",
    "minimal": "Минимализм",
    "french": "French mood",
    "dark": "Dark elegance",
    "soft": "Soft aesthetic",
    "all": "Все стили",
}
LENGTH_RANGES = {
    "5-6": (5, 6),
    "7-8": (7, 8),
    "9-10": (9, 10),
    "11-14": (11, 14),
    "any": (5, 18),
}


class Setup(StatesGroup):
    style = State()
    length = State()
    amount = State()


def get_webhook_secret() -> str:
    raw = os.getenv("WEBHOOK_SECRET", "")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest() if raw else ""


def keyboard(rows):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=label, callback_data=data) for label, data in row]
        for row in rows
    ])


def main_menu():
    return keyboard([
        [("✦ Подобрать username", "new")],
        [("Как проверить доступность", "help")],
    ])


def style_menu():
    return keyboard([
        [("Quiet luxury", "style:luxury"), ("Минимализм", "style:minimal")],
        [("French mood", "style:french"), ("Dark elegance", "style:dark")],
        [("Soft aesthetic", "style:soft"), ("Все стили", "style:all")],
    ])


def length_menu():
    return keyboard([
        [("5–6 символов", "length:5-6"), ("7–8 символов", "length:7-8")],
        [("9–10 символов", "length:9-10"), ("11–14 символов", "length:11-14")],
        [("Любая длина", "length:any")],
    ])


def amount_menu():
    return keyboard([
        [("10 вариантов", "amount:10"), ("20 вариантов", "amount:20")],
        [("30 вариантов", "amount:30")],
        [("← Назад", "back:length")],
    ])


CURATED = {
    "luxury": [
        "velvetmuse", "maisonnoir", "ivoryatelier", "sablecouture",
        "pearlmaison", "cashmereclub", "silkarchive", "opalstudio",
        "aureliamuse", "satinnoir", "monogrammuse", "atelierluxe",
        "maisonivory", "celesteatelier", "solenne", "marais",
        "cashmere", "aurelia", "allure", "couture", "atelier",
    ],
    "minimal": [
        "stillform", "pureform", "monoline", "quietform", "objectstudio",
        "formarchive", "theoryofmuse", "modernobject", "simplethings",
        "originstudio", "neutralform", "frameatelier", "still", "origin",
        "object", "essence", "archive", "volume", "method",
    ],
    "french": [
        "maisonblanche", "fleurnoire", "belleetoile", "ateliermarais",
        "amourluxe", "maisonfleur", "etoileatelier", "bijoumaison",
        "soleilnoir", "lumiere", "marais", "bijou", "etoile",
        "cherie", "maison", "atelier", "couture", "louvre",
    ],
    "dark": [
        "noiratelier", "midnightmuse", "onyxstudio", "nocturnearchive",
        "shadowmuse", "obsidianclub", "eclipseatelier", "velvetnoir",
        "ravenstudio", "nocturne", "obsidian", "midnight", "eclipse",
        "onyx", "umbra", "silence", "noir",
    ],
    "soft": [
        "petalstudio", "lilacmuse", "sundayatelier", "honeyarchive",
        "vanillasky", "peonyhouse", "serenemuse", "bloomatelier",
        "graceandco", "angelarchive", "serene", "vanilla", "peony",
        "solace", "bloom", "petal", "lilac", "grace",
    ],
}


def build_candidates(style: str, length_key: str, amount: int) -> list[str]:
    low, high = LENGTH_RANGES[length_key]
    if style == "all":
        source = [name for group in CURATED.values() for name in group]
    else:
        source = CURATED[style]

    # Only hand-picked words and coherent combinations; never random characters.
    candidates = list(dict.fromkeys(
        name for name in source
        if low <= len(name) <= high
        and all(ch in string.ascii_lowercase + "_" for ch in name)
    ))
    rng.shuffle(candidates)
    return candidates[:amount]

@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "<b>USERNAME HUNTER</b>\n"
        "<i>Curated Telegram usernames</i>\n\n"
        "Не случайный набор букв, а осмысленные сочетания в эстетике premium.",
        reply_markup=main_menu(),
    )


@dp.callback_query(F.data == "new")
async def new_generation(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.clear()
    await state.set_state(Setup.style)
    await callback.message.edit_text(
        "<b>01 / Стиль</b>\nВыбери настроение username:",
        reply_markup=style_menu(),
    )


@dp.callback_query(F.data.startswith("style:"))
async def choose_style(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    style = callback.data.split(":", 1)[1]
    if style not in (*WORDS.keys(), "all"):
        return
    await state.update_data(style=style)
    await state.set_state(Setup.length)
    await callback.message.edit_text(
        f"<b>02 / Длина</b>\nСтиль: <b>{STYLE_LABELS[style]}</b>\nВыбери длину:",
        reply_markup=length_menu(),
    )


@dp.callback_query(F.data.startswith("length:"))
async def choose_length(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    length_key = callback.data.split(":", 1)[1]
    if length_key not in LENGTH_RANGES:
        return
    await state.update_data(length=length_key)
    await state.set_state(Setup.amount)
    await callback.message.edit_text(
        "<b>03 / Количество</b>\nСколько вариантов показать?",
        reply_markup=amount_menu(),
    )


@dp.callback_query(F.data == "back:length")
async def back_to_length(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.set_state(Setup.length)
    data = await state.get_data()
    style = STYLE_LABELS.get(data.get("style", "all"), "Все стили")
    await callback.message.edit_text(
        f"<b>02 / Длина</b>\nСтиль: <b>{style}</b>\nВыбери длину:",
        reply_markup=length_menu(),
    )


@dp.callback_query(F.data.startswith("amount:"))
async def choose_amount(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    try:
        amount = int(callback.data.split(":", 1)[1])
    except ValueError:
        return
    if amount not in (10, 20, 30):
        return
    data = await state.get_data()
    style = data.get("style", "all")
    length_key = data.get("length", "any")
    candidates = build_candidates(style, length_key, amount * 4)
    await state.clear()

    if not username_checker_ready or user_client is None:
        await callback.message.edit_text(
            "<b>Проверка пока не настроена</b>\\n\\n"
            "Нужны API_ID, API_HASH и TELEGRAM_SESSION в секретных переменных Render. "
            "Непроверенные имена не показываем.",
            reply_markup=keyboard([[( "← В меню", "home")]]),
        )
        return

    found = []
    for username in candidates:
        try:
            available = await user_client(CheckUsernameRequest(username=username))
            if available:
                found.append(username)
            if len(found) >= amount:
                break
            await asyncio.sleep(1.2)
        except (UsernameOccupiedError, UsernameInvalidError):
            continue
        except FloodWaitError as exc:
            log.warning("Telegram rate limit: wait %s seconds", exc.seconds)
            break
        except RPCError:
            log.exception("Username availability check failed")
            continue

    if not found:
        await callback.message.edit_text(
            "<b>Свободные варианты не найдены</b>\\n\\n"
            "Telegram не подтвердил доступность среди проверенных имён. Попробуй позже.",
            reply_markup=keyboard([[( "↻ Ещё варианты", "new")], [( "⌂ В меню", "home")]]),
        )
        return

    markup = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="@" + username, url="https://t.me/" + username)]
        for username in found
    ] + [[InlineKeyboardButton(text="↻ Ещё варианты", callback_data="new")],
         [InlineKeyboardButton(text="⌂ В меню", callback_data="home")]])
    await callback.message.edit_text(
        f"<b>Telegram подтвердил доступность · {len(found)}</b>\\n"
        f"<i>{STYLE_LABELS.get(style, 'Все стили')} · {length_key.replace('-', '–') if length_key != 'any' else 'любая длина'}</i>\\n\\n"
        "Статус актуален на момент проверки и может измениться.",
        reply_markup=markup,
    )


@dp.callback_query(F.data.startswith("noop:"))
async def noop(callback: CallbackQuery):
    await callback.answer()


@dp.callback_query(F.data == "home")
async def home(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.clear()
    await callback.message.edit_text(
        "<b>USERNAME HUNTER</b>\n<i>Curated Telegram usernames</i>",
        reply_markup=main_menu(),
    )


@dp.callback_query(F.data == "help")
async def help_callback(callback: CallbackQuery):
    await callback.answer()
    await callback.message.edit_text(
        "<b>О проверке доступности</b>\n\n"
        "Telegram Bot API не умеет достоверно проверять, можно ли занять "
        "произвольный личный username. Ссылка, которая не открывается, не доказывает, "
        "что имя свободно. Бот предлагает идеи, а не обещает свободные имена.",
        reply_markup=keyboard([[("← В меню", "home")]]),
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
    global user_client, username_checker_ready
    api_id, api_hash, session = os.getenv("API_ID"), os.getenv("API_HASH"), os.getenv("TELEGRAM_SESSION")
    if api_id and api_hash and session:
        try:
            user_client = TelegramClient(StringSession(session), int(api_id), api_hash)
            await user_client.connect()
            username_checker_ready = await user_client.is_user_authorized()
            if not username_checker_ready:
                log.error("Checker session is not authorized.")
                await user_client.disconnect()
                user_client = None
        except Exception:
            log.exception("Could not initialize Telegram username checker")
            user_client = None
            username_checker_ready = False
    else:
        log.warning("Checker credentials missing; availability checks disabled.")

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
    if user_client is not None:
        await user_client.disconnect()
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
