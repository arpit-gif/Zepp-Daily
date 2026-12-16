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

from . import ai_coach, coach, crypto, insights, strava, summary, zepp

ROOT = Path(__file__).resolve().parent.parent
HISTORY = ROOT / "data" / "history.enc"
STRAVA_STATE = ROOT / "data" / "strava.enc"
ZEPP_STATE = ROOT / "data" / "zepp.enc"  # Zepp app token, reused so we rarely sign in
PLAN = ROOT / "data" / "plan.enc"  # written by the app when you save or change your plan
SITE = ROOT / "public"
KEEP_DAYS = 730          # daily health records (sleep, HRV, ...)
KEEP_WORKOUT_DAYS = 365  # workout summaries; full detail only for zepp.DETAIL_DAYS
BACKFILL_CHUNK = 120     # older daily data is filled in this many days per run
SHOW_DAYS = 365          # days and workouts sent to the app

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
    for w in new:  # keep fields fetched earlier (detail, coach feedback) when a workout is re-fetched
        by_id[w["id"]] = {**by_id.get(w["id"], {}), **w}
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


def apply_set_edits(workouts: list[dict], edits: dict) -> None:
    """Weights you add in the app (per workout, per set) override what the watch recorded."""
    for w in workouts:
        e = edits.get(w.get("id"))
        sets = (w.get("detail") or {}).get("sets") or w.get("sets")
        if not e or not sets:
            continue
        for i, s in enumerate(sets):
            if i < len(e) and isinstance(e[i], dict):
                if e[i].get("kg") not in (None, ""):
                    s["kg"] = float(e[i]["kg"])
                if e[i].get("exercise") not in (None, ""):
                    s["exercise"] = e[i]["exercise"]


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    passphrase = os.environ.get("DATA_PASSPHRASE")
    if not passphrase:
        log.error("DATA_PASSPHRASE is not set")
        return 2
    tz = os.environ.get("TIMEZONE") or "UTC"
    today = datetime.now(ZoneInfo(tz)).date()

    hist = load(HISTORY, passphrase, {"days": {}, "workouts": []})
    for k in ("weeks", "months", "records", "backfill"):
        hist.setdefault(k, {})
    first_run = not hist["days"]
    back = int(os.environ.get("BACKFILL_DAYS", "60")) if first_run else 4
    start = today - timedelta(days=back)
    oldest_wanted = today - timedelta(days=KEEP_DAYS)
    status = {"zepp": "not configured", "strava": "not configured"}

    if os.environ.get("ZEPP_EMAIL") and os.environ.get("ZEPP_PASSWORD"):
        client = None
        try:
            try:
                token = load(ZEPP_STATE, passphrase, {})
            except Exception:
                token = {}
            client = zepp.ZeppClient(os.environ["ZEPP_EMAIL"], os.environ["ZEPP_PASSWORD"], tz, token)
            client.ensure_login()  # no-op while the saved token still works
            if os.environ.get("ZEPP_PROBE"):
                client.probe(today - timedelta(days=90), today)
            # Workout history is read back a full year once; after that only recent ones.
            w_since = None if hist["backfill"].get("workouts") else today - timedelta(days=KEEP_WORKOUT_DAYS)
            new_days, new_workouts = zepp.fetch_all(client, start, today, w_since)
            hist["days"] = merge_days(hist["days"], new_days)
            hist["workouts"] = merge_workouts(hist["workouts"], new_workouts)
            hist["backfill"]["workouts"] = True
            # Fill in older daily data a chunk at a time, until two years or Zepp has nothing older.
            if not hist["backfill"].get("days_done") and hist["days"]:
                earliest = date.fromisoformat(min(hist["days"]))
                if earliest <= oldest_wanted:
                    hist["backfill"]["days_done"] = True
                else:
                    b_end = earliest - timedelta(days=1)
                    b_start = max(oldest_wanted, b_end - timedelta(days=BACKFILL_CHUNK - 1))
                    old_days, _ = zepp.fetch_all(client, b_start, b_end, today)
                    old_days = {d: r for d, r in old_days.items() if r}
                    hist["days"] = merge_days(hist["days"], old_days)
                    if not old_days:
                        hist["backfill"]["days_done"] = True
                    log.info("Backfilled %d older days (%s to %s)", len(old_days), b_start, b_end)
            n_detail = zepp.add_details(client, hist["workouts"], today)
            status["zepp"] = f"ok, {len(new_days)} days, {n_detail} workout details"
        except Exception as e:  # keep yesterday's data rather than failing the page
            log.exception("Zepp fetch failed")
            status["zepp"] = f"error: {type(e).__name__}: {str(e)[:200]}"
        finally:
            # Keep a fresh token for the next run, so it doesn't sign in again.
            if client is not None and client.logins and client.app_token:
                save(ZEPP_STATE, client.token_state(), passphrase)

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
    plan = {"plan": "", "profile": "", "updated": None}
    try:
        plan.update(load(PLAN, passphrase, {}))
    except Exception as e:
        log.exception("Could not read the saved plan")
        status["plan"] = f"error: {type(e).__name__}"
    apply_set_edits(hist["workouts"], plan.get("set_edits") or {})

    # Fold everything into long-term data points before old workouts age out.
    try:
        hist["weeks"] = insights.update_weeks(hist["weeks"], hist["workouts"])
        hist["months"] = insights.update_months(hist["months"], hist["days"], hist["workouts"])
        hist["records"] = insights.update_records(hist["records"], hist["workouts"], hist["weeks"],
                                                  plan.get("exercise_names") or {})
    except Exception as e:
        log.exception("Insights failed")
        status["insights"] = f"error: {type(e).__name__}: {str(e)[:200]}"

    cutoff = (today - timedelta(days=KEEP_DAYS)).isoformat()
    w_cutoff = (today - timedelta(days=KEEP_WORKOUT_DAYS)).isoformat()
    d_cutoff = (today - timedelta(days=zepp.DETAIL_DAYS)).isoformat()
    hist["days"] = {d: r for d, r in sorted(hist["days"].items()) if d >= cutoff}
    hist["workouts"] = [w for w in hist["workouts"] if w.get("date", "") >= w_cutoff]
    for w in hist["workouts"]:
        if w.get("date", "") < d_cutoff:
            w.pop("detail", None)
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

    note = None
    try:
        note = ai_coach.daily_note(coach_md, plan["plan"], plan["profile"], today)
        if note:
            status["coach"] = f"ok, {note['model']}"
    except Exception as e:  # the dashboard still works without the note
        log.exception("Coach note failed")
        status["coach"] = f"error: {type(e).__name__}: {str(e)[:200]}"
    try:  # feedback on the newest workout, so a "Refresh now" after training gets a coach reply
        fb = ai_coach.workout_feedback(hist["workouts"], coach_md, plan["plan"], plan["profile"], today)
        if fb:
            save(HISTORY, hist, passphrase)
    except Exception as e:
        log.exception("Workout feedback failed")
        status["feedback"] = f"error: {type(e).__name__}: {str(e)[:200]}"
    show = (today - timedelta(days=SHOW_DAYS)).isoformat()
    payload = {
        "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "timezone": tz,
        "status": status,
        "summary": report,
        "days": {d: r for d, r in hist["days"].items() if d >= show},
        "workouts": [w for w in hist["workouts"] if w.get("date", "") >= show],
        "weeks": hist["weeks"],
        "months": hist["months"],
        "records": hist["records"],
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
