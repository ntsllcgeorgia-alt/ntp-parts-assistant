"""Telegram reply poller - the phone half of human escalation.

Long-polls Telegram for Hazem's replies. When he replies to a ticket message
(or just sends a message), it records the answer so the widget can show it to
the waiting customer. Runs as a systemd service (ntp-telegram.service).

Also self-discovers the chat id: if TELEGRAM_CHAT_ID isn't set, the first
message it sees becomes the chat, printed so it can be pinned in the env.
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from studio import escalate  # noqa: E402

BOT = os.environ.get("TELEGRAM_BOT_TOKEN", "")
OFFSET_FILE = escalate._paths.kb("telegram_offset.txt")


def tg(method, **params):
    url = "https://api.telegram.org/bot%s/%s" % (BOT, method)
    data = urllib.parse.urlencode(params).encode() if params else None
    req = urllib.request.Request(url, data=data)
    return json.loads(urllib.request.urlopen(req, timeout=60).read())


def load_offset():
    try:
        return int(open(OFFSET_FILE).read().strip())
    except Exception:
        return 0


def save_offset(o):
    with open(OFFSET_FILE, "w") as fh:
        fh.write(str(o))


def confirm(chat_id, tid):
    try:
        tg("sendMessage", chat_id=chat_id,
           text="✅ Sent to the customer [#%s]. Thanks!" % tid)
    except Exception:
        pass


def main():
    if not BOT:
        print("TELEGRAM_BOT_TOKEN not set - poller idle")
        return
    print("telegram poller running")
    offset = load_offset()
    while True:
        try:
            res = tg("getUpdates", offset=offset + 1, timeout=50)
        except Exception as e:
            print("getUpdates error:", e)
            time.sleep(5)
            continue
        for upd in res.get("result", []):
            offset = upd["update_id"]
            save_offset(offset)
            msg = upd.get("message") or {}
            text = (msg.get("text") or "").strip()
            chat_id = str((msg.get("chat") or {}).get("id", ""))
            if not text:
                continue
            if not os.environ.get("TELEGRAM_CHAT_ID"):
                print("DISCOVERED chat id: %s  (set TELEGRAM_CHAT_ID=%s)"
                      % (chat_id, chat_id))
            # match the reply back to a ticket
            reply_to = (msg.get("reply_to_message") or {}).get("message_id")
            tid = escalate.ticket_for_message(reply_to) if reply_to else None
            if not tid:
                tid = escalate.oldest_open_ticket()   # plain message -> oldest open
            if tid:
                escalate.record_answer(tid, text)
                confirm(chat_id, tid)
                print("answered ticket #%s" % tid)


if __name__ == "__main__":
    main()
