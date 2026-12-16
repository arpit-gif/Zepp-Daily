"""Read-only client for the Zepp (Amazfit) cloud.

This uses Zepp's *unofficial* API, the same one the Zepp phone app talks to.
Data endpoints were documented by the open-source projects listed in the README.

Login uses Zepp's *web* sign-in (`com.huami.webapp`, as on user.zepp.com), not the
Android app identity. Zepp allows one Android session per account, so signing in
as Android (what the `huami-token` library does) logs the phone's Zepp app out,
and logging back in on the phone kills our token in turn. A web session sits next
to the phone session instead.

The app token is kept between runs (encrypted, by run.py) and we only sign in again
when Zepp rejects it, so logins are rare and stay clear of Zepp's rate limits.
"""

from __future__ import annotations

import base64
import json
import logging
import time
import uuid
from datetime import date, datetime, timedelta
from datetime import time as dtime
from urllib.parse import parse_qs, quote, urlparse
from zoneinfo import ZoneInfo

import requests

log = logging.getLogger(__name__)

DATA_HOST = "https://api-mifit.zepp.com"
REG_HOST = "https://api-user.huami.com"
WEB_APP = "com.huami.webapp"
WEB_REDIRECT = "https://s3-us-west-2.amazonaws.com/hm-registration/successsignin.html"
WEB_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
# Data calls use the phone app's headers; Zepp accepts a web-issued token with them.
DATA_HEADERS = {
    "hm-privacy-diagnostics": "false", "country": "US", "appplatform": "android_phone",
    "hm-privacy-ceip": "false", "timezone": "Europe/London", "channel": "a100900101016",
    "vb": "202509151347", "cv": "151689_9.12.5", "appname": "com.huami.midong", "v": "2.0",
    "vn": "9.12.5", "lang": "en_US", "user-agent": "Zepp/9.12.5 (Pixel 4; Android 12; Density/2.75)",
    "accept-encoding": "gzip",
}
NO_DATA = 255  # sentinel Zepp uses for "no value"

# Cloud sport type codes (from rolandsz/Mi-Fit-and-Zepp-workout-exporter). Unknown codes stay numeric.
SPORT_TYPES = {
    1: "Run", 6: "Walk", 8: "Treadmill", 9: "Ride", 10: "Indoor ride", 14: "Pool swim", 16: "Workout",
    21: "Rope skipping", 23: "Indoor rowing", 52: "Strength", 92: "Badminton",
}
RUN_TYPES = {1, 8}
DETAIL_DAYS = 90  # full workout detail (splits, HR, route) is kept this long
SLEEP_MODES = {4: "light", 5: "deep", 7: "awake", 8: "rem"}


class ZeppError(RuntimeError):
    pass


class ZeppClient:
    def __init__(self, email: str, password: str, tz: str = "UTC", token: dict | None = None):
        self.email = email
        self.password = password
        self.tz = ZoneInfo(tz)
        self.http = requests.Session()
        self.app_token: str | None = None
        self.user_id: str | None = None
        self.logins = 0  # sign-ins done by this run, so run.py knows to save the new token
        self._headers = dict(DATA_HEADERS)
        if token and token.get("email") == email and token.get("app_token") and token.get("user_id"):
            self.app_token, self.user_id = token["app_token"], str(token["user_id"])

    def token_state(self) -> dict:
        return {"email": self.email, "app_token": self.app_token, "user_id": self.user_id,
                "saved": int(time.time())}

    def ensure_login(self) -> None:
        if not self.app_token or not self.user_id:
            self.login()

    # ---------- auth ----------
    def login(self) -> None:
        """Web sign-in: email/password -> access code -> login token -> app token.

        Errors name the failing step only, never the credentials.
        """
        web = {"app_name": WEB_APP, "origin": "https://user.zepp.com", "referer": "https://user.zepp.com/"}
        r = self.http.post(
            f"{REG_HOST}/registrations/{quote(self.email, safe='')}/tokens",
            data={"client_id": "HuaMi", "json_response": "true", "name": self.email, "password": self.password,
                  "redirect_uri": WEB_REDIRECT, "state": "REDIRECTION", "token": "access"},
            headers=dict(web, **{"content-type": "application/x-www-form-urlencoded"}),
            allow_redirects=False, timeout=30,
        )
        access, country = None, None
        loc = r.headers.get("Location", "")
        if loc:
            q = parse_qs(urlparse(loc).query)
            access = (q.get("access") or [None])[0]
            country = (q.get("country_code") or [None])[0]
        if not access and r.status_code == 200:
            j = _json(r)
            access = j.get("access") or j.get("code")
            country = j.get("country_code")
        if not access:
            raise ZeppError(f"Zepp sign-in failed at the password step (HTTP {r.status_code}); "
                            "check ZEPP_EMAIL and ZEPP_PASSWORD")
        country = (country or "US").upper()

        hdr = dict(web, appname=WEB_APP, appplatform="web", **{"user-agent": WEB_UA})
        r = self.http.post(
            DATA_HOST + "/v2/client/login",
            data={"allow_registration": "false", "app_name": WEB_APP, "app_version": "1.0.0", "code": access,
                  "country_code": country, "device_id": f"web_{uuid.uuid4()}", "device_model": "web",
                  "dn": "api-mifit.zepp.com,api-user.zepp.com,api-watch.zepp.com,auth.zepp.com",
                  "grant_type": "access_token", "source": WEB_APP, "third_name": "huami"},
            headers=hdr, timeout=30,
        )
        info = _json(r).get("token_info") or {}
        login_token, user_id = info.get("login_token"), info.get("user_id")
        if not login_token or not user_id:
            raise ZeppError(f"Zepp sign-in failed at the session step (HTTP {r.status_code})")
        app_token = info.get("app_token")
        if not app_token:
            r = self.http.get(
                DATA_HOST + "/v1/client/app_tokens",
                params={"app_name": WEB_APP, "dn": "api-mifit.zepp.com,api-user.zepp.com,auth.zepp.com",
                        "login_token": login_token},
                headers=hdr, timeout=30,
            )
            app_token = (_json(r).get("token_info") or {}).get("app_token")
        if not app_token:
            raise ZeppError(f"Zepp sign-in failed at the app-token step (HTTP {r.status_code})")
        self.app_token, self.user_id = app_token, str(user_id)
        self.logins += 1
        log.info("Signed in to Zepp (web session)")

    def _get(self, path: str, params: dict, retry: bool = True) -> dict:
        self.ensure_login()
        headers = dict(self._headers, apptoken=self.app_token, **{"x-request-id": str(uuid.uuid4())})
        r = self.http.get(DATA_HOST + path, headers=headers, params=params, timeout=40)
        if r.status_code in (401, 403) and retry:
            log.info("Zepp token rejected (HTTP %s), signing in again", r.status_code)
            self.login()
            return self._get(path, params, retry=False)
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
                return {k: shape(x) for k, x in list(v.items())[:200]}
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

    def _history_rows(self, since: date, max_pages: int = 40) -> list[dict]:
        """Workout index rows, newest first, paging back until `since`."""
        rows, cursor = [], None
        for _ in range(max_pages):
            params = {"source": "run.mi.com", "userid": self.user_id, "limit": "100"}
            if cursor:
                params["trackid"] = cursor
            j = self._get("/v1/sport/run/history.json", params)
            data = j.get("data") or {}
            items = _maybe_json(data.get("summary") if isinstance(data, dict) else data)
            if isinstance(items, dict):
                items = items.get("data")
            items = [w for w in items or [] if isinstance(w, dict)]
            rows += items
            nxt = str(data.get("next", "-1")) if isinstance(data, dict) else "-1"
            oldest = self._local_date(_num(items[-1].get("trackid"))) if items else None
            if not items or nxt in ("-1", "", "None", cursor or "") or (oldest and oldest < since.isoformat()):
                break
            cursor = nxt
        return rows

    def detail(self, w: dict) -> dict:
        tid, src = w["id"].removeprefix("zepp-"), w.get("zepp_source")
        j = self._get("/v1/sport/run/detail.json", {"trackid": tid, "source": src or "run.mi.com"})
        return parse_detail(j.get("data") if isinstance(j.get("data"), dict) else {})

    def workouts(self, since: date) -> list[dict]:
        out = []
        for w in self._history_rows(since):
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
                "training_effect": _te(w.get("te")),
                "elevation_gain_m": _num(w.get("altitude_ascend")),
                "vo2_max": pick("VO2_max", "vo2_max", "vo2Max"),
                "anaerobic_te": pick("anaerobic_te", "anaerobicTe", "anaerobic_training_effect"),
                "training_load": pick("exercise_load", "training_load", "trainingLoad", "sport_load"),
                "recovery_h": pick("recovery_time", "recoveryTime"),
                "avg_cadence": pick("avg_cadence") or (pick("avg_frequency") if code in RUN_TYPES else None),
                "avg_stride_cm": pick("avg_stride_length"),
                "elevation_loss_m": pick("altitude_descend"),
                "avg_pace_s_km": round(dur / dist * 1000) if dur and dist and dist > 100 else None,
                "sport_code": code,
                "zepp_source": w.get("source"),
                "sets": parse_strength_groups(w.get("strength_training_group")),
            })
            out[-1] = {k: v for k, v in out[-1].items() if v is not None}
        return out


# ---------- parsing helpers (pure, unit tested) ----------

def _te(v):
    """Training effect arrives in tenths on some firmware (32 -> 3.2)."""
    n = _clean(v)
    if not isinstance(n, (int, float)) or n <= 0:
        return None
    return round(n / 10, 1) if n > 5 else n


def _rows(packed) -> list[list[str]]:
    if not isinstance(packed, str) or not packed.strip():
        return []
    return [seg.split(",") for seg in packed.strip().rstrip(";").split(";") if seg]


def _int(x):
    try:
        return int(float(x))
    except (TypeError, ValueError):
        return None


def parse_strength_groups(raw) -> list[dict] | None:
    """`strength_training_group`: one entry per set, with reps (`count`) and Zepp's exercise code."""
    v = _maybe_json(raw)
    if isinstance(v, str):
        v = _maybe_json(v)
    if not isinstance(v, list) or not v:
        return None
    sets = []
    for e in v:
        if isinstance(e, dict):
            reps = _int(e.get("count", e.get("reps")))
            code = e.get("actionType", e.get("action_type"))
            sets.append({k: x for k, x in (("reps", reps), ("exercise", code)) if x not in (None, -1)})
    return sets or None


def parse_detail(d: dict) -> dict:
    """Decode the packed, delta-encoded strings of a workout's detail into compact series.

    - kilo_pace: one row per km: [0] km index, [1] seconds for that km, [2] end location (geohash,
      dropped), [4] average heart rate.
    - heart_rate: "dt,dhr" pairs, both cumulative from the first absolute pair.
    - time + longitude_latitude: seconds since the previous point, and lat,lon in 1e-8 degrees
      (first point absolute, then deltas).
    - currentDistance: "dt,distance_cm" pairs, time cumulative, distance absolute.
    - lap (strength): ~70 positional columns per set; [1] seconds, [4] heart rate, [21] weight,
      [22] reps, [28] exercise code.
    """
    out: dict = {}
    splits = []
    for r in _rows(d.get("kilo_pace")):
        sec = _int(r[1]) if len(r) > 1 else None
        if sec and sec > 0:
            hr = _int(r[4]) if len(r) > 4 else None
            splits.append({"km": (_int(r[0]) or 0) + 1, "s": sec, **({"hr": hr} if hr and hr > 0 else {})})
    if splits:
        out["splits"] = splits

    hr, t, h = [], 0, 0
    for r in _rows(d.get("heart_rate")):
        if len(r) < 2:
            continue
        dt, dh = _int(r[0]) or 0, _int(r[1]) or 0
        t, h = t + dt, h + dh
        if 25 < h < 230 and (not hr or t - hr[-1][0] >= 15):
            hr.append([t, h])
    if len(hr) > 1:
        out["hr"] = hr

    dist, t = [], 0
    for r in _rows(d.get("currentDistance")):
        if len(r) < 2:
            continue
        t += _int(r[0]) or 0
        cm = _int(r[1])
        if cm is not None and cm >= 0 and (not dist or t - dist[-1][0] >= 30):
            dist.append([t, round(cm / 100)])
    if len(dist) > 1:
        out["dist"] = dist

    pts, lat, lon = [], 0, 0
    for i, r in enumerate(_rows(d.get("longitude_latitude"))):
        if len(r) < 2:
            continue
        a, b = _int(r[0]), _int(r[1])
        if a is None or b is None:
            continue
        lat, lon = (a, b) if i == 0 else (lat + a, lon + b)
        pts.append([round(lat / 1e8, 5), round(lon / 1e8, 5)])
    pts = [p for p in pts if -90 <= p[0] <= 90 and -180 <= p[1] <= 180 and p != [0, 0]]
    if len(pts) > 1:
        step = max(1, len(pts) // 400)
        out["route"] = pts[::step] + ([pts[-1]] if (len(pts) - 1) % step else [])

    sets = []
    for r in _rows(d.get("lap")):
        if len(r) < 29:
            continue
        reps = _int(r[22])
        if not reps or reps <= 0:
            continue
        s = {"reps": reps, "s": _int(r[1]), "hr": _int(r[4]), "exercise": _int(r[28])}
        try:
            w = float(r[21])
            if w > 0:
                s["kg"] = w
        except ValueError:
            pass
        sets.append({k: v for k, v in s.items() if v not in (None, -1, 0) or k == "exercise"})
    if sets:
        out["sets"] = sets
    return out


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


def _json(r) -> dict:
    try:
        j = r.json()
    except ValueError:
        return {}
    return j if isinstance(j, dict) else {}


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


def fetch_all(client: ZeppClient, start: date, end: date, workouts_since: date | None = None) -> tuple[dict[str, dict], list[dict]]:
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
    for d, v in client.lactate_threshold(start, end).items():
        put(d, "lactate_threshold", v)
    for d, rec in days.items():
        if "rhr" not in rec and rec.get("sleep", {}).get("rhr"):
            rec["rhr"] = rec["sleep"]["rhr"]
    return days, client.workouts(workouts_since or start)


def add_details(client: ZeppClient, workouts: list[dict], today: date, max_fetch: int = 12) -> int:
    """Fetch splits/HR/route/sets for recent workouts that don't have them yet. Returns count fetched."""
    cutoff = (today - timedelta(days=DETAIL_DAYS)).isoformat()
    todo = [w for w in workouts if w.get("source") == "zepp" and "detail" not in w and w.get("date", "") >= cutoff]
    n = 0
    for w in todo[:max_fetch]:
        try:
            w["detail"] = client.detail(w)
            n += 1
        except (ZeppError, requests.RequestException, KeyError) as e:
            log.warning("detail for %s failed: %s", w.get("id"), type(e).__name__)
    return n
