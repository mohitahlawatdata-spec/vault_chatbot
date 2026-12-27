"""The start file for Streamlit: the website, the owner's page and the bot in one app."""

import os
from dataclasses import replace

import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError

from app import st_owner, st_student
from app.config import load_config
from app.db import DatabaseError
from app.runtime import get_runtime
from app.shop import POLICIES
from app.st_common import owner_html


def read_config():
    try:
        for name, value in st.secrets.items():
            if isinstance(value, str | int):
                os.environ[name] = str(value)
    except StreamlitSecretNotFoundError:
        pass  # On your own computer the settings can come from a .env file instead.
    config = load_config()
    if not os.environ.get("BASE_URL", "").strip():
        config = replace(config, missing=(*config.missing, "BASE_URL"))
    return replace(config, admin_path="/admin?login={token}")


runtime = get_runtime(read_config())
content = runtime.call(runtime.services.content.get())

st.set_page_config(page_title=content.values["course_name"], page_icon=":material/school:")

# The owner's main colour, on every filled button.
st.html(
    '<style>[data-testid*="Button-primary"] { background: %s !important; }</style>'
    % content.values["accent_color"]
)

pages = {
    "course": st.Page(
        lambda: st_student.course_page(runtime, content, pages), title="Course", default=True
    ),
    "recover": st.Page(
        lambda: st_student.recover_page(runtime, pages),
        title="Get my channel link again",
        url_path="recover",
    ),
    "admin": st.Page(lambda: st_owner.admin_page(runtime), title="Owner", url_path="admin"),
}
for key, title in POLICIES.items():
    pages[key] = st.Page(
        lambda key=key, title=title: st_student.policy_page(content, key, title),
        title=title,
        url_path=key,
    )

page = st.navigation(list(pages.values()), position="hidden")
owner_html("p", content.values["business_name"], "font-weight:600")
try:
    page.run()
except DatabaseError:
    st.error("The database did not answer. Please reload the page in a minute.")

if page.url_path != "admin":
    st.divider()
    with st.container(horizontal=True):
        for key in ("course", "recover", *POLICIES):
            st.page_link(pages[key])
