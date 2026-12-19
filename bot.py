import os
import requests
import time
import threading
from flask import Flask

# --- НАСТРОЙКИ ---
TELEGRAM_TOKEN = "9147589281:AAEvatcAqOh1WfFC0TDQFMARvhDWXsrH69c"
ATLAS_API_KEY = "apikey-b8663bee3df344ed8c2e21ca0d987a51"

PROMPT = ("Photorealistic, 8k resolution, ultra-detailed skin texture, cinematic lighting. "
          "The person in the reference photo must perform the exact dance and movements from the video reference. "
          "Maintain 100% facial identity, exact bone structure, and features of the person from the photo "
          "throughout the entire video. Smooth motion, perfect temporal consistency, high quality.")

API = f"https://api.telegram.org/bot{9147589281:AAEvatcAqOh1WfFC0TDQFMARvhDWXsrH69c}"

# Состояния пользователя
WAIT_VIDEO, WAIT_PHOTO, WAIT_DURATION = 0, 1, 2
sessions = {}

# --- МИНИ-СЕРВЕР ДЛЯ RENDER ---
app = Flask(__name__)

@app.route('/')
def home():
    return "🤖 Bot is running and alive!"

# --- ХЕЛПЕРЫ TELEGRAM ---
def tg(method, **params):
    return requests.post(f"{API}/{method}", json=params).json()

def send_message(chat_id, text):
    tg("sendMessage", chat_id=chat_id, text=text)

def get_file_url(file_id):
    r = requests.get(f"{API}/getFile", params={"file_id": file_id}).json()
    return f"https://api.telegram.org/file/bot{TELEGRAM_TOKEN}/{r['result']['file_path']}"

# --- ГЕНЕРАЦИЯ ЧЕРЕЗ ATLAS ---
def generate(chat_id, video_url, photo_url, duration):
    try:
        send_message(chat_id, "🔄 Задача отправлена в Atlas. Генерирую видео, это займет несколько минут...")
        
        gen_url = "https://api.atlascloud.ai/api/v1/model/generateVideo"
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {ATLAS_API_KEY}"}
        data = {
            "model": "alibaba/wan-3.0-prime/reference-to-video",
            "prompt": PROMPT,
            "refers": [
                {"url": video_url, "type": "video"},
                {"url": photo_url, "type": "image"}
            ],
            "resolution": "720p",
            "duration": duration,
            "ratio": "9:16",
            "audio": True
        }
        resp = requests.post(gen_url, headers=headers, json=data)
        if resp.status_code != 200:
            raise Exception(f"Atlas: {resp.text}")
        
        pid = resp.json()["data"]["id"]
        poll_url = f"https://api.atlascloud.ai/api/v1/model/prediction/{pid}"
        
        while True:
            r = requests.get(poll_url, headers={"Authorization": f"Bearer {ATLAS_API_KEY}"}).json()
            status = r["data"]["status"]
            if status in ("completed", "succeeded"):
                out_url = r["data"]["outputs"][0]
                break
            if status == "failed":
                raise Exception(f"Генерация не удалась: {r['data'].get('error', 'unknown')}")
            time.sleep(10)
        
        # Отправка результата
        requests.post(f"{API}/sendVideo", data={"chat_id": chat_id, "caption": "✅ Готово!"}, files={"video": requests.get(out_url).content})
        
    except Exception as e:
        send_message(chat_id, f"❌ Ошибка: {e}")
    finally:
        sessions[chat_id]["busy"] = False
        sessions[chat_id]["state"] = WAIT_VIDEO

# --- ОБРАБОТКА СООБЩЕНИЙ ---
def handle_message(msg):
    chat_id = msg["chat"]["id"]
    s = sessions.setdefault(chat_id, {"state": WAIT_VIDEO, "busy": False, "video": None, "photo": None})
    text = (msg.get("text") or "").strip()
    
    if s["busy"]:
        return
    
    if text.startswith("/start"):
        s["state"] = WAIT_VIDEO
        send_message(chat_id,
            "👋 Привет! Я делаю видео с твоей моделью по референсу.\n\n"
            "1️⃣ Пришли ВИДЕО-РЕФЕРЕНС:\n"
            "• файлом прямо в чат (до 20 МБ)\n"
            "• или прямую ссылку на .mp4")
        return
    
    if s["state"] == WAIT_VIDEO:
        if "video" in msg:
            s["video"] = get_file_url(msg["video"]["file_id"])
        elif "document" in msg and str(msg["document"].get("mime_type", "")).startswith("video"):
            s["video"] = get_file_url(msg["document"]["file_id"])
        elif text.startswith("http"):
            s["video"] = text
        else:
            send_message(chat_id, "⚠️ Пришли видео файлом или прямую ссылку на .mp4")
            return
        s["state"] = WAIT_PHOTO
        send_message(chat_id, "✅ Видео принято!\n\n2️⃣ Теперь пришли ФОТО модели (картинкой).")
        return
    
    if s["state"] == WAIT_PHOTO:
        if "photo" in msg:
            s["photo"] = get_file_url(msg["photo"][-1]["file_id"])
        elif "document" in msg and str(msg["document"].get("mime_type", "")).startswith("image"):
            s["photo"] = get_file_url(msg["document"]["file_id"])
        elif text.startswith("http"):
            s["photo"] = text
        else:
            send_message(chat_id, "⚠️ Пришли фото файлом или прямую ссылку на изображение")
            return
        s["state"] = WAIT_DURATION
        send_message(chat_id, "✅ Фото принято!\n\n3️⃣ Укажи длительность видео в секундах (число от 2 до 30, например: `5`):")
        return
    
    if s["state"] == WAIT_DURATION:
        try:
            duration = int(text)
            if not (2 <= duration <= 30):
                raise ValueError()
        except ValueError:
            send_message(chat_id, "⚠️ Введи целое число от 2 до 30 (например: `5`)")
            return
        
        s["busy"] = True
        send_message(chat_id, f"🚀 Начинаю генерацию видео длиной {duration} сек...")
        threading.Thread(target=generate, args=(chat_id, s["video"], s["photo"], duration)).start()

# --- ПОЛЛИНГ TELEGRAM В ФОНЕ ---
def run_bot():
    print("🤖 Бот запущен и слушает сообщения...")
    offset = 0
    while True:
        try:
            res = tg("getUpdates", offset=offset, timeout=30)
            for update in res.get("result", []):
                offset = update["update_id"] + 1
                if "message" in update:
                    handle_message(update["message"])
        except Exception as e:
            print(f"⚠️ Ошибка в боте: {e}")
            time.sleep(5)

# Запускаем бота в фоновом потоке, а Flask поднимает веб-сервер для Render
if __name__ == "__main__":
    threading.Thread(target=run_bot, daemon=True).start()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
