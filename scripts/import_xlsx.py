"""Import an existing inventory spreadsheet. Columns are matched by header name (case-insensitive);
override with --col field=Header, e.g. --col qty="Amount" --col name="Item"."""
import argparse
import sys
from pathlib import Path

from openpyxl import load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from inventory import db  # noqa: E402

DEFAULT_HEADERS = {
    "name": ["name", "item", "nimetus", "toode"],
    "category": ["category", "type", "kategooria"],
    "qty": ["qty", "quantity", "amount", "count", "stock", "kogus"],
    "unit": ["unit", "ühik"],
    "min_qty": ["min", "min_qty", "minimum", "reorder"],
    "location": ["location", "place", "asukoht"],
    "aliases": ["aliases", "alias", "notes"],
}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("xlsx")
    ap.add_argument("--sheet")
    ap.add_argument("--col", action="append", default=[], metavar="FIELD=HEADER")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    ws = load_workbook(args.xlsx, data_only=True)[args.sheet] if args.sheet else \
        load_workbook(args.xlsx, data_only=True).active
    rows = list(ws.iter_rows(values_only=True))
    headers = [str(h or "").strip().lower() for h in rows[0]]
    overrides = dict(c.split("=", 1) for c in args.col)
    cols = {}
    for field, names in DEFAULT_HEADERS.items():
        wanted = [overrides[field].lower()] if field in overrides else names
        cols[field] = next((headers.index(n) for n in wanted if n in headers), None)
    if cols["name"] is None:
        sys.exit(f"No name column found in headers {headers}; use --col name=<Header>")
    print("Column mapping:", {k: (rows[0][v] if v is not None else None) for k, v in cols.items()})

    def get(row, field, default=None):
        i = cols[field]
        return row[i] if i is not None and i < len(row) and row[i] not in (None, "") else default

    db.init_db()
    added = skipped = 0
    with db.connect() as conn:
        for row in rows[1:]:
            name = get(row, "name")
            if not name:
                continue
            name = str(name).strip()
            if conn.execute("SELECT 1 FROM items WHERE name = ? COLLATE NOCASE", (name,)).fetchone():
                skipped += 1
                continue
            unit = str(get(row, "unit", "pcs"))
            category = str(get(row, "category", "misc"))
            if category.lower().startswith("filament") and unit == "pcs":
                print(f"  note: '{name}' is filament but unit is pcs; filament should be tracked in g")
            db.create_item(conn, name, category, unit, float(get(row, "qty", 0)), float(get(row, "min_qty", 0)),
                           str(get(row, "location", "")), str(get(row, "aliases", "")), transcript="import")
            added += 1
        if args.dry_run:
            conn.rollback()
            print("Dry run, nothing written.")
    print(f"Added {added} items, skipped {skipped} existing.")


if __name__ == "__main__":
    main()
