"""Starts the website and the bot together in one service."""

import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from telegram.request import BaseRequest

from . import admin, web
from .ai import Gemini
from .bot import INDIA, CourseBot
from .config import Config, load_config, setup_logging
from .content import ContentStore, format_rupees
from .db import Database, DatabaseError, parse_time
from .payments import Access, Razorpay, maintenance_loop
from .security import AdminAuth, OrderTokens

log = logging.getLogger(__name__)
HERE = Path(__file__).parent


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
    templates: Jinja2Templates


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

    templates = Jinja2Templates(HERE / "templates")
    templates.env.filters["rupees"] = format_rupees
    templates.env.filters["india_time"] = lambda value: (
        (parse_time(value) if isinstance(value, str) else value)
        .astimezone(INDIA)
        .strftime("%d %b %Y, %I:%M %p")
    )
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
        templates=templates,
    )


def create_app(services: Services) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if services.config.missing:
            log.warning("Still missing in the settings: %s", ", ".join(services.config.missing))
        jobs = [asyncio.create_task(services.bot.run())]
        if services.db.configured:
            jobs.append(
                asyncio.create_task(
                    maintenance_loop(services.db, services.content, services.access)
                )
            )
        yield
        for job in jobs:
            job.cancel()
        for result in await asyncio.gather(*jobs, return_exceptions=True):
            if isinstance(result, Exception):
                log.error("A background job had stopped", exc_info=result)
        await services.access.finish_background_work()
        await services.bot.stop()
        for client in (services.db, services.ai, services.razorpay):
            await client.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.services = services
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    app.include_router(web.router)
    app.include_router(admin.router)
    app.add_exception_handler(admin.NotLoggedIn, admin.not_logged_in)
    app.add_exception_handler(DatabaseError, admin.database_problem)

    @app.middleware("http")
    async def safety_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        private = request.url.path.startswith(("/success", "/admin", "/recover"))
        # Private pages must not be kept by browsers or leak their address to other sites.
        response.headers["Referrer-Policy"] = (
            "no-referrer" if private else "strict-origin-when-cross-origin"
        )
        if private:
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Robots-Tag"] = "noindex"
        return response

    return app


def main() -> None:
    config = load_config()
    setup_logging(config)
    app = create_app(build_services(config))
    log.info("The website is at %s", config.base_url)
    # The access log is off because private page addresses contain a token.
    uvicorn.run(app, host="0.0.0.0", port=config.port, access_log=False, log_config=None)


if __name__ == "__main__":
    main()
