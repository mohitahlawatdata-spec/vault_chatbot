"""Test set-up.

The database is real: Postgres plus PostgREST, the program behind Supabase's API,
loaded with sql/schema.sql. Telegram, Razorpay and Gemini are stand-ins from fakes.py.
Needs TEST_DATABASE_URL (an empty test database) and POSTGREST_BIN (path to postgrest).
"""

import os
import re
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from app import shop
from app.config import Config
from app.main import create_app
from app.services import build_services

from .fakes import OWNER, FakeInternet, FakeTelegram

SQL = Path(__file__).parent.parent / "sql"
POSTGREST = "http://127.0.0.1:3999"


def run_sql(sql: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["psql", os.environ["TEST_DATABASE_URL"], "-qtA", "-v", "ON_ERROR_STOP=1"],
        input=sql, text=True, capture_output=True, check=check,
    )  # fmt: skip


@pytest.fixture(scope="session")
def database():
    if not os.environ.get("TEST_DATABASE_URL") or not os.environ.get("POSTGREST_BIN"):
        pytest.skip("Set TEST_DATABASE_URL and POSTGREST_BIN to run these tests")
    # The three roles exist in every Supabase project.
    for role in ("anon", "authenticated", "service_role bypassrls"):
        run_sql(f"create role {role} nologin;", check=False)
    run_sql("grant usage on schema public to anon, authenticated, service_role;")
    schema = (SQL / "schema.sql").read_text()
    run_sql(schema)
    run_sql(schema)  # The guide says it is safe to run twice.
    process = subprocess.Popen(
        [os.environ["POSTGREST_BIN"]],
        env={
            **os.environ,
            "PGRST_DB_URI": os.environ["TEST_DATABASE_URL"],
            "PGRST_DB_SCHEMAS": "public",
            "PGRST_DB_ANON_ROLE": "service_role",
            "PGRST_DB_MAX_ROWS": "1000",
            "PGRST_SERVER_PORT": POSTGREST.rpartition(":")[2],
        },
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(100):
        try:
            if httpx.get(f"{POSTGREST}/settings").status_code == 200:
                break
        except httpx.HTTPError:
            pass
        time.sleep(0.1)
    yield run_sql
    process.terminate()
    process.wait()


@pytest.fixture
def clean_database(database):
    database(
        "truncate knowledge, students, messages, payments, settings restart identity cascade;"
        + (SQL / "sample_content.sql").read_text()
    )
    return database


@pytest.fixture
def config():
    return Config(
        bot_token="123:TEST-TOKEN",
        channel_id="-1001",
        owner_id=OWNER,
        gemini_key="gemini-key",
        supabase_url="https://db.test",
        supabase_key="sb_secret_test",
        razorpay_key_id="rzp_test_key",
        razorpay_key_secret="key-secret",
        razorpay_webhook_secret="hook-secret",
        base_url="https://course.test",
    )


@pytest.fixture
def world(clean_database, config):
    """The whole service running, with the bot polling a stand-in Telegram."""
    for limit in (shop.order_limit, shop.recover_limit, shop.razorpay_check_limit):
        limit._hits.clear()
    internet = FakeInternet(POSTGREST)
    telegram = FakeTelegram()
    services = build_services(config, internet, telegram)
    with TestClient(create_app(services), base_url=config.base_url) as client:
        telegram.wait_until(lambda: telegram.calls("getUpdates"))
        yield SimpleNamespace(
            http=client,
            tg=telegram,
            razorpay=internet.razorpay,
            gemini=internet.gemini,
            internet=internet,
            services=services,
            sql=lambda query: clean_database(query).stdout.strip(),
            run=client.portal.call,
        )


@pytest.fixture
def admin(world):
    """Logs in the way the owner does. Returns a function that submits admin forms."""
    world.tg.say(OWNER, "/admin")
    text = world.tg.next_reply(OWNER)
    token = re.search(r"/admin/login#(\S+)", text).group(1)
    page = world.http.post("/admin/login", data={"token": token})
    assert page.status_code == 200
    form_token = re.search(r'name="form_token" value="([^"]+)"', page.text).group(1)

    def submit(path, **fields):
        return world.http.post(path, data={"form_token": form_token, **fields})

    return submit
