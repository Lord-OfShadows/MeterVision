"""
A small stand-in for the Supabase Python client that executes the
PostgREST-style query builder calls used by the services as real SQL
against a local PostgreSQL database (with all migrations applied).

It lets the API tests exercise the real schema: CHECK / FK / UNIQUE
constraints, partial unique indexes and the plpgsql workflow functions.
Only the subset of the builder API used by this codebase is implemented.

Every statement runs inside a SAVEPOINT on one connection, and the test
fixture rolls the whole transaction back afterwards.
"""

from __future__ import annotations

import datetime as _dt
import json
import re
import uuid
from decimal import Decimal
from types import SimpleNamespace

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from postgrest.exceptions import APIError

# (base_table, embedded_table) -> (base_column, embedded_column)
FOREIGN_KEYS = {
    ("meter_readings", "consumers"): ("consumer_id", "id"),
    ("sync_queue", "meter_readings"): ("reading_id", "id"),
    ("anomalies", "meter_readings"): ("reading_id", "id"),
}

JSONB_COLUMNS = {"details", "raw_output", "metadata"}


def _to_json_value(value):
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (_dt.datetime, _dt.date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _to_json_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_to_json_value(v) for v in value]
    return value


def _param(column: str, value):
    if column in JSONB_COLUMNS and value is not None and not isinstance(value, str):
        return Jsonb(value)
    return value


class PgClient:

    def __init__(self, conn: psycopg.Connection):
        self.conn = conn
        self.storage = FakeStorage()
        self.statements: list[str] = []

    def table(self, name: str) -> "Query":
        return Query(self, name)

    def rpc(self, function: str, params: dict) -> "RpcCall":
        return RpcCall(self, function, params)

    # ------------------------------------------------------------
    def run(self, query, params=()):
        with self.conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SAVEPOINT sp")
            try:
                cur.execute(query, params)
                rows = cur.fetchall() if cur.description else []
                cur.execute("RELEASE SAVEPOINT sp")
            except psycopg.Error as exc:
                cur.execute("ROLLBACK TO SAVEPOINT sp")
                diag = exc.diag
                raise APIError(
                    {
                        "code": exc.sqlstate,
                        "message": diag.message_primary or str(exc),
                        "details": diag.message_detail,
                        "hint": diag.message_hint,
                    }
                ) from None
        return [{k: _to_json_value(v) for k, v in row.items()} for row in rows]


class RpcCall:

    def __init__(self, client: PgClient, function: str, params: dict):
        self.client, self.function, self.params = client, function, params

    def execute(self):
        # PostgREST resolves RPC arguments by name and casts JSON values to
        # the declared parameter types; mirror that with explicit casts.
        types = self.client.run(
            "SELECT unnest(proargnames) AS name, unnest(proargtypes::regtype[])::text AS type "
            "FROM pg_proc WHERE proname = %s",
            (self.function,),
        )
        type_of = {row["name"]: row["type"] for row in types}
        args = sql.SQL(", ").join(
            sql.SQL("{} := {}::{}").format(
                sql.Identifier(k), sql.Placeholder(), sql.SQL(type_of.get(k, "text"))
            )
            for k in self.params
        )
        query = sql.SQL("SELECT {}({}) AS result").format(sql.Identifier(self.function), args)
        rows = self.client.run(query, list(self.params.values()))
        return SimpleNamespace(data=rows[0]["result"] if rows else None, count=None)


class Query:

    def __init__(self, client: PgClient, table: str):
        self.client = client
        self.table = table
        self.mode = "select"
        self.columns = "*"
        self.embed: tuple[str, list[str]] | None = None
        self.count_mode = None
        self.filters: list[tuple] = []
        self.orders: list[tuple[str, bool]] = []
        self.limit_n: int | None = None
        self.offset_n: int | None = None
        self.payload = None
        self.on_conflict = None
        self.ignore_duplicates = False
        self.single = False

    # ---------------- statement kind ----------------
    def select(self, columns: str = "*", count: str | None = None):
        self.mode, self.count_mode = "select", count
        match = re.match(r"^\s*(.*?)\s*,\s*(\w+)!inner\(([^)]*)\)\s*$", columns)
        if match:
            self.columns = match.group(1)
            self.embed = (match.group(2), [c.strip() for c in match.group(3).split(",")])
        else:
            self.columns = columns
        return self

    def insert(self, payload):
        self.mode, self.payload = "insert", payload
        return self

    def upsert(self, payload, on_conflict: str | None = None, ignore_duplicates: bool = False, **_):
        self.mode, self.payload = "upsert", payload
        self.on_conflict, self.ignore_duplicates = on_conflict, ignore_duplicates
        return self

    def update(self, payload):
        self.mode, self.payload = "update", payload
        return self

    def delete(self):
        self.mode = "delete"
        return self

    # ---------------- filters ----------------
    def _f(self, op, column, value=None):
        self.filters.append((op, column, value))
        return self

    def eq(self, c, v): return self._f("=", c, v)
    def neq(self, c, v): return self._f("<>", c, v)
    def gt(self, c, v): return self._f(">", c, v)
    def gte(self, c, v): return self._f(">=", c, v)
    def lt(self, c, v): return self._f("<", c, v)
    def lte(self, c, v): return self._f("<=", c, v)
    def ilike(self, c, v): return self._f("ILIKE", c, v)
    def like(self, c, v): return self._f("LIKE", c, v)
    def in_(self, c, v): return self._f("IN", c, list(v))

    def is_(self, c, v):
        return self._f("IS NULL" if v in (None, "null") else "IS NOT NULL", c)

    def or_(self, expression: str):
        parts = []
        for part in expression.split(","):
            column, op, value = part.split(".", 2)
            parts.append((column, op, value))
        self.filters.append(("OR", None, parts))
        return self

    def order(self, column: str, desc: bool = False, **_):
        self.orders.append((column, desc))
        return self

    def limit(self, n: int):
        self.limit_n = n
        return self

    def range(self, start: int, end: int):
        self.offset_n, self.limit_n = start, end - start + 1
        return self

    def maybe_single(self):
        self.single = True
        self.limit_n = 1
        return self

    # ---------------- SQL building ----------------
    def _col(self, column: str):
        if "." in column:
            table, col = column.split(".", 1)
            return sql.Identifier(table, col)
        return sql.Identifier(self.table, column)

    def _where(self):
        clauses, params = [], []
        for op, column, value in self.filters:
            if op == "OR":
                ors = []
                for col, o, v in value:
                    if o == "is" and v == "null":
                        ors.append(sql.SQL("{} IS NULL").format(self._col(col)))
                    elif o == "eq":
                        ors.append(sql.SQL("{}::text = {}").format(self._col(col), sql.Placeholder()))
                        params.append(v)
                    else:
                        raise NotImplementedError(o)
                clauses.append(sql.SQL("(") + sql.SQL(" OR ").join(ors) + sql.SQL(")"))
            elif op in ("IS NULL", "IS NOT NULL"):
                clauses.append(sql.SQL("{} " + op).format(self._col(column)))
            elif op == "IN":
                clauses.append(sql.SQL("{}::text = ANY({})").format(self._col(column), sql.Placeholder()))
                params.append([str(v) for v in value])
            elif op in ("ILIKE", "LIKE"):
                clauses.append(sql.SQL("{}::text " + op + " {}").format(self._col(column), sql.Placeholder()))
                params.append(value)
            else:
                clauses.append(sql.SQL("{} " + op + " {}").format(self._col(column), sql.Placeholder()))
                params.append(value)
        if not clauses:
            return sql.SQL(""), params
        return sql.SQL(" WHERE ") + sql.SQL(" AND ").join(clauses), params

    def _from(self):
        base = sql.Identifier(self.table)
        if not self.embed:
            return base
        embed_table, _ = self.embed
        base_col, embed_col = FOREIGN_KEYS[(self.table, embed_table)]
        return sql.SQL("{} JOIN {} ON {} = {}").format(
            base, sql.Identifier(embed_table),
            sql.Identifier(self.table, base_col), sql.Identifier(embed_table, embed_col),
        )

    def _select_list(self):
        if self.columns.strip() == "*":
            cols = sql.SQL("{}.*").format(sql.Identifier(self.table))
        else:
            cols = sql.SQL(", ").join(
                sql.Identifier(self.table, c.strip()) for c in self.columns.split(",") if c.strip()
            )
        if self.embed:
            embed_table, embed_cols = self.embed
            obj = sql.SQL("json_build_object({})").format(
                sql.SQL(", ").join(
                    sql.SQL("{}, {}").format(sql.Literal(c), sql.Identifier(embed_table, c)) for c in embed_cols
                )
            )
            cols = cols + sql.SQL(", ") + obj + sql.SQL(" AS {}").format(sql.Identifier(embed_table))
        return cols

    def execute(self):
        where, params = self._where()

        if self.mode == "select":
            count = None
            if self.count_mode:
                rows = self.client.run(sql.SQL("SELECT COUNT(*) AS n FROM ") + self._from() + where, params)
                count = rows[0]["n"]
            query = sql.SQL("SELECT ") + self._select_list() + sql.SQL(" FROM ") + self._from() + where
            if self.orders:
                query += sql.SQL(" ORDER BY ") + sql.SQL(", ").join(
                    sql.SQL("{} {}").format(self._col(c), sql.SQL("DESC" if d else "ASC")) for c, d in self.orders
                )
            if self.limit_n is not None:
                query += sql.SQL(" LIMIT {}").format(sql.Literal(self.limit_n))
            if self.offset_n:
                query += sql.SQL(" OFFSET {}").format(sql.Literal(self.offset_n))
            data = self.client.run(query, params)
            if self.single:
                data = data[0] if data else None
            return SimpleNamespace(data=data, count=count)

        if self.mode in ("insert", "upsert"):
            rows = self.payload if isinstance(self.payload, list) else [self.payload]
            out = []
            for row in rows:
                cols = list(row.keys())
                query = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                    sql.Identifier(self.table),
                    sql.SQL(", ").join(map(sql.Identifier, cols)),
                    sql.SQL(", ").join(sql.Placeholder() * len(cols)),
                )
                if self.mode == "upsert":
                    targets = [c.strip() for c in (self.on_conflict or "id").split(",")]
                    target = sql.SQL(", ").join(map(sql.Identifier, targets))
                    if self.ignore_duplicates:
                        query += sql.SQL(" ON CONFLICT ({}) DO NOTHING").format(target)
                    else:
                        updates = [c for c in cols if c not in targets]
                        query += sql.SQL(" ON CONFLICT ({}) DO UPDATE SET {}").format(
                            target,
                            sql.SQL(", ").join(
                                sql.SQL("{} = EXCLUDED.{}").format(sql.Identifier(c), sql.Identifier(c)) for c in updates
                            ) if updates else sql.SQL("{} = EXCLUDED.{}").format(sql.Identifier(targets[0]), sql.Identifier(targets[0])),
                        )
                query += sql.SQL(" RETURNING *")
                out.extend(self.client.run(query, [_param(c, row[c]) for c in cols]))
            return SimpleNamespace(data=out, count=None)

        if self.mode == "update":
            cols = list(self.payload.keys())
            query = sql.SQL("UPDATE {} SET {}").format(
                sql.Identifier(self.table),
                sql.SQL(", ").join(sql.SQL("{} = {}").format(sql.Identifier(c), sql.Placeholder()) for c in cols),
            ) + where + sql.SQL(" RETURNING *")
            data = self.client.run(query, [_param(c, self.payload[c]) for c in cols] + params)
            return SimpleNamespace(data=data, count=None)

        if self.mode == "delete":
            query = sql.SQL("DELETE FROM {}").format(sql.Identifier(self.table)) + where + sql.SQL(" RETURNING *")
            return SimpleNamespace(data=self.client.run(query, params), count=None)

        raise NotImplementedError(self.mode)


class FakeStorage:
    """In-memory Supabase Storage."""

    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.fail_remove = False

    def from_(self, bucket: str):
        return _Bucket(self, bucket)


class _Bucket:

    def __init__(self, storage: FakeStorage, bucket: str):
        self.storage, self.bucket = storage, bucket

    def upload(self, path, data, options=None):
        key = f"{self.bucket}/{path}"
        if key in self.storage.objects:
            raise RuntimeError("Duplicate")
        self.storage.objects[key] = bytes(data)
        return SimpleNamespace(path=path)

    def get_public_url(self, path):
        return f"http://storage.local/storage/v1/object/public/{self.bucket}/{path}"

    def create_signed_url(self, path, expires_in):
        return {"signedURL": f"http://storage.local/signed/{self.bucket}/{path}?exp={expires_in}"}

    def download(self, path):
        return self.storage.objects[f"{self.bucket}/{path}"]

    def remove(self, paths):
        if self.storage.fail_remove:
            raise RuntimeError("storage down")
        removed = []
        for path in paths:
            if self.storage.objects.pop(f"{self.bucket}/{path}", None) is not None:
                removed.append({"name": path})
        return removed


def json_dumps(value) -> str:  # helper for debugging
    return json.dumps(value, default=str)
