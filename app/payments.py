"""Razorpay, and what happens after a payment: record it, then give one invite link.

The AI has no access to anything in this file.
"""

import asyncio
import hashlib
import hmac
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable
from datetime import timedelta

import httpx
from telegram import Bot
from telegram.error import BadRequest, TelegramError

from .content import ContentStore, format_rupees
from .db import Database, DatabaseError, parse_time, utc_now

log = logging.getLogger(__name__)


class RazorpayError(Exception):
    pass


def _matches(secret: str, message: bytes, signature: str) -> bool:
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), signature.encode())


class Razorpay:
    def __init__(
        self,
        key_id: str,
        key_secret: str,
        webhook_secret: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.key_id = key_id
        self._key_secret = key_secret
        self._webhook_secret = webhook_secret
        self._http = httpx.AsyncClient(
            base_url="https://api.razorpay.com/v1/",
            auth=(key_id, key_secret),
            timeout=15,
            transport=transport,
        )

    async def close(self) -> None:
        await self._http.aclose()

    def checkout_signature_ok(self, order_id: str, payment_id: str, signature: str) -> bool:
        return _matches(self._key_secret, f"{order_id}|{payment_id}".encode(), signature)

    def webhook_signature_ok(self, body: bytes, signature: str) -> bool:
        return _matches(self._webhook_secret, body, signature)

    async def _call(self, method: str, path: str, **kwargs) -> dict:
        try:
            response = await self._http.request(method, path, **kwargs)
        except httpx.HTTPError as error:
            raise RazorpayError(f"Could not reach Razorpay ({type(error).__name__})") from error
        if response.is_error:
            raise RazorpayError(f"Razorpay answered {response.status_code}")
        return response.json()

    async def create_order(self, amount: int) -> str:
        order = await self._call("POST", "orders", json={"amount": amount, "currency": "INR"})
        return order["id"]

    async def fetch_payment(self, payment_id: str) -> dict:
        return await self._call("GET", f"payments/{payment_id}")

    async def order_payments(self, order_id: str) -> list[dict]:
        return (await self._call("GET", f"orders/{order_id}/payments"))["items"]

    async def capture(self, payment: dict) -> dict:
        """Collects an approved payment, for accounts where automatic capture is off."""
        try:
            return await self._call(
                "POST",
                f"payments/{payment['id']}/capture",
                json={"amount": payment["amount"], "currency": payment["currency"]},
            )
        except RazorpayError:
            # Usually it was captured automatically a moment ago.
            return await self.fetch_payment(payment["id"])

    async def check(self) -> None:
        await self._call("GET", "orders", params={"count": 1})


class Access:
    """Turns verified payments into channel access. The only code that makes invite links."""

    def __init__(
        self,
        db: Database,
        content: ContentStore,
        razorpay: Razorpay,
        channel_id: str,
        get_bot: Callable[[], Bot | None],
        alert_owner: Callable[[str], Awaitable[None]],
    ):
        self._db = db
        self._content = content
        self._razorpay = razorpay
        self._channel_id = channel_id
        self._get_bot = get_bot
        self._alert_owner = alert_owner
        self._locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._alerted: set[str] = set()
        self._tasks: set[asyncio.Task] = set()

    async def _alert_once(self, key: str, text: str) -> None:
        if key not in self._alerted:
            self._alerted.add(key)
            await self._alert_owner(text)

    def in_background(self, work: Awaitable) -> None:
        async def run() -> None:
            try:
                await work
            except Exception:
                log.exception("Background work failed")

        task = asyncio.create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def finish_background_work(self) -> None:
        while self._tasks:
            await asyncio.gather(*self._tasks)

    # --- recording payments -----------------------------------------------------

    async def record(self, payment: dict) -> None:
        """Records a payment. Call this only with data Razorpay itself sent or returned."""
        order_id = payment.get("order_id")
        row = await self._db.find_payment("razorpay_order_id", order_id) if order_id else None
        if row is None:
            log.warning("Ignored payment %s: its order was not made here", payment.get("id"))
            return
        if payment["status"] == "failed":
            await self._db.mark_failed(order_id)
            return
        if payment["status"] == "authorized":
            payment = await self._razorpay.capture(payment)
        if payment["status"] != "captured":
            return
        if payment["amount"] != row["amount"] or payment["currency"] != "INR":
            await self._alert_once(
                f"amount:{payment['id']}",
                f"Payment {payment['id']} does not match its order amount, so no link was given. "
                "Please check it in the Razorpay dashboard.",
            )
            return
        if await self._db.mark_paid(order_id, payment["id"]):
            log.info("Payment %s recorded", payment["id"])
        else:
            row = await self._db.find_payment("razorpay_order_id", order_id)
            if row["razorpay_payment_id"] != payment["id"]:
                await self._alert_once(
                    f"double:{payment['id']}",
                    f"Order {order_id} was paid twice: {row['razorpay_payment_id']} and "
                    f"{payment['id']}. You may need to refund the second one in Razorpay.",
                )
                return
        self.in_background(self.ensure_link(row["id"]))

    async def refresh(self, order_id: str) -> None:
        """Asks Razorpay about an order, in case the webhook is late or was missed."""
        payments = await self._razorpay.order_payments(order_id)
        for payment in payments:
            # A failed attempt says nothing about a later one, so only look at good payments.
            if payment["status"] in ("authorized", "captured"):
                await self.record(payment)

    async def find_missed_payments(self, hours: float) -> None:
        """Asks Razorpay about recent unpaid orders.

        This records a payment even if the student closed the browser and no webhook
        arrived. On Streamlit it replaces the webhook.
        """
        for row in await self._db.unpaid_orders(utc_now() - timedelta(hours=hours)):
            try:
                await self.refresh(row["razorpay_order_id"])
            except RazorpayError as error:
                log.error("Could not check order %s: %s", row["razorpay_order_id"], error)

    # --- invite links -----------------------------------------------------------

    async def ensure_link(self, row_id: int) -> None:
        """Makes the invite link if this paid payment has none. Safe to call many times."""
        async with self._locks[row_id]:
            await self._ensure_link(row_id)

    async def _ensure_link(self, row_id: int) -> None:
        row = await self._db.find_payment("id", row_id)
        if row is None or row["status"] != "paid" or row["invite_link"]:
            return
        payment_id = row["razorpay_payment_id"]
        bot = self._get_bot()
        try:
            if bot is None or not self._channel_id:
                raise TelegramError("the bot or CHANNEL_ID is not set up")
            content = await self._content.get()
            expires_at = utc_now() + timedelta(days=content.number("link_valid_days"))
            invite = await bot.create_chat_invite_link(
                self._channel_id, name=payment_id[:32], member_limit=1, expire_date=expires_at
            )
        except TelegramError as error:
            log.error("Could not make a link for %s: %s", payment_id, error)
            await self._alert_once(
                f"link:{payment_id}",
                f"Payment {payment_id} is safe, but I could not make its channel link: {error}\n\n"
                "Check that I am an admin of the channel with permission to invite users. "
                "I will keep trying every minute.",
            )
            return
        saved = False
        try:
            saved = await self._db.store_link(row_id, invite.invite_link, expires_at)
        finally:
            if not saved:  # Never leave a working link that is not in the database.
                await self._try_revoke(bot, invite.invite_link)

    async def _revoke(self, bot: Bot, link: str) -> None:
        """Cancels a link. Raises TelegramError if the link may still work."""
        try:
            await bot.revoke_chat_invite_link(self._channel_id, link)
        except BadRequest as error:
            if "INVITE_HASH" not in str(error).upper():  # INVITE_HASH errors: already gone.
                raise

    async def _try_revoke(self, bot: Bot, link: str) -> None:
        try:
            await self._revoke(bot, link)
        except TelegramError as error:
            log.error("Could not cancel a link: %s", error)

    async def retry_missing_links(self) -> None:
        for row in await self._db.paid_without_link():
            await self.ensure_link(row["id"])

    async def member_joined(self, link: str, link_name: str | None, telegram_id: int) -> None:
        row = await self._db.find_payment("invite_link", link)
        if row is None and link_name:
            # The link was replaced by /resend just as somebody used it.
            row = await self._db.find_payment("razorpay_payment_id", link_name)
        if row is None:
            return
        if not await self._db.mark_joined(row["id"], telegram_id):
            row = await self._db.find_payment("id", row["id"])
            if row["joined_telegram_id"] != telegram_id:
                await self._alert_owner(
                    f"A second person (Telegram ID {telegram_id}) joined with the link of payment "
                    f"{row['razorpay_payment_id']}. Please check the channel's member list."
                )
        # Telegram's limit counts current members, so the link would work again after
        # this person leaves. Revoking it makes it truly single-use.
        if bot := self._get_bot():
            for used in {link, row["invite_link"]} - {None}:
                await self._try_revoke(bot, used)

    # --- owner actions ------------------------------------------------------------

    async def _find(self, reference: str) -> dict | None:
        if reference.isdigit():
            return await self._db.find_payment("id", int(reference))
        return await self._db.find_payment("razorpay_payment_id", reference)

    async def resend(self, reference: str) -> str:
        found = await self._find(reference)
        if found is None:
            return "I cannot find that payment. Copy the ID that starts with pay_ from Razorpay."
        async with self._locks[found["id"]]:
            row = await self._db.find_payment("id", found["id"])
            if row["status"] != "paid":
                return f"This payment's status is '{row['status']}', so it cannot get a link."
            if row["joined_telegram_id"]:
                return (
                    f"This link was already used by Telegram ID {row['joined_telegram_id']}, "
                    "so I did not make another one."
                )
            bot = self._get_bot()
            if bot is None:
                return "The bot is still starting. Please try again in a minute."
            if row["invite_link"] and parse_time(row["link_expires_at"]) > utc_now():
                try:
                    await self._revoke(bot, row["invite_link"])
                except TelegramError as error:
                    return f"I could not cancel the old link, so I did not make a new one: {error}"
            if not await self._db.clear_link(row["id"]):
                return "Somebody joined with this link just now, so I did not make another one."
            await self._ensure_link(row["id"])
            row = await self._db.find_payment("id", row["id"])
        if not row["invite_link"]:
            return "I could not make the link yet. I will keep trying every minute."
        until = parse_time(row["link_expires_at"]).strftime("%d %b %Y")
        return (
            f"New link for {row['name']}, for one person, valid until {until}:\n"
            f"{row['invite_link']}\n\nTheir success page shows it too. The old link is cancelled."
        )

    async def remove(self, reference: str) -> str:
        found = await self._find(reference)
        if found is None:
            return "I cannot find that payment. Copy the ID that starts with pay_ from Razorpay."
        async with self._locks[found["id"]]:
            row = await self._db.find_payment("id", found["id"])
            if row["status"] not in ("paid", "removed"):
                return f"This payment's status is '{row['status']}', so there is nobody to remove."
            bot = self._get_bot()
            if bot is None:
                return "The bot is still starting. Please try again in a minute."
            member = row["joined_telegram_id"]
            try:
                if row["invite_link"]:
                    await self._revoke(bot, row["invite_link"])
                if member:
                    await bot.ban_chat_member(self._channel_id, member)
                    # Lifting the ban keeps them out but lets them buy again later.
                    await bot.unban_chat_member(self._channel_id, member, only_if_banned=True)
            except TelegramError as error:
                return (
                    f"I could not remove them: {error}\n"
                    "Check that I am an admin with permission to ban users, then try again."
                )
            await self._db.mark_removed(row["id"])
        who = f"{row['name']} (Telegram ID {member})" if member else row["name"]
        done = "removed from the channel" if member else "had not joined, and the link is cancelled"
        return (
            f"{who}: {done}. {format_rupees(row['amount'])} is no longer counted in /stats.\n"
            "I do not send money back. Make the refund itself in the Razorpay dashboard."
        )


async def daily_cleanup(db: Database, content: ContentStore) -> None:
    current = await content.fresh()
    await db.delete_messages_before(utc_now() - timedelta(days=current.number("retention_days")))


async def maintenance_loop(db: Database, content: ContentStore, access: Access) -> None:
    """Every minute: find missed payments and retry links. Every day: delete old chats.

    Older unpaid orders are checked at the start, which also covers the time the app
    was asleep, and then every half hour.
    """
    next_cleanup = next_long_check = utc_now()
    while True:
        try:
            await access.retry_missing_links()
            if utc_now() >= next_long_check:
                await access.find_missed_payments(hours=72)
                next_long_check = utc_now() + timedelta(minutes=30)
            else:
                await access.find_missed_payments(hours=1)
            if utc_now() >= next_cleanup:
                await daily_cleanup(db, content)
                next_cleanup = utc_now() + timedelta(days=1)
        except DatabaseError as error:
            log.error("Maintenance will try again in a minute: %s", error)
        except Exception:
            log.exception("Maintenance will try again in a minute")
        await asyncio.sleep(60)
