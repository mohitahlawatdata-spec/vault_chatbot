"""Stand-ins for Telegram, Razorpay and Gemini that follow their documented behaviour."""

import asyncio
import hashlib
import hmac
import itertools
import json
import time

import httpx
from telegram.request import BaseRequest

OWNER = 1
CHANNEL = -1001
BOT = {"id": 123, "is_bot": True, "first_name": "Course bot", "username": "course_bot"}


def signature(secret: str, message: str | bytes) -> str:
    message = message.encode() if isinstance(message, str) else message
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


class FakeRazorpay:
    def __init__(self):
        self.orders: dict[str, dict] = {}
        self.payments: dict[str, dict] = {}
        self.auto_capture = True
        self.down = False

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            return httpx.Response(500, json={})
        parts = request.url.path.removeprefix("/v1/").split("/")
        body = json.loads(request.content or b"{}")
        if parts == ["orders"] and request.method == "POST":
            order = {"id": f"order_{len(self.orders) + 1:014d}", **body}
            self.orders[order["id"]] = order
            return httpx.Response(200, json=order)
        if parts == ["orders"]:
            return httpx.Response(200, json={"items": []})
        if parts[0] == "orders" and parts[2] == "payments":
            items = [p for p in self.payments.values() if p["order_id"] == parts[1]]
            return httpx.Response(200, json={"items": items})
        payment = self.payments.get(parts[1])
        if payment is None:
            return httpx.Response(400, json={"error": {}})
        if parts[-1] == "capture":
            if payment["status"] != "authorized":
                return httpx.Response(400, json={"error": {}})
            payment["status"] = "captured"
        return httpx.Response(200, json=payment)

    def pay(self, order_id: str, status: str | None = None, **changes) -> dict:
        payment = {
            "id": f"pay_{len(self.payments) + 1:014d}",
            "order_id": order_id,
            "amount": self.orders[order_id]["amount"],
            "currency": "INR",
            "status": status or ("captured" if self.auto_capture else "authorized"),
            **changes,
        }
        self.payments[payment["id"]] = payment
        return payment


class FakeGemini:
    def __init__(self):
        self.reply = "The course has 12 videos."
        self.status = 200
        self.requests: list[dict] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append({"path": request.url.path, **json.loads(request.content)})
        if self.status != 200:
            return httpx.Response(self.status, json={"error": {}})
        parts = [{"text": "private thinking", "thought": True}, {"text": self.reply}]
        return httpx.Response(200, json={"candidates": [{"content": {"parts": parts}}]})


class FakeInternet(httpx.AsyncBaseTransport):
    """Sends each request to the right stand-in, and database requests to PostgREST."""

    def __init__(self, postgrest: str):
        self.razorpay = FakeRazorpay()
        self.gemini = FakeGemini()
        self.database_down = False
        self._postgrest = httpx.URL(postgrest)
        self._real = httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await request.aread()
        host = request.url.host
        if host == "api.razorpay.com":
            return self.razorpay.handle(request)
        if host == "generativelanguage.googleapis.com":
            assert request.headers["x-goog-api-key"] == "gemini-key"
            return self.gemini.handle(request)
        assert host == "db.test"
        assert request.headers["apikey"] == "sb_secret_test"
        assert "authorization" not in request.headers  # New Supabase keys are refused there.
        if self.database_down:
            raise httpx.ConnectError("down")
        path = request.url.raw_path.removeprefix(b"/rest/v1")
        request.url = self._postgrest.copy_with(raw_path=path)
        request.headers["host"] = "localhost"
        return await self._real.handle_async_request(request)


class FakeTelegram(BaseRequest):
    """Telegram's server. The real python-telegram-bot code talks to this."""

    def __init__(self):
        self.log: list[tuple[str, dict]] = []
        self.links: dict[str, dict] = {}
        self.banned: set[int] = set()
        self.can_invite = True
        self._updates: list[dict] = []
        self._numbers = itertools.count(1)
        self._sent: dict[int, dict] = {}
        self._read = 0

    @property
    def read_timeout(self):
        return 5

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    async def do_request(self, url, method, request_data=None, **_):
        name = url.rsplit("/", 1)[1]
        data = dict(request_data.parameters) if request_data else {}
        if name == "getUpdates":
            await asyncio.sleep(0.01)
            offset = data.get("offset") or 0
            if not self.calls(name):
                self.log.append((name, data))
            result = [u for u in self._updates if u["update_id"] >= offset]
            return 200, self._ok(result)
        self.log.append((name, data))
        error = None
        result = True
        if name == "getMe":
            result = {**BOT, "can_join_groups": True, "can_read_all_group_messages": False,
                      "supports_inline_queries": False}  # fmt: skip
        elif name in ("sendMessage", "sendDocument", "copyMessage"):
            result = self._message(int(data["chat_id"]), BOT, data.get("text"))
            result["caption"] = data.get("caption")
            self._sent[result["message_id"]] = result
        elif name == "createChatInviteLink":
            if not self.can_invite:
                error = "Bad Request: not enough rights to manage chat invite link"
            else:
                link = f"https://t.me/+link{len(self.links) + 1}"
                self.links[link] = {**data, "revoked": False, "members": set()}
                result = self._link(link)
        elif name == "revokeChatInviteLink":
            self.links[data["invite_link"]]["revoked"] = True
            result = self._link(data["invite_link"])
        elif name == "banChatMember":
            self.banned.add(data["user_id"])
        elif name == "unbanChatMember":
            self.banned.discard(data["user_id"])
        elif name == "getChatMember":
            rights = ["can_be_edited", "is_anonymous", "can_manage_chat", "can_delete_messages",
                      "can_manage_video_chats", "can_restrict_members", "can_promote_members",
                      "can_change_info", "can_post_stories", "can_edit_stories",
                      "can_delete_stories"]  # fmt: skip
            result = {"status": "administrator", "user": BOT, **dict.fromkeys(rights, True),
                      "can_invite_users": self.can_invite}  # fmt: skip
        if error:
            return 400, json.dumps({"ok": False, "error_code": 400, "description": error}).encode()
        return 200, self._ok(result)

    @staticmethod
    def _ok(result) -> bytes:
        return json.dumps({"ok": True, "result": result}).encode()

    @staticmethod
    def _user(user_id: int) -> dict:
        return {"id": user_id, "is_bot": False, "first_name": f"Student{user_id}"}

    def _message(self, chat_id: int, sender: dict, text: str | None) -> dict:
        return {
            "message_id": next(self._numbers),
            "date": int(time.time()),
            "chat": {"id": chat_id, "type": "private"},
            "from": sender,
            "text": text,
        }

    def _link(self, link: str) -> dict:
        info = self.links[link]
        return {"invite_link": link, "creator": BOT, "creates_join_request": False,
                "is_primary": False, "is_revoked": info["revoked"], "name": info["name"],
                "member_limit": info["member_limit"]}  # fmt: skip

    def _push(self, kind: str, content: dict) -> None:
        self._updates.append({"update_id": next(self._numbers), kind: content})

    # --- what tests do -------------------------------------------------------------

    def say(self, user_id: int, text: str | None, reply_to: dict | None = None, **extra) -> None:
        message = {**self._message(user_id, self._user(user_id), text), **extra}
        if text and text.startswith("/"):
            message["entities"] = [
                {"type": "bot_command", "offset": 0, "length": len(text.split()[0])}
            ]
        if reply_to:
            message["reply_to_message"] = reply_to
        self._push("message", message)

    def join(self, user_id: int, link: str) -> bool:
        """Opens an invite link. Returns False if Telegram would refuse it."""
        info = self.links[link]
        if info["revoked"] or len(info["members"]) >= info["member_limit"]:
            return False
        info["members"].add(user_id)
        self._push("chat_member", self._change(user_id, "left", "member", self._link(link)))
        return True

    def _change(self, user_id: int, old: str, new: str, link: dict | None) -> dict:
        user = self._user(user_id)
        return {
            "chat": {"id": CHANNEL, "type": "channel", "title": "Course"},
            "from": user,
            "date": int(time.time()),
            "old_chat_member": {"status": old, "user": user},
            "new_chat_member": {"status": new, "user": user},
            "invite_link": link,
        }

    def calls(self, name: str) -> list[dict]:
        return [data for called, data in self.log if called == name]

    def wait_until(self, condition, seconds: float = 5):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if result := condition():
                return result
            time.sleep(0.01)
        raise AssertionError("Timed out waiting for the bot")

    def next_message(self, chat_id: int) -> dict:
        """The next message the bot sent to this chat that no test has read yet."""

        def find():
            for index in range(self._read, len(self.log)):
                name, data = self.log[index]
                if name in ("sendMessage", "copyMessage") and int(data["chat_id"]) == chat_id:
                    self._read = index + 1
                    return data
            return None

        return self.wait_until(find)

    def next_reply(self, chat_id: int) -> str:
        return self.next_message(chat_id).get("text")

    def last_sent(self, chat_id: int) -> dict:
        """The bot's last message as the person sees it, to reply to."""
        return [m for m in self._sent.values() if m["chat"]["id"] == chat_id][-1]
