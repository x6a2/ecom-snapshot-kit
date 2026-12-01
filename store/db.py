"""SQLite 存储：建库、连接、通用小工具。

三条铁律之一：每次抓取新建快照（runs + snapshot_rows 只追加），历史不可变。
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager

from app.paths import DB_PATH, ensure_dirs

SCHEMA = """
CREATE TABLE IF NOT EXISTS keywords (
  id          INTEGER PRIMARY KEY,
  query       TEXT NOT NULL UNIQUE,
  group_name  TEXT,
  source      TEXT,
  enabled     INTEGER DEFAULT 1,
  created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shops (
  id            INTEGER PRIMARY KEY,
  platform      TEXT NOT NULL,
  shop_id       TEXT NOT NULL,
  shop_name     TEXT NOT NULL,
  status        TEXT CHECK(status IN ('candidate','watched','ignored')) DEFAULT 'candidate',
  hit_count     INTEGER DEFAULT 0,
  best_rank     INTEGER,
  first_seen_at TEXT NOT NULL,
  note          TEXT,
  UNIQUE(platform, shop_id)
);

CREATE TABLE IF NOT EXISTS items (
  id            INTEGER PRIMARY KEY,
  platform      TEXT NOT NULL,
  item_id       TEXT NOT NULL,
  shop_id       TEXT,
  title         TEXT,
  url           TEXT NOT NULL,
  first_seen_at TEXT NOT NULL,
  last_seen_at  TEXT NOT NULL,
  UNIQUE(platform, item_id)
);

CREATE TABLE IF NOT EXISTS runs (
  id          INTEGER PRIMARY KEY,
  platform    TEXT NOT NULL,
  keyword_id  INTEGER NOT NULL,
  started_at  TEXT NOT NULL,
  finished_at TEXT,
  status      TEXT CHECK(status IN ('ok','partial','failed')),
  error       TEXT
);

CREATE TABLE IF NOT EXISTS snapshot_rows (
  id          INTEGER PRIMARY KEY,
  run_id      INTEGER NOT NULL REFERENCES runs(id),
  rank        INTEGER NOT NULL,
  raw_rank    INTEGER NOT NULL,
  platform    TEXT NOT NULL,
  item_id     TEXT NOT NULL,
  title       TEXT,
  price       REAL,
  sales_text  TEXT,
  sales_value INTEGER,
  is_ad       INTEGER DEFAULT 0,
  shop_name   TEXT,
  url         TEXT
);

CREATE INDEX IF NOT EXISTS idx_rows_item ON snapshot_rows(platform, item_id);
CREATE INDEX IF NOT EXISTS idx_rows_run  ON snapshot_rows(run_id, rank);
CREATE INDEX IF NOT EXISTS idx_items_shop ON items(platform, shop_id);

-- 本地界面状态（如「上次查看新品的时间」），与业务快照分开
CREATE TABLE IF NOT EXISTS ui_state (
  key   TEXT PRIMARY KEY,
  value TEXT
);
"""


def connect(db_path=None) -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(str(db_path or DB_PATH), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(db_path=None) -> None:
    with session(db_path) as conn:
        conn.executescript(SCHEMA)


@contextmanager
def session(db_path=None):
    conn = connect(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_ui_state(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM ui_state WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_ui_state(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO ui_state(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
