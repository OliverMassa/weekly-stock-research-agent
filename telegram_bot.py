"""
telegram_bot.py
---------------
Zwei-Wege-Kanal über einen Telegram-Bot: Ideen rausschicken, Freitext-Antworten
einsammeln.

Einrichtung (ca. 3 Minuten):
  1. In Telegram @BotFather öffnen, /newbot senden, Namen vergeben -> BOT-TOKEN.
  2. Dem neuen Bot eine Nachricht schreiben (z.B. "Hallo").
  3. Im Browser https://api.telegram.org/bot<TOKEN>/getUpdates öffnen,
     darin "chat":{"id": ...} suchen -> CHAT-ID.
  4. Beides in .env eintragen (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID).
  5. Test: python telegram_bot.py --test

Sicherheit: Der Token ist wie ein Passwort. Nie in Chats, Tickets oder Git posten.
Nachrichten aus fremden Chats werden ignoriert (nur die eigene CHAT-ID zählt).

Hinweis zu getUpdates: Telegram hält ungelesene Nachrichten nur etwa 24 Stunden
vor. Deshalb gibt es `python main.py collect` für einen täglichen Abruf, unabhängig
vom Wochenlauf.
"""

import os
import sys

import requests

API = "https://api.telegram.org"
MAX_LEN = 4000  # Telegram-Limit ist 4096 Zeichen pro Nachricht


def _token() -> str:
    return os.environ["TELEGRAM_BOT_TOKEN"]


def split_message(text: str, max_len: int = MAX_LEN) -> list[str]:
    """Teilt lange Texte an Absatz-/Zeilengrenzen in sendbare Stücke."""
    chunks, current = [], ""
    for para in text.split("\n"):
        while len(para) > max_len:  # Notfall: einzelne Zeile ist zu lang
            if current:
                chunks.append(current.rstrip("\n"))
                current = ""
            chunks.append(para[:max_len])
            para = para[max_len:]
        if len(current) + len(para) + 1 > max_len:
            chunks.append(current.rstrip("\n"))
            current = ""
        current += para + "\n"
    if current.strip():
        chunks.append(current.rstrip("\n"))
    return chunks


def _request(http_method, api_method: str, **kwargs):
    """HTTP-Aufruf, dessen Fehler nie die URL enthalten. In der URL steht der Bot-Token."""
    try:
        return http_method(f"{API}/bot{_token()}/{api_method}", **kwargs)
    except requests.RequestException as e:
        error = type(e).__name__
    # Außerhalb des except-Blocks, damit die Original-Exception nicht im Traceback hängt.
    raise RuntimeError(f"Telegram nicht erreichbar ({api_method}): {error}")


def send_message(text: str) -> None:
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    for chunk in split_message(text):
        resp = _request(
            requests.post, "sendMessage",
            json={"chat_id": chat_id, "text": chunk},
            timeout=15,
        )
        if not resp.ok:
            # Laut scheitern. Typische Ursachen: falscher Token, falsche Chat-ID,
            # Bot wurde nie angeschrieben (dann kennt Telegram den Chat nicht).
            raise RuntimeError(f"Telegram-Versand fehlgeschlagen (HTTP {resp.status_code}): {resp.text}")


def get_new_messages(last_update_id: int) -> tuple[list[dict], int]:
    """
    Holt neue Textnachrichten aus dem eigenen Chat. Bot-Befehle ("/help") und Nachrichten
    fremder Chats werden übersprungen. Gibt (Nachrichten, neuer Offset) zurück.
    """
    own_chat = str(os.environ["TELEGRAM_CHAT_ID"])
    resp = _request(
        requests.get, "getUpdates",
        params={"offset": last_update_id + 1, "timeout": 0},
        timeout=20,
    )
    if not resp.ok:
        raise RuntimeError(f"Telegram-Abruf fehlgeschlagen (HTTP {resp.status_code}): {resp.text}")

    messages, new_offset = [], last_update_id
    for u in resp.json().get("result", []):
        new_offset = max(new_offset, u["update_id"])
        msg = u.get("message") or {}
        text = msg.get("text")
        if not text or text.startswith("/"):
            continue
        if str(msg.get("chat", {}).get("id")) != own_chat:
            continue
        messages.append({"text": text, "date": msg.get("date")})
    return messages, new_offset


if __name__ == "__main__":
    if "--test" in sys.argv:
        from dotenv import load_dotenv

        load_dotenv()
        send_message("✅ Trading-Agent: Telegram-Verbindung funktioniert.")
        print("Testnachricht gesendet.")
    else:
        print("Aufruf: python telegram_bot.py --test")
