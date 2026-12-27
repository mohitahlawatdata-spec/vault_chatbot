"""Connects the parts, and starts and stops the bot and the background work."""

import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx
from telegram.request import BaseRequest

from .ai import Gemini
from .bot import CourseBot
from .config import Config
from .content import ContentStore
from .db import Database
from .payments import Access, Razorpay, maintenance_loop
from .security import AdminAuth, OrderTokens

log = logging.getLogger(__name__)


@dataclass
class Services:
    config: Config
    db: Database
    content: ContentStore
    ai: Gemini
    razorpay: Razorpay
    access: Access
    bot: CourseBot
    order_tokens: OrderTokens | None
    admin_auth: AdminAuth | None


def build_services(
    config: Config,
    transport: httpx.AsyncBaseTransport | None = None,
    telegram_request: BaseRequest | None = None,
) -> Services:
    """Connects the parts. Tests pass stand-ins for the outside services."""
    has_secret = bool(config.supabase_key or config.bot_token)
    db = Database(config.supabase_url, config.supabase_key, transport)
    content = ContentStore(db)
    ai = Gemini(config.gemini_key, config.gemini_model, transport)
    razorpay = Razorpay(
        config.razorpay_key_id,
        config.razorpay_key_secret,
        config.razorpay_webhook_secret,
        transport,
    )
    admin_auth = AdminAuth(config.derive_key("admin session")) if has_secret else None
    bot = CourseBot(config, db, content, ai, razorpay, admin_auth, telegram_request)
    access = Access(db, content, razorpay, config.channel_id, lambda: bot.api, bot.alert_owner)
    bot.access = access

    return Services(
        config=config,
        db=db,
        content=content,
        ai=ai,
        razorpay=razorpay,
        access=access,
        bot=bot,
        order_tokens=OrderTokens(config.derive_key("order page")) if has_secret else None,
        admin_auth=admin_auth,
    )


@asynccontextmanager
async def running(services: Services):
    """Runs the bot and the background work while the block is active."""
    if services.config.missing:
        log.warning("Still missing in the settings: %s", ", ".join(services.config.missing))
    jobs = [asyncio.create_task(services.bot.run())]
    if services.db.configured:
        jobs.append(
            asyncio.create_task(maintenance_loop(services.db, services.content, services.access))
        )
    try:
        yield
    finally:
        for job in jobs:
            job.cancel()
        for result in await asyncio.gather(*jobs, return_exceptions=True):
            if isinstance(result, Exception):
                log.error("A background job had stopped", exc_info=result)
        await services.access.finish_background_work()
        await services.bot.stop()
        for client in (services.db, services.ai, services.razorpay):
            await client.close()
