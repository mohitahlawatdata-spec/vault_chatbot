"""Small helpers for the Streamlit pages."""

import streamlit as st
from markupsafe import escape


def owner_html(tag: str, text: str, style: str = "") -> None:
    """Shows a text exactly as written. st.write would treat signs like $ and * as formatting."""
    st.html(f'<{tag} style="margin:0;padding:0;{style}">{escape(text)}</{tag}>')


def visitor() -> str:
    return st.context.ip_address or "unknown"
