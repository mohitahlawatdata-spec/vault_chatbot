"""The public website: course page, checkout, Razorpay webhook and success page."""

import json
import logging
import re
from urllib.parse import urlencode

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from markupsafe import Markup, escape

from .db import DatabaseError, parse_time, utc_now
from .payments import RazorpayError
from .security import RateLimit

log = logging.getLogger(__name__)
router = APIRouter()

POLICIES = {
    "terms": "Terms and conditions",
    "privacy": "Privacy policy",
    "refund": "Refund policy",
    "contact": "Contact us",
}
ORDER_COOKIE = "order"

# Many phones in India share one address, so these limits are generous.
order_limit = RateLimit(30, 10 * 60)
recover_limit = RateLimit(20, 10 * 60)
razorpay_check_limit = RateLimit(1, 8)


def simple_markup(text: str) -> Markup:
    """Turns the owner's plain text into HTML: "# heading", "- list item", paragraphs."""
    html: list[str] = []
    for block in re.split(r"\n\s*\n", text.strip()):
        paragraph: list[Markup] = []
        items: list[Markup] = []

        def flush() -> None:
            if paragraph:
                html.append(f"<p>{'<br>'.join(paragraph)}</p>")
                paragraph.clear()
            if items:
                html.append("<ul>" + "".join(f"<li>{item}</li>" for item in items) + "</ul>")
                items.clear()

        for line in block.splitlines():
            if line.startswith("# "):
                flush()
                html.append(f"<h2>{escape(line[2:])}</h2>")
            elif line.startswith("- "):
                if paragraph:
                    flush()
                items.append(escape(line[2:]))
            else:
                if items:
                    flush()
                paragraph.append(escape(line))
        flush()
    return Markup("\n".join(html))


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


def client_ip(request: Request) -> str:
    # Railway puts the visitor's address in X-Real-IP.
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "")


async def page(request: Request, template: str, status: int = 200, **values) -> HTMLResponse:
    services = request.app.state.services
    content = values.pop("content", None) or await services.content.get()
    return services.templates.TemplateResponse(
        request, template, {"c": content, "policies": POLICIES, **values}, status_code=status
    )


def success_path(request: Request, order_id: str) -> str:
    token = request.app.state.services.order_tokens.make(order_id)
    return f"/success/{order_id}?{urlencode({'t': token})}"


def order_from_cookie(request: Request) -> str | None:
    order_id, _, token = request.cookies.get(ORDER_COOKIE, "").partition(".")
    tokens = request.app.state.services.order_tokens
    return order_id if token and tokens and tokens.ok(order_id, token) else None


@router.get("/healthz", response_class=PlainTextResponse)
async def healthz() -> str:
    return "ok"


@router.get("/")
async def course_page(request: Request, payment: str = ""):
    services = request.app.state.services
    content = await services.content.get()
    ready = content.loaded and services.config.payments_ready
    previous = order_from_cookie(request)
    return await page(
        request,
        "course.html",
        content=content,
        ready=ready,
        failed=payment == "failed",
        previous=success_path(request, previous) if previous else None,
    )


@router.get("/policies/{name}")
async def policy_page(request: Request, name: str):
    if name not in POLICIES:
        return await page(request, "message.html", 404, title="Page not found", text="")
    content = await request.app.state.services.content.get()
    return await page(
        request,
        "policy.html",
        content=content,
        name=name,
        title=POLICIES[name],
        body=simple_markup(content.text(f"{name}_text")),
    )


@router.post("/api/order")
async def create_order(
    request: Request,
    name: str = Form(""),
    email: str = Form(""),
    phone: str = Form(""),
    shown_price: str = Form(""),
):
    services = request.app.state.services

    def refuse(message: str, status: int = 400, **extra) -> JSONResponse:
        return JSONResponse({"error": message, **extra}, status)

    if not order_limit.allow(client_ip(request)):
        return refuse("Too many tries. Please wait a few minutes.", 429)
    name = " ".join(name.split())
    email = email.strip().lower()
    clean = clean_phone(phone)
    if not 2 <= len(name) <= 100:
        return refuse("Please enter your full name.", field="name")
    if len(email) > 200 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return refuse("Please enter a correct email address.", field="email")
    if clean is None:
        return refuse("Please enter a correct 10-digit mobile number.", field="phone")

    try:
        content = await services.content.fresh()
        if not (content.loaded and services.config.payments_ready):
            return refuse("Payments are not available right now. Please try again later.", 503)
        if not content.is_on("sales_open"):
            return refuse(content.text("sales_closed_text"), 403)
        # The price comes from the database only. What the browser showed is compared,
        # never used, so nobody is charged an amount they did not see.
        amount = content.price_paise
        if shown_price != str(amount):
            return refuse("The price has just changed. Please reload the page.", 409)
        order_id = await services.razorpay.create_order(amount)
        await services.db.add_order(order_id, name, email, clean, amount)
    except (DatabaseError, RazorpayError) as error:
        log.error("Could not create an order: %s", error)
        return refuse("Could not start the payment. Please try again in a minute.", 502)

    response = JSONResponse(
        {
            "key": services.razorpay.key_id,
            "order_id": order_id,
            "amount": amount,
            "currency": "INR",
            "name": content.values["business_name"],
            "description": content.values["course_name"],
            "prefill": {"name": name, "email": email, "contact": clean},
            "theme": {"color": content.values["accent_color"]},
            "callback_url": f"{services.config.base_url}/payment/callback",
        }
    )
    response.set_cookie(
        ORDER_COOKIE,
        f"{order_id}.{services.order_tokens.make(order_id)}",
        max_age=60 * 60 * 24 * 60,
        httponly=True,
        secure=services.config.secure_cookies,
        samesite="lax",
    )
    return response


@router.post("/payment/callback")
async def payment_callback(
    request: Request,
    razorpay_order_id: str = Form(""),
    razorpay_payment_id: str = Form(""),
    razorpay_signature: str = Form(""),
):
    """The student's browser comes back here after paying."""
    services = request.app.state.services
    if not razorpay_payment_id:  # Razorpay sends error details instead when a payment fails.
        return RedirectResponse("/?payment=failed", 303)
    if not services.razorpay.checkout_signature_ok(
        razorpay_order_id, razorpay_payment_id, razorpay_signature
    ):
        log.warning("Refused a payment with a wrong signature")
        return await page(
            request,
            "message.html",
            400,
            title="We could not verify this payment",
            text="If money left your account, please contact us with your payment ID.",
        )
    try:
        await services.access.record(await services.razorpay.fetch_payment(razorpay_payment_id))
    except (DatabaseError, RazorpayError) as error:
        # The success page and the webhook will both try again.
        log.error("Could not record a payment yet: %s", error)
    return RedirectResponse(success_path(request, razorpay_order_id), 303)


@router.post("/webhook/razorpay")
async def razorpay_webhook(request: Request):
    services = request.app.state.services
    body = await request.body()
    if not services.razorpay.webhook_signature_ok(
        body, request.headers.get("x-razorpay-signature", "")
    ):
        log.warning("Refused a webhook with a wrong signature")
        return PlainTextResponse("wrong signature", 400)
    event = json.loads(body)
    payment = event.get("payload", {}).get("payment", {}).get("entity")
    if payment and event.get("event") in (
        "payment.authorized",
        "payment.captured",
        "payment.failed",
        "order.paid",
    ):
        try:
            await services.access.record(payment)
        except (DatabaseError, RazorpayError) as error:
            # Any answer except 2xx makes Razorpay send it again later.
            log.error("Could not record a webhook, Razorpay will send it again: %s", error)
            return PlainTextResponse("try again", 503)
    return PlainTextResponse("ok")


@router.get("/success/{order_id}")
async def success_page(request: Request, order_id: str, t: str = ""):
    services = request.app.state.services
    if not services.order_tokens or not services.order_tokens.ok(order_id, t):
        return await page(
            request,
            "message.html",
            403,
            title="This page is private",
            text="Only the person who paid can open it. If that is you, get your link again.",
            recover=True,
        )
    try:
        row = await services.db.find_payment("razorpay_order_id", order_id)
        if row and row["status"] in ("created", "failed") and razorpay_check_limit.allow(order_id):
            await services.access.refresh(order_id)
            row = await services.db.find_payment("razorpay_order_id", order_id)
    except (DatabaseError, RazorpayError) as error:
        log.error("Could not load a success page: %s", error)
        return await page(
            request,
            "message.html",
            503,
            title="Please wait a moment",
            text="Your payment is safe. This page will try again by itself.",
            refresh=10,
        )
    if row is None:
        return await page(request, "message.html", 404, title="Order not found", text="")

    if row["status"] != "paid":
        state = row["status"]  # created, failed or removed
    elif row["joined_telegram_id"]:
        state = "joined"
    elif not row["invite_link"]:
        state = "preparing"
    elif parse_time(row["link_expires_at"]) <= utc_now():
        state = "expired"
    else:
        state = "ready"
    expires = parse_time(row["link_expires_at"]) if row["link_expires_at"] else None
    return await page(
        request,
        "success.html",
        row=row,
        state=state,
        expires=expires,
        refresh=6 if state in ("created", "preparing") else None,
    )


@router.get("/recover")
async def recover_page(request: Request):
    return await page(request, "recover.html", error=None, form={})


@router.post("/recover")
async def recover(
    request: Request,
    payment_id: str = Form(""),
    email: str = Form(""),
    phone: str = Form(""),
):
    """Finds the payment again on another phone or after the browser was closed."""
    services = request.app.state.services
    form = {"payment_id": payment_id, "email": email, "phone": phone}

    async def refuse(message: str, status: int):
        return await page(request, "recover.html", status, error=message, form=form)

    if not recover_limit.allow(client_ip(request)):
        return await refuse("Too many tries. Please wait a few minutes.", 429)
    payment_id = payment_id.strip()
    not_found = (
        "We could not find a payment with these details. Enter the same email and phone "
        "you used when paying, or contact us."
    )
    if not re.fullmatch(r"pay_\w{5,40}", payment_id, re.ASCII):
        return await refuse("The payment ID starts with pay_. It is in Razorpay's email.", 400)
    try:
        row = await services.db.find_payment("razorpay_payment_id", payment_id)
        if row is None and services.config.payments_ready:
            try:
                payment = await services.razorpay.fetch_payment(payment_id)
            except RazorpayError:
                return await refuse(not_found, 404)
            await services.access.record(payment)
            row = await services.db.find_payment("razorpay_payment_id", payment_id)
    except (DatabaseError, RazorpayError) as error:
        log.error("Could not recover a payment: %s", error)
        return await refuse("Something is not working right now. Please try again soon.", 503)
    if row is None or row["email"] != email.strip().lower() or row["phone"] != clean_phone(phone):
        return await refuse(not_found, 404)
    return RedirectResponse(success_path(request, row["razorpay_order_id"]), 303)
