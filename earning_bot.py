"""স্পন্সর টাস্ক থেকে আয়ের টেলিগ্রাম বট।

চালু করার ধাপ:
  ১. @BotFather দিয়ে একটি বট বানান এবং টোকেন কপি করুন।
  ২. pip install python-telegram-bot
  ৩. এনভায়রনমেন্ট ভ্যারিয়েবল BOT_TOKEN ও ADMIN_ID (আপনার সংখ্যার টেলিগ্রাম আইডি) সেট করুন।
  ৪. প্রতিটি স্পন্সর চ্যানেলে বটকে অ্যাডমিন করুন (সদস্য যাচাইয়ের জন্য দরকার)।
  ৫. python earning_bot.py
  ৬. বটের চ্যাটে লিখুন: /addtask @sponsorchannel 10
"""
import os
import sqlite3

from telegram import InlineKeyboardButton as Button, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, filters

TOKEN = os.environ["BOT_TOKEN"]
ADMIN_ID = int(os.environ["ADMIN_ID"])
MIN_WITHDRAW = 100  # পয়েন্ট

db = sqlite3.connect("bot.db")
db.executescript("""
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, balance INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY, channel TEXT UNIQUE, reward INTEGER);
CREATE TABLE IF NOT EXISTS done(user_id INTEGER, task_id INTEGER, PRIMARY KEY(user_id, task_id));
CREATE TABLE IF NOT EXISTS withdrawals(id INTEGER PRIMARY KEY, user_id INTEGER,
    amount INTEGER, details TEXT, status TEXT DEFAULT 'pending');
""")


def add_user(uid):
    with db:
        db.execute("INSERT OR IGNORE INTO users(id) VALUES(?)", (uid,))


def balance_of(uid):
    return db.execute("SELECT balance FROM users WHERE id=?", (uid,)).fetchone()[0]


async def start(update, context):
    add_user(update.effective_user.id)
    await update.message.reply_text(
        "স্বাগতম! স্পন্সর টাস্ক শেষ করে পয়েন্ট আয় করুন।\n"
        "/tasks - চলমান টাস্ক\n/balance - আপনার পয়েন্ট\n"
        f"/withdraw <পেমেন্টের তথ্য> - কমপক্ষে {MIN_WITHDRAW} পয়েন্ট")


async def tasks(update, context):
    uid = update.effective_user.id
    add_user(uid)
    rows = db.execute(
        "SELECT id, channel, reward FROM tasks WHERE id NOT IN "
        "(SELECT task_id FROM done WHERE user_id=?)", (uid,)).fetchall()
    if not rows:
        await update.message.reply_text("এখন কোনো নতুন টাস্ক নেই।")
    for task_id, channel, reward in rows:
        keyboard = InlineKeyboardMarkup([[
            Button("যোগ দিন", url=f"https://t.me/{channel.lstrip('@')}"),
            Button("যাচাই করুন", callback_data=f"check:{task_id}")]])
        await update.message.reply_text(
            f"স্পন্সরড: {channel}-এ যোগ দিন, পাবেন {reward} পয়েন্ট", reply_markup=keyboard)


async def check(update, context):
    query = update.callback_query
    uid = query.from_user.id
    task_id = int(query.data.split(":")[1])
    task = db.execute("SELECT channel, reward FROM tasks WHERE id=?", (task_id,)).fetchone()
    if not task:
        return await query.answer("এই টাস্কটি শেষ হয়ে গেছে।", show_alert=True)
    try:
        member = await context.bot.get_chat_member(task[0], uid)
    except TelegramError:
        return await query.answer("এখন যাচাই করা যাচ্ছে না। পরে চেষ্টা করুন।", show_alert=True)
    if member.status not in ("member", "administrator", "creator"):
        return await query.answer("আগে চ্যানেলে যোগ দিন।", show_alert=True)
    add_user(uid)
    with db:
        new = db.execute("INSERT OR IGNORE INTO done VALUES(?,?)", (uid, task_id)).rowcount
        if new:
            db.execute("UPDATE users SET balance=balance+? WHERE id=?", (task[1], uid))
    await query.answer(f"+{task[1]} পয়েন্ট!" if new else "আগেই পুরস্কার পেয়েছেন।", show_alert=True)


async def balance(update, context):
    uid = update.effective_user.id
    add_user(uid)
    await update.message.reply_text(f"ব্যালেন্স: {balance_of(uid)} পয়েন্ট")


async def withdraw(update, context):
    uid = update.effective_user.id
    add_user(uid)
    details = " ".join(context.args)
    amount = balance_of(uid)
    if not details or amount < MIN_WITHDRAW:
        return await update.message.reply_text(
            f"লিখুন /withdraw <পেমেন্টের তথ্য>। দরকার {MIN_WITHDRAW} পয়েন্ট, আপনার আছে {amount}।")
    with db:
        wid = db.execute("INSERT INTO withdrawals(user_id, amount, details) VALUES(?,?,?)",
                         (uid, amount, details)).lastrowid
        db.execute("UPDATE users SET balance=0 WHERE id=?", (uid,))
    await update.message.reply_text(f"{amount} পয়েন্টের অনুরোধ #{wid} পাঠানো হয়েছে।")
    await context.bot.send_message(
        ADMIN_ID, f"উত্তোলন #{wid}: {amount} পয়েন্ট\n{details}\n/paid {wid} অথবা /reject {wid}")


async def addtask(update, context):
    try:
        channel, reward = context.args[0], int(context.args[1])
        if not channel.startswith("@") or reward <= 0:
            raise ValueError
    except (IndexError, ValueError):
        return await update.message.reply_text("লিখুন /addtask @channel 10")
    with db:
        db.execute("INSERT INTO tasks(channel, reward) VALUES(?,?) "
                   "ON CONFLICT(channel) DO UPDATE SET reward=excluded.reward", (channel, reward))
    await update.message.reply_text("টাস্ক সেভ হয়েছে।")


async def resolve(update, context):
    status = "paid" if update.message.text.startswith("/paid") else "rejected"
    if not context.args or not context.args[0].isdigit():
        return await update.message.reply_text("অনুরোধের নম্বর দিন।")
    wid = int(context.args[0])
    row = db.execute("SELECT user_id, amount FROM withdrawals WHERE id=? AND status='pending'",
                     (wid,)).fetchone()
    if not row:
        return await update.message.reply_text("এই নম্বরের কোনো অপেক্ষমাণ অনুরোধ নেই।")
    with db:
        db.execute("UPDATE withdrawals SET status=? WHERE id=?", (status, wid))
        if status == "rejected":
            db.execute("UPDATE users SET balance=balance+? WHERE id=?", (row[1], row[0]))
    label = "পরিশোধিত" if status == "paid" else "বাতিল"
    await update.message.reply_text(f"অনুরোধ #{wid}: {label}।")
    await context.bot.send_message(row[0], f"আপনার উত্তোলন #{wid}: {label}।")


def main():
    app = Application.builder().token(TOKEN).build()
    private = filters.ChatType.PRIVATE
    for name, handler in [("start", start), ("tasks", tasks),
                          ("balance", balance), ("withdraw", withdraw)]:
        app.add_handler(CommandHandler(name, handler, filters=private))
    admin = private & filters.User(ADMIN_ID)
    app.add_handler(CommandHandler("addtask", addtask, filters=admin))
    app.add_handler(CommandHandler(["paid", "reject"], resolve, filters=admin))
    app.add_handler(CallbackQueryHandler(check, pattern=r"^check:\d+$"))
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
