"""What a student does on the website, shared by the Streamlit app and the FastAPI site."""

import logging
import re

from .content import payment_details_in
from .db import DatabaseError, parse_time, utc_now
from .payments import RazorpayError
from .security import RateLimit

log = logging.getLogger(__name__)

POLICIES = {
    "terms": "Terms and conditions",
    "privacy": "Privacy policy",
    "refund": "Refund policy",
    "contact": "Contact us",
}

# Many phones in India share one address, so these limits are generous.
order_limit = RateLimit(30, 10 * 60)
recover_limit = RateLimit(20, 10 * 60)
razorpay_check_limit = RateLimit(1, 8)


class Refused(Exception):
    """Something the student has to correct or wait for. The text is shown to them."""

    def __init__(self, message: str, status: int = 400, field: str | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.field = field


def clean_phone(raw: str) -> str | None:
    """Returns the number as +<country><number>, or None. Ten digits means India."""
    digits = re.sub(r"[\s\-().]", "", raw)
    if re.fullmatch(r"0?[6-9]\d{9}", digits, re.ASCII):
        return "+91" + digits[-10:]
    if re.fullmatch(r"(\+|00)?91[6-9]\d{9}", digits, re.ASCII):
        return "+91" + digits[-10:]
    if re.fullmatch(r"\+[1-9]\d{7,14}", digits, re.ASCII) and not digits.startswith("+91"):
        return digits
    return None


async def start_order(
    services, visitor: str, name: str, email: str, phone: str, shown_price: str
) -> str:
    """Checks the form, makes a Razorpay order and returns its ID."""
    if not order_limit.allow(visitor):
        raise Refused("Too many tries. Please wait a few minutes.", 429)
    name = " ".join(name.split())
    email = email.strip().lower()
    clean = clean_phone(phone)
    if not 2 <= len(name) <= 100:
        raise Refused("Please enter your full name.", field="name")
    if len(email) > 200 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise Refused("Please enter a correct email address.", field="email")
    if clean is None:
        raise Refused("Please enter a correct 10-digit mobile number.", field="phone")
    try:
        content = await services.content.fresh()
        if not (content.loaded and services.config.payments_ready):
            raise Refused("Payments are not available right now. Please try again later.", 503)
        if not content.is_on("sales_open"):
            raise Refused(content.text("sales_closed_text"), 403)
        # The price comes from the database only. What the browser showed is compared,
        # never used, so nobody is charged an amount they did not see.
        amount = content.price_paise
        if shown_price != str(amount):
            raise Refused("The price has just changed. Please reload the page.", 409)
        order_id = await services.razorpay.create_order(amount)
        await services.db.add_order(order_id, name, email, clean, amount)
    except (DatabaseError, RazorpayError) as error:
        log.error("Could not create an order: %s", error)
        raise Refused("Could not start the payment. Please try again in a minute.", 502) from error
    return order_id


def checkout_options(services, content, row: dict) -> dict:
    """What Razorpay's payment window needs to know about an order."""
    return {
        "key": services.razorpay.key_id,
        "order_id": row["razorpay_order_id"],
        "amount": row["amount"],
        "currency": "INR",
        "name": content.values["business_name"],
        "description": content.values["course_name"],
        "prefill": {"name": row["name"], "email": row["email"], "contact": row["phone"]},
        "theme": {"color": content.values["accent_color"]},
    }


async def confirm_checkout(services, order_id: str, payment_id: str, signature: str) -> bool:
    """Handles what the browser brings back after paying. False if the signature is wrong."""
    if not services.razorpay.checkout_signature_ok(order_id, payment_id, signature):
        log.warning("Refused a payment with a wrong signature")
        return False
    try:
        await services.access.record(await services.razorpay.fetch_payment(payment_id))
    except (DatabaseError, RazorpayError) as error:
        # The success page and the background check will both try again.
        log.error("Could not record a payment yet: %s", error)
    return True


async def load_order(services, order_id: str) -> tuple[dict | None, str]:
    """Returns the order and its state: created, failed, removed, joined, preparing,
    expired or ready. Asks Razorpay first if the order does not look paid yet."""
    row = await services.db.find_payment("razorpay_order_id", order_id)
    if row and row["status"] in ("created", "failed") and razorpay_check_limit.allow(order_id):
        await services.access.refresh(order_id)
        row = await services.db.find_payment("razorpay_order_id", order_id)
    if row is None:
        return None, "missing"
    if row["status"] != "paid":
        return row, row["status"]
    if row["joined_telegram_id"]:
        return row, "joined"
    if not row["invite_link"]:
        return row, "preparing"
    if parse_time(row["link_expires_at"]) <= utc_now():
        return row, "expired"
    return row, "ready"


async def recover_order(services, visitor: str, payment_id: str, email: str, phone: str) -> str:
    """Finds a paid order again from another phone. Returns its order ID."""
    if not recover_limit.allow(visitor):
        raise Refused("Too many tries. Please wait a few minutes.", 429)
    payment_id = payment_id.strip()
    not_found = Refused(
        "We could not find a payment with these details. Enter the same email and phone "
        "you used when paying, or contact us.",
        404,
    )
    if not re.fullmatch(r"pay_\w{5,40}", payment_id, re.ASCII):
        raise Refused("The payment ID starts with pay_. It is in Razorpay's email.")
    try:
        row = await services.db.find_payment("razorpay_payment_id", payment_id)
        if row is None and services.config.payments_ready:
            try:
                payment = await services.razorpay.fetch_payment(payment_id)
            except RazorpayError:
                raise not_found from None
            await services.access.record(payment)
            row = await services.db.find_payment("razorpay_payment_id", payment_id)
    except (DatabaseError, RazorpayError) as error:
        log.error("Could not recover a payment: %s", error)
        raise Refused("Something is not working right now. Please try again soon.", 503) from error
    if row is None or row["email"] != email.strip().lower() or row["phone"] != clean_phone(phone):
        raise not_found
    return row["razorpay_order_id"]


def check_note(question: str, answer: str, topic: str, base_url: str) -> str:
    """Returns what is wrong with a course note, or an empty text."""
    if not question or not answer:
        return "Write both a question and an answer."
    if len(question) > 500 or len(answer) > 3500 or len(topic) > 100:
        return "This is too long. Split it into smaller notes."
    if found := payment_details_in(f"{question}\n{answer}", base_url):
        return f"This contains {found}. Telegram does not allow that in the bot."
    return ""
