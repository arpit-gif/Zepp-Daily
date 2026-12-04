"""Read-only client for the Zepp (Amazfit) cloud.

This uses Zepp's *unofficial* API, the same one the Zepp phone app talks to.
Login is handled by the MIT-licensed `huami-token` library, which implements the
encrypted email/password handshake. Data endpoints were documented by the
open-source projects listed in the README.

Zepp rate-limits logins, so we log in once per run and re-login only when Zepp
rejects the token.
"""

from __future__ import annotations

import base64
import json
import logging
import sys
import time
import uuid
from datetime import date, datetime, timedelta
from datetime import time as dtime
from zoneinfo import ZoneInfo

import requests

log = logging.getLogger(__name__)

DATA_HOST = "https://api-mifit.zepp.com"
NO_DATA = 255  # sentinel Zepp uses for "no value"

# Cloud sport type codes (from rolandsz/Mi-Fit-and-Zepp-workout-exporter). Unknown codes stay numeric.
SPORT_TYPES = {
    1: "Run", 6: "Walk", 8: "Treadmill", 9: "Ride", 10: "Indoor ride", 16: "Workout",
    23: "Indoor rowing", 92: "Badminton",
}
SLEEP_MODES = {4: "light", 5: "deep", 7: "awake", 8: "rem"}


class ZeppError(RuntimeError):
    pass


class ZeppClient:
    def __init__(self, email: str, password: str, tz: str = "UTC"):
        self.email = email
        self.password = password
        self.tz = ZoneInfo(tz)
        self.http = requests.Session()
        self.app_token: str | None = None
        self.user_id: str | None = None

    # ---------- auth ----------
    def login(self) -> None:
        from huami_token.zepp import ZeppSession  # imported lazily so tests don't need it
        from loguru import logger

        # huami-token logs request payloads at DEBUG level, which would include the
        # password. Only let warnings through so nothing sensitive reaches CI logs.
        logger.remove()
        logger.add(sys.stderr, level="WARNING")

        session = ZeppSession(self.email, self.password)
        session.login()
        self.app_token = session.app_token
        self.user_id = session.user_id
        self._headers = _headers_template()

    def _get(self, path: str, params: dict, retry: bool = True) -> dict:
        if not self.app_token:
            self.login()
        headers = dict(self._headers, apptoken=self.app_token, **{"x-request-id": str(uuid.uuid4())})
        r = self.http.get(DATA_HOST + path, headers=headers, params=params, timeout=40)
        if r.status_code == 429 and retry:
            time.sleep(15)
            return self._get(path, params, retry=False)
        try:
            j = r.json()
        except ValueError as e:
            raise ZeppError(f"{path}: HTTP {r.status_code}, non-JSON response") from e
        if _invalid_token(j) and retry:
            log.info("Zepp token rejected, logging in again")
            self.login()
            return self._get(path, params, retry=False)
        return j

    # ---------- helpers ----------
    def _ms_range(self, start: date, end: date) -> tuple[int, int]:
        a = datetime.combine(start, dtime.min, self.tz)
        b = datetime.combine(end, dtime.max, self.tz)
        return int(a.timestamp() * 1000), int(b.timestamp() * 1000)

    def _local_date(self, ts) -> str | None:
        try:
            ts = int(ts)
        except (TypeError, ValueError):
            return None
        if ts > 10**12:
            ts //= 1000
        return datetime.fromtimestamp(ts, self.tz).date().isoformat()

    def _events(self, event_type: str, start: date, end: date, sub_type: str | None = None, v2: bool = True) -> list:
        frm, to = self._ms_range(start, end)
        if v2:
            path = "/v2/users/me/events"
            params = {"eventType": event_type, "from": frm, "to": to, "limit": "200", "reverse": "false"}
            if sub_type:
                params["subType"] = sub_type
        else:
            path = f"/users/{self.user_id}/events"
            params = {"eventType": event_type, "from": frm, "to": to, "limit": "1000", "userId": self.user_id}
        try:
            j = self._get(path, params)
        except (ZeppError, requests.RequestException) as e:
            log.warning("events %s failed: %s", event_type, e)
            return []
        items = j.get("items")
        if items is None and isinstance(j.get("data"), dict):
            items = j["data"].get("items")
        return items if isinstance(items, list) else []

    # ---------- data ----------
    def daily(self, start: date, end: date) -> dict[str, dict]:
        """Steps, distance, calories and full sleep per day, keyed by ISO date."""
        j = self._get(
            "/v1/data/band_data.json",
            {"query_type": "summary", "device_type": "android_phone", "userid": self.user_id,
             "from_date": start.isoformat(), "to_date": end.isoformat()},
        )
        out: dict[str, dict] = {}
        for day in j.get("data") or []:
            d = day.get("date_time") or day.get("date")
            s = _b64_json(day.get("summary"))
            if not d or not isinstance(s, dict):
                continue
            rec = out.setdefault(d, {})
            stp = s.get("stp") or {}
            if stp:
                rec["steps"] = stp.get("ttl")
                rec["distance_m"] = stp.get("dis")
                rec["calories"] = stp.get("cal")
            sleep = parse_sleep(s.get("slp") or {})
            if sleep:
                rec["sleep"] = sleep
        return out

    def readiness(self, start: date, end: date) -> dict[str, dict]:
        out = {}
        for it in self._events("readiness", start, end, "watch_score"):
            v = _maybe_json(it.get("value"))
            d = self._local_date(it.get("timestamp") or it.get("time"))
            if not d or not isinstance(v, dict):
                continue
            out[d] = {k: _clean(v.get(k)) for k in (
                "rdnsScore", "sleepHRV", "sleepRHR", "hrvBaseline", "hrvScore", "rhrScore",
                "sleepScore", "skinTempCalibrated", "mentScore")}
        return out

    def hrv(self, start: date, end: date) -> dict[str, float]:
        """Average SDNN (ms) per day from HRV measurements."""
        buckets: dict[str, list] = {}
        for it in self._events("hrv_sdnn", start, end, "real_data"):
            v = _maybe_json(it.get("value"))
            if not isinstance(v, dict):
                continue
            d = self._local_date(v.get("startTime") or it.get("timestamp"))
            vals = [_num(s.get("sdnn")) for s in v.get("samples") or [] if isinstance(s, dict)]
            vals = [x for x in vals if isinstance(x, (int, float)) and 0 < x < NO_DATA]
            if d and vals:
                buckets.setdefault(d, []).extend(vals)
        return {d: round(sum(v) / len(v), 1) for d, v in buckets.items()}

    def stress(self, start: date, end: date) -> dict[str, dict]:
        out = {}
        for it in self._events("all_day_stress", start, end, v2=False):
            d = self._local_date(it.get("timestamp") or it.get("time"))
            if d:
                out[d] = {"avg": _clean(it.get("avgStress")), "max": _clean(it.get("maxStress")),
                          "high_pct": _clean(it.get("highProportion"))}
        return out

    def spo2(self, start: date, end: date) -> dict[str, float]:
        buckets: dict[str, list] = {}
        for it in self._events("blood_oxygen", start, end, v2=False):
            d = self._local_date(it.get("timestamp") or it.get("time"))
            extra = _maybe_json(it.get("extra"))
            val = None
            if isinstance(extra, dict):
                val = extra.get("spo2") or extra.get("value")
            if val is None and it.get("subType") == "click":
                val = it.get("score")
            val = _num(val)
            if d and isinstance(val, (int, float)) and 70 <= val <= 100:
                buckets.setdefault(d, []).append(val)
        return {d: round(sum(v) / len(v)) for d, v in buckets.items()}

    def pai(self, start: date, end: date) -> dict[str, dict]:
        out = {}
        for it in self._events("PaiHealthInfo", start, end, v2=False):
            d = self._local_date(it.get("timestamp") or it.get("time"))
            if d:
                out[d] = {"daily": _clean(it.get("dailyPai")), "total": _clean(it.get("totalPai")),
                          "rest_hr": _clean(it.get("restHr"))}
        return out

    def body_charge(self, start: date, end: date) -> dict[str, dict]:
        out = {}
        for it in self._events("Charge", start, end, "real_data"):
            d = self._local_date(it.get("timestamp") or it.get("time"))
            v = _maybe_json(it.get("value"))
            samples = v.get("samples") if isinstance(v, dict) else None
            totals = [_clean(s.get("total")) for s in samples or [] if isinstance(s, dict)]
            totals = [t for t in totals if isinstance(t, (int, float))]
            if d and totals:
                out[d] = {"max": max(totals), "min": min(totals), "last": totals[-1]}
        return out

    def lactate_threshold(self, start: date, end: date) -> dict[str, dict]:
        """Lactate threshold heart rate (bpm) and pace (seconds per km), estimated by the watch after runs."""
        out = {}
        for it in self._events("LactateThreshold", start, end, "summary"):
            val = _maybe_json(it.get("value")) if isinstance(it, dict) else None
            samples = (val or {}).get("samples") if isinstance(val, dict) else None
            for smp in samples or ([val] if isinstance(val, dict) else []):
                d = smp.get("dateString") or self._local_date(it.get("timestamp"))
                hr, pace = _clean(smp.get("lactateThresholdHr")), _clean(smp.get("lactateThresholdPace"))
                if d and (hr or pace):
                    out[d] = {k: v for k, v in (("hr", hr), ("pace_s_km", pace)) if isinstance(v, (int, float)) and v > 0}
        return out

    def probe(self, start: date, end: date) -> None:
        """Log which performance fields this account returns: names and types only, never values
        (Actions logs of a public repository are public)."""
        def shape(v):
            if isinstance(v, dict):
                return {k: shape(x) for k, x in list(v.items())[:40]}
            if isinstance(v, list):
                return [shape(v[0]), f"x{len(v)}"] if v else []
            n = _num(v)
            return "unset" if n in (-1, 255) else type(v).__name__
        for et, sub in [("LactateThreshold", "summary"), ("VO2Max", None), ("Vo2Max", "summary"), ("vo2max", None),
                        ("TrainingLoad", "summary"), ("TrainingStatus", "summary"), ("RecoveryTime", "summary"),
                        ("SportLoad", None), ("DailyHealth", "summary"), ("RespiratoryRate", None)]:
            items = self._events(et, start, end, sub)
            log.info("probe event %s/%s: %d items %s", et, sub, len(items),
                     json.dumps(shape(_maybe_json(items[0].get("value")) if items and isinstance(items[0], dict) else None))[:600])
        j = self._get("/v1/sport/run/history.json", {"source": "run.mi.com", "userid": self.user_id, "limit": "5"})
        data = j.get("data") or {}
        rows = _maybe_json(data.get("summary") if isinstance(data, dict) else data)
        if isinstance(rows, dict):
            rows = rows.get("data")
        j = self._get("/v1/sport/run/history.json", {"source": "run.mi.com", "userid": self.user_id, "limit": "60"})
        data = j.get("data") or {}
        rows = _maybe_json(data.get("summary") if isinstance(data, dict) else data)
        if isinstance(rows, dict):
            rows = rows.get("data")
        seen = set()
        for w in rows or []:
            t = w.get("type")
            if t in seen:
                continue
            seen.add(t)
            extra = {k: shape(_maybe_json(w[k])) for k in w if k in ("strength_training_group", "add_info", "pb", "child_list")}
            log.info("probe workout type %s fields: %s extra: %s", t, json.dumps(shape(w))[:4000], json.dumps(extra)[:1500])
            try:
                det = self._get("/v1/sport/run/detail.json", {"trackid": w.get("trackid"), "source": w.get("source")})
            except Exception as e:  # noqa: BLE001
                log.info("probe detail type %s failed: %s", t, type(e).__name__)
                continue
            dd = det.get("data") if isinstance(det.get("data"), dict) else {}
            desc = {}
            for k, v in dd.items():
                if isinstance(v, str) and (";" in v or "," in v):
                    segs = [x for x in v.split(";") if x]
                    desc[k] = f"packed segs={len(segs)} cols={[len(x.split(',')) for x in segs[:3]]}"
                else:
                    desc[k] = shape(_maybe_json(v))
            log.info("probe detail type %s: %s", t, json.dumps(desc)[:4000])

    def workouts(self, since: date, limit: int = 60) -> list[dict]:
        j = self._get("/v1/sport/run/history.json",
                      {"source": "run.mi.com", "userid": self.user_id, "limit": str(limit)})
        data = j.get("data") or {}
        items = data.get("summary") if isinstance(data, dict) else data
        items = _maybe_json(items)
        if isinstance(items, dict):
            items = items.get("data")
        out = []
        for w in items or []:
            if not isinstance(w, dict):
                continue
            start_ts = _num(w.get("trackid")) or _num(w.get("start_time"))
            d = self._local_date(start_ts)
            if not d or d < since.isoformat():
                continue
            code = _num(w.get("type"))
            pick = lambda *ks: next((v for v in (_clean(w.get(k)) for k in ks) if isinstance(v, (int, float)) and v > 0), None)  # noqa: E731
            dur, dist = _num(w.get("run_time")), _num(w.get("dis"))
            out.append({
                "id": f"zepp-{w.get('trackid')}",
                "source": "zepp",
                "date": d,
                "start": datetime.fromtimestamp(int(start_ts), self.tz).isoformat(timespec="minutes"),
                "type": SPORT_TYPES.get(code, f"Sport {code}"),
                "duration_s": _num(w.get("run_time")),
                "distance_m": _num(w.get("dis")),
                "calories": _num(w.get("calorie")),
                "avg_hr": _num(w.get("avg_heart_rate")),
                "max_hr": _num(w.get("max_heart_rate")),
                "training_effect": _num(w.get("te")),
                "elevation_gain_m": _num(w.get("altitude_ascend")),
                "vo2_max": pick("VO2_max", "vo2_max", "vo2Max"),
                "anaerobic_te": pick("anaerobic_te", "anaerobicTe", "anaerobic_training_effect"),
                "training_load": pick("training_load", "trainingLoad", "sport_load", "exercise_load"),
                "recovery_h": pick("recovery_time", "recoveryTime"),
                "avg_cadence": pick("avg_cadence", "avg_stride_frequency", "avg_step_frequency"),
                "avg_pace_s_km": round(dur / dist * 1000) if dur and dist and dist > 100 else None,
            })
        return out


# ---------- parsing helpers (pure, unit tested) ----------

def parse_sleep(slp: dict) -> dict | None:
    """Decode Zepp's `slp` block. Stage minutes are inclusive (stop - start + 1)."""
    if not slp:
        return None
    mins = {"light": 0, "deep": 0, "rem": 0, "awake": 0}
    for seg in slp.get("stage") or []:
        mode = SLEEP_MODES.get(seg.get("mode"))
        if mode and isinstance(seg.get("start"), (int, float)) and isinstance(seg.get("stop"), (int, float)):
            mins[mode] += int(seg["stop"] - seg["start"] + 1)
    if not any(mins.values()):
        mins["light"] = int(slp.get("lt") or 0)
        mins["deep"] = int(slp.get("dp") or 0)
        mins["awake"] = int(slp.get("wk") or 0)
    asleep = mins["light"] + mins["deep"] + mins["rem"]
    if asleep == 0:
        return None
    out = {"asleep_min": asleep, **{f"{k}_min": v for k, v in mins.items()}}
    if slp.get("ss"):
        out["score"] = slp["ss"]
    if slp.get("rhr"):
        out["rhr"] = slp["rhr"]
    for key, name in (("st", "start"), ("ed", "end")):
        if slp.get(key):
            out[name] = int(slp[key])
    return out


def _headers_template() -> dict:
    try:
        from huami_token.constants import HEADERS
        return dict(HEADERS.ZEPP_DEVICES.value)
    except Exception:  # pragma: no cover - fallback if the library layout changes
        return {"appname": "com.huami.midong", "appPlatform": "web", "User-Agent": "Zepp/9.0"}


def _invalid_token(j) -> bool:
    if not isinstance(j, dict):
        return False
    data = j.get("data") if isinstance(j.get("data"), dict) else {}
    return "invalid token" in str(j.get("message", "")).lower() or str(data.get("code", "")) == "0102"


def _b64_json(raw):
    if isinstance(raw, (dict, list)) or raw is None:
        return raw
    try:
        return json.loads(base64.b64decode(raw).decode("utf-8"))
    except Exception:
        return _maybe_json(raw)


def _maybe_json(v):
    if isinstance(v, str) and v[:1] in "[{":
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return int(f) if f.is_integer() else round(f, 2)


def _clean(v):
    """Zepp sends many numbers as strings; convert them and drop "no data" sentinels."""
    n = _num(v)
    if n is None:
        return v if isinstance(v, str) and v.strip() else None
    return None if n in (NO_DATA, -1) else n


def fetch_all(client: ZeppClient, start: date, end: date) -> tuple[dict[str, dict], list[dict]]:
    """Fetch every source for the window and merge into per-day records."""
    days = client.daily(start, end)
    # Events are fetched one day wider so a night that starts the day before is included.
    ev_start = start - timedelta(days=1)

    def put(d, key, val):
        if val not in (None, {}, []):
            days.setdefault(d, {})[key] = val

    for d, r in client.readiness(ev_start, end).items():
        put(d, "readiness", r.get("rdnsScore"))
        put(d, "hrv_ms", r.get("sleepHRV"))
        put(d, "rhr", r.get("sleepRHR"))
        put(d, "hrv_baseline_ms", r.get("hrvBaseline"))
    for d, v in client.hrv(ev_start, end).items():
        put(d, "hrv_sdnn_ms", v)
    for d, v in client.stress(ev_start, end).items():
        put(d, "stress", v)
    for d, v in client.spo2(ev_start, end).items():
        put(d, "spo2", v)
    for d, v in client.pai(ev_start, end).items():
        put(d, "pai", v)
        if "rhr" not in days.get(d, {}):
            put(d, "rhr", v.get("rest_hr"))
    for d, v in client.body_charge(ev_start, end).items():
        put(d, "body_charge", v)
    for d, v in client.lactate_threshold(start - timedelta(days=60), end).items():
        put(d, "lactate_threshold", v)
    for d, rec in days.items():
        if "rhr" not in rec and rec.get("sleep", {}).get("rhr"):
            rec["rhr"] = rec["sleep"]["rhr"]
    return days, client.workouts(start)
