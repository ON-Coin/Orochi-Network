import asyncio
import hashlib
import hmac
import json
import urllib.parse
from datetime import datetime
from contextlib import asynccontextmanager

import aiosqlite
from aiogram import Bot, Dispatcher, types
from aiogram.filters import CommandStart, Command, CommandObject
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo
from fastapi import FastAPI, HTTPException, Header
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import uvicorn

# ==============================================================================
# 1. ASOSIY SOZLAMALAR (BU YERGA O'Z MA'LUMOTLARINGIZNI KIRITING)
# ==============================================================================
BOT_TOKEN = "9298642673:AAFfbPeodUD9Y5Pi9KstguGxCPwU2hwKxg8"  # Masalan: "7123456789:AAH..."
OWNER_ID =  8813084675                                 # Sizning Telegram ID raqamingiz (@userinfobot dan olinadi)
WEBAPP_URL = "https://on-coin.github.io/Orochi-Network/"  # GitHub Pages HTTPS havolangiz
CHANNEL_USERNAME = "@orochi_network"                   # Tekshiriladigan kanal (bot kanalda ADMIN bo'lishi shart!)

DB_PATH = "oncoin.db"
REFERRAL_BONUS = 2500
CHANNEL_TASK_BONUS = 5000
# ==============================================================================

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


# --- MA'LUMOTLAR BAZASI (Har bir foydalanuvchi uchun shaxsiy hisob) ---
async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                balance INTEGER DEFAULT 0,
                energy INTEGER DEFAULT 1000,
                max_energy INTEGER DEFAULT 1000,
                tap_power INTEGER DEFAULT 1,
                multitap_lv INTEGER DEFAULT 1,
                limit_lv INTEGER DEFAULT 1,
                free_refills INTEGER DEFAULT 3,
                referrer_id INTEGER DEFAULT NULL,
                channel_verified INTEGER DEFAULT 0,
                x_done INTEGER DEFAULT 0,
                wallet_address TEXT DEFAULT NULL,
                created_at TEXT,
                updated_at TEXT
            )
        """)
        await db.commit()


# --- TELEGRAM WEBAPP IMZOSINI TEKSHIRISH ---
def verify_telegram_webapp_data(init_data: str) -> dict:
    if not init_data:
        raise HTTPException(status_code=401, detail="initData topilmadi")
    parsed_data = dict(urllib.parse.parse_qsl(init_data))
    received_hash = parsed_data.pop("hash", None)
    if not received_hash:
        raise HTTPException(status_code=401, detail="Hash topilmadi")

    data_check_string = "\n".join(
        f"{k}={v}" for k, v in sorted(parsed_data.items())
    )
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    calculated_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()

    if calculated_hash != received_hash:
        raise HTTPException(status_code=403, detail="Noto'g'ri Telegram imzosi")

    return json.loads(parsed_data.get("user", "{}"))


async def is_user_subscribed(user_id: int) -> bool:
    try:
        member = await bot.get_chat_member(chat_id=CHANNEL_USERNAME, user_id=user_id)
        return member.status in ("member", "administrator", "creator")
    except Exception:
        return False


# --- /start: HAR BIR FOYDALANUVCHI UCHUN SHAXSIY HISOB OCHISH ---
@dp.message(CommandStart())
async def cmd_start(message: types.Message, command: CommandObject):
    user = message.from_user
    referrer_id = None

    if command.args and command.args.startswith("ref_"):
        try:
            ref_candidate = int(command.args.replace("ref_", ""))
            if ref_candidate != user.id:
                referrer_id = ref_candidate
        except ValueError:
            pass

    now = datetime.utcnow().isoformat()
    is_new = False

    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT user_id, balance FROM users WHERE user_id = ?", (user.id,))
        row = await cur.fetchone()

        if not row:
            is_new = True
            await db.execute(
                """
                INSERT INTO users (user_id, username, first_name, balance, referrer_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (user.id, user.username or "", user.first_name or "Player", 0, referrer_id, now, now)
            )
            if referrer_id:
                await db.execute(
                    "UPDATE users SET balance = balance + ?, updated_at = ? WHERE user_id = ?",
                    (REFERRAL_BONUS, now, referrer_id)
                )
            await db.commit()
            current_balance = 0
        else:
            current_balance = row[1]

    # Yangi foydalanuvchi qo'shilganda Owner'ga xabar yuborish
    if is_new and OWNER_ID:
        try:
            await bot.send_message(
                OWNER_ID,
                f"🆕 <b>Yangi foydalanuvchi hisobi ochildi!</b>\n"
                f"👤 Ism: {user.first_name}\n"
                f"🆔 ID: <code>{user.id}</code>\n"
                f"🔗 Username: @{user.username or 'yoq'}\n"
                f"👥 Taklif qilgan ID: <code>{referrer_id or 'Yoq'}</code>",
                parse_mode="HTML"
            )
        except Exception:
            pass

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔥 Play ON Coin ($ON)", web_app=WebAppInfo(url=WEBAPP_URL))],
        [InlineKeyboardButton(text="📢 Official Channel", url=f"https://t.me/{CHANNEL_USERNAME.lstrip('@')}")]
    ])

    await message.answer(
        f"👋 Welcome, <b>{user.first_name}</b>!\n\n"
        f"Your personal account is active.\n"
        f"🆔 Account ID: <code>{user.id}</code>\n"
        f"💰 Balance: <b>{current_balance:,} $ON</b>\n\n"
        f"Invite friends to earn <b>+{REFERRAL_BONUS:,} $ON</b> per verified referral!",
        parse_mode="HTML",
        reply_markup=keyboard
    )


# --- /admin: FAQAT OWNER UCHUN STATISTIKA ---
@dp.message(Command("admin"))
async def cmd_admin(message: types.Message):
    if message.from_user.id != OWNER_ID:
        return

    async with aiosqlite.connect(DB_PATH) as db:
        cur1 = await db.execute("SELECT COUNT(*), COALESCE(SUM(balance), 0) FROM users")
        total_users, total_coins = await cur1.fetchone()
        cur2 = await db.execute("SELECT COUNT(*) FROM users WHERE wallet_address IS NOT NULL")
        wallets_connected = (await cur2.fetchone())[0]

    await message.answer(
        f"👑 <b>Owner Admin Panel</b>\n\n"
        f"👥 Jami foydalanuvchilar: <b>{total_users:,}</b>\n"
        f"🪙 Jami yig'ilgan coinlar: <b>{total_coins:,} $ON</b>\n"
        f"💎 Wallet ulaganlar: <b>{wallets_connected:,}</b>",
        parse_mode="HTML"
    )


# --- FASTAPI SERVER ---
@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    polling_task = asyncio.create_task(dp.start_polling(bot))
    yield
    polling_task.cancel()
    await bot.session.close()


app = FastAPI(lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class SyncPayload(BaseModel):
    balance: int
    energy: int
    max_energy: int
    tap_power: int
    multitap_lv: int = 1
    limit_lv: int = 1
    free_refills: int = 3
    x_done: bool = False


class WalletPayload(BaseModel):
    wallet_address: str


@app.get("/api/me")
async def get_profile(x_telegram_init_data: str = Header(default="")):
    tg_user = verify_telegram_webapp_data(x_telegram_init_data)
    uid = tg_user["id"]
    now = datetime.utcnow().isoformat()

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM users WHERE user_id = ?", (uid,))
        row = await cur.fetchone()

        if not row:
            await db.execute(
                "INSERT INTO users (user_id, username, first_name, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (uid, tg_user.get("username", ""), tg_user.get("first_name", "Player"), now, now)
            )
            await db.commit()
            cur = await db.execute("SELECT * FROM users WHERE user_id = ?", (uid,))
            row = await cur.fetchone()

        ref_cur = await db.execute(
            "SELECT user_id, first_name, username, channel_verified FROM users WHERE referrer_id = ?",
            (uid,)
        )
        refs = [dict(r) for r in await ref_cur.fetchall()]

    bot_info = await bot.get_me()
    return {
        "user": dict(row),
        "referrals": refs,
        "ref_link": f"https://t.me/{bot_info.username}?start=ref_{uid}"
    }


@app.post("/api/sync")
async def sync_progress(payload: SyncPayload, x_telegram_init_data: str = Header(default="")):
    tg_user = verify_telegram_webapp_data(x_telegram_init_data)
    uid = tg_user["id"]
    now = datetime.utcnow().isoformat()

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            UPDATE users
            SET balance = ?, energy = ?, max_energy = ?, tap_power = ?,
                multitap_lv = ?, limit_lv = ?, free_refills = ?, x_done = ?, updated_at = ?
            WHERE user_id = ?
            """,
            (
                payload.balance,
                payload.energy,
                payload.max_energy,
                payload.tap_power,
                payload.multitap_lv,
                payload.limit_lv,
                payload.free_refills,
                1 if payload.x_done else 0,
                now,
                uid
            )
        )
        await db.commit()
    return {"status": "synced", "balance": payload.balance}


@app.post("/api/verify-channel")
async def verify_channel(x_telegram_init_data: str = Header(default="")):
    tg_user = verify_telegram_webapp_data(x_telegram_init_data)
    uid = tg_user["id"]

    if not await is_user_subscribed(uid):
        return {"verified": False, "message": f"Please join {CHANNEL_USERNAME} first!"}

    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT channel_verified, balance FROM users WHERE user_id = ?", (uid,))
        row = await cur.fetchone()
        if row and row[0] == 0:
            new_balance = row[1] + CHANNEL_TASK_BONUS
            await db.execute(
                "UPDATE users SET channel_verified = 1, balance = ?, updated_at = ? WHERE user_id = ?",
                (new_balance, datetime.utcnow().isoformat(), uid)
            )
            await db.commit()
            return {"verified": True, "reward": CHANNEL_TASK_BONUS, "balance": new_balance}

    return {"verified": True, "reward": 0, "message": "Already verified"}


@app.post("/api/connect-wallet")
async def connect_wallet(payload: WalletPayload, x_telegram_init_data: str = Header(default="")):
    tg_user = verify_telegram_webapp_data(x_telegram_init_data)
    uid = tg_user["id"]

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE users SET wallet_address = ?, updated_at = ? WHERE user_id = ?",
            (payload.wallet_address, datetime.utcnow().isoformat(), uid)
        )
        await db.commit()
    return {"status": "connected", "wallet": payload.wallet_address}


if __name__ == "__main__":
    uvicorn.run("bot_server:app", host="0.0.0.0", port=8000, reload=False)
