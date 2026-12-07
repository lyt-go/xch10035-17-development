"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3
from typing import Any

from app.seed import SEED_COLLECTIONS, SEED_ROWS


class WriteScope:
    """单次写事务内对模块 JSON 与业务集合 JSON 的统一读写视图。"""

    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def module_rows(self, module: str) -> list[dict[str, Any]]:
        return Store.read(self.db, module)

    def put_module(self, module: str, records: list[dict[str, Any]]) -> None:
        self.db.execute(
            "INSERT INTO modules (name, records) VALUES (?, ?) "
            "ON CONFLICT(name) DO UPDATE SET records=excluded.records",
            (module, json.dumps(records, ensure_ascii=False)),
        )

    def collection_rows(self, name: str) -> list[dict[str, Any]]:
        row = self.db.execute(
            "SELECT records FROM json_collections WHERE name=?", (name,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def put_collection(self, name: str, records: list[dict[str, Any]]) -> None:
        self.db.execute(
            "INSERT INTO json_collections (name, records) VALUES (?, ?) "
            "ON CONFLICT(name) DO UPDATE SET records=excluded.records",
            (name, json.dumps(records, ensure_ascii=False)),
        )


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS json_collections (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )
            db.executemany(
                "INSERT OR IGNORE INTO json_collections VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_COLLECTIONS.items()
                ],
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def atomic(self):
        """跨模块 JSON 与业务集合的单写事务：校验、级联与落库在同一写锁内完成。"""
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield WriteScope(db)

    @contextmanager
    def edit(self, module):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = self.read(db, module)
            token = self.active.set((db, module, records))
            try:
                yield
                db.execute(
                    "UPDATE modules SET records=? WHERE name=?",
                    (json.dumps(records, ensure_ascii=False), module),
                )
            finally:
                self.active.reset(token)

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(SEED_ROWS)

    def rows(self, module):
        active = self.active.get()
        if active:
            db, current, records = active
            return records if module == current else self.read(db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def collection_rows(self, name: str) -> list[dict[str, Any]]:
        """读取 JSON 业务集合（批单/回执/时段）的全部记录。"""
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT records FROM json_collections WHERE name=?", (name,)
            ).fetchone()
            return json.loads(row[0]) if row else []

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
