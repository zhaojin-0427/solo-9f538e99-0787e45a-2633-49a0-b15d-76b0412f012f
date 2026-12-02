"""SQLite 持久化层：门批、已制模板、最近一次重排（钻孔单/超限记录）。"""

import sqlite3
from contextlib import contextmanager

from .solver import MadeTemplate, normalize_pair

SCHEMA = """
CREATE TABLE IF NOT EXISTS door (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    position  INTEGER NOT NULL,
    label     TEXT NOT NULL,
    height    INTEGER NOT NULL,
    uppers    TEXT NOT NULL,
    lowers    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS template (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    name    TEXT NOT NULL UNIQUE,
    a       INTEGER NOT NULL,
    b       INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS run (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    status        TEXT NOT NULL CHECK (status IN ('active', 'withdrawn')),
    limit_value   INTEGER NOT NULL,
    min_new       INTEGER,
    plan_json     TEXT
);

CREATE TABLE IF NOT EXISTS run_door (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      INTEGER NOT NULL REFERENCES run(id),
    door_id     INTEGER NOT NULL REFERENCES door(id),
    a           INTEGER NOT NULL,
    b           INTEGER NOT NULL,
    orientation TEXT NOT NULL,
    upper_pos   INTEGER NOT NULL,
    lower_pos   INTEGER NOT NULL,
    is_new      INTEGER NOT NULL,
    template_id INTEGER REFERENCES template(id),
    new_seq     INTEGER,
    group_no    INTEGER
);
"""

# 旧库升级：缺列时补列（沿用原 SQLite 卷）
MIGRATIONS = (
    ("run", "min_new", "INTEGER"),
    ("run", "plan_json", "TEXT"),
    ("run_door", "group_no", "INTEGER"),
)

# 旧版 run.min_new 是 NOT NULL；新逻辑在「单组超过 12 种、整批撤单」
# 时没有可汇总的最少副数（NULL），需要原地重建该表放开约束。
# 逐条执行（不用 executescript，避免其隐式 COMMIT 打断迁移事务）。
RUN_REBUILD = (
    """CREATE TABLE run_new (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    status        TEXT NOT NULL CHECK (status IN ('active', 'withdrawn')),
    limit_value   INTEGER NOT NULL,
    min_new       INTEGER,
    plan_json     TEXT
)""",
    "INSERT INTO run_new (id, created_at, status, limit_value, min_new,"
    " plan_json) SELECT id, created_at, status, limit_value, min_new,"
    " plan_json FROM run",
    "DROP TABLE run",
    "ALTER TABLE run_new RENAME TO run",
)


def _columns(conn, table):
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def _min_new_not_null(conn):
    for row in conn.execute("PRAGMA table_info(run)"):
        if row["name"] == "min_new":
            return bool(row["notnull"])
    return False


def _migrate(conn):
    for table, column, decl in MIGRATIONS:
        if column not in _columns(conn, table):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
    if _min_new_not_null(conn):
        conn.execute("DROP TABLE IF EXISTS run_new")
        for statement in RUN_REBUILD:
            conn.execute(statement)


def init_db(app):
    app.config["DB_PATH"].parent.mkdir(parents=True, exist_ok=True)
    # 迁移期间需关闭外键（重建 run 时 run_door 仍引用它），故用独立连接，
    # 不经过 connect()（后者会把外键打开）。
    # 多 worker 同时启动时用 BEGIN IMMEDIATE 串行化建表/迁移，避免重复重建。
    conn = sqlite3.connect(app.config["DB_PATH"], timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout = 10000")
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.executescript(SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        try:
            _migrate(conn)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    finally:
        conn.close()


@contextmanager
def connect(app):
    conn = sqlite3.connect(app.config["DB_PATH"])
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def replace_doors(app, doors):
    """整批替换门数据（门数 <= solver.MAX_DOORS，已在视图层校验）。"""
    with connect(app) as conn:
        conn.execute("DELETE FROM run_door")
        conn.execute("DELETE FROM run")
        conn.execute("DELETE FROM door")
        for i, d in enumerate(doors, start=1):
            conn.execute(
                "INSERT INTO door (position, label, height, uppers, lowers)"
                " VALUES (?, ?, ?, ?, ?)",
                (i, d.label, d.height, ",".join(map(str, d.uppers)),
                 ",".join(map(str, d.lowers))),
            )


def load_doors(app):
    with connect(app) as conn:
        rows = conn.execute(
            "SELECT * FROM door ORDER BY position").fetchall()
    return rows


def insert_template(app, name, a, b):
    a, b = normalize_pair(a, b)
    with connect(app) as conn:
        conn.execute(
            "INSERT INTO template (name, a, b) VALUES (?, ?, ?)",
            (name, a, b),
        )


def delete_template(app, template_id):
    with connect(app) as conn:
        # 历史钻孔单的明细可能引用该模板，先清理 run 再删模板
        conn.execute("DELETE FROM run_door")
        conn.execute("DELETE FROM run")
        conn.execute("DELETE FROM template WHERE id = ?", (template_id,))


def load_templates(app):
    with connect(app) as conn:
        rows = conn.execute(
            "SELECT * FROM template ORDER BY a, b, id").fetchall()
    return [
        MadeTemplate(tid=r["id"], name=r["name"], a=r["a"], b=r["b"])
        for r in rows
    ]


def get_template(app, template_id):
    with connect(app) as conn:
        r = conn.execute(
            "SELECT * FROM template WHERE id = ?", (template_id,)).fetchone()
    if r is None:
        return None
    return MadeTemplate(tid=r["id"], name=r["name"], a=r["a"], b=r["b"])


def save_run(app, status, limit_value, min_new, plan_json, assignments,
             door_rows):
    """保存一次重排。新单保存前，旧 active 单一律撤下（withdrawn）。"""
    with connect(app) as conn:
        conn.execute(
            "UPDATE run SET status = 'withdrawn' WHERE status = 'active'")
        cur = conn.execute(
            "INSERT INTO run (status, limit_value, min_new, plan_json)"
            " VALUES (?, ?, ?, ?)",
            (status, limit_value, min_new, plan_json),
        )
        run_id = cur.lastrowid
        if assignments is not None:
            for asg in assignments:
                door_row = door_rows[asg["door_index"]]
                conn.execute(
                    "INSERT INTO run_door (run_id, door_id, a, b,"
                    " orientation, upper_pos, lower_pos, is_new,"
                    " template_id, new_seq, group_no)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (run_id, door_row["id"], asg["a"], asg["b"],
                     asg["orientation"], asg["upper_pos"], asg["lower_pos"],
                     1 if asg["is_new"] else 0, asg["template_id"],
                     asg["new_seq"], asg.get("group_index")),
                )


def load_latest_run(app):
    with connect(app) as conn:
        run = conn.execute(
            "SELECT * FROM run ORDER BY id DESC LIMIT 1").fetchone()
        if run is None:
            return None, []
        details = conn.execute(
            "SELECT rd.*, d.label, d.height FROM run_door rd"
            " JOIN door d ON d.id = rd.door_id"
            " WHERE rd.run_id = ? ORDER BY d.position",
            (run["id"],),
        ).fetchall()
    return run, details
