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
