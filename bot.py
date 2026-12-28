import telebot
from telebot import types
import sqlite3
import db
import os
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID"))


bot = telebot.TeleBot(TOKEN)

db.init_db()



# ---------------- STATES ----------------

user_states = {}
waiting_for_reason = {}

# ---------------- FILE PARSER ----------------

def parse_task_file(filepath):

    users = {}
    username = None
    current_phrase = None

    with open(filepath, "r", encoding="utf-8") as f:

        for line in f:
            line = line.rstrip()

            if line.startswith("User:"):
                if current_phrase and username:
                    users[username].append(current_phrase.strip())

                username = line.replace("User:", "").strip().lstrip("@")
                users.setdefault(username, [])
                current_phrase = None

            elif line.startswith("-"):
                if current_phrase and username:
                    users[username].append(current_phrase.strip())

                current_phrase = line[1:].strip()

            elif line != "":
                if current_phrase is not None:
                    current_phrase += "\n" + line

        if current_phrase and username:
            users[username].append(current_phrase.strip())

    return users

# ---------------- KEYBOARD ----------------

def keyboard(show_start=False):

    markup = types.ReplyKeyboardMarkup(resize_keyboard=True)

    if show_start:
        markup.add("Почати🎤", "Статистика📊")
        markup.add("Прогрес")
    else:
        markup.add("Прогрес", "Статистика📊")

    return markup

# ---------------- SEND PHRASE ----------------

def send_phrase(user_id, username):

    db.cursor.execute(
        "SELECT id, phrase FROM tasks WHERE username=? AND (approved IS NULL OR approved=0) ORDER BY id",
        (username,)
    )

    tasks = db.cursor.fetchall()

    if not tasks:
        bot.send_message(user_id, "✅ Усі фрази виконані!", reply_markup=keyboard())
        return

    task_id, phrase = tasks[0]

    user_states[user_id] = task_id

    bot.send_message(
        user_id,
        f"🎙 Озвуч фразу:\n\n{phrase}",
        reply_markup=keyboard()
    )

# ---------------- START ----------------

@bot.message_handler(commands=["start"])
def start(message):

    username = message.from_user.username
    user_id = message.chat.id

    if not username:
        bot.send_message(user_id, "⚠️ У тебе немає username.")
        return

    db.cursor.execute(
        "INSERT OR REPLACE INTO users(username,user_id) VALUES(?,?)",
        (username, user_id)
    )
    db.conn.commit()

    db.cursor.execute(
        "SELECT COUNT(*) FROM tasks WHERE username=? AND (approved IS NULL OR approved=0)",
        (username,)
    )
    count = db.cursor.fetchone()[0]

    text = f"👋 Привіт @{username}!"

    if count:
        text += f"\n\n🔔 У тебе є фрази для озвучки: {count}\nНатисни «Почати🎤»"

    bot.send_message(user_id, text, reply_markup=keyboard(count > 0))

# ---------------- User static ----------------

@bot.message_handler(func=lambda m: m.text in ["Почати🎤", "Статистика📊"])
def handle_message(message):
    username = message.from_user.username
    text = message.text

    if text == "Почати🎤":
        send_phrase(message.chat.id, username)

    else:

        db.cursor.execute(
            "SELECT COUNT(*) FROM tasks WHERE username=?",
            (username,)
        )
        total = db.cursor.fetchone()[0]

        db.cursor.execute(
            "SELECT COUNT(*) FROM tasks WHERE username=? AND approved=1",
            (username,)
        )
        approved = db.cursor.fetchone()[0]

        db.cursor.execute(
            "SELECT COUNT(*) FROM tasks WHERE username=? AND approved=0",
            (username,)
        )
        rejected = db.cursor.fetchone()[0]

        db.cursor.execute(
            "SELECT COUNT(*) FROM tasks WHERE username=? AND approved IS NULL",
            (username,)
        )
        pending = db.cursor.fetchone()[0]

        bot.send_message(
            message.chat.id,
            f"""📊 Твоя статистика за весь час:

🎙 Всього: {total}
✅ Прийнято: {approved}
❌ Відхилено: {rejected}
⏳ Очікує: {pending}
"""
        )

# ---------------- User progress ----------------

@bot.message_handler(func=lambda m: m.text == "Прогрес")
def progress(message):

    username = message.from_user.username

    db.cursor.execute(
         "SELECT COUNT(*) FROM tasks WHERE username=? AND archived=0",
         (username,)
    )
    total = db.cursor.fetchone()[0]

    db.cursor.execute(
        "SELECT COUNT(*) FROM tasks WHERE username=? AND approved=1 AND archived=0",
        (username,)
    )

    approved = db.cursor.fetchone()[0]

    progress = int((approved / total) * 100) if total > 0 else 0

    bar = "🟩" * (progress // 10) + "⬜" * (10 - progress // 10)

    bot.send_message(
        message.chat.id,
        f"""📈 Твій прогрес:

{bar} {progress}%

✅ Виконано: {approved}
🎙 Всього: {total}
"""
    )




# ---------------- VOICE ----------------

@bot.message_handler(content_types=["voice"])
def voice(message):

    if message.from_user.id in waiting_for_reason:
        reject_reason(message)
        return

    user_id = message.chat.id
    username = message.from_user.username

    if user_id not in user_states:
        if not username:
            bot.send_message(user_id, "Напиши /start")
            return

        bot.send_message(user_id, "⚠️ Це голосове не збережено. Запиши фразу ще раз.")
        send_phrase(user_id, username)
        return

    task_id = user_states[user_id]

    db.cursor.execute(
        "UPDATE tasks SET voice_id=?, approved=NULL WHERE id=?",
        (message.voice.file_id, task_id)
    )
    db.conn.commit()

    markup = types.InlineKeyboardMarkup()

    markup.add(
        types.InlineKeyboardButton(
            "✅ Відправити на перевірку",
            callback_data=f"send_{task_id}"
        )
    )

    markup.add(
        types.InlineKeyboardButton(
            "🔄 Перезаписати",
            callback_data=f"redo_{task_id}"
        )
    )

    bot.send_message(
        user_id,
        "Відправити на перевірку?",
        reply_markup=markup
    )

# ---------------- USER BUTTONS ----------------

@bot.callback_query_handler(func=lambda call: call.data.startswith("send_") or call.data.startswith("redo_"))
def user_buttons(call):

    task_id = int(call.data.split("_")[1])

    if call.data.startswith("redo_"):
        bot.send_message(call.message.chat.id, "🔄 Запиши голос ще раз.")
        return

    db.cursor.execute(
        "SELECT username, phrase, voice_id FROM tasks WHERE id=?",
        (task_id,)
    )

    username, phrase, voice_id = db.cursor.fetchone()

    markup = types.InlineKeyboardMarkup()

    markup.add(
        types.InlineKeyboardButton(
            "✅ Прийняти",
            callback_data=f"approve_{task_id}"
        )
    )

    markup.add(
        types.InlineKeyboardButton(
            "❌ Відхилити",
            callback_data=f"reject_{task_id}"
        )
    )

    bot.send_message(
        ADMIN_ID,
        f"🎧 Озвучка від @{username}\n\n{phrase}"
    )

    bot.send_voice(
        ADMIN_ID,
        voice_id,
        reply_markup=markup
    )

    bot.send_message(call.message.chat.id, "✅ Відправлено на перевірку")

# ---------------- ADMIN BUTTONS ----------------

@bot.callback_query_handler(func=lambda call: call.data.startswith("approve_") or call.data.startswith("reject_"))
def admin_buttons(call):

    if call.message.chat.id != ADMIN_ID:
        return

    task_id = int(call.data.split("_")[1])

    db.cursor.execute(
        "SELECT username, phrase FROM tasks WHERE id=?",
        (task_id,)
    )
    username, phrase = db.cursor.fetchone()

    db.cursor.execute(
        "SELECT user_id FROM users WHERE username=?",
        (username,)
    )
    user = db.cursor.fetchone()
    user_id = user[0] if user else None

    # ---------------- CHOOSE REASON TYPE ----------------
    @bot.callback_query_handler(func=lambda call: call.data.startswith("reason_"))
    def choose_reason(call):

        
        bot.answer_callback_query(call.id)

        _, reason_type, task_id = call.data.split("_")
        task_id = int(task_id)

        db.cursor.execute(
            "SELECT username FROM tasks WHERE id=?",
            (task_id,)
        )
        username = db.cursor.fetchone()[0]

        db.cursor.execute(
            "SELECT user_id FROM users WHERE username=?",
            (username,)
        )
        user= db.cursor.fetchone()

        user_id = user[0] if user else None

        waiting_for_reason[call.from_user.id] = {
            "task_id" : task_id,
            "user_id" : user_id,
            "type" : reason_type
        }

        if reason_type == "text" :
            bot.send_message(call.message.chat.id,"Напиши причину:")
        else :
            bot.send_message(call.message.chat.id,"Запиши голосове:" )

    # ===================== APPROVE =====================
    if call.data.startswith("approve_"):

        # 🧹 очищаємо стан
        waiting_for_reason.pop(call.from_user.id, None)

        db.cursor.execute(
            "UPDATE tasks SET approved=1 WHERE id=?",
            (task_id,)
        )
        db.conn.commit()

        if user_id:
            bot.send_message(
                user_id,
                f"✅ Фраза прийнята:\n{phrase}"
            )
            send_phrase(user_id, username)

        db.cursor.execute(
            "SELECT COUNT(*) FROM tasks WHERE username=? AND (approved IS NULL OR approved=0)",
            (username,)
        )
        left = db.cursor.fetchone()[0]

        if left:
            bot.send_message(ADMIN_ID, f"✅ Прийнято. Очікуємо на нову фразу від @{username} (залишилось: {left})")
        else:
            bot.send_message(ADMIN_ID, f"🎉 Прийнято. @{username} виконав усі фрази")

    # ===================== REJECT =====================
    elif call.data.startswith("reject_"):

     markup = types.InlineKeyboardMarkup()

     markup.add(
         types.InlineKeyboardButton(
             "Написати",
             callback_data=f"reason_text_{task_id}"
         )
     )
     
     markup.add(
         types.InlineKeyboardButton(
             "Голосом",
             callback_data=f"reason_voice_{task_id}"
         )
     )

     bot.send_message(
         ADMIN_ID,
         "Як хочеш вказати причину?",
         reply_markup=markup
     )

    # ===================== CLEAN BUTTONS =====================
    bot.edit_message_reply_markup(
        call.message.chat.id,
        call.message.message_id,
        reply_markup=None
    )

# ---------------- REJECT REASON ----------------

@bot.message_handler(content_types=["text" , "voice"])
def reject_reason(message):

    data = waiting_for_reason.get(message.from_user.id)

    if not data:
        return

    task_id = data["task_id"]
    user_id = data["user_id"]
    reason_type = data["type"]

    if reason_type != message.content_type:
        bot.send_message(ADMIN_ID, "❗ Надішли правильний тип (текст або голос)")
        return

    waiting_for_reason.pop(message.from_user.id, None)

    db.cursor.execute(
        "UPDATE tasks SET approved=0 WHERE id=?",
        (task_id,)
    )
    db.conn.commit()

    if not user_id:
        bot.send_message(ADMIN_ID, "⚠️ Фразу відхилено, але людину не знайдено, повідомлення не надіслано.")
        return

    db.cursor.execute("SELECT phrase, username FROM tasks WHERE id=?", (task_id,))
    phrase, username = db.cursor.fetchone()

    # наступне голосове запишеться саме в цю фразу
    user_states[user_id] = task_id

    if reason_type == "text":
        bot.send_message(user_id, f"❌ Відхилено\n\nПричина:\n{message.text}")
    else:
        bot.send_message(user_id, "❌ Відхилено\nПричина (голосове):")
        bot.send_voice(user_id, message.voice.file_id)

    bot.send_message(user_id, f"🔄 Запиши ще раз:\n\n{phrase}", reply_markup=keyboard())
    bot.send_message(ADMIN_ID, f"❌ Відхилено. Очікуємо на нову озвучку від @{username}")

# ---------------- FILE UPLOAD ----------------

@bot.message_handler(content_types=["document"])
def upload_file(message):

    if message.chat.id != ADMIN_ID:
        bot.send_message(message.chat.id, "⛔ Тільки адмін.")
        return

    file_info = bot.get_file(message.document.file_id)
    downloaded = bot.download_file(file_info.file_path)

    os.makedirs("uploads", exist_ok=True)

    filepath = os.path.join("uploads", message.document.file_name)

    with open(filepath, "wb") as f:
        f.write(downloaded)

    users_tasks = parse_task_file(filepath)

    total = 0
    report = []

    for username, phrases in users_tasks.items():

        if not phrases:
            report.append(f"⚠️ @{username}: фраз не знайдено")
            continue

        # якщо попереднє завдання виконане повністю, прогрес починається заново
        db.cursor.execute(
            "SELECT COUNT(*) FROM tasks WHERE username=? AND (approved IS NULL OR approved=0)",
            (username,)
        )

        if db.cursor.fetchone()[0] == 0:
            db.cursor.execute("UPDATE tasks SET archived=1 WHERE username=?", (username,))

        for phrase in phrases:

            db.cursor.execute(
                "INSERT INTO tasks(username,phrase,voice_id,approved) VALUES(?,?,?,NULL)",
                (username, phrase, None)
            )

        db.conn.commit()
        total += len(phrases)

        db.cursor.execute(
            "SELECT user_id FROM users WHERE username=?",
            (username,)
        )

        user = db.cursor.fetchone()

        if not user:
            report.append(f"⚠️ @{username}: {len(phrases)}, не знає про них (не натискав /start або username інший)")
            continue

        try:
            bot.send_message(
                user[0],
                f"🔔 Тобі призначили фрази: {len(phrases)}\nНатисни «Почати🎤»",
                reply_markup=keyboard(True)
            )
            report.append(f"✅ @{username}: {len(phrases)}, сповіщення надіслано")
        except Exception as e:
            print(f"Не вдалося сповістити @{username}: {e}")
            report.append(f"❌ @{username}: {len(phrases)}, сповіщення не дійшло")

    if total:
        bot.send_message(ADMIN_ID, f"📄 Додано фраз: {total}\n\n" + "\n".join(report))
    else:
        bot.send_message(ADMIN_ID, "⚠️ Фраз не знайдено. Перевір формат: рядок «User: @username», далі фрази з «-».")

# ---------------- RUN ----------------

print("✅ Бот запущений...")

bot.infinity_polling()