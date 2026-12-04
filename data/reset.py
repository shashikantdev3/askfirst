"""Reset the demo before every run: clears pending actions and records, reloads data/seed.json.

    uv run python data/reset.py                                   # local server
    uv run python data/reset.py --url https://<service-url> --code <demo-code>

The server owns the store (memory or Firestore), so the reset goes through its API.
The BigQuery audit history is kept on purpose: it is the audit trail.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default=os.environ.get("ASKFIRST_URL", "http://localhost:8000"))
    parser.add_argument("--code", default=os.environ.get("ASKFIRST_DEMO_CODE", ""))
    args = parser.parse_args()
    req = urllib.request.Request(
        args.url.rstrip("/") + "/api/reset",
        data=json.dumps({"code": args.code}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = json.loads(resp.read())
    print(f"reset ok: {body.get('seeded', 0)} seed records loaded")
    return 0


if __name__ == "__main__":
    sys.exit(main())
