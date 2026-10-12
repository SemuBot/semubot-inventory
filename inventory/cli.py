"""Typed REPL against the same pipeline as the kiosk, minus speech. Useful for prompt testing."""
import argparse

from . import agent, db, export


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--user", help="act as if this member badged in")
    args = ap.parse_args()
    db.init_db()
    session_id = None
    print("Type a command (empty line to quit).")
    while True:
        try:
            text = input("> ").strip()
        except EOFError:
            break
        if not text:
            break
        r = agent.handle_text(session_id, text, args.user)
        session_id = r["session_id"]
        print(f"  {r['reply']}")
        for p in r["pending"]:
            print(f"  [pending] {p['summary']}" + (f"  ! {'; '.join(p['warnings'])}" if p["warnings"] else ""))
        for a in r["applied"]:
            print(f"  [applied] {a}")
        if r["applied"]:
            export.export_xlsx()
        if r["timings"]:
            print(f"  ({r['timings']})")


if __name__ == "__main__":
    main()
