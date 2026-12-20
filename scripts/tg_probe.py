"""S28.1: check Telegram Business behaviour on a test account (design §32.2). Not shipped.

Standard library only. Talks to the Bot API with long polling (getUpdates), so no webhook or
tunnel is needed. Prints no message text, no names, and never the token; chat IDs show only
their last three digits. Raw update shapes (keys and value types only) go to shapes.jsonl.

The bot token is read from TG_BOT_TOKEN in an env file (default: $TG_PROBE_ENV). State (the
connection, the owner, the last customer message) is kept next to that file.

    python -I scripts/tg_probe.py info
    python -I scripts/tg_probe.py listen --seconds 60
    python -I scripts/tg_probe.py reply | buttons | read
    python -I scripts/tg_probe.py media --dir <folder>  (picture.jpg video.mp4 voice.mp3/.m4a)
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

API = "https://api.telegram.org"
CONTENT = (
    "text", "photo", "video", "voice", "audio", "document", "sticker", "animation",
    "video_note", "location", "contact", "poll", "venue", "dice",
)  # fmt: skip


class Probe:
    def __init__(self, env_file: Path):
        values = {}
        for line in env_file.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
        self.token = values.get("TG_BOT_TOKEN", "")
        if not self.token:
            sys.exit(f"TG_BOT_TOKEN is empty in {env_file}")
        self.state_file = env_file.parent / "tg_probe_state.json"
        self.shapes_file = env_file.parent / "shapes.jsonl"
        self.state = json.loads(self.state_file.read_text()) if self.state_file.exists() else {}

    def save(self) -> None:
        self.state_file.write_text(json.dumps(self.state))
        os.chmod(self.state_file, 0o600)

    def call(self, method: str, params: dict | None = None, files: dict | None = None,
             timeout: float = 30) -> dict:  # fmt: skip
        url = f"{API}/bot{self.token}/{method}"
        if files:
            body, ctype = multipart(params or {}, files)
        else:
            body, ctype = json.dumps(params or {}).encode(), "application/json"
        request = urllib.request.Request(url, data=body, headers={"Content-Type": ctype})  # noqa: S310
        try:
            with urllib.request.urlopen(request, timeout=timeout) as answer:  # noqa: S310
                return json.load(answer)
        except urllib.error.HTTPError as e:
            return json.load(e)
        except OSError as e:  # never print the URL: it holds the token
            return {"ok": False, "error_code": None, "description": e.__class__.__name__}

    # --- commands -------------------------------------------------------------------------

    def info(self) -> None:
        me = self.call("getMe").get("result", {})
        hook = self.call("getWebhookInfo").get("result", {})
        print(f"bot can connect to business: {me.get('can_connect_to_business')}")
        print(f"webhook set: {bool(hook.get('url'))}, pending: {hook.get('pending_update_count')}")

    def listen(self, seconds: int) -> None:
        end = time.monotonic() + seconds
        allowed = [
            "business_connection", "business_message", "edited_business_message",
            "deleted_business_messages", "callback_query",
        ]  # fmt: skip
        while time.monotonic() < end:
            wait = max(1, min(25, int(end - time.monotonic())))
            params = {"offset": self.state.get("offset", 0), "timeout": wait,
                      "allowed_updates": allowed}  # fmt: skip
            answer = self.call("getUpdates", params, timeout=wait + 10)
            if not answer.get("ok"):
                print(f"getUpdates failed: {answer.get('error_code')} {answer.get('description')}")
                return
            for update in answer["result"]:
                self.state["offset"] = update["update_id"] + 1
                with self.shapes_file.open("a") as f:
                    f.write(json.dumps(shape(update)) + "\n")
                self.handle(update)
                self.save()
        print("listening ended")

    def handle(self, update: dict) -> None:
        kind = next(k for k in update if k != "update_id")
        item = update[kind]
        if kind == "business_connection":
            self.state["connection"] = item["id"]
            self.state["owner"] = item["user"]["id"]
            rights = sorted(k for k, v in (item.get("rights") or {}).items() if v)
            print(f"[connection] enabled={item.get('is_enabled')} rights={rights}")
        elif kind in ("business_message", "edited_business_message"):
            self.state["connection"] = item.get("business_connection_id")
            self.learn_owner()
            sender = item.get("from") or {}
            if item.get("sender_business_bot"):
                role = "bot"
            elif sender.get("id") == self.state.get("owner"):
                role = "owner (staff)"
            else:
                role = "customer"
                if kind == "business_message":
                    self.state["chat"] = item["chat"]["id"]
                    self.state["last_customer_message"] = item["message_id"]
            content = [k for k in CONTENT if k in item] or ["other"]
            print(
                f"[{kind}] from={role} chat=..{str(item['chat']['id'])[-3:]} "
                f"chat_type={item['chat'].get('type')} content={content} "
                f"caption={'caption' in item} first_name={bool(sender.get('first_name'))} "
                f"sender_is_chat={sender.get('id') == item['chat']['id']} "
                f"message_id={item['message_id']}"
            )
        elif kind == "deleted_business_messages":
            print(f"[deleted] count={len(item.get('message_ids', []))}")
        elif kind == "callback_query":
            message = item.get("message") or {}
            answered = self.call("answerCallbackQuery", {"callback_query_id": item["id"]})
            print(
                f"[button tap] data={item.get('data')} "
                f"on_business_message={bool(message.get('business_connection_id'))} "
                f"answered={answered.get('ok')}"
            )

    def learn_owner(self) -> None:
        if self.state.get("owner") or not self.state.get("connection"):
            return
        answer = self.call(
            "getBusinessConnection", {"business_connection_id": self.state["connection"]}
        )
        if answer.get("ok"):
            self.state["owner"] = answer["result"]["user"]["id"]

    def target(self) -> dict:
        if not (self.state.get("connection") and self.state.get("chat")):
            sys.exit("No customer message seen yet: run listen while the test person writes.")
        return {"business_connection_id": self.state["connection"], "chat_id": self.state["chat"]}

    def reply(self) -> None:
        text = "Test reply from the bot (S28.1, plain text)."
        self.report("sendMessage", self.call("sendMessage", {**self.target(), "text": text}))

    def buttons(self) -> None:
        keyboard = {
            "inline_keyboard": [
                [{"text": "Option A", "callback_data": "BTN:test_a"}],
                [{"text": "Option B", "callback_data": "BTN:test_b"}],
            ]
        }
        params = {**self.target(), "text": "Test buttons (S28.1). Tap one.",
                  "reply_markup": keyboard}  # fmt: skip
        self.report("sendMessage+buttons", self.call("sendMessage", params))

    def read(self) -> None:
        params = {**self.target(), "message_id": self.state.get("last_customer_message")}
        self.report("readBusinessMessage", self.call("readBusinessMessage", params))

    def media(self, folder: Path) -> None:
        sends = [
            ("sendPhoto", "photo", "picture.jpg", "image/jpeg"),
            ("sendVideo", "video", "video.mp4", "video/mp4"),
            ("sendVoice", "voice", "voice.mp3", "audio/mpeg"),
            ("sendVoice", "voice", "voice.m4a", "audio/mp4"),
        ]
        first_photo_id = None
        for method, field, name, ctype in sends:
            upload = {field: (name, ctype, (folder / name).read_bytes())}
            answer = self.call(method, self.target(), files=upload, timeout=120)
            self.report(f"{method} {name}", answer)
            result = answer.get("result") or {}
            if method == "sendPhoto" and result.get("photo"):
                first_photo_id = result["photo"][-1]["file_id"]
            kinds = [k for k in ("photo", "video", "voice", "audio", "document") if k in result]
            if kinds:
                print(f"    arrived as: {kinds}")
        if first_photo_id:
            again = self.call("sendPhoto", {**self.target(), "photo": first_photo_id})
            self.report("sendPhoto again by file_id", again)

    @staticmethod
    def report(what: str, answer: dict) -> None:
        if not answer.get("ok"):
            print(f"{what}: FAILED {answer.get('error_code')} {answer.get('description')}")
            return
        result = answer.get("result")
        detail = f"message_id {result.get('message_id')}" if isinstance(result, dict) else result
        print(f"{what}: OK ({detail})")


def shape(value):
    """Keys and value types only, so the file holds no text, names, or IDs."""
    if isinstance(value, dict):
        return {k: shape(v) for k, v in value.items()}
    if isinstance(value, list):
        return [shape(value[0])] if value else []
    return type(value).__name__


def multipart(fields: dict, files: dict) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    parts = []
    for key, value in fields.items():
        head = f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n'
        parts.append(f"{head}{value}\r\n".encode())
    for key, (name, ctype, data) in files.items():
        head = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"; '
            f'filename="{name}"\r\nContent-Type: {ctype}\r\n\r\n'
        )
        parts.append(head.encode() + data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = ["info", "listen", "reply", "buttons", "read", "media"]
    parser.add_argument("command", choices=commands)
    parser.add_argument("--env", default=os.environ.get("TG_PROBE_ENV", ""))
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--dir", default=".")
    args = parser.parse_args()
    if not args.env:
        sys.exit("Give --env <file with TG_BOT_TOKEN> or set TG_PROBE_ENV.")
    probe = Probe(Path(args.env))
    if args.command == "listen":
        probe.listen(args.seconds)
    elif args.command == "media":
        probe.media(Path(args.dir))
    else:
        getattr(probe, args.command)()


if __name__ == "__main__":
    main()
