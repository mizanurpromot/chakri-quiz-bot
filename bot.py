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


def ensure_user(user, referred_by=None):
    with db() as c:
        row = c.execute("SELECT * FROM users WHERE user_id=?", (user.id,)).fetchone()
        if row is None:
            c.execute("INSERT INTO users(user_id, name, referred_by) VALUES(?,?,?)",
                      (user.id, user.first_name, referred_by))
            if referred_by and referred_by != user.id:
                c.execute("UPDATE users SET points=points+? WHERE user_id=?",
                          (REFERRAL_POINTS, referred_by))


def menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("💼 আজকের চাকরি", callback_data="jobs"),
         InlineKeyboardButton("🧠 Quiz খেলো", callback_data="quiz")],
        [InlineKeyboardButton("✅ Daily Check-in", callback_data="checkin"),
         InlineKeyboardButton("🏆 Leaderboard", callback_data="board")],
        [InlineKeyboardButton("👥 বন্ধু Invite করো", callback_data="invite"),
         InlineKeyboardButton("⭐ আমার Point", callback_data="points")],
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    referred_by = None
    if context.args and context.args[0].startswith("ref_"):
        try:
            referred_by = int(context.args[0][4:])
        except ValueError:
            pass
    ensure_user(update.effective_user, referred_by)
    await update.message.reply_text(
        "স্বাগতম! প্রতিদিন চাকরির খবর আর quiz — বন্ধু invite করলে point, "
        "leaderboard-এ নাম উঠবে।", reply_markup=menu())


async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    user = q.from_user
    ensure_user(user)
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
                c.execute("UPDATE users SET points=points+? WHERE user_id=?",
                          (QUIZ_POINTS, user.id))
            await q.message.reply_text(f"সঠিক! +{QUIZ_POINTS} point 🎉", reply_markup=menu())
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
            c.execute("UPDATE users SET points=points+?, last_checkin=? WHERE user_id=?",
                      (CHECKIN_POINTS, now.isoformat(), user.id))
        await q.message.reply_text(f"Check-in সফল! +{CHECKIN_POINTS} point", reply_markup=menu())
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
            f"প্রতি বন্ধু join করলে +{REFERRAL_POINTS} point।", reply_markup=menu())
    elif q.data == "points":
        with db() as c:
            row = c.execute("SELECT points FROM users WHERE user_id=?",
                            (user.id,)).fetchone()
        await q.message.reply_text(f"তোমার point: {row['points']}", reply_markup=menu())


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
    feeds = [u.strip() for u in os.environ.get("JOB_FEED_URLS", "").split(",") if u.strip()]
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
    app.add_handler(CallbackQueryHandler(on_button))
    app.run_polling()


if __name__ == "__main__":
    main()
