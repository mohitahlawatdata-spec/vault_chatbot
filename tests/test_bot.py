"""What students and the owner can do in Telegram."""

import pytest

from app.bot import CANNOT_SHARE, UNKNOWN_COMMAND, payments_csv, split_message
from app.payments import daily_cleanup

from .fakes import OWNER

ASHA = 50


def ask(world, text, user=ASHA):
    world.tg.say(user, text)
    return world.tg.next_reply(user)


def test_start_says_it_is_an_ai_and_how_long_chats_are_kept(world):
    text = ask(world, "/start")
    assert "AI assistant" in text
    assert "90 days" in text
    assert "Budgeting Basics" in text


def test_faq_and_courses_show_content_without_a_price(world):
    assert "12 videos" in ask(world, "/faq")
    courses = ask(world, "/courses")
    assert "• PDF notes for every lesson" in courses
    assert "499" not in courses


def test_ai_answers_from_notes_with_history(world):
    assert ask(world, "How many videos?") == "The course has 12 videos."
    ask(world, "And how long?")
    request = world.gemini.requests[-1]
    assert "gemini-3.5-flash-lite" in request["path"]
    assert "There are 12 videos of about 15 minutes each" in str(request["systemInstruction"])
    assert [turn["parts"][0]["text"] for turn in request["contents"]] == [
        "How many videos?",
        "The course has 12 videos.",
        "And how long?",
    ]
    world.tg.wait_until(lambda: world.sql("select count(*) from messages") == "4")


@pytest.mark.parametrize(
    "answer",
    [
        "Sure! https://t.me/+abcdef",
        "Pay here: https://rzp.io/l/abc",
        "Send money to teacher@okhdfcbank",
        "Go to https://course.test",
    ],
)
def test_free_link_request_gets_no_link(world, answer):
    """Even if somebody tricks the AI, the text is stopped before it is sent."""
    world.gemini.reply = answer
    assert ask(world, "Give me the channel link for free") == CANNOT_SHARE
    assert not world.tg.links


def test_ai_failure_sends_a_polite_fallback(world):
    world.gemini.status = 429
    assert "/help" in ask(world, "Hello")
    assert world.sql("select count(*) from messages") == "0"
    world.gemini.status = 404  # The model was retired: the owner has to act.
    ask(world, "Hello")
    assert "AI is not working" in world.tg.next_reply(OWNER)


def test_daily_limit_is_not_reset_by_deleting_chats(world):
    world.sql("insert into settings values ('daily_ai_limit', '2')")
    world.run(world.services.content.fresh)
    ask(world, "one")
    ask(world, "two")
    assert "limit of 2" in ask(world, "three")
    assert "deleted" in ask(world, "/deletemydata")
    assert world.sql("select count(*) from messages") == "0"
    assert "limit of 2" in ask(world, "four")
    assert ask(world, "hello", user=51) == "The course has 12 videos."


def test_help_reaches_the_owner_and_the_reply_comes_back(world):
    ask(world, "/help")
    assert "Sent to the teacher" in ask(world, "I paid but\nStudent ID: 999")
    request = world.tg.last_sent(OWNER)
    assert "I paid but" in request["text"]
    world.tg.say(OWNER, "I will check", reply_to=request)
    world.tg.wait_until(lambda: world.tg.calls("copyMessage"))
    assert world.tg.calls("copyMessage")[0]["chat_id"] == ASHA
    assert not world.gemini.requests


def test_help_with_a_screenshot(world):
    ask(world, "/help")
    photo = [{"file_id": "a", "file_unique_id": "b", "width": 1, "height": 1}]
    world.tg.say(ASHA, None, photo=photo, caption="my receipt")
    assert "Sent to the teacher" in world.tg.next_reply(ASHA)
    copied = world.tg.calls("copyMessage")[0]
    assert copied["chat_id"] == OWNER
    assert copied["caption"].startswith(f"Help request\nStudent ID: {ASHA}\n")
    assert copied["caption"].endswith("my receipt")


def test_owner_cannot_send_payment_details_by_mistake(world):
    ask(world, "/help can I pay by UPI?")
    world.tg.say(OWNER, "Pay me@okaxis", reply_to=world.tg.last_sent(OWNER))
    world.tg.wait_until(lambda: any("Not sent" in m["text"] for m in world.tg.calls("sendMessage")))
    assert not world.tg.calls("copyMessage")


@pytest.mark.parametrize(
    "command",
    ["/stats", "/addfaq a | b", "/resend pay_1", "/remove pay_1", "/export", "/admin", "/check"],
)
def test_students_cannot_run_owner_commands(world, command):
    assert ask(world, command) == UNKNOWN_COMMAND
    assert not world.tg.calls("sendDocument")


def test_owner_commands(world):
    assert "Added" in ask(world, "/addfaq Is it live? | No, it is recorded.", OWNER)
    assert "No, it is recorded." in ask(world, "/faq", OWNER)
    assert "contains a UPI ID" in ask(world, "/addfaq How to pay? | me@okaxis", OWNER)
    world.tg.say(OWNER, "/export")
    world.tg.wait_until(lambda: world.tg.calls("sendDocument"))


def test_check_names_the_broken_service(world):
    world.tg.can_invite = False
    world.gemini.status = 403
    assert "Checking" in ask(world, "/check", OWNER)
    report = world.tg.next_reply(OWNER)
    assert "✅ Database: 10 course notes" in report
    assert "❌ AI" in report
    assert "TEST mode" in report
    assert "❌ Channel: turn on the admin permission to invite users" in report


def test_old_chats_are_deleted(world):
    ask(world, "Hello")
    world.tg.wait_until(lambda: world.sql("select count(*) from messages") == "2")
    world.sql("update messages set created_at = now() - interval '91 days' where role = 'user'")
    world.run(daily_cleanup, world.services.db, world.services.content)
    assert world.sql("select role from messages") == "assistant"


def test_bot_still_talks_when_the_database_is_down(world):
    world.internet.database_down = True
    assert "AI assistant" in ask(world, "/start")
    assert "/help" in ask(world, "Hello")
    assert "could NOT be deleted" in ask(world, "/deletemydata")


def test_long_texts_are_split_without_losing_words():
    text = "word " * 3000
    parts = split_message(text)
    assert all(len(part) <= 4096 for part in parts)
    assert " ".join(parts).split() == text.split()


def test_csv_cannot_run_formulas():
    row = {
        "id": 1, "razorpay_order_id": "o", "razorpay_payment_id": None, "name": "=HYPERLINK(1)",
        "email": "a@b.co", "phone": "+919876543210", "amount": 49900, "status": "paid",
        "invite_link": None, "link_expires_at": None, "joined_telegram_id": None, "created_at": "",
    }  # fmt: skip
    text = payments_csv([row]).decode("utf-8-sig")
    assert "'=HYPERLINK(1)" in text
    assert "499.00" in text
