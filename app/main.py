"""The website and the bot in one service, for hosts such as Railway.

For Streamlit, the start file is streamlit_app.py instead.
"""

import logging
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import admin, web
from .config import load_config, setup_logging
from .content import format_rupees
from .db import DatabaseError, india_time
from .services import Services, build_services, running

log = logging.getLogger(__name__)
HERE = Path(__file__).parent


def create_app(services: Services) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        async with running(services):
            yield

    templates = Jinja2Templates(HERE / "templates")
    templates.env.filters["rupees"] = format_rupees
    templates.env.filters["india_time"] = india_time

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.services = services
    app.state.templates = templates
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
