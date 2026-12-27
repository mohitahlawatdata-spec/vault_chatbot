"""The owner's admin page. Login is a one-time link that the bot sends to the owner."""

import logging

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .content import GROUPS, PLACEHOLDERS, Content, check_group, payment_details_in
from .db import DatabaseError

log = logging.getLogger(__name__)
SESSION_COOKIE = "admin_session"


class NotLoggedIn(Exception):
    pass


def session_of(request: Request) -> str:
    auth = request.app.state.services.admin_auth
    session = request.cookies.get(SESSION_COOKIE, "")
    if auth is None or not auth.session_ok(session):
        raise NotLoggedIn
    return session


async def form_session(request: Request, form_token: str = Form("")) -> str:
    """Every form must carry a token that only our own admin pages know."""
    session = session_of(request)
    if not request.app.state.services.admin_auth.form_ok(session, form_token):
        raise NotLoggedIn
    return session


router = APIRouter(prefix="/admin")


def render(request: Request, template: str, status: int = 200, **values) -> HTMLResponse:
    services = request.app.state.services
    session = request.cookies.get(SESSION_COOKIE, "")
    values["form_token"] = services.admin_auth.form_token(session) if services.admin_auth else ""
    values.setdefault("saved", request.query_params.get("saved"))
    return services.templates.TemplateResponse(request, template, values, status_code=status)


def login_page(request: Request, status: int = 200, error: str = "") -> HTMLResponse:
    return render(request, "admin/login.html", status, error=error)


@router.get("/login")
async def login_form(request: Request):
    return login_page(request)


@router.post("/login")
async def login(request: Request, token: str = Form("")):
    services = request.app.state.services
    session = services.admin_auth.use_login_token(token) if services.admin_auth else None
    if session is None:
        return login_page(request, 403, "This link is old or was already used.")
    response = RedirectResponse("/admin", 303)
    response.set_cookie(
        SESSION_COOKIE,
        session,
        httponly=True,
        secure=services.config.secure_cookies,
        samesite="lax",
        path="/admin",
    )
    return response


@router.post("/logout", dependencies=[Depends(form_session)])
async def logout():
    response = RedirectResponse("/admin/login", 303)
    response.delete_cookie(SESSION_COOKIE, path="/admin")
    return response


def settings_page(
    request: Request, content: Content, status: int = 200, group: str = "", form=None, errors=None
) -> HTMLResponse:
    return render(
        request,
        "admin/settings.html",
        status,
        tab="settings",
        groups=GROUPS,
        c=content,
        placeholders=PLACEHOLDERS,
        # After a mistake, show what the owner typed so that nothing is lost.
        typed=form or {},
        typed_group=group,
        errors=errors or {},
    )


@router.get("", dependencies=[Depends(session_of)])
async def settings(request: Request):
    return settings_page(request, await request.app.state.services.content.fresh())


@router.post("/settings/{group_key}", dependencies=[Depends(form_session)])
async def save_settings(request: Request, group_key: str):
    services = request.app.state.services
    group = next((group for group in GROUPS if group.key == group_key), None)
    if group is None:
        return RedirectResponse("/admin", 303)
    form = {key: str(value) for key, value in (await request.form()).items()}
    values, errors = check_group(group, form, services.config.base_url)
    if errors:
        content = await services.content.fresh()
        return settings_page(request, content, 400, group.key, form, errors)
    await services.content.save(values)
    log.info("The owner changed the settings in '%s'", group.title)
    return RedirectResponse(f"/admin?saved={group.key}#{group.key}", 303)


async def notes_page(request: Request, status: int = 200, error: str = "", form=None):
    rows = await request.app.state.services.db.list_knowledge(active_only=False)
    return render(
        request, "admin/notes.html", status, tab="notes", rows=rows, error=error, form=form or {}
    )


@router.get("/notes", dependencies=[Depends(session_of)])
async def notes(request: Request):
    return await notes_page(request)


@router.post("/notes", dependencies=[Depends(form_session)])
async def save_note(
    request: Request,
    note_id: int | None = Form(None),
    question: str = Form(""),
    answer: str = Form(""),
    topic: str = Form(""),
    is_active: str = Form(""),
):
    """Adds a note, or changes the one with the given ID."""
    services = request.app.state.services
    question, answer, topic = question.strip(), answer.strip(), topic.strip() or "General"
    error = ""
    if not question or not answer:
        error = "Write both a question and an answer."
    elif len(question) > 500 or len(answer) > 3500 or len(topic) > 100:
        error = "This is too long. Split it into smaller notes."
    elif found := payment_details_in(f"{question}\n{answer}", services.config.base_url):
        error = f"This contains {found}. Telegram does not allow that in the bot."
    if error:
        form = {
            "id": note_id,
            "question": question,
            "answer": answer,
            "topic": topic,
            "is_active": bool(is_active),
        }
        return await notes_page(request, 400, error, form)
    if note_id is None:
        await services.db.add_knowledge(question, answer, topic)
    else:
        await services.db.update_knowledge(
            note_id,
            {
                "question": question,
                "answer": answer,
                "topic": topic,
                "is_active": bool(is_active),
            },
        )
    return RedirectResponse("/admin/notes?saved=1", 303)


@router.post("/notes/{note_id}/delete", dependencies=[Depends(form_session)])
async def delete_note(request: Request, note_id: int):
    await request.app.state.services.db.delete_knowledge(note_id)
    return RedirectResponse("/admin/notes?saved=1", 303)


@router.get("/payments", dependencies=[Depends(session_of)])
async def payments(request: Request):
    rows = await request.app.state.services.db.recent_payments(200)
    return render(request, "admin/payments.html", tab="payments", rows=rows)


async def not_logged_in(request: Request, _: NotLoggedIn) -> HTMLResponse:
    return login_page(request, 403)


async def database_problem(request: Request, error: DatabaseError) -> HTMLResponse:
    log.error("Admin page problem: %s", error)
    return render(request, "admin/problem.html", 503, error=str(error))
