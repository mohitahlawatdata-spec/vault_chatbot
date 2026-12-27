"""The same service inside Streamlit: pages, one background bot, and no webhook."""

import functools
import re

import pytest
from streamlit.testing.v1 import AppTest

from app import runtime, shop

from .conftest import POSTGREST
from .fakes import OWNER, FakeInternet, FakeTelegram

SETTINGS = {
    "TELEGRAM_BOT_TOKEN": "123:TEST-TOKEN",
    "CHANNEL_ID": "-1001",
    "OWNER_TELEGRAM_ID": str(OWNER),
    "GEMINI_API_KEY": "gemini-key",
    "SUPABASE_URL": "https://db.test",
    "SUPABASE_SECRET_KEY": "sb_secret_test",
    "RAZORPAY_KEY_ID": "rzp_test_key",
    "RAZORPAY_KEY_SECRET": "key-secret",
    "BASE_URL": "https://course.test",
}


class Site:
    def __init__(self):
        self.tg = FakeTelegram()
        self.internet = FakeInternet(POSTGREST)
        self.razorpay = self.internet.razorpay

    def build(self, config):
        return runtime.build_services(config, self.internet, self.tg)

    @property
    def runtime(self):
        return runtime._shared["runtime"]

    def open(self, **query) -> AppTest:
        page = AppTest.from_file("../streamlit_app.py", default_timeout=20)
        for name, value in query.items():
            page.query_params[name] = value
        return page.run()


@pytest.fixture
def site(clean_database, monkeypatch):
    for limit in (shop.order_limit, shop.recover_limit, shop.razorpay_check_limit):
        limit._hits.clear()
    for name, value in SETTINGS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("RAZORPAY_WEBHOOK_SECRET", raising=False)
    site = Site()
    monkeypatch.setattr(runtime, "Runtime", functools.partial(runtime.Runtime, build=site.build))
    yield site
    site.runtime.stop()
    runtime._shared["runtime"] = None


def fill_and_pay(page: AppTest, phone="9876543210") -> AppTest:
    page.text_input[0].set_value("Asha Rao")
    page.text_input[1].set_value("asha@example.com")
    page.text_input[2].set_value(phone)
    return page.button[0].click().run()


def test_payment_is_found_without_a_webhook(site):
    page = fill_and_pay(site.open())
    assert not page.exception
    assert page.header[0].value == "Finish your payment"
    order = page.query_params["order"]
    site.razorpay.pay(order)
    # The browser is closed now. Only the background check runs.
    access = site.runtime.services.access
    site.runtime.call(access.find_missed_payments(hours=1))
    site.runtime.call(access.finish_background_work())
    assert len(site.tg.links) == 1
    page = site.open(order=order, t=page.query_params["t"])
    assert page.header[0].value == "Payment received"
    assert "https://t.me/+link1" in [code.value for code in page.code]
    site.runtime.call(access.find_missed_payments(hours=1))
    assert len(site.tg.links) == 1


def test_order_page_is_private(site):
    page = fill_and_pay(site.open())
    order = page.query_params["order"]
    assert site.open(order=order, t="wrong").header[0].value == "This page is private"
    assert site.open(order=order).header[0].value == "This page is private"


def test_form_mistakes_are_explained(site):
    page = fill_and_pay(site.open(), phone="123")
    assert "10-digit" in page.error[0].value
    assert not site.razorpay.orders


def test_visitor_who_saw_the_old_price_is_not_charged_the_new_one(site):
    page = site.open()
    site.runtime.call(site.runtime.services.content.save({"price": "799"}))
    page = fill_and_pay(page)
    assert "price has just changed" in page.error[0].value
    assert not site.razorpay.orders


def test_many_visitors_share_one_bot_and_a_new_key_restarts_it(site, monkeypatch):
    site.open()
    first = site.runtime
    site.open()
    assert site.runtime is first
    monkeypatch.setenv("CHANNEL_ID", "-1002")
    site.open()
    assert site.runtime is not first
    assert not first.alive
    assert site.runtime.alive


def test_owner_login_link_points_to_the_streamlit_page(site):
    site.open()
    site.tg.say(OWNER, "/admin")
    link = site.tg.next_reply(OWNER)
    token = re.search(r"https://course\.test/admin\?login=(\S+)", link).group(1)
    auth = site.runtime.services.admin_auth
    assert auth.session_ok(auth.use_login_token(token))
    assert auth.use_login_token(token) is None


def test_missing_settings_do_not_crash_the_page(site, monkeypatch):
    for name in SETTINGS:
        monkeypatch.delenv(name)
    page = site.open()
    assert not page.exception
    assert page.subheader[1].value == "Payments are not available right now"
