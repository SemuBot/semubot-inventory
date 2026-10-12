"""Read-only spreadsheet view of the database. SQLite stays the source of truth."""
import threading

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from . import config, db

_lock = threading.Lock()


def _sheet(wb, title, headers, rows):
    ws = wb.create_sheet(title)
    ws.append(headers)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        ws.append(list(r))
    for i, h in enumerate(headers, 1):
        width = max([len(str(h))] + [len(str(r[i - 1])) for r in rows[:500]]) + 2
        ws.column_dimensions[get_column_letter(i)].width = min(width, 50)
    ws.freeze_panes = "A2"
    return ws


def export_xlsx():
    with _lock, db.connect() as conn:
        wb = Workbook()
        wb.remove(wb.active)
        low_ids = {d["id"] for d in db.low_stock(conn)}
        items = conn.execute("SELECT id, name, category, qty, unit, min_qty, location, aliases"
                             " FROM items ORDER BY category, name").fetchall()
        ws = _sheet(wb, "Inventory", ["id", "name", "category", "qty", "unit", "min", "location", "aliases"],
                    [tuple(r) for r in items])
        red = PatternFill("solid", fgColor="F8CBAD")
        for row_idx, r in enumerate(items, 2):
            if r["id"] in low_ids:
                for c in ws[row_idx]:
                    c.fill = red
        low = db.low_stock(conn)
        _sheet(wb, "Low stock", ["name", "qty", "unit", "min", "used 30d", "days left", "reason"],
               [(d["name"], d["qty"], d["unit"], d["min_qty"], d["used_30d"], d["days_left"], d["reason"])
                for d in low])
        jobs = conn.execute(
            "SELECT j.id, j.started_at, j.finished_at, j.status, p.name, u.name, i.name, j.grams, j.project"
            " FROM print_jobs j JOIN printers p ON p.id = j.printer_id JOIN users u ON u.id = j.user_id"
            " JOIN items i ON i.id = j.filament_item_id ORDER BY j.id DESC LIMIT 2000").fetchall()
        _sheet(wb, "Print jobs", ["id", "started (UTC)", "finished (UTC)", "status", "printer", "member",
                                  "filament", "grams", "project"], [tuple(r) for r in jobs])
        txns = conn.execute(
            "SELECT t.id, t.ts, u.name, i.name, t.delta, i.unit, t.kind, t.project, t.note, t.transcript"
            " FROM transactions t JOIN items i ON i.id = t.item_id LEFT JOIN users u ON u.id = t.user_id"
            " ORDER BY t.id DESC LIMIT 5000").fetchall()
        _sheet(wb, "Ledger", ["id", "time (UTC)", "member", "item", "delta", "unit", "kind", "project", "note",
                              "transcript"], [tuple(r) for r in txns])
        config.EXPORT_DIR.mkdir(parents=True, exist_ok=True)
        out = config.EXPORT_DIR / "inventory.xlsx"
        tmp = out.with_suffix(".tmp.xlsx")
        wb.save(tmp)
        tmp.replace(out)  # atomic, so a synced folder never sees a half-written file
        return out
