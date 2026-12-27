"""The rules about money and access."""

import json

import pytest

from .fakes import OWNER, signature

STUDENT = {"name": "Asha Rao", "email": "Asha@example.com", "phone": "98765 43210"}


def make_order(world, price="49900", **changes):
    return world.http.post("/api/order", data={**STUDENT, "shown_price": price, **changes})


def order_id(world):
    response = make_order(world)
    assert response.status_code == 200, response.text
    return response.json()["order_id"]


def come_back(world, payment, secret="key-secret"):
    """The browser returns from Razorpay after paying."""
    return world.http.post(
        "/payment/callback",
        data={
            "razorpay_order_id": payment["order_id"],
            "razorpay_payment_id": payment["id"],
            "razorpay_signature": signature(secret, f"{payment['order_id']}|{payment['id']}"),
        },
    )


def webhook(world, payment, event="payment.captured", secret="hook-secret"):
    body = json.dumps({"event": event, "payload": {"payment": {"entity": payment}}})
    return world.http.post(
        "/webhook/razorpay",
        content=body,
        headers={"X-Razorpay-Signature": signature(secret, body)},
    )


def settle(world):
    world.run(world.services.access.finish_background_work)


def pay(world):
    payment = world.razorpay.pay(order_id(world))
    page = come_back(world, payment)
    settle(world)
    return payment, str(page.url)


def test_paying_gives_one_link_and_reloading_shows_the_same(world):
    payment, url = pay(world)
    page = world.http.get(url)
    assert "https://t.me/+link1" in page.text
    assert payment["id"] in page.text
    assert world.http.get(url).text == page.text
    assert len(world.tg.links) == 1
    link = world.tg.links["https://t.me/+link1"]
    assert (link["member_limit"], link["name"]) == (1, payment["id"])
    saved = world.sql("select name, email, phone, amount, status from payments")
    assert saved == "Asha Rao|asha@example.com|+919876543210|49900|paid"


def test_wrong_signatures_are_rejected(world):
    payment = world.razorpay.pay(order_id(world))
    assert come_back(world, payment, secret="wrong").status_code == 400
    assert webhook(world, payment, secret="wrong").status_code == 400
    assert world.http.post("/webhook/razorpay", content="{}").status_code == 400
    settle(world)
    assert world.sql("select status from payments") == "created"
    assert not world.tg.links


def test_same_webhook_twice_makes_one_payment_and_one_link(world):
    payment = world.razorpay.pay(order_id(world))
    for event in ("payment.captured", "payment.captured", "order.paid"):
        assert webhook(world, payment, event).status_code == 200
    come_back(world, payment)
    settle(world)
    assert world.sql("select count(*) from payments") == "1"
    assert len(world.tg.links) == 1


def test_browser_closed_webhook_records_and_student_recovers_link(world):
    payment = world.razorpay.pay(order_id(world))
    webhook(world, payment)
    settle(world)
    assert "Open your channel link" in world.http.get("/").text  # Same phone.
    world.http.cookies.clear()  # Another phone.
    form = {"payment_id": payment["id"], "email": "asha@example.com", "phone": "+91 9876543210"}
    assert "https://t.me/+link1" in world.http.post("/recover", data=form).text
    for wrong in (
        {"email": "b@example.com"},
        {"phone": "9876543211"},
        {"payment_id": "pay_other1"},
    ):
        page = world.http.post("/recover", data={**form, **wrong})
        assert page.status_code == 404
        assert "t.me" not in page.text


def test_missed_webhook_is_found_by_the_recover_page(world):
    payment = world.razorpay.pay(order_id(world))
    form = {"payment_id": payment["id"], "email": "asha@example.com", "phone": "9876543210"}
    page = world.http.post("/recover", data=form)
    settle(world)
    assert "https://t.me/+link1" in world.http.get(str(page.url)).text


def test_failed_payment_gives_no_link_but_can_be_tried_again(world):
    order = order_id(world)
    failed = world.razorpay.pay(order, "failed")
    webhook(world, failed, "payment.failed")
    settle(world)
    assert world.sql("select status from payments") == "failed"
    assert not world.tg.links
    page = world.http.post("/payment/callback", data={"error[code]": "BAD_REQUEST_ERROR"})
    assert "did not go through" in page.text
    come_back(world, world.razorpay.pay(order))
    settle(world)
    assert world.sql("select status from payments") == "paid"
    webhook(world, failed, "payment.failed")  # Arrives late and out of order.
    assert world.sql("select status from payments") == "paid"


def test_approved_but_not_captured_payment_is_collected(world):
    world.razorpay.auto_capture = False
    payment, url = pay(world)
    assert world.razorpay.payments[payment["id"]]["status"] == "captured"
    assert "https://t.me/+link1" in world.http.get(url).text


def test_wrong_amount_gives_no_link_and_alerts_owner(world):
    payment = world.razorpay.pay(order_id(world), amount=100)
    webhook(world, payment)
    settle(world)
    assert not world.tg.links
    assert "does not match" in world.tg.next_reply(OWNER)


def test_success_page_is_only_for_the_payer(world):
    payment, url = pay(world)
    for bad in (url.split("?")[0], url[:-1] + ("A" if url[-1] != "A" else "B")):
        page = world.http.get(bad)
        assert page.status_code == 403
        assert "t.me" not in page.text


def test_link_failure_keeps_payment_alerts_once_and_retries(world):
    world.tg.can_invite = False
    payment, url = pay(world)
    assert "Your payment is safe" in world.http.get(url).text
    world.run(world.services.access.retry_missing_links)
    alerts = [m for m in world.tg.calls("sendMessage") if payment["id"] in m["text"]]
    assert len(alerts) == 1
    world.tg.can_invite = True
    world.run(world.services.access.retry_missing_links)
    assert "https://t.me/+link1" in world.http.get(url).text


def test_only_one_person_can_ever_use_a_link(world):
    payment, url = pay(world)
    link = "https://t.me/+link1"
    assert world.tg.join(50, link)
    world.tg.wait_until(lambda: world.tg.links[link]["revoked"])
    assert not world.tg.join(51, link)
    world.tg.links[link]["members"].clear()  # The first person leaves the channel.
    assert not world.tg.join(51, link)
    assert world.sql("select joined_telegram_id from payments") == "50"
    assert "You have joined" in world.http.get(url).text


def test_resend_replaces_an_unused_link_only(world):
    payment, url = pay(world)
    world.tg.say(OWNER, f"/resend {payment['id']}")
    assert "https://t.me/+link2" in world.tg.next_reply(OWNER)
    assert world.tg.links["https://t.me/+link1"]["revoked"]
    assert "https://t.me/+link2" in world.http.get(url).text
    world.tg.join(50, "https://t.me/+link2")
    world.tg.wait_until(lambda: world.tg.links["https://t.me/+link2"]["revoked"])
    world.tg.say(OWNER, f"/resend {payment['id']}")
    assert "already used" in world.tg.next_reply(OWNER)
    assert len(world.tg.links) == 2


def test_expired_link_can_be_resent(world):
    payment, url = pay(world)
    world.sql("update payments set link_expires_at = now() - interval '1 hour'")
    assert "expired" in world.http.get(url).text
    world.tg.say(OWNER, f"/resend {payment['id']}")
    assert "https://t.me/+link2" in world.tg.next_reply(OWNER)


def test_remove_takes_the_member_out_and_updates_stats(world):
    payment, url = pay(world)
    world.tg.join(50, "https://t.me/+link1")
    world.tg.wait_until(lambda: world.sql("select joined_telegram_id from payments") == "50")
    world.tg.say(OWNER, "/stats")
    assert "Total amount: ₹499" in world.tg.next_reply(OWNER)
    world.tg.say(OWNER, f"/remove {payment['id']}")
    assert "removed from the channel" in world.tg.next_reply(OWNER)
    assert world.tg.calls("banChatMember")[0]["user_id"] == 50
    assert "access has ended" in world.http.get(url).text
    world.tg.say(OWNER, "/stats")
    assert "Total amount: ₹0" in world.tg.next_reply(OWNER)
    webhook(world, payment)  # A late repeat must not bring the access back.
    settle(world)
    assert world.sql("select status from payments") == "removed"


def test_browser_cannot_choose_the_price(world):
    response = make_order(world, price="100")
    assert response.status_code == 409
    make_order(world, amount="100")
    assert [order["amount"] for order in world.razorpay.orders.values()] == [49900]


@pytest.mark.parametrize(
    "bad", [{"name": ""}, {"email": "asha"}, {"phone": "12345"}, {"phone": "1234567890"}]
)
def test_checkout_checks_the_form(world, bad):
    response = make_order(world, **bad)
    assert response.status_code == 400
    assert response.json()["field"] == next(iter(bad))


def test_nothing_is_sold_while_the_price_cannot_be_read(world):
    world.internet.database_down = True
    assert make_order(world).status_code == 502
    assert not world.razorpay.orders


def test_webhook_asks_for_a_repeat_when_the_database_is_down(world):
    payment = world.razorpay.pay(order_id(world))
    world.internet.database_down = True
    assert webhook(world, payment).status_code == 503
    world.internet.database_down = False
    assert webhook(world, payment).status_code == 200
    settle(world)
    assert len(world.tg.links) == 1


def test_public_database_roles_can_read_nothing(clean_database):
    for role in ("anon", "authenticated"):
        for table in ("knowledge", "students", "messages", "payments", "settings"):
            result = clean_database(f"set role {role}; select * from {table};", check=False)
            assert "permission denied" in result.stderr
