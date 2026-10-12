"""Fill an empty database with a small demo makerspace."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from inventory import db  # noqa: E402

ITEMS = [
    # name, category, unit, qty, min, location, aliases
    ("M3x8 socket head bolt", "fasteners", "pcs", 180, 50, "Drawer A1", "M3 8mm bolt, M3 screw 8"),
    ("M3x12 socket head bolt", "fasteners", "pcs", 140, 50, "Drawer A2", "M3 12mm bolt, M3 screw 12"),
    ("M3x20 socket head bolt", "fasteners", "pcs", 60, 30, "Drawer A3", "M3 20mm bolt"),
    ("M3 hex nut", "fasteners", "pcs", 400, 100, "Drawer A4", "M3 nut"),
    ("M3 heat-set insert", "fasteners", "pcs", 90, 50, "Drawer A5", "threaded insert M3, brass insert"),
    ("M8 hex nut", "fasteners", "pcs", 30, 20, "Drawer B1", "M8 nut"),
    ("M8x40 hex bolt", "fasteners", "pcs", 25, 10, "Drawer B2", "M8 bolt"),
    ("PLA Galaxy Silver", "filament", "g", 850, 300, "Filament shelf", "silver PLA, galaxy silver"),
    ("PLA Black", "filament", "g", 2400, 500, "Filament shelf", "black PLA"),
    ("PETG Transparent", "filament", "g", 400, 500, "Filament shelf", "clear PETG"),
    ("TPU 95A Red", "filament", "g", 600, 200, "Filament shelf", "flexible, red TPU"),
    ("608 bearing", "mechanical", "pcs", 40, 10, "Drawer C1", "skateboard bearing"),
    ("Raspberry Pi 5 4GB", "electronics", "pcs", 3, 1, "Cabinet E", "RPi 5, pi five"),
    ("Jumper wires M-F", "electronics", "pcs", 200, 50, "Drawer E2", "dupont wires"),
]
USERS = ["Veiko Vunder"]
PRINTERS = [("Bambu Lab #1", "X1 Carbon"), ("Bambu Lab #2", "P1S"), ("Prusa MK4", "MK4")]

db.init_db()
with db.connect() as conn:
    if conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]:
        sys.exit("Database already has items; not seeding.")
    for name in USERS:
        conn.execute("INSERT INTO users(name) VALUES (?)", (name,))
    for name, model in PRINTERS:
        conn.execute("INSERT INTO printers(name, model) VALUES (?,?)", (name, model))
    for name, cat, unit, qty, mn, loc, aliases in ITEMS:
        db.create_item(conn, name, cat, unit, qty, mn, loc, aliases, transcript="seed")
print(f"Seeded {len(ITEMS)} items, {len(USERS)} users, {len(PRINTERS)} printers into {db.config.DB_PATH}")
