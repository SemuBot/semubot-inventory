"""Claude tool definitions. Read tools run immediately; write tools are only staged
and get applied when a human confirms (see apply_staged)."""
import json

from . import config, db


def _tool(name, description, properties, required):
    return {
        "name": name,
        "description": description,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        },
    }


_USER = {"type": "string", "description": "Full name of the member, exactly as in the members list."}
_PROJECT = {"type": "string", "description": "Project name if mentioned, else empty string."}

TOOLS = [
    _tool("search_items", "Fuzzy-search the inventory. Returns ids, names and current quantities.",
          {"query": {"type": "string"}}, ["query"]),
    _tool("low_stock_report", "Items below their minimum or projected to run out soon at the 30-day usage rate.",
          {"category": {"type": "string", "description": "Catalog category to filter on (e.g. filament), "
                                                            "or empty string for all."}}, []),
    _tool("printer_status", "Which printers are busy, who is printing what.", {}, []),
    _tool("recent_activity", "Latest ledger transactions (with ids), optionally for one member. Use before undo.",
          {"user": {"type": "string", "description": "Member name, or empty string for everyone."},
           "limit": {"type": "integer", "minimum": 1, "maximum": 30}},
          ["user"]),
    _tool("adjust_stock",
          "Stage a stock change. Negative delta = consumed (user required), positive = restocked. If the "
          "description fits several catalog items (e.g. M3 bolts in different lengths), ask which one "
          "instead of picking.",
          {"item_id": {"type": "integer"}, "delta": {"type": "number"},
           "user": {"type": "string", "description": "Member name; required when delta < 0, may be empty for restock."},
           "project": _PROJECT, "note": {"type": "string"}},
          ["item_id", "delta", "user"]),
    _tool("set_stock_count", "Stage a stocktake: the actual counted quantity on the shelf.",
          {"item_id": {"type": "integer"}, "counted_qty": {"type": "number"}, "user": _USER},
          ["item_id", "counted_qty", "user"]),
    _tool("start_print",
          "Stage a print job: marks the printer busy for the member and deducts filament grams.",
          {"user": _USER, "printer_id": {"type": "integer"}, "filament_item_id": {"type": "integer"},
           "grams": {"type": "number", "exclusiveMinimum": 0}, "project": _PROJECT},
          ["user", "printer_id", "filament_item_id", "grams"]),
    _tool("finish_print",
          "Stage marking a print job as finished, which frees the printer. Pass the member's name; add "
          "printer_id only if they named a printer.",
          {"user": {"type": "string", "description": "Member whose print ended, or empty string."},
           "printer_id": {"type": "integer"}}, []),
    _tool("create_item", "Stage a new inventory item (only after search_items found no match).",
          {"name": {"type": "string"}, "category": {"type": "string"},
           "unit": {"type": "string", "description": "pcs, g (filament), m, ml ..."},
           "qty": {"type": "number"}, "min_qty": {"type": "number"},
           "location": {"type": "string"}, "aliases": {"type": "string", "description": "Comma-separated alternative names."}},
          ["name", "category", "unit", "qty"]),
    _tool("update_item", "Stage changes to an item's minimum quantity, location or aliases.",
          {"item_id": {"type": "integer"}, "min_qty": {"type": "number"},
           "location": {"type": "string"}, "aliases": {"type": "string"}},
          ["item_id"]),
    _tool("add_user", "Stage registering a new member.", {"name": {"type": "string"}}, ["name"]),
    _tool("remove_pending", "Drop an action from the pending plan (numbered as shown to you), e.g. when the "
          "member corrects it. Stage the corrected action separately.",
          {"number": {"type": "integer", "minimum": 1}}, ["number"]),
    _tool("undo_transaction", "Stage reverting a ledger transaction by id (from recent_activity).",
          {"txn_id": {"type": "integer"}}, ["txn_id"]),
]

READ_TOOLS = {"search_items", "low_stock_report", "printer_status", "recent_activity"}


class ToolError(Exception):
    pass


_SCHEMAS = {t["name"]: t["input_schema"]["properties"] for t in TOOLS}


def coerce_args(name, args):
    """Local models sometimes send numbers as strings ("100"); cast per schema."""
    for key, spec in _SCHEMAS.get(name, {}).items():
        v = args.get(key)
        if isinstance(v, str) and spec.get("type") in ("integer", "number"):
            try:
                args[key] = int(v) if spec["type"] == "integer" else float(v)
            except ValueError:
                raise ToolError(f"{key} must be a number, got {v!r}")
    return args


def _fmt_qty(q, unit):
    q = int(q) if float(q).is_integer() else round(q, 1)
    return f"{q} {unit}"


def _item(conn, item_id):
    row = db.get_item(conn, item_id)
    if not row:
        raise ToolError(f"No item with id {item_id}. Use search_items.")
    return row


def _resolve_user(conn, name, staged, required=True):
    """Map a spoken name to a member. A new full name with no look-alikes is registered as part of
    the same plan (the human confirms it in the read-back); anything ambiguous is an error."""
    name = (name or "").strip()
    if not name:
        if required:
            raise ToolError("Who is this for? A member name is required - ask the user.")
        return None
    row = db.find_user(conn, name)
    if row:
        return row["name"]
    if any(s["tool"] == "add_user" and s["input"]["name"].lower() == name.lower() for s in staged):
        return name
    similar = db.similar_users(conn, name)
    if similar:
        raise ToolError(f"Unknown member '{name}'. Did they mean {' or '.join(similar)}? Use the exact "
                        "name if so; otherwise ask for their full name.")
    if len(name.split()) < 2:
        raise ToolError(f"Unknown member '{name}'. Ask for their full name.")
    staged.append({"tool": "add_user", "input": {"name": name}, "summary": f"Register new member {name}",
                   "warnings": []})
    return name


def run_read_tool(conn, name, args) -> str:
    if name == "search_items":
        rows = db.search_items(conn, args["query"])
        return json.dumps([{"id": r["id"], "name": r["name"], "qty": r["qty"], "unit": r["unit"],
                            "location": r["location"]} for r in rows]) or "[]"
    if name == "low_stock_report":
        cat = (args.get("category") or "").strip().lower()
        return json.dumps([d for d in db.low_stock(conn) if not cat or d["category"].lower() == cat])
    if name == "printer_status":
        busy = {j["printer_id"]: j for j in db.open_jobs(conn)}
        out = []
        for p in conn.execute("SELECT * FROM printers ORDER BY id"):
            j = busy.get(p["id"])
            out.append({"id": p["id"], "name": p["name"], "busy": bool(j),
                        **({"user": j["user_name"], "filament": j["filament"], "grams": j["grams"],
                            "project": j["project"], "since": j["started_at"]} if j else {})})
        return json.dumps(out)
    if name == "recent_activity":
        return json.dumps(db.recent_activity(conn, args.get("user") or None, args.get("limit", 10)))
    raise ToolError(f"Unknown tool {name}")


def stage_write_tool(conn, name, args, staged) -> dict:
    """Validate a write tool call and return the staged action (not yet applied)."""
    warnings = []
    if name == "adjust_stock":
        item = _item(conn, args["item_id"])
        delta = args["delta"]
        if delta == 0:
            raise ToolError("delta must not be 0")
        user = _resolve_user(conn, args.get("user"), staged, required=delta < 0)
        args["user"] = user
        new = item["qty"] + delta
        if new < 0:
            warnings.append(f"stock would go negative ({_fmt_qty(new, item['unit'])}) - shelf count may be off")
        verb = "Take" if delta < 0 else "Add"
        summary = f"{verb} {_fmt_qty(abs(delta), item['unit'])} {item['name']}"
        if user:
            summary += f" ({user}{', ' + args['project'] if args.get('project') else ''})"
        if abs(delta) >= (config.LARGE_CHANGE_G if item["unit"] == "g" else config.LARGE_CHANGE):
            warnings.append("unusually large change")
    elif name == "set_stock_count":
        item = _item(conn, args["item_id"])
        args["user"] = _resolve_user(conn, args["user"], staged)
        summary = (f"Stocktake {item['name']}: {_fmt_qty(item['qty'], item['unit'])}"
                   f" -> {_fmt_qty(args['counted_qty'], item['unit'])}")
    elif name == "start_print":
        user = args["user"] = _resolve_user(conn, args["user"], staged)
        printer = db.get_printer(conn, args["printer_id"])
        if not printer:
            raise ToolError(f"No printer with id {args['printer_id']}.")
        fil = _item(conn, args["filament_item_id"])
        if fil["unit"] != "g":
            raise ToolError(f"'{fil['name']}' is tracked in {fil['unit']}, not grams - pick a filament item.")
        busy = db.open_job_on(conn, printer["id"])
        if busy:
            warnings.append(f"{printer['name']} still shows a job by {busy['user_name']}; it will be closed")
        if fil["qty"] < args["grams"]:
            warnings.append(f"only {_fmt_qty(fil['qty'], 'g')} of {fil['name']} in stock")
        summary = f"{user} prints on {printer['name']}: {_fmt_qty(args['grams'], 'g')} {fil['name']}"
        if args.get("project"):
            summary += f" ({args['project']})"
    elif name == "finish_print":
        jobs = db.open_jobs(conn)
        active = "Active prints: " + (", ".join(f"{j['printer_name']} (id {j['printer_id']}, {j['user_name']})"
                                                for j in jobs) or "none") + "."
        if args.get("printer_id"):
            jobs = [j for j in jobs if j["printer_id"] == args["printer_id"]]
        elif args.get("user"):
            jobs = [j for j in jobs if j["user_name"].lower() == args["user"].strip().lower()]
        else:
            raise ToolError("Which printer, or whose print? Ask the member.")
        if not jobs:
            raise ToolError(f"No matching active print. {active}")
        if len(jobs) > 1:
            raise ToolError(f"Several prints match. {active} Ask which printer.")
        job = jobs[0]
        args["printer_id"] = job["printer_id"]
        summary = f"Finish {job['user_name']}'s print on {job['printer_name']}, freeing the printer"
    elif name == "create_item":
        if conn.execute("SELECT 1 FROM items WHERE name = ? COLLATE NOCASE", (args["name"],)).fetchone():
            raise ToolError(f"'{args['name']}' already exists - use adjust_stock.")
        summary = f"New item {args['name']} ({args['category']}), {_fmt_qty(args['qty'], args['unit'])}"
    elif name == "update_item":
        item = _item(conn, args["item_id"])
        changes = [f"{k}={args[k]}" for k in ("min_qty", "location", "aliases") if k in args]
        if not changes:
            raise ToolError("Nothing to update.")
        summary = f"Update {item['name']}: {', '.join(changes)}"
    elif name == "add_user":
        if db.find_user(conn, args["name"]):
            raise ToolError(f"{args['name']} is already a member.")
        summary = f"Register new member {args['name']}"
    elif name == "undo_transaction":
        t = conn.execute("SELECT t.*, i.name, i.unit FROM transactions t JOIN items i ON i.id = t.item_id"
                         " WHERE t.id = ?", (args["txn_id"],)).fetchone()
        if not t:
            raise ToolError(f"No transaction {args['txn_id']}.")
        if t["kind"] == "undo" or conn.execute("SELECT 1 FROM transactions WHERE reverts = ?", (t["id"],)).fetchone():
            raise ToolError("That transaction is already an undo or was already undone.")
        summary = f"Undo {t['kind']} of {_fmt_qty(abs(t['delta']), t['unit'])} {t['name']} (#{t['id']})"
    else:
        raise ToolError(f"Unknown tool {name}")
    return {"tool": name, "input": args, "summary": summary, "warnings": warnings}


def apply_staged(conn, staged, transcript="") -> list[str]:
    """Apply all staged actions in one DB transaction. Caller commits."""
    done = []

    def uid(name):
        return db.find_user(conn, name)["id"] if name else None

    for s in staged:
        a, t = s["input"], s["tool"]
        if t == "add_user":
            conn.execute("INSERT INTO users(name) VALUES (?)", (a["name"].strip(),))
        elif t == "adjust_stock":
            kind = "use" if a["delta"] < 0 else "restock"
            db.add_txn(conn, a["item_id"], a["delta"], kind, uid(a.get("user")), a.get("project", ""),
                       a.get("note", ""), transcript)
        elif t == "set_stock_count":
            item = db.get_item(conn, a["item_id"])
            delta = a["counted_qty"] - item["qty"]
            if delta:
                db.add_txn(conn, item["id"], delta, "stocktake", uid(a["user"]), transcript=transcript)
        elif t == "start_print":
            conn.execute("UPDATE print_jobs SET finished_at = CURRENT_TIMESTAMP, status = 'done'"
                         " WHERE printer_id = ? AND finished_at IS NULL", (a["printer_id"],))
            user_id = uid(a["user"])
            txn = db.add_txn(conn, a["filament_item_id"], -a["grams"], "print", user_id,
                             a.get("project", ""), transcript=transcript)
            conn.execute("INSERT INTO print_jobs(user_id, printer_id, filament_item_id, grams, project, txn_id)"
                         " VALUES (?,?,?,?,?,?)",
                         (user_id, a["printer_id"], a["filament_item_id"], a["grams"], a.get("project", ""), txn))
        elif t == "finish_print":
            conn.execute("UPDATE print_jobs SET finished_at = CURRENT_TIMESTAMP, status = 'done'"
                         " WHERE printer_id = ? AND finished_at IS NULL", (a["printer_id"],))
        elif t == "create_item":
            db.create_item(conn, a["name"], a["category"], a["unit"], a["qty"], a.get("min_qty", 0),
                           a.get("location", ""), a.get("aliases", ""), transcript=transcript)
        elif t == "update_item":
            for k in ("min_qty", "location", "aliases"):
                if k in a:
                    conn.execute(f"UPDATE items SET {k} = ? WHERE id = ?", (a[k], a["item_id"]))
        elif t == "undo_transaction":
            orig = conn.execute("SELECT * FROM transactions WHERE id = ?", (a["txn_id"],)).fetchone()
            db.add_txn(conn, orig["item_id"], -orig["delta"], "undo", orig["user_id"],
                       note=f"undo #{orig['id']}", transcript=transcript, reverts=orig["id"])
            conn.execute("UPDATE print_jobs SET status = 'undone', finished_at = COALESCE(finished_at, CURRENT_TIMESTAMP)"
                         " WHERE txn_id = ?", (orig["id"],))
        done.append(s["summary"])
    return done
