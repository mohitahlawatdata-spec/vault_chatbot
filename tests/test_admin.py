"""The owner changes things without touching code."""

import logging
import re

import pytest

from app.config import RedactingFormatter
from app.content import GROUPS, SETTINGS, check_value, format_rupees, payment_details_in
from app.markup import simple_markup
from app.shop import clean_phone

from .test_payments import come_back, make_order, settle

GROUP = {group.key: group for group in GROUPS}


def form_for(group, **changes):
    values = {setting.key: setting.default for setting in GROUP[group].settings}
    return {**values, **changes}


def test_new_price_is_used_and_old_orders_still_work(world, admin):
    old = make_order(world).json()["order_id"]
    page = admin("/admin/settings/sales", **form_for("sales", price="799.50"))
    assert "Saved." in page.text
    assert "₹799.50" in world.http.get("/").text
    assert make_order(world, price="49900").status_code == 409  # The page showed the old price.
    assert make_order(world, price="79950").json()["amount"] == 79950
    payment = world.razorpay.pay(old)
    assert payment["amount"] == 49900
    come_back(world, payment)
    settle(world)
    assert len(world.tg.links) == 1


def test_texts_change_on_the_website_and_in_the_bot(world, admin):
    admin("/admin/settings/page", **form_for("page", course_name="Tally <b>Course</b>"))
    admin("/admin/settings/bot", **form_for("bot", welcome_text="Hi from {course_name}"))
    assert "Tally &lt;b&gt;Course&lt;/b&gt;" in world.http.get("/").text
    world.tg.say(50, "/start")
    text = world.tg.next_reply(50)
    assert text.startswith("Hi from Tally <b>Course</b>")
    assert "AI assistant" in text  # The owner cannot remove this by mistake.


def test_clearing_a_box_restores_the_starting_text(world, admin):
    admin("/admin/settings/page", **form_for("page", headline="New"))
    assert world.sql("select value from settings") == "New"
    admin("/admin/settings/page", **form_for("page", headline=""))
    assert world.sql("select count(*) from settings") == "0"
    assert SETTINGS["headline"].default in world.http.get("/").text


def test_sales_can_be_paused(world, admin):
    form = form_for("sales")
    del form["sales_open"]  # What a browser sends for an empty checkbox.
    admin("/admin/settings/sales", **form)
    assert "New admissions are closed" in world.http.get("/").text
    assert make_order(world).status_code == 403


@pytest.mark.parametrize(
    ("group", "change"),
    [
        ("sales", {"price": "free"}),
        ("sales", {"price": "0"}),
        ("sales", {"price": "NaN"}),
        ("bot", {"welcome_text": "Pay at https://rzp.io/abc"}),
        ("bot", {"welcome_text": "Only {price}"}),
        ("bot", {"welcome_text": "Hello {coursename}"}),
        ("page", {"course_points": "UPI: me@okaxis"}),
        ("ai", {"daily_ai_limit": "-5"}),
        ("page", {"accent_color": "red;}"}),
    ],
)
def test_mistakes_are_explained_and_nothing_is_saved(world, admin, group, change):
    page = admin(f"/admin/settings/{group}", **form_for(group, **change))
    assert page.status_code == 400
    assert "Nothing was saved" in page.text
    assert world.sql("select count(*) from settings") == "0"


def test_course_notes_can_be_added_changed_and_deleted(world, admin):
    admin("/admin/notes", question="Is it live?", answer="No", topic="Format")
    note_id = world.sql("select id from knowledge where question = 'Is it live?'")
    admin("/admin/notes", note_id=note_id, question="Is it live?", answer="Never", topic="Format")
    # The checkbox was off, so the bot no longer uses it.
    assert world.sql(f"select answer, is_active from knowledge where id = {note_id}") == "Never|f"
    page = admin("/admin/notes", question="How to pay?", answer="me@okaxis")
    assert "contains a UPI ID" in page.text
    assert "How to pay?" in page.text  # What was typed is not lost.
    admin(f"/admin/notes/{note_id}/delete")
    assert world.sql(f"select count(*) from knowledge where id = {note_id}") == "0"


def test_admin_pages_need_a_login(world):
    for path in ("/admin", "/admin/notes", "/admin/payments"):
        page = world.http.get(path)
        assert page.status_code == 403
        assert "Owner login" in page.text
    assert world.http.post("/admin/settings/sales", data={"price": "1"}).status_code == 403
    assert world.http.post("/admin/login", data={"token": "guess"}).status_code == 403
    assert world.sql("select count(*) from settings") == "0"


def test_login_link_works_once_and_forms_need_their_token(world, admin):
    make_order(world)
    assert "Asha Rao" in world.http.get("/admin/payments").text
    used = re.search(r"#(\S+)", world.tg.calls("sendMessage")[0]["text"]).group(1)
    assert world.http.post("/admin/login", data={"token": used}).status_code == 403
    # Another website can make the owner's browser send a form, but not with this token.
    assert world.http.post("/admin/settings/sales", data={"price": "1"}).status_code == 403
    admin("/admin/logout")
    assert world.http.get("/admin").status_code == 403


def test_a_broken_price_in_the_database_stops_sales(world):
    world.sql("insert into settings values ('price', 'abc')")
    assert make_order(world).status_code == 503
    assert "not available" in world.http.get("/").text


@pytest.mark.parametrize("name", ["terms", "privacy", "refund", "contact"])
def test_policy_pages(world, name):
    page = world.http.get(f"/policies/{name}")
    assert page.status_code == 200
    assert "{" not in re.sub(r"<style>.*?</style>", "", page.text)


def test_every_starting_value_is_valid():
    for group in GROUPS:
        for setting in group.settings:
            assert check_value(setting, setting.default) == setting.default


def test_small_helpers():
    assert format_rupees(49900) == "₹499"
    assert format_rupees(12345650) == "₹1,23,456.50"
    assert check_value(SETTINGS["price"], "₹1,000") == "1000"
    assert clean_phone("098765-43210") == "+919876543210"
    assert clean_phone("+14155550123") == "+14155550123"
    assert simple_markup("# A\ntext\n- <x>\n- y") == (
        "<h2>A</h2>\n<p>text</p>\n<ul><li>&lt;x&gt;</li><li>y</li></ul>"
    )
    site = "https://course.test"
    assert payment_details_in("Write to help@example.com or @teacher", site) is None
    assert payment_details_in("asha.rao@ybl", site) == "a UPI ID"


def test_secrets_are_hidden_in_logs():
    record = logging.LogRecord("x", 20, "", 1, "url/bot%s/getMe", ("123:TOKEN",), None)
    assert "123:TOKEN" not in RedactingFormatter(["123:TOKEN", ""]).format(record)
