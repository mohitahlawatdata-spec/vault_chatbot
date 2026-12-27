"""Settings that come from environment variables: keys, tokens and addresses.

Everything the owner may want to change day to day (price, texts, limits)
lives in the database instead. See content.py.
"""

import hashlib
import hmac
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"

REQUIRED = (
    "TELEGRAM_BOT_TOKEN",
    "CHANNEL_ID",
    "OWNER_TELEGRAM_ID",
    "GEMINI_API_KEY",
    "SUPABASE_URL",
    "SUPABASE_SECRET_KEY",
    "RAZORPAY_KEY_ID",
    "RAZORPAY_KEY_SECRET",
)


@dataclass(frozen=True)
class Config:
    bot_token: str = field(default="", repr=False)
    channel_id: str = ""
    owner_id: int = 0
    gemini_key: str = field(default="", repr=False)
    gemini_model: str = DEFAULT_GEMINI_MODEL
    supabase_url: str = ""
    supabase_key: str = field(default="", repr=False)
    razorpay_key_id: str = ""
    razorpay_key_secret: str = field(default="", repr=False)
    razorpay_webhook_secret: str = field(default="", repr=False)
    base_url: str = "http://localhost:8000"
    port: int = 8000
    admin_path: str = "/admin/login#{token}"
    missing: tuple[str, ...] = ()

    @property
    def secure_cookies(self) -> bool:
        return self.base_url.startswith("https://")

    @property
    def payments_ready(self) -> bool:
        return bool(self.razorpay_key_id and self.razorpay_key_secret)

    def derive_key(self, purpose: str) -> bytes:
        """A separate signing key per purpose, so no extra secret has to be set up."""
        root = self.supabase_key or self.bot_token
        if not root:
            raise RuntimeError("No secret is configured yet")
        return hmac.new(root.encode(), purpose.encode(), hashlib.sha256).digest()


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        name, separator, value = line.partition("=")
        if separator and not name.lstrip().startswith("#"):
            os.environ.setdefault(name.strip(), value.strip())


def load_config() -> Config:
    _load_dotenv(Path(".env"))

    def read(name: str) -> str:
        # Pasted values often bring along spaces or quotation marks.
        return os.environ.get(name, "").strip().strip("\"'").strip()

    problems = [name for name in REQUIRED if not read(name)]

    owner = read("OWNER_TELEGRAM_ID")
    if owner and not owner.isdigit():
        problems.append("OWNER_TELEGRAM_ID (it must be a number)")
        owner = ""

    base_url = read("BASE_URL")
    if not base_url and read("RAILWAY_PUBLIC_DOMAIN"):
        base_url = read("RAILWAY_PUBLIC_DOMAIN")
    if base_url and "://" not in base_url:
        base_url = "https://" + base_url

    supabase_url = read("SUPABASE_URL").rstrip("/").removesuffix("/rest/v1")

    return Config(
        bot_token=read("TELEGRAM_BOT_TOKEN"),
        channel_id=read("CHANNEL_ID"),
        owner_id=int(owner or 0),
        gemini_key=read("GEMINI_API_KEY"),
        gemini_model=read("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL,
        supabase_url=supabase_url,
        supabase_key=read("SUPABASE_SECRET_KEY"),
        razorpay_key_id=read("RAZORPAY_KEY_ID"),
        razorpay_key_secret=read("RAZORPAY_KEY_SECRET"),
        razorpay_webhook_secret=read("RAZORPAY_WEBHOOK_SECRET"),
        base_url=(base_url or "http://localhost:8000").rstrip("/"),
        port=int(read("PORT") or 8000),
        missing=tuple(problems),
    )


class RedactingFormatter(logging.Formatter):
    """Replaces any secret value that would otherwise end up in the logs."""

    def __init__(self, secrets: list[str]):
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")
        self._secrets = [secret for secret in secrets if secret]

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        for secret in self._secrets:
            text = text.replace(secret, "[hidden]")
        return text


def setup_logging(config: Config) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(
        RedactingFormatter(
            [
                config.bot_token,
                config.gemini_key,
                config.supabase_key,
                config.razorpay_key_secret,
                config.razorpay_webhook_secret,
            ]
        )
    )
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    # httpx logs full addresses, and Telegram addresses contain the bot token.
    logging.getLogger("httpx").setLevel(logging.WARNING)
