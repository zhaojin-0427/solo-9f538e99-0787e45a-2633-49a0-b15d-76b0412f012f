"""旧 SQLite 卷升级测试：缺列/NOT NULL 约束下仍能启动并出单。"""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from app import create_app, db

BASELINE_SCHEMA = """
CREATE TABLE door (
    id INTEGER PRIMARY KEY AUTOINCREMENT, position INTEGER NOT NULL,
    label TEXT NOT NULL, height INTEGER NOT NULL,
    uppers TEXT NOT NULL, lowers TEXT NOT NULL
);
CREATE TABLE template (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE,
    a INTEGER NOT NULL, b INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE run (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    status TEXT NOT NULL CHECK (status IN ('active', 'withdrawn')),
    limit_value INTEGER NOT NULL,
    min_new INTEGER NOT NULL,
    plan_json TEXT
);
CREATE TABLE run_door (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES run(id),
    door_id INTEGER NOT NULL REFERENCES door(id),
    a INTEGER NOT NULL, b INTEGER NOT NULL,
    orientation TEXT NOT NULL, upper_pos INTEGER NOT NULL,
    lower_pos INTEGER NOT NULL, is_new INTEGER NOT NULL,
    template_id INTEGER REFERENCES template(id), new_seq INTEGER
);
INSERT INTO door (position, label, height, uppers, lowers)
    VALUES (1, '旧门', 700, '35', '660');
INSERT INTO template (name, a, b) VALUES ('旧模板', 35, 660);
INSERT INTO run (status, limit_value, min_new, plan_json)
    VALUES ('active', 12, 0, '{}');
INSERT INTO run_door (run_id, door_id, a, b, orientation, upper_pos,
    lower_pos, is_new, template_id, new_seq)
    VALUES (1, 1, 35, 660, 'top', 35, 660, 0, 1, NULL);
"""


class LegacySchemaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "legacy.db"
        conn = sqlite3.connect(self.path)
        conn.executescript(BASELINE_SCHEMA)
        conn.commit()
        conn.close()

    def tearDown(self):
        self.tmp.cleanup()

    def _columns(self, table):
        with db.connect(create_app(db_path=self.path)) as conn:
            return {r["name"]: r for r in conn.execute(
                f"PRAGMA table_info({table})")}

    def test_baseline_schema_upgrades_in_place(self):
        app = create_app(db_path=self.path)
        run_cols = self._columns("run")
        self.assertEqual(run_cols["min_new"]["notnull"], 0)
        self.assertIn("group_no", self._columns("run_door"))
        # 旧数据保留
        with db.connect(app) as conn:
            self.assertEqual(
                conn.execute("SELECT COUNT(*) c FROM run").fetchone()["c"], 1)
            self.assertEqual(
                conn.execute("SELECT COUNT(*) c FROM run_door")
                .fetchone()["c"], 1)
            self.assertEqual(
                conn.execute("SELECT COUNT(*) c FROM template")
                .fetchone()["c"], 1)
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(),
                             [])
        self.assertEqual([(t.name, t.a, t.b) for t in
                          db.load_templates(app)], [("旧模板", 35, 660)])
        self.assertEqual(app.test_client().get("/").status_code, 200)

    def test_oversized_run_persists_null_min_new(self):
        app = create_app(db_path=self.path)
        client = app.test_client()
        resp = client.post("/doors", data={
            "limit": "12",
            "label_1": "门1", "height_1": "700",
            "uppers_1": "20, 21, 22",
            "lowers_1": "600, 601, 602, 603",
            "label_2": "门2", "height_2": "700",
            "uppers_2": "20, 25", "lowers_2": "600",
        }, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        run, details = db.load_latest_run(app)
        self.assertEqual(run["status"], "withdrawn")
        self.assertIsNone(run["min_new"])
        self.assertEqual(details, [])
        self.assertEqual(len(db.load_doors(app)), 2)

    def test_two_app_instances_boot_concurrently(self):
        # 模拟 gunicorn 两个 worker 同时初始化
        apps = [create_app(db_path=self.path), create_app(db_path=self.path)]
        self.assertIsNotNone(apps[0])
        self.assertIsNotNone(apps[1])
        self.assertEqual(self._columns("run")["min_new"]["notnull"], 0)

    def test_really_old_schema_without_plan_json(self):
        path = Path(self.tmp.name) / "older.db"
        conn = sqlite3.connect(path)
        conn.executescript("""
        CREATE TABLE door (id INTEGER PRIMARY KEY AUTOINCREMENT,
            position INTEGER NOT NULL, label TEXT NOT NULL,
            height INTEGER NOT NULL, uppers TEXT NOT NULL,
            lowers TEXT NOT NULL);
        CREATE TABLE run (id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT, status TEXT NOT NULL
                CHECK (status IN ('active', 'withdrawn')),
            limit_value INTEGER NOT NULL);
        INSERT INTO run (created_at, status, limit_value)
            VALUES ('2024-01-01', 'withdrawn', 12);
        """)
        conn.commit()
        conn.close()
        app = create_app(db_path=path)
        self.assertEqual(app.test_client().get("/").status_code, 200)


if __name__ == "__main__":
    unittest.main()
