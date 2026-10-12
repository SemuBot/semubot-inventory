import difflib
import re
import sqlite3

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    badge_uid TEXT UNIQUE,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS items(
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    category TEXT NOT NULL DEFAULT 'misc',
    unit TEXT NOT NULL DEFAULT 'pcs',
    qty REAL NOT NULL DEFAULT 0,          -- cache of SUM(transactions.delta)
    min_qty REAL NOT NULL DEFAULT 0,
    location TEXT NOT NULL DEFAULT '',
    aliases TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS printers(
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    model TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS transactions(
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    user_id INTEGER REFERENCES users(id),
    item_id INTEGER NOT NULL REFERENCES items(id),
    delta REAL NOT NULL,
    kind TEXT NOT NULL,                   -- initial|use|restock|print|stocktake|undo
    project TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    transcript TEXT NOT NULL DEFAULT '',
    reverts INTEGER REFERENCES transactions(id)
);
CREATE TABLE IF NOT EXISTS print_jobs(
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    printer_id INTEGER NOT NULL REFERENCES printers(id),
    filament_item_id INTEGER NOT NULL REFERENCES items(id),
    grams REAL NOT NULL,
    project TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT,
    status TEXT NOT NULL DEFAULT 'printing',  -- printing|done|undone
    txn_id INTEGER REFERENCES transactions(id)
);
CREATE INDEX IF NOT EXISTS idx_txn_item_ts ON transactions(item_id, ts);
CREATE INDEX IF NOT EXISTS idx_txn_user_ts ON transactions(user_id, ts);
CREATE INDEX IF NOT EXISTS idx_jobs_open ON print_jobs(printer_id, finished_at);

-- The ledger is append-only: mistakes are fixed with 'undo' rows, never edits.
CREATE TRIGGER IF NOT EXISTS txn_no_update BEFORE UPDATE ON transactions
BEGIN SELECT RAISE(ABORT, 'transactions are append-only'); END;
CREATE TRIGGER IF NOT EXISTS txn_no_delete BEFORE DELETE ON transactions
BEGIN SELECT RAISE(ABORT, 'transactions are append-only'); END;
"""


def connect() -> sqlite3.Connection:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def init_db() -> None:
    with connect() as conn:
        conn.execute("PRAGMA journal_mode=WAL")  # required by Litestream
        conn.executescript(SCHEMA)


def add_txn(conn, item_id, delta, kind, user_id=None, project="", note="",
            transcript="", reverts=None) -> int:
    cur = conn.execute(
        "INSERT INTO transactions(user_id, item_id, delta, kind, project, note, transcript, reverts)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (user_id, item_id, delta, kind, project, note, transcript, reverts),
    )
    conn.execute("UPDATE items SET qty = qty + ? WHERE id = ?", (delta, item_id))
    return cur.lastrowid


def create_item(conn, name, category="misc", unit="pcs", qty=0, min_qty=0,
                location="", aliases="", user_id=None, transcript="") -> int:
    cur = conn.execute(
        "INSERT INTO items(name, category, unit, min_qty, location, aliases) VALUES (?,?,?,?,?,?)",
        (name, category, unit, min_qty, location, aliases),
    )
    if qty:
        add_txn(conn, cur.lastrowid, qty, "initial", user_id=user_id, transcript=transcript)
    return cur.lastrowid


def get_item(conn, item_id):
    return conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()


def get_printer(conn, printer_id):
    return conn.execute("SELECT * FROM printers WHERE id = ?", (printer_id,)).fetchone()


def find_user(conn, name):
    return conn.execute("SELECT * FROM users WHERE name = ? COLLATE NOCASE", (name.strip(),)).fetchone()


def similar_users(conn, name, n=3):
    """Look-alike spellings plus members sharing a name part ("Veiko" -> "Veiko Vunder")."""
    names = [r["name"] for r in conn.execute("SELECT name FROM users")]
    parts = {p for p in name.lower().split() if len(p) >= 3}
    shared = [m for m in names if parts & set(m.lower().split())]
    close = difflib.get_close_matches(name, names, n=n, cutoff=0.5)
    return list(dict.fromkeys(shared + close))[:n]


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9.]+", " ", s.lower()).strip()


def search_items(conn, query: str, limit=8):
    q = _norm(query)
    q_tokens = set(q.split())
    scored = []
    for row in conn.execute("SELECT * FROM items"):
        hay = _norm(f"{row['name']} {row['aliases']} {row['category']}")
        tokens = set(hay.split())
        overlap = len(q_tokens & tokens) / max(len(q_tokens), 1)
        ratio = difflib.SequenceMatcher(None, q, _norm(row["name"])).ratio()
        score = 0.6 * overlap + 0.4 * ratio + (0.3 if q and q in hay else 0)
        if score > 0.25:
            scored.append((score, row))
    scored.sort(key=lambda t: -t[0])
    return [r for _, r in scored[:limit]]


def open_jobs(conn):
    return conn.execute(
        "SELECT j.*, u.name AS user_name, p.name AS printer_name, i.name AS filament"
        " FROM print_jobs j JOIN users u ON u.id = j.user_id"
        " JOIN printers p ON p.id = j.printer_id JOIN items i ON i.id = j.filament_item_id"
        " WHERE j.finished_at IS NULL ORDER BY j.started_at"
    ).fetchall()


def open_job_on(conn, printer_id):
    return conn.execute(
        "SELECT j.*, u.name AS user_name FROM print_jobs j JOIN users u ON u.id = j.user_id"
        " WHERE j.printer_id = ? AND j.finished_at IS NULL", (printer_id,)
    ).fetchone()


def low_stock(conn, days_threshold=None):
    """Items under min_qty, or projected to run out within days_threshold at the 30-day usage rate."""
    days_threshold = days_threshold or config.LOW_STOCK_DAYS
    rows = conn.execute(
        "SELECT i.*, COALESCE(-SUM(CASE WHEN t.delta < 0 AND t.kind IN ('use','print')"
        "   AND t.ts >= datetime('now','-30 days') THEN t.delta END), 0) AS used_30d"
        " FROM items i LEFT JOIN transactions t ON t.item_id = i.id GROUP BY i.id"
    ).fetchall()
    out = []
    for r in rows:
        per_day = r["used_30d"] / 30
        days_left = r["qty"] / per_day if per_day > 0 else None
        below_min = r["min_qty"] > 0 and r["qty"] <= r["min_qty"]
        running_out = days_left is not None and days_left < days_threshold
        if below_min or running_out:
            out.append({
                "id": r["id"], "name": r["name"], "category": r["category"],
                "qty": r["qty"], "unit": r["unit"], "min_qty": r["min_qty"],
                "used_30d": round(r["used_30d"], 1),
                "days_left": round(days_left, 1) if days_left is not None else None,
                "reason": "below minimum" if below_min else f"~{days_left:.0f} days left at current use",
            })
    out.sort(key=lambda d: (d["days_left"] is None, d["days_left"] or 0))
    return out


def recent_activity(conn, user_name=None, limit=10):
    sql = ("SELECT t.id, t.ts, t.delta, t.kind, t.project, t.reverts, i.name AS item, i.unit,"
           " u.name AS user,"
           " EXISTS(SELECT 1 FROM transactions r WHERE r.reverts = t.id) AS undone"
           " FROM transactions t JOIN items i ON i.id = t.item_id"
           " LEFT JOIN users u ON u.id = t.user_id")
    args = []
    if user_name:
        sql += " WHERE u.name = ? COLLATE NOCASE"
        args.append(user_name)
    sql += " ORDER BY t.id DESC LIMIT ?"
    args.append(limit)
    return [dict(r) for r in conn.execute(sql, args)]
