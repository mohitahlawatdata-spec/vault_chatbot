"""The Telegram bot: answers for students, and commands for the owner only.

Nothing here sells anything. There is no price, payment link or buy command, and
send() refuses to send a payment link or UPI ID even if one is in a saved text.
"""

import asyncio
import csv
import io
import logging
import re
import time
from collections import defaultdict
from datetime import datetime, time as clock_time, timedelta, timezone

from telegram import (
    BotCommand,
    BotCommandScopeChat,
    LinkPreviewOptions,
    Message,
    Update,
    User,
)
from telegram.constants import ChatAction, ChatMemberStatus, MessageLimit
from telegram.error import InvalidToken, NetworkError, TelegramError
from telegram.ext import (
    Application,
    ChatMemberHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
from telegram.request import BaseRequest

from .ai import AIError, Gemini
from .config import Config
from .content import ContentStore, format_rupees, has_invite_link, payment_details_in
from .db import Database, DatabaseError
from .payments import Access, Razorpay, RazorpayError
from .security import AdminAuth

log = logging.getLogger(__name__)

INDIA = timezone(timedelta(hours=5, minutes=30))
ALLOWED_UPDATES = [Update.MESSAGE, Update.CHAT_MEMBER, Update.MY_CHAT_MEMBER]

STUDENT_COMMANDS = [
    BotCommand("start", "Welcome message"),
    BotCommand("courses", "What the course contains"),
    BotCommand("faq", "Common questions"),
    BotCommand("help", "Talk to the teacher"),
    BotCommand("deletemydata", "Delete my chat history"),
]
OWNER_COMMANDS = [
    BotCommand("admin", "Change price, texts and course notes"),
    BotCommand("stats", "Students, payments and total amount"),
    BotCommand("addfaq", "Add a question and answer"),
    BotCommand("resend", "New link for a payment"),
    BotCommand("remove", "Remove a member after a refund"),
    BotCommand("export", "Backup of all payments"),
    BotCommand("check", "Test every connected service"),
]

HELP_HEADER = "Help request\nStudent ID: {id}\nName: {name}\n\n"
_HELP_REQUEST = re.compile(r"Help request\nStudent ID: (\d+)\n")

DATABASE_DOWN = "Sorry, something is not working right now. Please try again in a few minutes."
UNKNOWN_COMMAND = "I do not know that command. Send /help to reach the teacher."
CANNOT_SHARE = "I cannot share payment details or links here. Send /help to reach the teacher."


def split_message(text: str, limit: int = MessageLimit.MAX_TEXT_LENGTH) -> list[str]:
    """Splits a long text at line ends or spaces so that every part fits in one message."""
    parts = []
    while len(text) > limit:
        cut = max(text.rfind("\n", 1, limit), text.rfind(" ", 1, limit))
        if cut < 1:
            cut = limit
        parts.append(text[:cut])
        text = text[cut:].lstrip()
    return parts + [text] if text else parts


def payments_csv(rows: list[dict]) -> bytes:
    columns = [
        "id", "razorpay_order_id", "razorpay_payment_id", "name", "email", "phone",
        "amount_rupees", "status", "invite_link", "link_expires_at", "joined_telegram_id",
        "created_at",
    ]  # fmt: skip
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(columns)
    for row in rows:
        cells = {**row, "amount_rupees": f"{row['amount'] / 100:.2f}"}
        line = ["" if cells[column] is None else str(cells[column]) for column in columns]
        # Excel would run a cell that starts like a formula, and students type these texts.
        writer.writerow(["'" + cell if cell[:1] in tuple("=+-@\t\r") else cell for cell in line])
    return output.getvalue().encode("utf-8-sig")


class CourseBot:
    def __init__(
        self,
        config: Config,
        db: Database,
        content: ContentStore,
        ai: Gemini,
        razorpay: Razorpay,
        admin_auth: AdminAuth | None,
        request: BaseRequest | None = None,
    ):
        self._config = config
        self._db = db
        self._content = content
        self._ai = ai
        self._razorpay = razorpay
        self._admin_auth = admin_auth
        self.access: Access | None = None  # Set in main.py; it needs this bot and we need it.
        self._ready = False
        self._waiting_for_help: set[int] = set()
        self._student_locks: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        # Counted here as well, so deleting the chat history does not reset the daily limit.
        self._questions_today: defaultdict[tuple[str, int], int] = defaultdict(int)
        self._last_ai_alert = float("-inf")
        self.app = self._build(request) if config.bot_token else None

    # --- starting and stopping ---------------------------------------------------

    def _build(self, request: BaseRequest | None) -> Application:
        builder = Application.builder().token(self._config.bot_token).concurrent_updates(True)
        if request:
            builder = builder.request(request).get_updates_request(request)
        app = builder.build()
        private = filters.ChatType.PRIVATE
        for name, action in {
            "start": self.start_command,
            "courses": self.courses_command,
            "faq": self.faq_command,
            "help": self.help_command,
            "deletemydata": self.delete_command,
            "id": self.id_command,
        }.items():
            app.add_handler(CommandHandler(name, action, private & filters.UpdateType.MESSAGE))
        for name, action in {
            "admin": self.admin_command,
            "stats": self.stats_command,
            "addfaq": self.addfaq_command,
            "resend": self.resend_command,
            "remove": self.remove_command,
            "export": self.export_command,
            "check": self.check_command,
        }.items():
            app.add_handler(
                CommandHandler(name, self._owner_only(action), private & filters.UpdateType.MESSAGE)
            )
        app.add_handler(MessageHandler(private & filters.COMMAND, self.unknown_command))
        app.add_handler(
            MessageHandler(private & ~filters.StatusUpdate.ALL & ~filters.COMMAND, self.any_message)
        )
        app.add_handler(ChatMemberHandler(self.member_changed, ChatMemberHandler.CHAT_MEMBER))
        app.add_handler(ChatMemberHandler(self.bot_added, ChatMemberHandler.MY_CHAT_MEMBER))
        app.add_error_handler(self.on_error)
        return app

    @property
    def api(self):
        """The Telegram connection, or None until the bot has started."""
        return self.app.bot if self.app and self._ready else None

    async def run(self) -> None:
        """Connects to Telegram and keeps trying while the network is down."""
        if self.app is None:
            return
        while not self._ready:
            try:
                await self.app.initialize()
                self._ready = True
            except InvalidToken:
                log.error("Telegram refused TELEGRAM_BOT_TOKEN. Copy it again from BotFather.")
                return
            except TelegramError as error:
                log.error("Could not reach Telegram, trying again in 15 seconds: %s", error)
                await asyncio.sleep(15)
        await self.app.start()
        await self.app.updater.start_polling(
            allowed_updates=ALLOWED_UPDATES,
            bootstrap_retries=-1,
            error_callback=self._polling_error,
        )
        log.info("The bot @%s is running", self.app.bot.username)
        try:
            await self.app.bot.set_my_commands(STUDENT_COMMANDS)
            if self._config.owner_id:
                await self.app.bot.set_my_commands(
                    STUDENT_COMMANDS + OWNER_COMMANDS, BotCommandScopeChat(self._config.owner_id)
                )
        except TelegramError as error:
            # The owner's menu needs the owner to have opened the bot once.
            log.warning("Could not set the command menu: %s", error)

    async def stop(self) -> None:
        if self.app is None:
            return
        if self.app.updater.running:
            await self.app.updater.stop()
        if self.app.running:
            await self.app.stop()
        if self._ready:
            await self.app.shutdown()

    @staticmethod
    def _polling_error(error: TelegramError) -> None:
        # A short "Conflict" is normal while Railway replaces the old copy with a new one.
        log.warning("Telegram connection problem, trying again: %s", error)

    async def on_error(self, update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        if isinstance(context.error, NetworkError):
            log.warning("Telegram problem: %s", context.error)
        else:
            log.error("Could not handle an update", exc_info=context.error)
        if isinstance(update, Update) and update.effective_chat and update.message:
            try:
                await context.bot.send_message(update.effective_chat.id, DATABASE_DOWN)
            except TelegramError:
                pass

    # --- helpers ------------------------------------------------------------------

    async def alert_owner(self, text: str) -> None:
        log.warning("Alert for the owner: %s", text)
        if self.api and self._config.owner_id:
            try:
                await self.api.send_message(self._config.owner_id, "⚠️ " + text)
            except TelegramError as error:
                log.error("Could not send the alert: %s", error)

    async def send(self, message: Message, text: str) -> None:
        """Sends a text to a student. Every text a student gets goes through here."""
        if found := payment_details_in(text, self._config.base_url):
            log.error("Did not send a text to a student because it contains %s", found)
            text = CANNOT_SHARE
        for part in split_message(text):
            await message.reply_text(
                part, link_preview_options=LinkPreviewOptions(is_disabled=True)
            )

    def _is_owner(self, user: User) -> bool:
        return bool(self._config.owner_id) and user.id == self._config.owner_id

    def _owner_only(self, action):
        async def guarded(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
            if not self._is_owner(update.effective_user):
                await self.unknown_command(update, context)
                return
            try:
                await action(update, context)
            except DatabaseError as error:
                await update.message.reply_text(f"Database problem: {error}")

        return guarded

    async def _save_student(self, user: User) -> None:
        await self._db.save_student(user.id, user.full_name, user.username)

    # --- student commands -----------------------------------------------------------

    async def start_command(self, update: Update, _) -> None:
        content = await self._content.get()
        await self.send(update.message, f"{content.text('welcome_text')}\n\n{content.bot_notice}")
        try:
            await self._save_student(update.effective_user)
        except DatabaseError as error:
            log.error("Could not save a student: %s", error)

    async def courses_command(self, update: Update, _) -> None:
        await self.send(update.message, (await self._content.get()).text("courses_text"))

    async def faq_command(self, update: Update, _) -> None:
        try:
            rows = await self._db.list_knowledge()
        except DatabaseError as error:
            log.error("Could not read the FAQs: %s", error)
            await self.send(update.message, DATABASE_DOWN)
            return
        if not rows:
            await self.send(update.message, "No questions have been added yet. Try /help.")
            return
        await self.send(
            update.message,
            "\n\n".join(f"❓ {row['question']}\n{row['answer']}" for row in rows),
        )

    async def id_command(self, update: Update, _) -> None:
        await update.message.reply_text(f"Your Telegram ID is {update.effective_user.id}")

    async def delete_command(self, update: Update, _) -> None:
        user_id = update.effective_user.id
        async with self._student_locks[user_id]:  # Wait for an answer that is being written.
            try:
                await self._db.delete_messages(user_id)
            except DatabaseError as error:
                log.error("Could not delete chats: %s", error)
                await self.send(
                    update.message,
                    "Your chats could NOT be deleted right now. Please try again soon.",
                )
                return
        await self.send(update.message, "Done. Your saved chat history with me is deleted.")

    async def help_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if context.args:
            question = update.message.text.split(maxsplit=1)[1]
            await self._forward_to_owner(update.message, question)
            return
        self._waiting_for_help.add(update.effective_user.id)
        await self.send(update.message, (await self._content.get()).text("help_prompt"))

    async def unknown_command(self, update: Update, _) -> None:
        await self.send(update.message, UNKNOWN_COMMAND)

    # --- messages --------------------------------------------------------------------

    async def any_message(self, update: Update, _) -> None:
        message, user = update.message, update.effective_user
        if message is None:
            return
        if self._is_owner(user) and message.reply_to_message:
            if await self._answer_student(message):
                return
        if user.id in self._waiting_for_help:
            self._waiting_for_help.discard(user.id)
            await self._forward_to_owner(message, message.text)
        elif message.text:
            await self._answer_with_ai(message, user)
        else:
            await self.send(
                message,
                "I can only read text. To send this to the teacher, "
                "send /help first and then send it again.",
            )

    async def _answer_with_ai(self, message: Message, user: User) -> None:
        content = await self._content.get()
        async with self._student_locks[user.id]:
            if not content.is_on("ai_enabled"):
                await self.send(message, content.text("ai_down_text"))
                return
            try:
                await self._save_student(user)
                midnight = datetime.combine(datetime.now(INDIA), clock_time(), INDIA)
                today = (midnight.date().isoformat(), user.id)
                used = max(
                    self._questions_today[today],
                    await self._db.count_questions_since(
                        user.id, midnight.astimezone(timezone.utc)
                    ),
                )
                if used >= content.number("daily_ai_limit"):
                    await self.send(message, content.text("limit_text"))
                    return
                await message.reply_chat_action(ChatAction.TYPING)
                notes, history = await asyncio.gather(
                    self._db.list_knowledge(),
                    self._db.recent_messages(user.id, content.number("history_messages")),
                )
                answer = await self._ai.answer(content, notes, history, message.text)
                self._questions_today[today] = used + 1
            except (AIError, DatabaseError) as error:
                log.error("No AI answer: %s", error)
                await self.send(message, content.text("ai_down_text"))
                if isinstance(error, AIError) and error.needs_owner:
                    await self._alert_about_ai(error)
                return
            # The AI never sees a real link, but it must not be able to make one up either.
            if has_invite_link(answer) or payment_details_in(answer, self._config.base_url):
                answer = CANNOT_SHARE
            await self.send(message, answer)
            try:
                await self._db.save_exchange(user.id, message.text, answer)
            except DatabaseError as error:
                log.error("Could not save the chat: %s", error)

    async def _alert_about_ai(self, error: AIError) -> None:
        if time.monotonic() - self._last_ai_alert > 60 * 60:
            self._last_ai_alert = time.monotonic()
            await self.alert_owner(
                f"The AI is not working: {error}. Check GEMINI_API_KEY on Railway "
                "and the Gemini model on the admin page (/admin)."
            )

    async def _forward_to_owner(self, message: Message, text: str | None) -> None:
        content = await self._content.get()
        user = message.from_user
        name = " ".join(user.full_name.split()) + (f" (@{user.username})" if user.username else "")
        header = HELP_HEADER.format(id=user.id, name=name)
        try:
            if not self._config.owner_id:
                raise TelegramError("OWNER_TELEGRAM_ID is not set")
            if text:
                for part in split_message(text, MessageLimit.MAX_TEXT_LENGTH - len(header)):
                    await message.get_bot().send_message(self._config.owner_id, header + part)
            elif (
                message.photo or message.document or message.video or message.voice or message.audio
            ):
                caption = header + (message.caption or "")
                await message.copy(
                    self._config.owner_id, caption=caption[: MessageLimit.CAPTION_LENGTH]
                )
            else:
                self._waiting_for_help.add(user.id)
                await self.send(
                    message, "Please send text, a photo, a video, a file or a voice note."
                )
                return
        except TelegramError as error:
            log.error("Could not forward a help request: %s", error)
            await self.send(
                message, "Sorry, I could not reach the teacher. Please try again later."
            )
            return
        await self.send(message, content.text("help_sent"))

    async def _answer_student(self, message: Message) -> bool:
        """Sends the owner's reply to the student. False if it was not a help request."""
        original = message.reply_to_message
        if not original.from_user or original.from_user.id != message.get_bot().id:
            return False
        match = _HELP_REQUEST.match(original.text or original.caption or "")
        if not match:
            return False
        if found := payment_details_in(
            message.text or message.caption or "", self._config.base_url
        ):
            await message.reply_text(
                f"Not sent: your reply contains {found}. "
                "Telegram does not allow bots to take payment for a course."
            )
            return True
        try:
            await message.copy(int(match.group(1)))
        except TelegramError as error:
            await message.reply_text(f"Not sent: {error}")
            return True
        await message.reply_text("Sent to the student.")
        return True

    # --- owner commands -----------------------------------------------------------------

    async def admin_command(self, update: Update, _) -> None:
        if self._admin_auth is None:
            await update.message.reply_text("Set SUPABASE_SECRET_KEY first.")
            return
        # The token is after "#", which browsers never send to servers or write in logs.
        link = f"{self._config.base_url}/admin/login#{self._admin_auth.new_login_token()}"
        await update.message.reply_text(
            f"Open this link to change the price, texts and course notes:\n{link}\n\n"
            "It works once, for 10 minutes. Do not share it.",
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )

    async def stats_command(self, update: Update, _) -> None:
        students, paid = await asyncio.gather(
            self._db.count_students(), self._db.list_payments("paid")
        )
        total = format_rupees(sum(row["amount"] for row in paid))
        joined = sum(1 for row in paid if row["joined_telegram_id"])
        await update.message.reply_text(
            f"Students who used the bot: {students}\nPayments: {len(paid)}\n"
            f"Joined the channel: {joined}\nTotal amount: {total}"
        )

    async def addfaq_command(self, update: Update, _) -> None:
        body = update.message.text.partition(" ")[2].strip()
        separator = "|" if "|" in body else "\n"
        question, _, answer = (part.strip() for part in body.partition(separator))
        if not question or not answer:
            await update.message.reply_text(
                "Write it like this:\n/addfaq Is there a certificate? | No, there is no certificate."
            )
            return
        if found := payment_details_in(f"{question}\n{answer}", self._config.base_url):
            await update.message.reply_text(f"Not added: it contains {found}.")
            return
        await self._db.add_knowledge(question, answer, "General")
        await update.message.reply_text("Added. The bot uses it from now on. Edit it in /admin.")

    async def resend_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if len(context.args) != 1:
            await update.message.reply_text("Write it like this:\n/resend pay_ABC123")
            return
        await update.message.reply_text(await self.access.resend(context.args[0]))

    async def remove_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if len(context.args) != 1:
            await update.message.reply_text("Write it like this:\n/remove pay_ABC123")
            return
        await update.message.reply_text(await self.access.remove(context.args[0]))

    async def export_command(self, update: Update, _) -> None:
        rows = await self._db.list_payments()
        await update.message.reply_document(
            payments_csv(rows),
            filename=f"payments-{datetime.now(INDIA):%Y-%m-%d}.csv",
            caption=f"{len(rows)} rows. It contains personal data, so keep it private.",
        )

    async def check_command(self, update: Update, _) -> None:
        await update.message.reply_text("Checking, this takes a few seconds...")
        await update.message.reply_text("\n".join(await self.check_services()))

    async def check_services(self) -> list[str]:
        """One line per service, in words the owner can act on."""

        async def database() -> str:
            await self._db.count_students()
            await self._db.load_settings()
            return f"{len(await self._db.list_knowledge())} course notes"

        async def gemini() -> str:
            await self._ai.check(await self._content.get())
            return "answers"

        async def razorpay() -> str:
            await self._razorpay.check()
            if not self._config.razorpay_webhook_secret:
                raise RazorpayError("RAZORPAY_WEBHOOK_SECRET is not set")
            test = self._config.razorpay_key_id.startswith("rzp_test_")
            return "TEST mode, no real money" if test else "LIVE mode, real money"

        async def channel() -> str:
            if not self._config.channel_id:
                raise TelegramError("CHANNEL_ID is not set")
            member = await self.api.get_chat_member(self._config.channel_id, self.api.id)
            if member.status != ChatMemberStatus.ADMINISTRATOR:
                raise TelegramError("make this bot an admin of the channel")
            if not member.can_invite_users:
                raise TelegramError("turn on the admin permission to invite users")
            if not member.can_restrict_members:
                raise TelegramError("turn on the admin permission to ban users")
            return "the bot can invite and remove members"

        async def line(name: str, check) -> str:
            try:
                return f"✅ {name}: {await check()}"
            except (DatabaseError, AIError, RazorpayError, TelegramError) as error:
                return f"❌ {name}: {error}"

        lines = await asyncio.gather(
            line("Database", database),
            line("AI", gemini),
            line("Payments", razorpay),
            line("Channel", channel),
        )
        return [*lines, f"🌐 Website: {self._config.base_url}"]

    # --- channel events --------------------------------------------------------------------

    async def member_changed(self, update: Update, _) -> None:
        change = update.chat_member
        if self._config.channel_id not in (str(change.chat.id), f"@{change.chat.username}"):
            return
        outside = (ChatMemberStatus.LEFT, ChatMemberStatus.BANNED)
        joined = (
            change.old_chat_member.status in outside
            and change.new_chat_member.status == ChatMemberStatus.MEMBER
        )
        if joined and change.invite_link:
            await self._record_join(
                change.invite_link.invite_link,
                change.invite_link.name,
                change.new_chat_member.user.id,
            )

    async def _record_join(self, link: str, name: str | None, telegram_id: int) -> None:
        for wait in (2, 10, 30, None):
            try:
                await self.access.member_joined(link, name, telegram_id)
                return
            except DatabaseError as error:
                log.error("Could not record a join: %s", error)
                if wait is None:
                    await self.alert_owner(
                        f"Telegram ID {telegram_id} joined with the link of payment {name}, "
                        "but I could not save that. Please note it down for /remove."
                    )
                    return
                await asyncio.sleep(wait)

    async def bot_added(self, update: Update, _) -> None:
        """Tells the owner the channel's ID, which is hard to find otherwise."""
        change = update.my_chat_member
        if change.chat.type != "channel" or not self._config.owner_id:
            return
        if change.new_chat_member.status != ChatMemberStatus.ADMINISTRATOR:
            return
        if self._config.channel_id == str(change.chat.id):
            return
        if change.from_user.id != self._config.owner_id:
            return
        try:
            await self.api.send_message(
                self._config.owner_id,
                f"I am now an admin of the channel '{change.chat.title}'.\n"
                f"Its ID, for the CHANNEL_ID setting, is:\n{change.chat.id}",
            )
        except TelegramError as error:
            log.error("Could not send the channel ID: %s", error)
