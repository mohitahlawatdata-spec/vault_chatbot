"""Everything the owner can change without touching code.

Each setting below appears on the admin page. Its starting value is used until
the owner saves a different one, which is then stored in the "settings" table.
To add a new editable setting, add one line here and use it where it is needed.
"""

import logging
import re
import time
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

from .db import Database, DatabaseError

log = logging.getLogger(__name__)

CACHE_SECONDS = 30
MIN_PRICE, MAX_PRICE = 1, 500_000  # rupees; Razorpay's limits for one payment


@dataclass(frozen=True)
class Setting:
    key: str
    label: str
    default: str
    kind: str = "text"  # text, long, whole, money, yesno, color or email
    help: str = ""
    low: int = 0
    high: int = 0


@dataclass(frozen=True)
class Group:
    key: str
    title: str
    intro: str
    settings: tuple[Setting, ...]
    in_telegram: bool = False  # These texts are sent by the bot, so payment details are refused.


GROUPS = (
    Group(
        "sales",
        "Price and sales",
        "A new price applies to the next student who presses Pay. "
        "Anyone who is already paying finishes at the price they saw.",
        (
            Setting("price", "Price in rupees", "499", "money"),
            Setting("sales_open", "Accept new payments", "yes", "yesno"),
            Setting(
                "sales_closed_text",
                "Message while payments are off",
                "New admissions are closed right now. Please check back soon.",
            ),
        ),
    ),
    Group(
        "page",
        "Course page",
        "The text on your website.",
        (
            Setting("business_name", "Your name or business name", "My Course"),
            Setting("course_name", "Course name", "Budgeting Basics (sample course)"),
            Setting("headline", "Headline", "Take control of your money in 4 weeks"),
            Setting(
                "course_intro",
                "Introduction",
                "Short video lessons and notes in simple Hindi, made for students and "
                "first-time earners. Learn at your own pace in a private Telegram channel.",
                "long",
            ),
            Setting(
                "course_points",
                "What the student gets",
                "12 recorded video lessons, about 15 minutes each\n"
                "PDF notes for every lesson\n"
                "A ready-to-use monthly budget sheet\n"
                "Doubts answered by the teacher",
                "long",
                "One point per line. The bot's /courses command shows these too.",
            ),
            Setting("pay_button", "Pay button text", "Pay {price} and join"),
            Setting(
                "success_text",
                "Message after payment",
                "Welcome! Open the link below in Telegram to join your private channel.",
                "long",
            ),
            Setting("accent_color", "Main colour", "#0b6b50", "color"),
        ),
    ),
    Group(
        "access",
        "Channel access",
        "Each payment gives one link for one person.",
        (
            Setting(
                "link_valid_days",
                "Days before an unused link expires",
                "7",
                "whole",
                "Only affects links made from now on.",
                1,
                365,
            ),
        ),
    ),
    Group(
        "bot",
        "Bot messages",
        "What the bot says in Telegram. Do not write prices, payment links or UPI IDs here. "
        "The bot always adds a short notice that it is an AI and how long chats are kept.",
        (
            Setting(
                "welcome_text",
                "/start message",
                "Namaste! I can answer your questions about {course_name}. "
                "Just type your question in English, Hindi or Hinglish.\n\n"
                "/courses - what the course contains\n"
                "/faq - common questions\n"
                "/help - talk to the teacher",
                "long",
            ),
            Setting("courses_text", "/courses message", "{course_name}\n\n{course_points}", "long"),
            Setting(
                "help_prompt",
                "Reply to /help",
                "Please type your question now, or send a screenshot. "
                "Your next message goes to the teacher.",
                "long",
            ),
            Setting(
                "help_sent",
                "After a question is sent to you",
                "Sent to the teacher. The reply will come here.",
                "long",
            ),
            Setting(
                "limit_text",
                "When the daily AI limit is reached",
                "You have reached today's limit of {daily_ai_limit} questions. "
                "Please come back tomorrow, or send /help to reach the teacher.",
                "long",
            ),
            Setting(
                "ai_down_text",
                "When the AI cannot answer",
                "Sorry, I cannot answer right now. Please try again in a few minutes, "
                "or send /help to reach the teacher.",
                "long",
            ),
        ),
        in_telegram=True,
    ),
    Group(
        "ai",
        "AI answers",
        "The AI only answers from your course notes. "
        "It can never confirm payments, give links or offer discounts, whatever you write here.",
        (
            Setting("ai_enabled", "AI answers are on", "yes", "yesno"),
            Setting(
                "ai_style",
                "How the AI should talk",
                "Be warm and encouraging. Keep answers to 2 to 4 short sentences.",
                "long",
            ),
            Setting(
                "daily_ai_limit", "AI questions per student per day", "30", "whole", "", 1, 500
            ),
            Setting(
                "history_messages",
                "Earlier messages the AI remembers",
                "6",
                "whole",
                "More messages use more of your free AI limit.",
                0,
                30,
            ),
            Setting(
                "ai_model",
                "Gemini model",
                "",
                "text",
                "Leave empty to use the usual one. Change it if Google retires the current model.",
            ),
            Setting(
                "retention_days",
                "Days to keep chats",
                "90",
                "whole",
                "Older chats are deleted every day. The bot and the privacy page show this number.",
                1,
                365,
            ),
        ),
        in_telegram=True,
    ),
    Group(
        "policies",
        "Contact and policy pages",
        "Start a line with # for a heading and with - for a list item. "
        "These are samples: replace them with your own rules before you go live.",
        (
            Setting("contact_email", "Contact email", "", "email"),
            Setting("contact_phone", "Contact phone", ""),
            Setting(
                "contact_text",
                "Contact page",
                "Write to us about the course, your payment or your channel link. "
                "Please include your payment ID, which starts with pay_.\n\n"
                "We usually reply within 1 working day.",
                "long",
            ),
            Setting(
                "terms_text",
                "Terms page",
                "# What you are buying\n"
                "You get personal access to the private Telegram channel of {course_name}. "
                "The price is {price}, paid once.\n\n"
                "# Your access\n"
                "- One payment gives access to one person.\n"
                "- Your joining link works once and expires after {link_valid_days} days if unused.\n"
                "- Please do not record, copy or share the lessons.\n\n"
                "# If the rules are broken\n"
                "We may remove anyone who shares the lessons or their access.",
                "long",
            ),
            Setting(
                "privacy_text",
                "Privacy page",
                "# What we store\n"
                "- When you pay: your name, email, phone number, payment ID and amount.\n"
                "- When you use our Telegram bot: your Telegram ID, name, username and chats.\n"
                "- When you join the channel: the Telegram ID that joined.\n\n"
                "# Why we store it\n"
                "To give you access, answer your questions and handle refunds.\n\n"
                "# Who processes it\n"
                "- Razorpay handles payments. We never see your UPI PIN or card details.\n"
                "- Google Gemini writes the bot's answers. Google may use these chats to improve "
                "its products, so please do not share personal or payment details with the bot.\n"
                "- Supabase stores our database, and our hosting provider runs the website and the bot.\n\n"
                "# How long we keep it\n"
                "Bot chats are deleted after {retention_days} days, or at once if you send "
                "/deletemydata to the bot. Questions you send with /help also reach the teacher's "
                "own Telegram chat. We keep payment records for as long as the law requires.\n\n"
                "# Your choices\n"
                "Contact us to see, correct or delete your data.",
                "long",
            ),
            Setting(
                "refund_text",
                "Refund page",
                "# Refunds\n"
                "Contact us within 7 days of payment if you want a refund. "
                "Please include your payment ID.\n\n"
                "Approved refunds go back to the account you paid from, usually within "
                "5 to 7 working days. Your channel access ends when the refund is made.\n\n"
                "# Paid twice or got no link?\n"
                "Contact us and we will fix it or return the extra payment.",
                "long",
            ),
        ),
    ),
)

SETTINGS = {setting.key: setting for group in GROUPS for setting in group.settings}

# Words in {curly brackets} that are replaced with the current value.
PLACEHOLDERS = (
    "price",
    "business_name",
    "course_name",
    "course_points",
    "daily_ai_limit",
    "link_valid_days",
    "retention_days",
)
_PLACEHOLDER = re.compile(r"\{(\w+)\}")

_PAYMENT_LINK = re.compile(
    r"upi://|razorpay\.\w+|\brzp\.io|paytm\.\w+|phonepe\.\w+|\bphon\.pe|gpay\.\w+"
    r"|pay\.google\.\w+|instamojo\.\w+|cashfree\.\w+|paypal\.\w+|stripe\.com",
    re.IGNORECASE,
)
# name@bank with no dot after it, which is a UPI ID and not an email address.
_UPI_ID = re.compile(r"(?<![\w.\-])[\w.\-]{2,}@[a-z][a-z0-9]+\b(?!\.\w)", re.IGNORECASE)
_INVITE_LINK = re.compile(r"(?:t|telegram)\.(?:me|dog)/(?:\+|joinchat)", re.IGNORECASE)


def payment_details_in(text: str, base_url: str) -> str | None:
    """Names the payment detail found in a text that is about to go to Telegram."""
    if _PAYMENT_LINK.search(text):
        return "a payment link"
    if _UPI_ID.search(text):
        return "a UPI ID"
    if (host := urlsplit(base_url).netloc) and host.lower() in text.lower():
        return "a link to your payment website"
    return None


def has_invite_link(text: str) -> bool:
    return bool(_INVITE_LINK.search(text))


def format_rupees(paise: int) -> str:
    """49900 becomes ₹499 and 12345650 becomes ₹1,23,456.50."""
    rupees, rest = divmod(paise, 100)
    digits = str(rupees)
    head, tail = digits[:-3], digits[-3:]
    while head:
        tail = head[-2:] + "," + tail
        head = head[:-2]
    return f"₹{tail}" + (f".{rest:02d}" if rest else "")


def check_value(setting: Setting, raw: str) -> str:
    """Returns the cleaned value, or raises ValueError with a message for the owner."""
    value = raw.replace("\r\n", "\n").strip()
    if setting.kind == "yesno":
        return "yes" if value == "yes" else "no"
    if not value:
        return setting.default
    if setting.kind == "money":
        try:
            amount = Decimal(value.replace(",", "").removeprefix("₹").strip())
        except InvalidOperation:
            raise ValueError("Write only a number, for example 499.") from None
        if not amount.is_finite() or not MIN_PRICE <= amount <= MAX_PRICE:
            raise ValueError(f"The price must be between {MIN_PRICE} and {MAX_PRICE} rupees.")
        if amount != round(amount, 2):
            raise ValueError("Use at most 2 digits after the point.")
        return f"{amount.normalize():f}"
    if setting.kind == "whole":
        if not re.fullmatch(r"[0-9]{1,6}", value) or not setting.low <= int(value) <= setting.high:
            raise ValueError(f"Write a whole number from {setting.low} to {setting.high}.")
        return str(int(value))
    if setting.kind == "color":
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            raise ValueError("Pick a colour, for example #0b6b50.")
        return value.lower()
    if setting.kind == "email":
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise ValueError("Write a full email address.")
        return value
    limit = 10_000 if setting.kind == "long" else 200
    if len(value) > limit:
        raise ValueError(f"Keep this under {limit} characters.")
    return value


def check_group(group: Group, form: dict[str, str], base_url: str) -> tuple[dict, dict]:
    """Checks one form from the admin page. Returns (clean values, errors by key)."""
    values, errors = {}, {}
    for setting in group.settings:
        try:
            value = check_value(setting, form.get(setting.key, ""))
            for name in _PLACEHOLDER.findall(value):
                if name not in PLACEHOLDERS:
                    raise ValueError(f"{{{name}}} is not a known word. Check the spelling.")
            if group.in_telegram or setting.key in PLACEHOLDERS:
                if found := payment_details_in(value, base_url):
                    raise ValueError(
                        f"This contains {found}. Telegram does not allow that in the bot."
                    )
                if "{price}" in value:
                    raise ValueError("The price cannot be shown in Telegram.")
            if setting.key == "ai_model" and value and not re.fullmatch(r"[\w.\-]+", value):
                raise ValueError("Write only the model name, for example gemini-3.5-flash-lite.")
            values[setting.key] = value
        except ValueError as error:
            errors[setting.key] = str(error)
    return values, errors


class Content:
    """The current value of every setting."""

    def __init__(self, saved: dict[str, str], loaded: bool):
        # False means the price is not known for sure, so nothing may be sold.
        self.loaded = loaded
        self.values = {}
        for key, setting in SETTINGS.items():
            try:
                self.values[key] = check_value(setting, saved.get(key, setting.default))
            except ValueError:  # Edited by hand in Supabase and not valid.
                log.error("The saved value of '%s' is not valid, using the starting value", key)
                self.values[key] = setting.default
                if key == "price":
                    self.loaded = False

    @property
    def price_paise(self) -> int:
        return int(Decimal(self.values["price"]) * 100)

    @property
    def price(self) -> str:
        return format_rupees(self.price_paise)

    def number(self, key: str) -> int:
        return int(self.values[key])

    def is_on(self, key: str) -> bool:
        return self.values[key] == "yes"

    def lines(self, key: str) -> list[str]:
        return [line.strip() for line in self.values[key].splitlines() if line.strip()]

    def text(self, key: str) -> str:
        """The text with its {placeholders} filled in."""

        def fill(match: re.Match) -> str:
            name = match.group(1)
            if name == "price":
                return self.price
            if name == "course_points":
                return "\n".join(f"• {line}" for line in self.lines(name))
            return self.values[name] if name in PLACEHOLDERS else match.group(0)

        return _PLACEHOLDER.sub(fill, self.values[key])

    @property
    def bot_notice(self) -> str:
        """Always sent with /start. Fixed here because the bot must never hide these facts."""
        return (
            "I am an AI assistant, so I can make mistakes. "
            f"Chats are saved for {self.values['retention_days']} days and then deleted; "
            "send /deletemydata to delete yours at any time. "
            "Please do not share personal, payment or password details here."
        )


class ContentStore:
    """Reads settings from the database and remembers them for a few seconds."""

    def __init__(self, db: Database):
        self._db = db
        self._content = Content({}, loaded=False)
        self._read_at = float("-inf")

    async def fresh(self) -> Content:
        """Straight from the database. Raises DatabaseError when it cannot be read."""
        self._content = Content(await self._db.load_settings(), loaded=True)
        self._read_at = time.monotonic()
        return self._content

    async def get(self) -> Content:
        if time.monotonic() - self._read_at < CACHE_SECONDS:
            return self._content
        try:
            return await self.fresh()
        except DatabaseError:
            return self._content

    async def save(self, values: dict[str, str]) -> None:
        # A value equal to the starting value is not stored, so clearing a box restores it.
        changed = {key: value for key, value in values.items() if value != SETTINGS[key].default}
        restored = [key for key in values if key not in changed]
        if changed:
            await self._db.save_settings(changed)
        if restored:
            await self._db.delete_settings(restored)
        await self.fresh()
