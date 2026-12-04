"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS

# 仅做过程数据的辅助模块：不进运营概览与领域服务注册表。
AUX_MODULES = ("timeout_ticket", "timeout_claim")


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def edit_many(self, *modules: str):
        """跨模块事务：同一连接内同时持有多个模块的快照，提交时一并写回。"""
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            snapshots = {module: self.read(db, module) for module in modules}
            token = self.active.set((db, set(modules), snapshots))
            try:
                yield
                # upsert：旧库里尚未建表行的过程模块也能在首次写入时自动补齐。
                db.executemany(
                    "INSERT INTO modules(name, records) VALUES(?, ?) "
                    "ON CONFLICT(name) DO UPDATE SET records=excluded.records",
                    [
                        (module, json.dumps(rows, ensure_ascii=False))
                        for module, rows in snapshots.items()
                    ],
                )
            finally:
                self.active.reset(token)

    @contextmanager
    def edit(self, module):
        with self.edit_many(module):
            yield

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(name for name in SEED_ROWS if name not in AUX_MODULES)

    def rows(self, module):
        active = self.active.get()
        if active:
            db, current, snapshots = active
            if module in current:
                return snapshots[module]
            return self.read(db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                if key in AUX_MODULES:
                    continue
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
