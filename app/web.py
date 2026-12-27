"""The public website: course page, checkout, Razorpay webhook and success page."""

import json
import logging
from urllib.parse import urlencode

from fastapi import APIRouter, Form, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
)

from . import shop
from .db import DatabaseError, parse_time
from .markup import simple_markup
from .payments import RazorpayError
from .shop import POLICIES, Refused

log = logging.getLogger(__name__)
router = APIRouter()

ORDER_COOKIE = "order"


def client_ip(request: Request) -> str:
    # Railway puts the visitor's address in X-Real-IP.
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "")


async def page(request: Request, template: str, status: int = 200, **values) -> HTMLResponse:
    services = request.app.state.services
    content = values.pop("content", None) or await services.content.get()
    return request.app.state.templates.TemplateResponse(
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
    try:
        order_id = await shop.start_order(
            services, client_ip(request), name, email, phone, shown_price
        )
        row = await services.db.find_payment("razorpay_order_id", order_id)
    except Refused as error:
        return JSONResponse({"error": error.message, "field": error.field}, error.status)
    response = JSONResponse(
        {
            **shop.checkout_options(services, await services.content.get(), row),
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
    if not await shop.confirm_checkout(
        services, razorpay_order_id, razorpay_payment_id, razorpay_signature
    ):
        return await page(
            request,
            "message.html",
            400,
            title="We could not verify this payment",
            text="If money left your account, please contact us with your payment ID.",
        )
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
        row, state = await shop.load_order(services, order_id)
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
    try:
        order_id = await shop.recover_order(
            request.app.state.services, client_ip(request), payment_id, email, phone
        )
    except Refused as error:
        form = {"payment_id": payment_id, "email": email, "phone": phone}
        return await page(request, "recover.html", error.status, error=error.message, form=form)
    return RedirectResponse(success_path(request, order_id), 303)
