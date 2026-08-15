#!/usr/bin/env python3
"""Fill template.html with trajectory data (and optional annotations).

Usage:
  python3 render.py --data traj.json [--annotations ann.json] -o out.html

Kept separate from parsing so the learn tier can regenerate the page after
annotations are written, without re-parsing the session log.
"""

import argparse
import json
from pathlib import Path

TEMPLATE = Path(__file__).parent / "template.html"


def embed(html, element_id, payload):
    """Replace the JSON body of <script id=...> with payload, safely escaped."""
    marker = f'<script id="{element_id}" type="application/json">'
    start = html.index(marker) + len(marker)
    end = html.index("</script>", start)
    # "</" inside a script element would end it early; escape the slash.
    body = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    return html[:start] + body + html[end:]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--data", required=True, help="trajectory JSON from parse_trajectory.py")
    ap.add_argument("--annotations", help="optional annotations JSON (learn tier)")
    ap.add_argument("--template", default=str(TEMPLATE))
    ap.add_argument("-o", "--output", required=True)
    args = ap.parse_args()

    html = Path(args.template).read_text(encoding="utf-8")
    data = json.loads(Path(args.data).read_text(encoding="utf-8"))
    html = embed(html, "trajectory-data", data)
    ann = None
    if args.annotations:
        ann = json.loads(Path(args.annotations).read_text(encoding="utf-8"))
        warn_unmatched_whys(data, ann)
    html = embed(html, "annotations-data", ann)
    Path(args.output).write_text(html, encoding="utf-8")
    print(args.output)


def warn_unmatched_whys(data, ann):
    """A why keyed to a nonexistent event id would vanish silently — warn."""
    import sys
    valid = {e["id"] for turn in data.get("turns", []) for e in turn.get("events", [])}
    for turn in (ann or {}).get("turns", []):
        for event_id in (turn.get("whys") or {}):
            if event_id not in valid:
                print(f"warning: annotation why '{event_id}' matches no event; "
                      "it will not be shown", file=sys.stderr)


if __name__ == "__main__":
    main()
