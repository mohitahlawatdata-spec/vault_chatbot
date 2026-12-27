"""All database access, through Supabase's REST API with the server's secret key."""

from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

PAGE_SIZE = 1000  # Supabase returns at most 1000 rows per request.


INDIA = timezone(timedelta(hours=5, minutes=30))


class DatabaseError(Exception):
    pass


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def india_time(value: str | datetime) -> str:
    moment = parse_time(value) if isinstance(value, str) else value
    return moment.astimezone(INDIA).strftime("%d %b %Y, %I:%M %p")


class Database:
    def __init__(self, url: str, key: str, transport: httpx.AsyncBaseTransport | None = None):
        self.configured = bool(url and key)
        headers = {"apikey": key}
        # Older "service_role" keys are JWTs and also need this header.
        # New "sb_secret_" keys must not be sent in it.
        if key and not key.startswith("sb_"):
            headers["Authorization"] = f"Bearer {key}"
        self._http = httpx.AsyncClient(
            base_url=(url or "http://not-configured") + "/rest/v1/",
            headers=headers,
            timeout=10,
            transport=transport,
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def _request(
        self,
        method: str,
        table: str,
        params: dict | None = None,
        json: Any = None,
        prefer: str = "",
    ) -> httpx.Response:
        if not self.configured:
            raise DatabaseError("Supabase is not set up yet")
        try:
            response = await self._http.request(
                method,
                table,
                params=params,
                json=json,
                headers={"Prefer": prefer} if prefer else None,
            )
        except httpx.HTTPError as error:
            raise DatabaseError(f"Could not reach Supabase ({type(error).__name__})") from error
        if response.is_error:
            try:
                detail = response.json().get("message", "")
            except ValueError:
                detail = ""
            raise DatabaseError(f"Supabase answered {response.status_code} for {table}: {detail}")
        return response

    async def _select(self, table: str, **params: Any) -> list[dict]:
        return (await self._request("GET", table, {"select": "*", **params})).json()

    async def _select_all(self, table: str, **params: Any) -> list[dict]:
        rows: list[dict] = []
        while True:
            page = await self._select(
                table, **params, order="id.asc", limit=PAGE_SIZE, offset=len(rows)
            )
            rows += page
            if len(page) < PAGE_SIZE:
                return rows

    async def _update(self, table: str, filters: dict, values: dict) -> list[dict]:
        """Update matching rows and return them. An empty list means nothing matched."""
        response = await self._request("PATCH", table, filters, values, "return=representation")
        return response.json()

    async def _count(self, table: str, **filters: Any) -> int:
        response = await self._request(
            "GET", table, {"select": "*", "limit": 1, **filters}, prefer="count=exact"
        )
        return int(response.headers["content-range"].split("/")[1])

    # --- settings -------------------------------------------------------------

    async def load_settings(self) -> dict[str, str]:
        return {row["key"]: row["value"] for row in await self._select("settings")}

    async def save_settings(self, values: dict[str, str]) -> None:
        now = utc_now().isoformat()
        rows = [{"key": key, "value": value, "updated_at": now} for key, value in values.items()]
        await self._request(
            "POST", "settings", {"on_conflict": "key"}, rows, "resolution=merge-duplicates"
        )

    async def delete_settings(self, keys: list[str]) -> None:
        await self._request("DELETE", "settings", {"key": f"in.({','.join(keys)})"})

    # --- knowledge ------------------------------------------------------------

    async def list_knowledge(self, active_only: bool = True) -> list[dict]:
        filters = {"is_active": "is.true"} if active_only else {}
        return await self._select_all("knowledge", **filters)

    async def add_knowledge(self, question: str, answer: str, topic: str) -> None:
        await self._request(
            "POST", "knowledge", json={"question": question, "answer": answer, "topic": topic}
        )

    async def update_knowledge(self, row_id: int, values: dict) -> None:
        values = {**values, "updated_at": utc_now().isoformat()}
        await self._update("knowledge", {"id": f"eq.{row_id}"}, values)

    async def delete_knowledge(self, row_id: int) -> None:
        await self._request("DELETE", "knowledge", {"id": f"eq.{row_id}"})

    # --- students and messages --------------------------------------------------

    async def save_student(self, telegram_id: int, name: str, username: str | None) -> None:
        await self._request(
            "POST",
            "students",
            {"on_conflict": "telegram_id"},
            {"telegram_id": telegram_id, "name": name, "username": username},
            "resolution=merge-duplicates",
        )

    async def count_students(self) -> int:
        return await self._count("students")

    async def recent_messages(self, telegram_id: int, limit: int) -> list[dict]:
        if limit < 1:
            return []
        rows = await self._select(
            "messages", telegram_id=f"eq.{telegram_id}", order="id.desc", limit=limit
        )
        return rows[::-1]

    async def count_questions_since(self, telegram_id: int, since: datetime) -> int:
        return await self._count(
            "messages",
            telegram_id=f"eq.{telegram_id}",
            role="eq.user",
            created_at=f"gte.{since.isoformat()}",
        )

    async def save_exchange(self, telegram_id: int, question: str, answer: str) -> None:
        await self._request(
            "POST",
            "messages",
            json=[
                {"telegram_id": telegram_id, "role": "user", "text": question},
                {"telegram_id": telegram_id, "role": "assistant", "text": answer},
            ],
        )

    async def delete_messages(self, telegram_id: int) -> None:
        await self._request("DELETE", "messages", {"telegram_id": f"eq.{telegram_id}"})

    async def delete_messages_before(self, moment: datetime) -> None:
        await self._request("DELETE", "messages", {"created_at": f"lt.{moment.isoformat()}"})

    # --- payments ---------------------------------------------------------------

    async def add_order(
        self, order_id: str, name: str, email: str, phone: str, amount: int
    ) -> None:
        await self._request(
            "POST",
            "payments",
            json={
                "razorpay_order_id": order_id,
                "name": name,
                "email": email,
                "phone": phone,
                "amount": amount,
            },
        )

    async def find_payment(self, column: str, value: Any) -> dict | None:
        rows = await self._select("payments", **{column: f"eq.{value}"}, limit=1)
        return rows[0] if rows else None

    async def list_payments(self, status: str | None = None) -> list[dict]:
        return await self._select_all("payments", **({"status": f"eq.{status}"} if status else {}))

    async def recent_payments(self, limit: int) -> list[dict]:
        return await self._select("payments", order="id.desc", limit=limit)

    async def paid_without_link(self) -> list[dict]:
        return await self._select(
            "payments", status="eq.paid", invite_link="is.null", order="id.asc"
        )

    async def unpaid_orders(self, since: datetime) -> list[dict]:
        return await self._select_all(
            "payments", status="in.(created,failed)", created_at=f"gte.{since.isoformat()}"
        )

    async def mark_paid(self, order_id: str, payment_id: str) -> bool:
        """True only for the one call that turned this order into a paid one."""
        return bool(
            await self._update(
                "payments",
                {"razorpay_order_id": f"eq.{order_id}", "status": "in.(created,failed)"},
                {"status": "paid", "razorpay_payment_id": payment_id},
            )
        )

    async def mark_failed(self, order_id: str) -> None:
        await self._update(
            "payments",
            {"razorpay_order_id": f"eq.{order_id}", "status": "eq.created"},
            {"status": "failed"},
        )

    async def mark_removed(self, row_id: int) -> None:
        await self._update("payments", {"id": f"eq.{row_id}"}, {"status": "removed"})

    async def store_link(self, row_id: int, link: str, expires_at: datetime) -> bool:
        """Saves the link unless the payment already has one."""
        return bool(
            await self._update(
                "payments",
                {"id": f"eq.{row_id}", "status": "eq.paid", "invite_link": "is.null"},
                {"invite_link": link, "link_expires_at": expires_at.isoformat()},
            )
        )

    async def clear_link(self, row_id: int) -> bool:
        """Clears the link so a new one can be made, unless somebody has joined."""
        return bool(
            await self._update(
                "payments",
                {"id": f"eq.{row_id}", "joined_telegram_id": "is.null"},
                {"invite_link": None, "link_expires_at": None},
            )
        )

    async def mark_joined(self, row_id: int, telegram_id: int) -> bool:
        return bool(
            await self._update(
                "payments",
                {"id": f"eq.{row_id}", "joined_telegram_id": "is.null"},
                {"joined_telegram_id": telegram_id},
            )
        )
