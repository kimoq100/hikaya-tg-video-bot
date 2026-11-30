"""Persistent storage: Supabase (PostgREST over HTTPS) with an in-memory fallback.

GitHub Actions runners are wiped after every run, so real data lives in Supabase.
If SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY are missing the bot still works but
keeps data in memory only (lost on restart) and says so in the logs.
Keys are read from environment variables and are never logged.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from typing import Any, Optional

import httpx

log = logging.getLogger("db")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class MemoryBackend:
    persistent = False

    def __init__(self) -> None:
        self.tables: dict[str, list[dict]] = {}
        self._seq = 0

    def _t(self, name: str) -> list[dict]:
        return self.tables.setdefault(name, [])

    def _match(self, row: dict, eq: dict, gte: dict, neq: dict) -> bool:
        for k, v in eq.items():
            if row.get(k) != v:
                return False
        for k, v in neq.items():
            if row.get(k) == v:
                return False
        for k, v in gte.items():
            if row.get(k) is None or row.get(k) < v:
                return False
        return True

    async def select(self, table, eq=None, gte=None, neq=None, order=None, desc=True,
                     limit=None, offset=0, count=False):
        rows = [r for r in self._t(table) if self._match(r, eq or {}, gte or {}, neq or {})]
        total = len(rows)
        if order:
            rows.sort(key=lambda r: (r.get(order) is None, r.get(order)), reverse=desc)
        rows = rows[offset:]
        if limit is not None:
            rows = rows[:limit]
        return [dict(r) for r in rows], total

    async def insert(self, table, row):
        row = dict(row)
        self._seq += 1
        row.setdefault("id", self._seq)
        row.setdefault("created_at", now_iso())
        self._t(table).append(row)
        return dict(row)

    async def upsert(self, table, row, conflict):
        keys = conflict.split(",")
        for existing in self._t(table):
            if all(existing.get(k) == row.get(k) for k in keys):
                existing.update(row)
                return dict(existing)
        return await self.insert(table, row)

    async def update(self, table, eq, values):
        n = 0
        for r in self._t(table):
            if self._match(r, eq, {}, {}):
                r.update(values)
                n += 1
        return n


class SupabaseBackend:
    persistent = True

    def __init__(self, url: str, key: str) -> None:
        self.base = url.rstrip("/") + "/rest/v1"
        self.headers = {"apikey": key, "Content-Type": "application/json"}
        if not key.startswith("sb_"):  # legacy JWT keys also go in Authorization; new sb_secret_ keys must not
            self.headers["Authorization"] = f"Bearer {key}"
        self.client = httpx.AsyncClient(timeout=20)

    async def _req(self, method: str, table: str, params=None, json=None, headers=None):
        h = dict(self.headers)
        h.update(headers or {})
        last: Optional[Exception] = None
        for attempt in range(3):  # limited retry on network errors
            try:
                r = await self.client.request(
                    method, f"{self.base}/{table}", params=params, json=json, headers=h
                )
                if r.status_code >= 500:
                    raise httpx.HTTPError(f"HTTP {r.status_code}")
                if r.status_code >= 400:
                    raise RuntimeError(f"db {method} {table} -> {r.status_code}: {r.text[:200]}")
                return r
            except httpx.HTTPError as exc:
                last = exc
        raise RuntimeError(f"db unreachable: {type(last).__name__}")

    @staticmethod
    def _filters(eq, gte, neq) -> dict:
        p: dict[str, Any] = {}
        for k, v in (eq or {}).items():
            p[k] = f"eq.{str(v).lower() if isinstance(v, bool) else v}"
        for k, v in (neq or {}).items():
            p[k] = f"neq.{v}"
        for k, v in (gte or {}).items():
            p[k] = f"gte.{v}"
        return p

    async def select(self, table, eq=None, gte=None, neq=None, order=None, desc=True,
                     limit=None, offset=0, count=False):
        params = self._filters(eq, gte, neq)
        params["select"] = "*"
        if order:
            params["order"] = f"{order}.{'desc' if desc else 'asc'}"
        if limit is not None:
            params["limit"] = limit
        if offset:
            params["offset"] = offset
        hdr = {"Prefer": "count=exact"} if count else {}
        r = await self._req("GET", table, params=params, headers=hdr)
        total = len(r.json())
        cr = r.headers.get("content-range", "")
        if count and "/" in cr and cr.split("/")[-1].isdigit():
            total = int(cr.split("/")[-1])
        return r.json(), total

    async def insert(self, table, row):
        r = await self._req("POST", table, json=row, headers={"Prefer": "return=representation"})
        data = r.json()
        return data[0] if data else row

    async def upsert(self, table, row, conflict):
        r = await self._req(
            "POST", table, params={"on_conflict": conflict}, json=row,
            headers={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        data = r.json()
        return data[0] if data else row

    async def update(self, table, eq, values):
        r = await self._req("PATCH", table, params=self._filters(eq, None, None), json=values,
                            headers={"Prefer": "return=representation"})
        return len(r.json())


def make_backend():
    url = os.getenv("SUPABASE_URL", "").strip()
    key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if url and key:
        log.info("storage: Supabase (persistent)")
        return SupabaseBackend(url, key)
    log.warning("storage: SUPABASE_URL/SUPABASE_SERVICE_ROLE_KEY not set -> in-memory only, data is lost on restart")
    return MemoryBackend()
