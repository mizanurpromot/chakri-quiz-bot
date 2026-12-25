"""Job Alert + Quiz Telegram bot (Bangla).
Daily job posts (admin adds with /addjob), BCS/SSC quiz, referral points,
leaderboard. Token from BOT_TOKEN env only — never hard-code it.
"""
import os
import random
import urllib.request
import xml.etree.ElementTree as ET
import sqlite3
from datetime import datetime, timedelta, timezone

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler,
                          ContextTypes)

BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_IDS = {int(x) for x in os.environ.get("ADMIN_IDS", "").split(",") if x.strip()}
DB_PATH = os.environ.get("DATABASE_PATH", "bot.db")
REFERRAL_POINTS = 20
CHECKIN_POINTS = 10
QUIZ_POINTS = 5
REFERRAL_TAKA = 20
QUIZ_TAKA = 2
CHECKIN_TAKA = 1
WITHDRAW_MIN_TAKA = 200
WITHDRAW_INVITES = 20


def join_links():
    """JOIN_LINKS env: comma-separated name|url pairs to join before activation."""
    raw = os.environ.get(
        "JOIN_LINKS", "Socinvo Promo bot|https://t.me/socinvopromo_bot")
    links = []
    for pair in raw.split(","):
        pair = pair.strip()
        if not pair:
            continue
        if "|" in pair:
            name, url = (part.strip() for part in pair.split("|", 1))
        else:
            name, url = pair, pair
        if url:
            links.append((name or url, url))
    return links

QUESTIONS = [
    ("বাংলাদেশের জাতীয় ফুল কোনটি?", ["গোলাপ", "শাপলা", "জবা", "গাঁদা"], 1),
    ("ঢাকা কোন নদীর তীরে অবস্থিত?", ["পদ্মা", "মেঘনা", "বুড়িগঙ্গা", "যমুনা"], 2),
    ("বাংলাদেশের স্বাধীনতা দিবস কোনটি?", ["২১ ফেব্রুয়ারি", "২৬ মার্চ", "১৬ ডিসেম্বর", "১৪ এপ্রিল"], 1),
    ("কোনটি মৌলিক সংখ্যা?", ["৯", "১৫", "১৭", "২১"], 2),
    ("পানির রাসায়নিক সংকেত কোনটি?", ["CO2", "H2O", "O2", "NaCl"], 1),
    ("বাংলাদেশের সবচেয়ে বড় জেলা কোনটি?", ["ঢাকা", "রাঙামাটি", "চট্টগ্রাম", "খুলনা"], 1),
    ("ইংরেজিতে 'সততা' কোনটি?", ["Honesty", "Bravery", "Kindness", "Patience"], 0),
    ("কোন গ্রহকে লাল গ্রহ বলা হয়?", ["শুক্র", "মঙ্গল", "বৃহস্পতি", "শনি"], 1),
    ("বাংলা বর্ণমালায় স্বরবর্ণ কয়টি?", ["৯টি", "১০টি", "১১টি", "১২টি"], 2),
    ("বাংলাদেশের জাতীয় পাখি কোনটি?", ["কাক", "দোয়েল", "শালিক", "ময়না"], 1),
]


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS users(
            user_id INTEGER PRIMARY KEY, name TEXT, points INTEGER DEFAULT 0,
            referred_by INTEGER, last_checkin TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS jobs(
            id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT, created TEXT)""")
        cols = {r["name"] for r in c.execute("PRAGMA table_info(users)")}
        if "balance" not in cols:
            c.execute("ALTER TABLE users ADD COLUMN balance INTEGER DEFAULT 0")
        if "invites" not in cols:
            c.execute("ALTER TABLE users ADD COLUMN invites INTEGER DEFAULT 0")
        if "activated" not in cols:
            c.execute("ALTER TABLE users ADD COLUMN activated INTEGER DEFAULT 0")
        c.execute("""CREATE TABLE IF NOT EXISTS withdrawals(
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER,
            amount INTEGER, status TEXT DEFAULT 'pending', created TEXT)""")


def ensure_user(user, referred_by=None):
    with db() as c:
        row = c.execute("SELECT * FROM users WHERE user_id=?", (user.id,)).fetchone()
        if row is None:
            c.execute("INSERT INTO users(user_id, name, referred_by) VALUES(?,?,?)",
                      (user.id, user.first_name, referred_by))
            if referred_by and referred_by != user.id:
                c.execute("UPDATE users SET points=points+?, balance=balance+?, "
                          "invites=invites+1 WHERE user_id=?",
                          (REFERRAL_POINTS, REFERRAL_TAKA, referred_by))


def is_activated(user_id):
    with db() as c:
        row = c.execute("SELECT activated FROM users WHERE user_id=?",
                        (user_id,)).fetchone()
    return bool(row and row["activated"])


def activation_markup():
    buttons = [[InlineKeyboardButton(f"➡️ {name}-এ join করো", url=url)]
               for name, url in join_links()]
    buttons.append([InlineKeyboardButton("✅ Join করেছি", callback_data="activate")])
    return InlineKeyboardMarkup(buttons)


ACTIVATION_TEXT = ("অ্যাকাউন্ট active করতে আগে এগুলোতে join করো, "
                   "তারপর নিচের ✅ Join করেছি button-এ চাপ দাও।")


def menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("💼 আজকের চাকরি", callback_data="jobs"),
         InlineKeyboardButton("🧠 Quiz খেলো", callback_data="quiz")],
        [InlineKeyboardButton("✅ Daily Check-in", callback_data="checkin"),
         InlineKeyboardButton("🏆 Leaderboard", callback_data="board")],
        [InlineKeyboardButton("👥 বন্ধু Invite করো", callback_data="invite"),
         InlineKeyboardButton("⭐ আমার Point", callback_data="points")],
        [InlineKeyboardButton("💰 Balance", callback_data="balance"),
         InlineKeyboardButton("💸 Withdraw", callback_data="withdraw")],
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    referred_by = None
    if context.args and context.args[0].startswith("ref_"):
        try:
            referred_by = int(context.args[0][4:])
        except ValueError:
            pass
    ensure_user(update.effective_user, referred_by)
    if not is_activated(update.effective_user.id):
        await update.message.reply_text(
            ACTIVATION_TEXT, reply_markup=activation_markup())
        return
    await update.message.reply_text(
        "স্বাগতম! প্রতিদিন চাকরির খবর আর quiz — বন্ধু invite করলে point, "
        "leaderboard-এ নাম উঠবে।", reply_markup=menu())


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    user = q.from_user
    ensure_user(user)
    if q.data == "activate":
        with db() as c:
            c.execute("UPDATE users SET activated=1 WHERE user_id=?", (user.id,))
        await q.message.reply_text(
            "🎉 তোমার অ্যাকাউন্ট active হয়ে গেছে! এখন menu থেকে সব ব্যবহার করতে পারবে।",
            reply_markup=menu())
        return
    if not is_activated(user.id):
        await q.message.reply_text(
            ACTIVATION_TEXT, reply_markup=activation_markup())
        return
    if q.data == "jobs":
        with db() as c:
            rows = c.execute("SELECT text FROM jobs ORDER BY id DESC LIMIT 5").fetchall()
        text = "\n\n".join(r["text"] for r in rows) or "আজ এখনো চাকরির খবর আসেনি, পরে আবার দেখো।"
        await q.message.reply_text(text, reply_markup=menu())
    elif q.data == "quiz":
        idx = random.randrange(len(QUESTIONS))
        question, options, _ = QUESTIONS[idx]
        buttons = [[InlineKeyboardButton(opt, callback_data=f"ans:{idx}:{i}")]
                   for i, opt in enumerate(options)]
        await q.message.reply_text(question, reply_markup=InlineKeyboardMarkup(buttons))
    elif q.data.startswith("ans:"):
        _, idx, choice = q.data.split(":")
        _, options, correct = QUESTIONS[int(idx)]
        if int(choice) == correct:
            with db() as c:
                c.execute("UPDATE users SET points=points+?, balance=balance+? "
                          "WHERE user_id=?",
                          (QUIZ_POINTS, QUIZ_TAKA, user.id))
            await q.message.reply_text(
                f"সঠিক! +{QUIZ_POINTS} point আর +{QUIZ_TAKA} টাকা balance-এ যোগ হলো 🎉",
                reply_markup=menu())
        else:
            await q.message.reply_text(
                f"ভুল হয়েছে। সঠিক উত্তর: {options[correct]}", reply_markup=menu())
    elif q.data == "checkin":
        now = datetime.now(timezone.utc)
        with db() as c:
            row = c.execute("SELECT last_checkin FROM users WHERE user_id=?",
                            (user.id,)).fetchone()
            if row["last_checkin"] and now - datetime.fromisoformat(row["last_checkin"]) < timedelta(hours=24):
                await q.message.reply_text("আজকের check-in হয়ে গেছে।", reply_markup=menu())
                return
            c.execute("UPDATE users SET points=points+?, balance=balance+?, "
                      "last_checkin=? WHERE user_id=?",
                      (CHECKIN_POINTS, CHECKIN_TAKA, now.isoformat(), user.id))
        await q.message.reply_text(
            f"Check-in সফল! +{CHECKIN_POINTS} point আর +{CHECKIN_TAKA} টাকা "
            "balance-এ যোগ হলো", reply_markup=menu())
    elif q.data == "board":
        with db() as c:
            rows = c.execute(
                "SELECT name, points FROM users ORDER BY points DESC LIMIT 10").fetchall()
        lines = [f"{i+1}. {r['name']} — {r['points']} point" for i, r in enumerate(rows)]
        await q.message.reply_text("🏆 Leaderboard\n" + "\n".join(lines), reply_markup=menu())
    elif q.data == "invite":
        me = await context.bot.get_me()
        await q.message.reply_text(
            f"তোমার invite link:\nhttps://t.me/{me.username}?start=ref_{user.id}\n"
            f"প্রতি বন্ধু join করলে +{REFERRAL_TAKA} টাকা আর +{REFERRAL_POINTS} point পাবে।",
            reply_markup=menu())
    elif q.data == "points":
        with db() as c:
            row = c.execute("SELECT points FROM users WHERE user_id=?",
                            (user.id,)).fetchone()
        await q.message.reply_text(f"তোমার point: {row['points']}", reply_markup=menu())
    elif q.data == "balance":
        with db() as c:
            row = c.execute("SELECT balance, invites FROM users WHERE user_id=?",
                            (user.id,)).fetchone()
        await q.message.reply_text(
            f"💰 তোমার balance: {row['balance']} টাকা\n"
            f"👥 Invite হয়েছে: {row['invites']} জন\n"
            f"আয় করো: প্রতি invite-এ {REFERRAL_TAKA} টাকা, quiz-এর সঠিক উত্তরে "
            f"{QUIZ_TAKA} টাকা, daily check-in-এ {CHECKIN_TAKA} টাকা।\n"
            f"💸 {WITHDRAW_MIN_TAKA} টাকা হলে withdraw করতে পারবে।",
            reply_markup=menu())
    elif q.data == "withdraw":
        with db() as c:
            row = c.execute("SELECT balance, invites FROM users WHERE user_id=?",
                            (user.id,)).fetchone()
            balance, invites = row["balance"], row["invites"]
            if balance < WITHDRAW_MIN_TAKA:
                await q.message.reply_text(
                    f"Withdraw করতে {WITHDRAW_MIN_TAKA} টাকা লাগবে। "
                    f"তোমার এখন আছে {balance} টাকা।", reply_markup=menu())
                return
            if invites < WITHDRAW_INVITES:
                await q.message.reply_text(
                    f"Withdraw-এর মূল শর্ত: মোট {WITHDRAW_INVITES} জনকে invite করতে হবে।\n"
                    f"তোমার invite হয়েছে {invites} জন, আরো "
                    f"{WITHDRAW_INVITES - invites} জন বাকি।", reply_markup=menu())
                return
            c.execute("UPDATE users SET balance=balance-? WHERE user_id=?",
                      (WITHDRAW_MIN_TAKA, user.id))
            cur = c.execute(
                "INSERT INTO withdrawals(user_id, amount, status, created) "
                "VALUES(?,?, 'pending', ?)",
                (user.id, WITHDRAW_MIN_TAKA, datetime.now(timezone.utc).isoformat()))
            wid = cur.lastrowid
        for admin_id in ADMIN_IDS:
            try:
                await context.bot.send_message(
                    admin_id,
                    f"💸 নতুন withdraw request #{wid}\n"
                    f"User: {user.first_name} (id {user.id})\n"
                    f"পরিমাণ: {WITHDRAW_MIN_TAKA} টাকা\n"
                    f"Payment হয়ে গেলে লেখো: /paid {wid}")
            except Exception:
                pass
        await q.message.reply_text(
            f"✅ তোমার {WITHDRAW_MIN_TAKA} টাকার withdraw request পাঠানো হয়েছে। "
            "Payment হলে এখানেই জানিয়ে দেওয়া হবে।", reply_markup=menu())


async def paid(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        return
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("ব্যবহার: /paid <withdrawal id>")
        return
    wid = int(context.args[0])
    with db() as c:
        row = c.execute("SELECT * FROM withdrawals WHERE id=?", (wid,)).fetchone()
        if row is None:
            await update.message.reply_text(f"#{wid} নম্বর withdraw request পাওয়া যায়নি।")
            return
        if row["status"] == "paid":
            await update.message.reply_text(f"#{wid} আগেই paid করা হয়েছে।")
            return
        c.execute("UPDATE withdrawals SET status='paid' WHERE id=?", (wid,))
    try:
        await context.bot.send_message(
            row["user_id"],
            f"🎉 তোমার {row['amount']} টাকার payment হয়ে গেছে!")
    except Exception:
        pass
    await update.message.reply_text(f"#{wid} paid হিসেবে mark করা হয়েছে, user-কে জানানো হয়েছে।")


async def addjob(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id not in ADMIN_IDS:
        return
    text = " ".join(context.args)
    if not text:
        await update.message.reply_text("ব্যবহার: /addjob <চাকরির বিবরণ ও link>")
        return
    with db() as c:
        c.execute("INSERT INTO jobs(text, created) VALUES(?,?)",
                  (text, datetime.now(timezone.utc).isoformat()))
        users = c.execute("SELECT user_id FROM users").fetchall()
    await update.message.reply_text("চাকরির খবর যোগ হয়েছে, সবাইকে পাঠানো হচ্ছে।")
    for row in users:
        try:
            await context.bot.send_message(row["user_id"], f"💼 নতুন চাকরি:\n{text}")
        except Exception:
            pass


async def auto_jobs(context: ContextTypes.DEFAULT_TYPE):
    """Fetch public job RSS feeds, store new posts, broadcast automatically."""
    feeds = [u.strip() for u in os.environ.get("JOB_FEED_URLS", "https://board.akibh.dev/feed.xml").split(",") if u.strip()]
    for url in feeds:
        try:
            data = urllib.request.urlopen(url, timeout=20).read()
            root = ET.fromstring(data)
        except Exception:
            continue
        for item in root.iter("item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            if not title:
                continue
            text = f"{title}\n{link}"
            with db() as c:
                exists = c.execute("SELECT id FROM jobs WHERE text=?", (text,)).fetchone()
                if exists:
                    continue
                c.execute("INSERT INTO jobs(text, created) VALUES(?,?)",
                          (text, datetime.now(timezone.utc).isoformat()))
                users = c.execute("SELECT user_id FROM users").fetchall()
            for row in users:
                try:
                    await context.bot.send_message(row["user_id"], f"💼 নতুন চাকরি:\n{text}")
                except Exception:
                    pass


def main():
    init_db()
    app = Application.builder().token(BOT_TOKEN).build()
    if app.job_queue:
        app.job_queue.run_repeating(auto_jobs, interval=3600, first=30)
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("addjob", addjob))
    app.add_handler(CommandHandler("paid", paid))
    app.add_handler(CallbackQueryHandler(on_button))
    port = os.environ.get("PORT")
    external_url = os.environ.get("RENDER_EXTERNAL_URL")
    if port and external_url:
        app.run_webhook(listen="0.0.0.0", port=int(port), url_path="webhook",
                        webhook_url=f"{external_url.rstrip('/')}/webhook")
    else:
        app.run_polling()


if __name__ == "__main__":
    main()
