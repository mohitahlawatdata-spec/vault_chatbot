"""The pages students see on Streamlit."""

import logging

import streamlit as st

from . import shop
from .content import Content, format_rupees
from .db import DatabaseError, india_time
from .markup import simple_markup
from .payments import RazorpayError
from .runtime import Runtime
from .shop import Refused
from .st_common import owner_html, visitor

log = logging.getLogger(__name__)

# Opens Razorpay's payment window in the page and gives the signed result to Python.
CHECKOUT_JS = """
const opened = (window.courseOrdersOpened ??= new Set());

function loadRazorpay() {
  if (window.Razorpay) return Promise.resolve();
  window.courseRazorpayScript ??= new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = "https://checkout.razorpay.com/v1/checkout.js";
    script.onload = resolve;
    script.onerror = () => {
      window.courseRazorpayScript = undefined;
      reject(new Error("Razorpay did not load"));
    };
    document.head.append(script);
  });
  return window.courseRazorpayScript;
}

export default function ({ data, parentElement, setTriggerValue }) {
  const button = parentElement.querySelector("button");
  const problem = parentElement.querySelector("p");
  button.textContent = data.button;
  button.style.background = data.options.theme.color;

  button.onclick = async () => {
    problem.hidden = true;
    button.disabled = true;
    try {
      await loadRazorpay();
      new window.Razorpay({
        ...data.options,
        handler: (result) => setTriggerValue("paid", result),
        modal: { confirm_close: true, ondismiss: () => { button.disabled = false; } },
      }).open();
    } catch (error) {
      console.error(error);
      problem.hidden = false;
      button.disabled = false;
    }
  };

  // Open it at once the first time, so the student does not have to press Pay twice.
  if (data.open && !opened.has(data.options.order_id)) {
    opened.add(data.options.order_id);
    button.click();
  }
}
"""
CHECKOUT_HTML = """
<button type="button"></button>
<p role="alert" hidden>Could not open the payment window. Check your internet and try again.
If you came from Instagram or another app, open this page in Chrome or Safari.</p>
"""
CHECKOUT_CSS = """
button { width: 100%; padding: .75rem 1rem; border: 0; border-radius: .5rem; color: #fff;
  font: 600 1rem var(--st-font); cursor: pointer; }
button:disabled { opacity: .6; cursor: progress; }
button:focus-visible { outline: 3px solid var(--st-text-color); outline-offset: 2px; }
p { color: #a32020; font: 1rem var(--st-font); }
"""


def course_page(runtime: Runtime, content: Content, pages: dict) -> None:
    order_id = st.query_params.get("order")
    if order_id:
        order_page(runtime, content, pages, order_id, st.query_params.get("t", ""))
        return

    # The price this visitor has on the screen, before it is drawn again below.
    price_seen = st.session_state.get("price_seen", content.price_paise)
    st.session_state.price_seen = content.price_paise

    owner_html("p", content.values["course_name"], "font-weight:600")
    owner_html("h1", content.text("headline"))
    owner_html("p", content.text("course_intro"))
    st.subheader("What you get")
    st.html(simple_markup("\n".join(f"- {point}" for point in content.lines("course_points"))))

    with st.container(border=True):
        if not (content.loaded and runtime.config.payments_ready):
            st.subheader("Payments are not available right now")
            st.write("Please try again in a few minutes.")
            return
        if not content.is_on("sales_open"):
            owner_html("h3", content.text("sales_closed_text"))
            return
        owner_html("p", content.price, "font-size:2.2rem;font-weight:700")
        st.caption("One-time payment")
        with st.form("pay", border=False):
            name = st.text_input("Full name", max_chars=100, autocomplete="name")
            email = st.text_input("Email", max_chars=200, autocomplete="email")
            phone = st.text_input("Mobile number", max_chars=20, autocomplete="tel")
            pressed = st.form_submit_button(
                content.text("pay_button").replace("$", r"\$"),
                key="pay_button",  # Keeps the click even if the price in the label changes.
                type="primary",
                width="stretch",
            )
        if pressed:
            try:
                order_id = runtime.call(
                    shop.start_order(
                        runtime.services, visitor(), name, email, phone, str(price_seen)
                    )
                )
            except Refused as error:
                st.error(error.message)
            else:
                st.session_state.open_checkout = order_id
                token = runtime.services.order_tokens.make(order_id)
                # In the address, so that reloading the page or opening it from the
                # browser's history shows the same order again.
                st.query_params.from_dict({"order": order_id, "t": token})
                st.rerun()
        st.caption("By paying you agree to the terms, privacy policy and refund policy below.")


def order_page(runtime: Runtime, content: Content, pages: dict, order_id: str, token: str) -> None:
    services = runtime.services
    if not services.order_tokens or not services.order_tokens.ok(order_id, token):
        st.header("This page is private")
        st.write("Only the person who paid can open it. If that is you, get your link again.")
        st.page_link(pages["recover"])
        return
    try:
        row, state = runtime.call(shop.load_order(services, order_id))
    except (DatabaseError, RazorpayError) as error:
        log.error("Could not load an order: %s", error)
        st.header("Please wait a moment")
        st.write("If you have paid, your payment is safe. This page will try again by itself.")
        watch_order(runtime, order_id, None)
        return

    if state == "missing":
        st.header("Order not found")
    elif state in ("created", "failed"):
        pay_for_order(runtime, content, row)
        watch_order(runtime, order_id, state)
    elif state == "preparing":
        st.header("Payment received")
        st.write(
            "Your payment is safe. We are making your channel link, and this page will show it "
            "by itself. If nothing appears after 10 minutes, contact us."
        )
        watch_order(runtime, order_id, state)
    elif state == "ready":
        st.header("Payment received")
        owner_html("p", content.text("success_text"))
        st.link_button("Join the private channel", row["invite_link"], type="primary")
        st.code(row["invite_link"], language=None)
        st.write(
            f"The link works for one person only, until {india_time(row['link_expires_at'])}. "
            "Do not share it. If somebody else opens it first, you cannot join."
        )
    elif state == "joined":
        st.header("You have joined the channel")
        st.write(
            "This link was used and no longer works. Open Telegram to find the channel in your "
            "chats. Did somebody else use your link? Contact us with the payment ID below."
        )
    elif state == "expired":
        st.header("Your link has expired")
        st.write(
            "Your payment is safe, but the link was not used in time. Contact us with the "
            "payment ID below and we will send a new one."
        )
    elif state == "removed":
        st.header("This access has ended")
        st.write("Contact us if you think this is a mistake.")

    if row and row["razorpay_payment_id"]:
        st.write("Payment ID (save it, you can use it to get your link again on any phone):")
        st.code(row["razorpay_payment_id"], language=None)
        st.caption(f"Amount: {format_rupees(row['amount'])}")


def pay_for_order(runtime: Runtime, content: Content, row: dict) -> None:
    order_id = row["razorpay_order_id"]
    amount = format_rupees(row["amount"])
    if row["status"] == "failed":
        st.header("The payment did not go through")
        st.write("You can try again. If money left your account, wait here and do not pay again.")
    else:
        st.header("Finish your payment")
        st.write("After you pay, this page shows your channel link by itself. Keep it open.")
    checkout = st.components.v2.component(
        "razorpay_checkout", html=CHECKOUT_HTML, css=CHECKOUT_CSS, js=CHECKOUT_JS
    )
    result = checkout(
        key=f"checkout-{order_id}",
        data={
            "options": shop.checkout_options(runtime.services, content, row),
            "button": f"Pay {amount} with Razorpay",
            "open": st.session_state.get("open_checkout") == order_id,
        },
        on_paid_change=lambda: None,
    )
    if result.paid:
        signed = runtime.call(
            shop.confirm_checkout(
                runtime.services,
                order_id,
                str(result.paid.get("razorpay_payment_id", "")),
                str(result.paid.get("razorpay_signature", "")),
            )
        )
        if signed:
            st.rerun()
        st.error(
            "We could not verify this payment. If money left your account, "
            "please contact us with your payment ID."
        )


@st.fragment(run_every=5)
def watch_order(runtime: Runtime, order_id: str, shown_state: str | None) -> None:
    """Checks again every few seconds and redraws the page when something changed."""
    try:
        _, state = runtime.call(shop.load_order(runtime.services, order_id))
    except (DatabaseError, RazorpayError):
        return
    if state != shown_state:
        st.rerun()


def recover_page(runtime: Runtime, pages: dict) -> None:
    st.header("Get your channel link again")
    st.write(
        "Paid but did not see your link? Enter the same details you used when paying. "
        "The payment ID starts with pay_ and is in the email from Razorpay."
    )
    with st.form("recover"):
        payment_id = st.text_input("Payment ID", max_chars=60, placeholder="pay_")
        email = st.text_input("Email", max_chars=200, autocomplete="email")
        phone = st.text_input("Mobile number", max_chars=20, autocomplete="tel")
        pressed = st.form_submit_button("Find my payment", type="primary")
    if pressed:
        try:
            order_id = runtime.call(
                shop.recover_order(runtime.services, visitor(), payment_id, email, phone)
            )
        except Refused as error:
            st.error(error.message)
            return
        token = runtime.services.order_tokens.make(order_id)
        st.switch_page(pages["course"], query_params={"order": order_id, "t": token})


def policy_page(content: Content, key: str, title: str) -> None:
    st.header(title)
    st.html(simple_markup(content.text(f"{key}_text")))
    email, phone = content.values["contact_email"], content.values["contact_phone"]
    if email or phone:
        st.subheader("How to reach us")
        for line in (email, phone):
            if line:
                owner_html("p", line)
