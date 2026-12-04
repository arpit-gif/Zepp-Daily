"""Daily job: fetch Zepp (+ Strava), merge into history, summarize, encrypt, write the site.

Environment:
  DATA_PASSPHRASE   required, unlocks the dashboard
  ZEPP_EMAIL, ZEPP_PASSWORD
  TIMEZONE          e.g. Asia/Kolkata (default UTC)
  STRAVA_CLIENT_ID, STRAVA_CLIENT_SECRET, STRAVA_REFRESH_TOKEN   optional
  BACKFILL_DAYS     days to fetch on the first run (default 60)
  COACH_LINK_TOKEN  optional; publishes an unencrypted coach file at /c/<token>/coach.md
  GEMINI_API_KEY / ANTHROPIC_API_KEY, COACH_MODEL   optional; daily AI coaching note (see ai_coach.py)
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import ai_coach, coach, crypto, strava, summary, zepp

ROOT = Path(__file__).resolve().parent.parent
HISTORY = ROOT / "data" / "history.enc"
STRAVA_STATE = ROOT / "data" / "strava.enc"
PLAN = ROOT / "data" / "plan.enc"  # written by the app when you save or change your plan
SITE = ROOT / "public"
KEEP_DAYS = 400

log = logging.getLogger("zepp-daily")


def load(path: Path, passphrase: str, default):
    if not path.exists():
        return default
    return crypto.decrypt_json(path.read_text(), passphrase)


def save(path: Path, obj, passphrase: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(crypto.encrypt_json(obj, passphrase))


def normalize(v):
    """Turn numeric strings (as Zepp sometimes sends them) into numbers, recursively."""
    if isinstance(v, dict):
        return {k: normalize(x) for k, x in v.items()}
    if isinstance(v, list):
        return [normalize(x) for x in v]
    if isinstance(v, str):
        n = summary.num(v)
        return v if n is None else n
    return v


def merge_days(old: dict, new: dict) -> dict:
    out = dict(old)
    for d, rec in new.items():
        out[d] = {**out.get(d, {}), **rec}
    return out


def merge_workouts(old: list, new: list) -> list:
    by_id = {w["id"]: w for w in old}
    by_id.update({w["id"]: w for w in new})
    ws = sorted(by_id.values(), key=lambda w: w.get("start", ""), reverse=True)
    # A workout recorded by the watch usually appears in both Zepp and Strava. Keep the
    # Strava copy (richer: name, link) when both start within 3 minutes of each other.
    strava_starts = [w["start"] for w in ws if w["source"] == "strava"]

    def dup(w):
        if w["source"] != "zepp":
            return False
        try:
            t = datetime.fromisoformat(w["start"])
            return any(abs((datetime.fromisoformat(s) - t).total_seconds()) < 180 for s in strava_starts)
        except (KeyError, ValueError):
            return False

    return [w for w in ws if not dup(w)]


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    passphrase = os.environ.get("DATA_PASSPHRASE")
    if not passphrase:
        log.error("DATA_PASSPHRASE is not set")
        return 2
    tz = os.environ.get("TIMEZONE") or "UTC"
    today = datetime.now(ZoneInfo(tz)).date()

    hist = load(HISTORY, passphrase, {"days": {}, "workouts": []})
    first_run = not hist["days"]
    back = int(os.environ.get("BACKFILL_DAYS", "60")) if first_run else 4
    start = today - timedelta(days=back)
    status = {"zepp": "not configured", "strava": "not configured"}

    if os.environ.get("ZEPP_EMAIL") and os.environ.get("ZEPP_PASSWORD"):
        try:
            client = zepp.ZeppClient(os.environ["ZEPP_EMAIL"], os.environ["ZEPP_PASSWORD"], tz)
            client.login()
            if os.environ.get("ZEPP_PROBE"):
                client.probe(today - timedelta(days=90), today)
            new_days, new_workouts = zepp.fetch_all(client, start, today)
            hist["days"] = merge_days(hist["days"], new_days)
            hist["workouts"] = merge_workouts(hist["workouts"], new_workouts)
            status["zepp"] = f"ok, {len(new_days)} days"
        except Exception as e:  # keep yesterday's data rather than failing the page
            log.exception("Zepp fetch failed")
            status["zepp"] = f"error: {type(e).__name__}: {str(e)[:200]}"

    if os.environ.get("STRAVA_CLIENT_ID") and os.environ.get("STRAVA_CLIENT_SECRET"):
        try:
            state = load(STRAVA_STATE, passphrase, {})
            refresh = state.get("refresh_token") or os.environ.get("STRAVA_REFRESH_TOKEN")
            if not refresh:
                raise RuntimeError("no Strava refresh token")
            access, new_refresh = strava.refresh_access_token(
                os.environ["STRAVA_CLIENT_ID"], os.environ["STRAVA_CLIENT_SECRET"], refresh)
            if new_refresh != state.get("refresh_token"):
                save(STRAVA_STATE, {"refresh_token": new_refresh}, passphrase)
            acts = strava.activities(access, start, tz)
            hist["workouts"] = merge_workouts(hist["workouts"], acts)
            status["strava"] = f"ok, {len(acts)} activities"
        except Exception as e:
            log.exception("Strava fetch failed")
            status["strava"] = f"error: {type(e).__name__}: {str(e)[:200]}"

    hist["days"] = normalize(hist["days"])
    cutoff = (today - timedelta(days=KEEP_DAYS)).isoformat()
    hist["days"] = {d: r for d, r in sorted(hist["days"].items()) if d >= cutoff}
    hist["workouts"] = [w for w in hist["workouts"] if w.get("date", "") >= cutoff]
    save(HISTORY, hist, passphrase)

    try:
        report = summary.summarize(hist["days"], hist["workouts"], today)
    except Exception as e:  # never lose the dashboard over a summary bug
        log.exception("Summary failed")
        status["summary"] = f"error: {type(e).__name__}: {str(e)[:200]}"
        report = {"date": today.isoformat(), "level": "unknown", "headline": "Summary unavailable today",
                  "advice": "The data was fetched but the summary step failed. Charts below are up to date.",
                  "metrics": [], "flags": []}
    coach_md = coach.build(hist["days"], hist["workouts"], report, today)

    plan = {"plan": "", "profile": "", "updated": None}
    try:
        plan.update(load(PLAN, passphrase, {}))
    except Exception as e:
        log.exception("Could not read the saved plan")
        status["plan"] = f"error: {type(e).__name__}"
    note = None
    try:
        note = ai_coach.daily_note(coach_md, plan["plan"], plan["profile"], today)
        if note:
            status["coach"] = f"ok, {note['model']}"
    except Exception as e:  # the dashboard still works without the note
        log.exception("Coach note failed")
        status["coach"] = f"error: {type(e).__name__}: {str(e)[:200]}"
    payload = {
        "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "timezone": tz,
        "status": status,
        "summary": report,
        "days": {d: r for d, r in hist["days"].items() if d >= (today - timedelta(days=120)).isoformat()},
        "workouts": [w for w in hist["workouts"] if w.get("date", "") >= (today - timedelta(days=120)).isoformat()],
        "coach_md": coach_md,
        "plan": plan,
        "coach_note": note,
    }
    if SITE.exists():
        shutil.rmtree(SITE)
    shutil.copytree(ROOT / "web", SITE)
    (SITE / "data.enc").write_text(crypto.encrypt_json(payload, passphrase))
    token = os.environ.get("COACH_LINK_TOKEN", "").strip()
    if token:
        # Readable by anyone who has the link, so the token must be long and random.
        if len(token) < 24 or not token.isalnum():
            log.warning("COACH_LINK_TOKEN must be 24+ letters/digits; coach link not published")
        else:
            (SITE / "c" / token).mkdir(parents=True)
            (SITE / "c" / token / "coach.md").write_text(coach_md)
    log.info("Summary for %s: %s (%s)", report["date"], report["headline"], status)

    # Fail the run only when nothing at all could be fetched, so GitHub emails you.
    sources = [status["zepp"], status["strava"]]
    errors = [v for v in sources if v.startswith("error")]
    configured = [v for v in sources if v != "not configured"]
    return 1 if configured and len(errors) == len(configured) else 0


if __name__ == "__main__":
    sys.exit(main())
