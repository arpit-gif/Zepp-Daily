"""One-time Strava hookup: exchange the code from Strava's "Authorize" redirect for a
refresh token and store it encrypted in data/strava.enc. Run by the
"Connect Strava" workflow; the code is single-use and expires within minutes.
"""

from __future__ import annotations

import os
import re
import sys

import requests

from . import run


def main() -> int:
    raw = os.environ.get("STRAVA_CODE", "").strip()
    m = re.search(r"code=([0-9a-f]+)", raw)
    code = m.group(1) if m else raw
    if not code:
        print("Paste the full localhost URL (or just the code) into the workflow input.")
        return 2
    r = requests.post("https://www.strava.com/oauth/token", data={
        "client_id": os.environ["STRAVA_CLIENT_ID"], "client_secret": os.environ["STRAVA_CLIENT_SECRET"],
        "code": code, "grant_type": "authorization_code"}, timeout=30)
    if r.status_code != 200:
        print(f"Strava refused the code (HTTP {r.status_code}). Codes expire fast: authorize again and rerun.")
        return 1
    j = r.json()
    run.save(run.STRAVA_STATE, {"refresh_token": j["refresh_token"]}, os.environ["DATA_PASSPHRASE"])
    name = (j.get("athlete") or {}).get("firstname", "")
    print(f"Strava connected{(' for ' + name) if name else ''}. Token saved encrypted.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
