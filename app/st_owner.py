"""The owner's admin page on Streamlit."""

import streamlit as st

from .content import GROUPS, PLACEHOLDERS, check_group, format_rupees
from .db import india_time
from .runtime import Runtime
from .shop import check_note


def admin_page(runtime: Runtime) -> None:
    auth = runtime.services.admin_auth
    if auth is None or not auth.session_ok(st.session_state.get("admin_session", "")):
        login(runtime)
        return
    st.title("Admin")
    with st.container(horizontal=True, vertical_alignment="center"):
        section = st.segmented_control(
            "Section",
            ["Price and texts", "Course notes", "Payments"],
            default="Price and texts",
            label_visibility="collapsed",
        )
        if st.button("Log out", type="tertiary"):
            del st.session_state.admin_session
            st.rerun()
    if message := st.session_state.pop("admin_saved", None):
        st.success(message)
    if section == "Course notes":
        notes_section(runtime)
    elif section == "Payments":
        payments_section(runtime)
    else:
        settings_section(runtime)


def login(runtime: Runtime) -> None:
    st.header("Owner login")
    token = st.query_params.get("login")
    if token and st.button("Log in", type="primary"):
        auth = runtime.services.admin_auth
        session = auth.use_login_token(token) if auth else None
        st.query_params.clear()
        if session:
            st.session_state.admin_session = session
            st.rerun()
        st.error("This link is old or was already used.")
    if not token:
        st.write("Send **/admin** to your bot in Telegram and open the link it gives you.")


def saved(message: str) -> None:
    """Redraws the page with fresh values in every box."""
    st.session_state.admin_saved = message
    st.session_state.admin_version = st.session_state.get("admin_version", 0) + 1
    st.rerun()


def widget_key(name: str) -> str:
    return f"{name}-{st.session_state.get('admin_version', 0)}"


def settings_section(runtime: Runtime) -> None:
    content = runtime.call(runtime.services.content.fresh())
    group = st.selectbox("What do you want to change?", GROUPS, format_func=lambda g: g.title)
    st.write(group.intro)
    st.caption(
        "Clear a box and save to get the starting text back. These words are replaced with the "
        "current value: " + " ".join(f"`{{{name}}}`" for name in PLACEHOLDERS)
    )
    errors = st.session_state.pop("admin_errors", {})
    typed = {}
    with st.form(widget_key(f"form-{group.key}")):
        for setting in group.settings:
            key, value = widget_key(setting.key), content.values[setting.key]
            if setting.kind == "yesno":
                checked = st.checkbox(setting.label, value == "yes", key=key)
                typed[setting.key] = "yes" if checked else ""
            elif setting.kind == "long":
                typed[setting.key] = st.text_area(
                    setting.label, value, key=key, height="content", help=setting.help or None
                )
            elif setting.kind == "color":
                typed[setting.key] = st.color_picker(setting.label, value, key=key)
            else:
                typed[setting.key] = st.text_input(
                    setting.label, value, key=key, help=setting.help or None
                )
            if setting.key in errors:
                st.error(errors[setting.key])
        pressed = st.form_submit_button("Save", type="primary")
    if errors:
        st.error("Nothing was saved. Correct the boxes marked above.")
    if pressed:
        values, errors = check_group(group, typed, runtime.config.base_url)
        if errors:
            st.session_state.admin_errors = errors
            st.rerun()
        runtime.call(runtime.services.content.save(values))
        saved(f"Saved: {group.title}.")


def note_form(runtime: Runtime, note: dict | None) -> None:
    name = f"note-{note['id']}" if note else "note-new"
    note = note or {"id": None, "question": "", "answer": "", "topic": "General"}
    with st.form(widget_key(name), border=False):
        question = st.text_input("Question", note["question"], max_chars=500)
        answer = st.text_area("Answer", note["answer"], max_chars=3500)
        topic = st.text_input("Topic", note["topic"], max_chars=100)
        active = note["id"] is None or st.checkbox("The bot uses this note", note["is_active"])
        with st.container(horizontal=True):
            save = st.form_submit_button("Save note" if note["id"] else "Add note", type="primary")
            delete = note["id"] is not None and st.form_submit_button("Delete note")
    if save:
        question, answer, topic = question.strip(), answer.strip(), topic.strip() or "General"
        if error := check_note(question, answer, topic, runtime.config.base_url):
            st.error(f"Not saved. {error}")
            return
        db = runtime.services.db
        if note["id"] is None:
            runtime.call(db.add_knowledge(question, answer, topic))
        else:
            runtime.call(
                db.update_knowledge(
                    note["id"],
                    {"question": question, "answer": answer, "topic": topic, "is_active": active},
                )
            )
        saved("Saved. The bot uses it from now on.")
    if delete:
        confirm_delete(runtime, note)


@st.dialog("Delete this note?")
def confirm_delete(runtime: Runtime, note: dict) -> None:
    st.text(note["question"])
    st.write("This cannot be undone.")
    if st.button("Delete", type="primary"):
        runtime.call(runtime.services.db.delete_knowledge(note["id"]))
        saved("The note is deleted.")


def notes_section(runtime: Runtime) -> None:
    st.write(
        "The AI answers only from these notes, and /faq shows them. Do not write prices or "
        "payment details here, because Telegram does not allow them in the bot."
    )
    rows = runtime.call(runtime.services.db.list_knowledge(active_only=False))
    with st.container(border=True):
        st.subheader("Add a note")
        note_form(runtime, None)
    if not rows:
        st.info("There are no notes yet, so the AI cannot answer anything.")
    for row in rows:
        with st.expander(row["question"] + ("" if row["is_active"] else " (off)")):
            note_form(runtime, row)


def payments_section(runtime: Runtime) -> None:
    st.write(
        'The latest 200 orders. "created" means the student has not paid. To make a new link or '
        "remove someone, send `/resend` or `/remove` with the payment ID to your bot."
    )
    rows = runtime.call(runtime.services.db.recent_payments(200))
    if not rows:
        st.info("No orders yet.")
        return

    def channel(row: dict) -> str:
        if row["status"] != "paid":
            return ""
        if row["joined_telegram_id"]:
            return "joined"
        return "link not used yet" if row["invite_link"] else "making the link"

    st.dataframe(
        [
            {
                "Date": india_time(row["created_at"]),
                "Name": row["name"],
                "Amount": format_rupees(row["amount"]),
                "Status": row["status"],
                "Channel": channel(row),
                "Payment ID": row["razorpay_payment_id"] or "",
                "Email": row["email"],
                "Phone": row["phone"],
            }
            for row in rows
        ],
        hide_index=True,
    )
