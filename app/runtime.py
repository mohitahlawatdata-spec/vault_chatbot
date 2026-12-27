"""Runs the bot in the background of a Streamlit app.

Streamlit runs its script again for every visitor and every click, but Telegram allows
only one copy of a bot. So the bot lives in one background thread of the process, and
every page uses that one.
"""

import asyncio
import logging
import sys
import threading
from collections.abc import Coroutine

from .config import Config, setup_logging
from .services import Services, build_services, running

log = logging.getLogger(__name__)

# Kept in "sys" because Streamlit loads this file again when the code changes, and
# the old bot has to be found and stopped then.
_shared = sys.__dict__.setdefault("_course_bot", {"lock": threading.Lock(), "runtime": None})


class Runtime:
    def __init__(self, config: Config, build=build_services):
        self.config = config
        self._build = build
        self._loop = asyncio.new_event_loop()
        self._started = threading.Event()
        self._stop: asyncio.Event | None = None
        self._error: BaseException | None = None
        self.services: Services | None = None
        self._thread = threading.Thread(target=self._run, name="course-bot", daemon=True)
        self._thread.start()
        self._started.wait(30)
        if self.services is None:
            raise RuntimeError("The background service did not start") from self._error

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._main())
        except BaseException as error:
            self._error = error
            log.exception("The background service stopped")
        finally:
            self._started.set()
            self._loop.close()

    async def _main(self) -> None:
        self._stop = asyncio.Event()
        services = self._build(self.config)
        async with running(services):
            self.services = services
            self._started.set()
            await self._stop.wait()

    @property
    def alive(self) -> bool:
        return self._thread.is_alive()

    def call(self, work: Coroutine):
        """Runs async work in the background thread and waits for its result."""
        return asyncio.run_coroutine_threadsafe(work, self._loop).result(60)

    def stop(self) -> None:
        if self.alive and self._stop:
            self._loop.call_soon_threadsafe(self._stop.set)
            self._thread.join(30)


def get_runtime(config: Config) -> Runtime:
    """The one running service. It restarts by itself when a key or setting changed."""
    with _shared["lock"]:
        current = _shared["runtime"]
        if current and current.alive and current.config == config:
            return current
        if current:
            log.info("Restarting the bot with the new settings")
            current.stop()
            _shared["runtime"] = None
        setup_logging(config)
        _shared["runtime"] = Runtime(config)
        return _shared["runtime"]
