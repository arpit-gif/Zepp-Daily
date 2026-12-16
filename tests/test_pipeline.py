import base64
import json
from datetime import date, timedelta

from pipeline import crypto, run, summary, zepp


def test_encrypt_roundtrip():
    blob = crypto.encrypt_json({"a": [1, 2, "é"]}, "pass phrase")
    assert crypto.decrypt_json(blob, "pass phrase") == {"a": [1, 2, "é"]}


def test_wrong_passphrase_fails():
    blob = crypto.encrypt_json({"a": 1}, "right")
    try:
        crypto.decrypt_json(blob, "wrong")
    except Exception:
        return
    raise AssertionError("decrypt with wrong passphrase should fail")


def test_parse_sleep_counts_stages_inclusive():
    slp = {"st": 1700000000, "ed": 1700027000, "ss": 82, "rhr": 54,
           "stage": [{"start": 1380, "stop": 1439, "mode": 4},   # 60 light
                     {"start": 1440, "stop": 1529, "mode": 5},   # 90 deep
                     {"start": 1530, "stop": 1544, "mode": 7},   # 15 awake
                     {"start": 1545, "stop": 1604, "mode": 8}]}  # 60 rem
    s = zepp.parse_sleep(slp)
    assert s["light_min"] == 60 and s["deep_min"] == 90 and s["rem_min"] == 60 and s["awake_min"] == 15
    assert s["asleep_min"] == 210 and s["score"] == 82 and s["rhr"] == 54


def test_parse_sleep_empty():
    assert zepp.parse_sleep({}) is None
    assert zepp.parse_sleep({"lt": 0, "dp": 0}) is None


def test_b64_summary_decode():
    raw = base64.b64encode(json.dumps({"stp": {"ttl": 9000}}).encode()).decode()
    assert zepp._b64_json(raw) == {"stp": {"ttl": 9000}}


def _history(today, n=30, hrv=60, rhr=52, sleep=450):
    return {(today - timedelta(days=i)).isoformat(): {
        "hrv_ms": hrv + (i % 3) - 1, "rhr": rhr + (i % 2), "steps": 9000,
        "sleep": {"asleep_min": sleep, "deep_min": 80, "rem_min": 90, "light_min": 280, "awake_min": 20}}
        for i in range(1, n + 1)}


def test_summary_good_day():
    today = date(2026, 12, 4)
    days = _history(today)
    days[today.isoformat()] = {"hrv_ms": 61, "rhr": 52, "sleep": {"asleep_min": 460, "deep_min": 90, "rem_min": 95}}
    s = summary.summarize(days, [], today)
    assert s["level"] == "good" and s["date"] == "2026-12-04"
    keys = {m["key"] for m in s["metrics"]}
    assert {"hrv", "rhr", "sleep", "steps"} <= keys


def test_summary_recovery_day():
    today = date(2026, 12, 4)
    days = _history(today)
    days[today.isoformat()] = {"hrv_ms": 40, "rhr": 59, "sleep": {"asleep_min": 330}}
    s = summary.summarize(days, [], today)
    assert s["level"] == "rest"
    assert set(s["flags"]) >= {"hrv_low", "rhr_high", "sleep_short"}


def test_summary_caution_single_flag():
    today = date(2026, 12, 4)
    days = _history(today)
    days[today.isoformat()] = {"hrv_ms": 60, "rhr": 52, "sleep": {"asleep_min": 320}}
    s = summary.summarize(days, [], today)
    assert s["level"] == "caution" and "Sleep was short" in s["advice"]


def test_summary_no_data():
    assert summary.summarize({}, [], date(2026, 12, 4))["level"] == "unknown"


def test_training_load_ratio():
    day = date(2026, 12, 4)
    ws = [{"date": (day - timedelta(days=i)).isoformat(), "duration_s": 3600} for i in range(0, 35, 2)]
    load = summary.training_load(ws, day)
    assert load["acute_min"] == 240 and load["status"] in {"steady", "high", "low"}


def test_merge_workouts_prefers_strava_duplicate():
    z = {"id": "zepp-1", "source": "zepp", "date": "2026-12-03", "start": "2026-12-03T07:00+05:30"}
    s = {"id": "strava-9", "source": "strava", "date": "2026-12-03", "start": "2026-12-03T07:01+05:30"}
    other = {"id": "zepp-2", "source": "zepp", "date": "2026-12-02", "start": "2026-12-02T18:00+05:30"}
    out = run.merge_workouts([z, other], [s])
    assert [w["id"] for w in out] == ["strava-9", "zepp-2"]


def test_run_without_credentials_writes_site(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "HISTORY", tmp_path / "history.enc")
    monkeypatch.setattr(run, "STRAVA_STATE", tmp_path / "strava.enc")
    monkeypatch.setattr(run, "PLAN", tmp_path / "plan.enc")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(run, "SITE", tmp_path / "public")
    monkeypatch.setenv("DATA_PASSPHRASE", "pw")
    for k in ("ZEPP_EMAIL", "ZEPP_PASSWORD", "STRAVA_CLIENT_ID", "STRAVA_CLIENT_SECRET"):
        monkeypatch.delenv(k, raising=False)
    assert run.main() == 0
    payload = crypto.decrypt_json((tmp_path / "public" / "data.enc").read_text(), "pw")
    assert payload["summary"]["level"] == "unknown"
    assert (tmp_path / "public" / "index.html").exists()


def test_coach_export_has_tables():
    from pipeline import coach
    today = date(2026, 12, 4)
    days = _history(today)
    ws = [{"id": "s1", "source": "strava", "date": "2026-12-03", "start": "2026-12-03T07:00", "type": "Run",
           "name": "Tempo", "duration_s": 3000, "distance_m": 10000, "avg_hr": 152.4}]
    md = coach.build(days, ws, summary.summarize(days, ws, today), today)
    assert "| 2026-12-03 |" in md and "Tempo" in md and "10.00 km" in md and "152" in md


def test_coach_link_published(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "HISTORY", tmp_path / "history.enc")
    monkeypatch.setattr(run, "STRAVA_STATE", tmp_path / "strava.enc")
    monkeypatch.setattr(run, "PLAN", tmp_path / "plan.enc")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(run, "SITE", tmp_path / "public")
    monkeypatch.setenv("DATA_PASSPHRASE", "pw")
    monkeypatch.setenv("COACH_LINK_TOKEN", "a" * 32)
    for k in ("ZEPP_EMAIL", "ZEPP_PASSWORD", "STRAVA_CLIENT_ID", "STRAVA_CLIENT_SECRET"):
        monkeypatch.delenv(k, raising=False)
    assert run.main() == 0
    assert (tmp_path / "public" / "c" / ("a" * 32) / "coach.md").exists()


def test_signing_roundtrip(tmp_path, monkeypatch):
    import sys as _sys
    from pipeline import signing
    monkeypatch.setattr(signing, "STATE", tmp_path / "signing.enc")
    monkeypatch.setenv("DATA_PASSPHRASE", "pw")
    (tmp_path / "in.jks").write_bytes(b"\x00keystore")
    monkeypatch.setattr(_sys, "argv", ["x", "save", str(tmp_path / "in.jks"), "secretpw"])
    assert signing.main() == 0
    monkeypatch.setattr(_sys, "argv", ["x", "load", str(tmp_path / "out.jks")])
    assert signing.main() == 0
    assert (tmp_path / "out.jks").read_bytes() == b"\x00keystore"


def test_summary_accepts_string_numbers():
    # Zepp returns many values as strings, e.g. avgStress "35".
    today = date(2026, 12, 4)
    days = {d: {k: (str(v) if k in ("hrv_ms", "rhr") else v) for k, v in r.items()} for d, r in _history(today).items()}
    days[today.isoformat()] = {"hrv_ms": "41", "rhr": "58", "readiness": "64", "stress": {"avg": "65"},
                               "spo2": "97", "sleep": {"asleep_min": 400}}
    s = summary.summarize(days, [{"date": "2026-12-03", "duration_s": "1800"}], today)
    assert s["level"] == "rest" and "stress_high" in s["flags"]


def test_clean_converts_and_drops_sentinels():
    assert zepp._clean("35") == 35 and zepp._clean("255") is None and zepp._clean(None) is None


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body, self.text = status, body, str(body)

    def json(self):
        return self._body


def test_daily_note_uses_plan_and_falls_back(monkeypatch):
    from pipeline import ai_coach
    calls = []

    def fake_post(url, headers, json, timeout):
        calls.append((url, json))
        if "gemini-3.8-flash" in url:
            return _Resp(429, {})
        return _Resp(200, {"candidates": [{"content": {"parts": [
            {"text": "thinking", "thought": True}, {"text": "Easy 6 km today."}]}}]})

    monkeypatch.setattr(ai_coach.requests, "post", fake_post)
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.delenv("COACH_MODEL", raising=False)
    note = ai_coach.daily_note("| table |", "Sat long run 16 km", "", date(2026, 12, 4))
    assert note == {"text": "Easy 6 km today.", "model": "gemini-3.5-flash-lite", "date": "2026-12-04"}
    system = calls[0][1]["systemInstruction"]["parts"][0]["text"]
    assert "Sat long run 16 km" in system and "Friday, 04 December 2026" in system


def test_daily_note_none_without_key(monkeypatch):
    from pipeline import ai_coach
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("COACH_MODEL", raising=False)
    assert ai_coach.daily_note("", "", "", date(2026, 12, 4)) is None


def test_run_includes_plan_and_note(tmp_path, monkeypatch):
    from pipeline import ai_coach
    monkeypatch.setattr(run, "HISTORY", tmp_path / "history.enc")
    monkeypatch.setattr(run, "STRAVA_STATE", tmp_path / "strava.enc")
    monkeypatch.setattr(run, "PLAN", tmp_path / "plan.enc")
    monkeypatch.setattr(run, "SITE", tmp_path / "public")
    monkeypatch.setenv("DATA_PASSPHRASE", "pw")
    for k in ("ZEPP_EMAIL", "ZEPP_PASSWORD", "STRAVA_CLIENT_ID", "STRAVA_CLIENT_SECRET"):
        monkeypatch.delenv(k, raising=False)
    (tmp_path / "plan.enc").write_text(crypto.encrypt_json(
        {"plan": "HM 15 Feb", "profile": "", "updated": "2026-12-04T01:00:00Z"}, "pw"))
    seen = {}

    def fake_note(coach_md, plan, profile, today):
        seen["plan"] = plan
        return {"text": "Rest.", "model": "m", "date": today.isoformat()}

    monkeypatch.setattr(ai_coach, "daily_note", fake_note)
    assert run.main() == 0
    payload = crypto.decrypt_json((tmp_path / "public" / "data.enc").read_text(), "pw")
    assert seen["plan"] == "HM 15 Feb"
    assert payload["plan"]["plan"] == "HM 15 Feb" and payload["coach_note"]["text"] == "Rest."
    assert payload["status"]["coach"] == "ok, m"


def test_run_survives_coach_failure(tmp_path, monkeypatch):
    from pipeline import ai_coach
    monkeypatch.setattr(run, "HISTORY", tmp_path / "history.enc")
    monkeypatch.setattr(run, "STRAVA_STATE", tmp_path / "strava.enc")
    monkeypatch.setattr(run, "PLAN", tmp_path / "plan.enc")
    monkeypatch.setattr(run, "SITE", tmp_path / "public")
    monkeypatch.setenv("DATA_PASSPHRASE", "pw")
    for k in ("ZEPP_EMAIL", "ZEPP_PASSWORD", "STRAVA_CLIENT_ID", "STRAVA_CLIENT_SECRET"):
        monkeypatch.delenv(k, raising=False)

    def boom(*a):
        raise ai_coach.CoachError("Gemini HTTP 500")

    monkeypatch.setattr(ai_coach, "daily_note", boom)
    assert run.main() == 0
    payload = crypto.decrypt_json((tmp_path / "public" / "data.enc").read_text(), "pw")
    assert payload["coach_note"] is None and payload["status"]["coach"].startswith("error")


def test_parse_detail_splits_hr_route_sets():
    d = {
        "kilo_pace": "0,330,abc123defg,-1,150,330;1,320,abc123defh,-1,155,650;2,200,x,-1,0,850",
        "heart_rate": "0,100;15,10;15,5;5,1",
        "currentDistance": "0,0;30,10000;30,20000",
        "longitude_latitude": "2850000000,7700000000;100,-200;100,-200",
        "lap": ";".join(",".join(["30" if i == 1 else "120" if i == 4 else "20.5" if i == 21 else "12" if i == 22
                                  else "7" if i == 28 else "0" for i in range(70)]) for _ in range(2)),
    }
    out = zepp.parse_detail(d)
    assert out["splits"][0] == {"km": 1, "s": 330, "hr": 150} and "hr" not in out["splits"][2]
    assert out["hr"] == [[0, 100], [15, 110], [30, 115]]
    assert out["dist"] == [[0, 0], [30, 100], [60, 200]]
    assert out["route"][0] == [28.5, 77.0] and len(out["route"]) == 3
    assert out["sets"] == [{"reps": 12, "s": 30, "hr": 120, "exercise": 7, "kg": 20.5}] * 2


def test_strength_groups_and_te():
    assert zepp.parse_strength_groups('[{"count":12,"actionType":3},{"count":10}]') == [
        {"reps": 12, "exercise": 3}, {"reps": 10}]
    assert zepp._te("32") == 3.2 and zepp._te(2.5) == 2.5 and zepp._te("-1") is None


def test_best_effort_and_records():
    from pipeline import insights
    w = {"id": "a", "type": "Run", "date": "2026-12-01", "distance_m": 6200, "duration_s": 1900,
         "detail": {"splits": [{"km": i + 1, "s": s} for i, s in enumerate([320, 300, 310, 305, 315, 330, 90])]}}
    assert insights.best_effort(w, 1) == 300
    assert insights.best_effort(w, 5) == 300 + 310 + 305 + 315 + 320  # best 5 consecutive of the first 6
    assert insights.best_effort(w, 10) is None
    weeks = insights.update_weeks({}, [w])
    assert weeks["2026-11-30"]["run_m"] == 6200 and weeks["2026-11-30"]["runs"] == 1
    rec = insights.update_records({}, [w], weeks)
    assert rec["best_1k"]["value"] == 300 and rec["longest_run_m"]["value"] == 6200
    # A slower later run never replaces a record.
    slow = dict(w, id="b", detail={"splits": [{"km": 1, "s": 400}]})
    assert insights.update_records(rec, [slow], weeks)["best_1k"]["id"] == "a"


def test_old_weeks_survive_after_workouts_age_out():
    from pipeline import insights
    weeks = {"2025-01-06": {"run_m": 30000, "workouts": 4}}
    w = {"id": "x", "type": "Run", "date": "2026-12-01", "distance_m": 5000, "duration_s": 1500}
    out = insights.update_weeks(weeks, [w])
    assert out["2025-01-06"]["run_m"] == 30000 and out["2026-11-30"]["run_m"] == 5000


def test_merge_keeps_detail_and_set_edits_apply():
    old = [{"id": "zepp-1", "source": "zepp", "start": "2026-12-01T07:00", "detail": {"sets": [{"reps": 10}]}}]
    new = [{"id": "zepp-1", "source": "zepp", "start": "2026-12-01T07:00", "avg_hr": 120}]
    merged = run.merge_workouts(old, new)
    assert merged[0]["detail"]["sets"] == [{"reps": 10}] and merged[0]["avg_hr"] == 120
    run.apply_set_edits(merged, {"zepp-1": [{"kg": "22.5", "exercise": "Squat"}]})
    assert merged[0]["detail"]["sets"][0] == {"reps": 10, "kg": 22.5, "exercise": "Squat"}


def test_workout_feedback_once(monkeypatch):
    from pipeline import ai_coach
    monkeypatch.setattr(ai_coach, "_ask", lambda system, ask: ("Nice even pacing.", "m"))
    ws = [{"id": "a", "type": "Run", "date": "2026-12-04", "start": "2026-12-04T07:00", "distance_m": 5000,
           "detail": {"splits": [{"km": 1, "s": 300, "hr": 150}]}}]
    assert ai_coach.workout_feedback(ws, "", "", "", date(2026, 12, 4))["text"] == "Nice even pacing."
    assert ai_coach.workout_feedback(ws, "", "", "", date(2026, 12, 4)) is None
    assert "km 1 5:00/km HR 150" in ai_coach.describe_workout(ws[0])


class _Resp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body, headers or {}

    def json(self):
        if self._body is None:
            raise ValueError("no json")
        return self._body


class _FakeHttp:
    """Records calls; answers the web sign-in and data calls."""

    def __init__(self, data_responses=()):
        self.calls = []
        self.data = list(data_responses)

    def post(self, url, data=None, headers=None, **kw):
        self.calls.append(("POST", url, data, headers))
        if "/registrations/" in url:
            loc = "https://s3-us-west-2.amazonaws.com/x?access=ACC&country_code=IN"
            return _Resp(303, None, {"Location": loc})
        return _Resp(200, {"token_info": {"login_token": "LT", "user_id": "42"}})

    def get(self, url, params=None, headers=None, **kw):
        self.calls.append(("GET", url, params, headers))
        if url.endswith("/v1/client/app_tokens"):
            return _Resp(200, {"token_info": {"app_token": "AT-new"}})
        return self.data.pop(0) if self.data else _Resp(200, {"items": []})


def test_zepp_login_uses_web_identity_not_android():
    from pipeline import zepp
    c = zepp.ZeppClient("a@b.c", "pw")
    c.http = _FakeHttp()
    c.login()
    assert (c.app_token, c.user_id, c.logins) == ("AT-new", "42", 1)
    login = [x for x in c.http.calls if x[1].endswith("/v2/client/login")][0]
    assert login[2]["app_name"] == "com.huami.webapp"
    assert login[2]["device_model"] == "web"
    assert login[2]["country_code"] == "IN"
    assert all("android" not in str(x[2]) for x in c.http.calls if x[0] == "POST")


def test_zepp_saved_token_is_reused_without_login():
    from pipeline import zepp
    c = zepp.ZeppClient("a@b.c", "pw", token={"email": "a@b.c", "app_token": "AT-old", "user_id": "42"})
    c.http = _FakeHttp()
    c.ensure_login()
    c._get("/v2/users/me/events", {})
    assert c.logins == 0
    assert not [x for x in c.http.calls if x[0] == "POST"]
    assert c.http.calls[-1][3]["apptoken"] == "AT-old"


def test_zepp_token_for_other_account_is_ignored():
    from pipeline import zepp
    c = zepp.ZeppClient("a@b.c", "pw", token={"email": "x@y.z", "app_token": "AT", "user_id": "1"})
    assert c.app_token is None


def test_zepp_relogs_once_when_token_rejected():
    from pipeline import zepp
    c = zepp.ZeppClient("a@b.c", "pw", token={"email": "a@b.c", "app_token": "AT-old", "user_id": "42"})
    c.http = _FakeHttp([_Resp(401, {"message": "invalid token"}), _Resp(200, {"items": [1]})])
    assert c._get("/v2/users/me/events", {}) == {"items": [1]}
    assert c.logins == 1 and c.app_token == "AT-new"


def test_run_saves_new_zepp_token(tmp_path, monkeypatch):
    from pipeline import zepp
    for name in ("HISTORY", "STRAVA_STATE", "PLAN", "ZEPP_STATE"):
        monkeypatch.setattr(run, name, tmp_path / f"{name}.enc")
    monkeypatch.setattr(run, "SITE", tmp_path / "public")
    monkeypatch.setenv("DATA_PASSPHRASE", "pw")
    monkeypatch.setenv("ZEPP_EMAIL", "a@b.c")
    monkeypatch.setenv("ZEPP_PASSWORD", "pw")
    for k in ("GEMINI_API_KEY", "ANTHROPIC_API_KEY", "STRAVA_CLIENT_ID", "STRAVA_CLIENT_SECRET"):
        monkeypatch.delenv(k, raising=False)

    def fake_login(self):
        self.app_token, self.user_id, self.logins = "AT", "42", self.logins + 1

    monkeypatch.setattr(zepp.ZeppClient, "login", fake_login)
    monkeypatch.setattr(zepp, "fetch_all", lambda *a: ({}, []))
    monkeypatch.setattr(zepp, "add_details", lambda *a: 0)
    assert run.main() == 0
    saved = crypto.decrypt_json((tmp_path / "ZEPP_STATE.enc").read_text(), "pw")
    assert saved["app_token"] == "AT" and saved["email"] == "a@b.c"

    # Next run reuses it: no sign-in.
    monkeypatch.setattr(zepp.ZeppClient, "login", lambda self: (_ for _ in ()).throw(AssertionError("login")))
    assert run.main() == 0
