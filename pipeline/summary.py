"""Rule-based daily summary. No AI service is needed.

Baselines are personal: each metric is compared with your own recent history
(7 days for "this week", 30 days for "normal for you").
"""

from __future__ import annotations

from datetime import date, timedelta
from statistics import mean, pstdev

SLEEP_TARGET_MIN = 7.5 * 60


def num(v):
    """Numbers from the watch can arrive as strings; anything unusable becomes None."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return int(f) if f.is_integer() else f


def _series(days: dict, key_fn, end: date, n: int) -> list[float]:
    vals = []
    for i in range(1, n + 1):
        rec = days.get((end - timedelta(days=i)).isoformat())
        v = num(key_fn(rec)) if rec else None
        if v is not None:
            vals.append(float(v))
    return vals


def _hrv(rec):
    return num(rec.get("hrv_ms")) or num(rec.get("hrv_sdnn_ms"))


def _sleep_min(rec):
    return num((rec.get("sleep") or {}).get("asleep_min"))


def _fmt_hm(minutes: float) -> str:
    m = int(round(minutes))
    return f"{m // 60}h {m % 60:02d}m"


def _pct(a: float, b: float) -> int:
    return int(round((a - b) / b * 100)) if b else 0


def pick_day(days: dict, today: date) -> date | None:
    """The newest day (today or earlier) that has sleep or HRV data."""
    for i in range(0, 4):
        d = today - timedelta(days=i)
        rec = days.get(d.isoformat()) or {}
        if _sleep_min(rec) or _hrv(rec):
            return d
    return None


def summarize(days: dict, workouts: list[dict], today: date) -> dict:
    day = pick_day(days, today)
    if day is None:
        return {"date": today.isoformat(), "level": "unknown",
                "headline": "No new data from your watch yet",
                "advice": "Open the Zepp app so the watch syncs, the summary updates on the next run.",
                "metrics": [], "flags": []}

    rec = days.get(day.isoformat(), {})
    metrics, flags = [], []

    # HRV: compare with your 30-day normal range.
    hrv = _hrv(rec)
    hrv_hist = _series(days, _hrv, day, 30)
    if hrv is not None and len(hrv_hist) >= 5:
        base, sd = mean(hrv_hist), pstdev(hrv_hist) or 1
        z = (hrv - base) / sd
        status = "low" if z < -1 else "high" if z > 1 else "normal"
        if status == "low":
            flags.append("hrv_low")
        metrics.append({"key": "hrv", "label": "HRV", "value": round(hrv), "unit": "ms",
                        "baseline": round(base), "delta_pct": _pct(hrv, base), "status": status})
    elif hrv is not None:
        metrics.append({"key": "hrv", "label": "HRV", "value": round(hrv), "unit": "ms", "status": "building baseline"})

    # Resting heart rate: 3+ bpm above normal is a classic strain/illness signal.
    rhr = num(rec.get("rhr"))
    rhr_hist = _series(days, lambda r: r.get("rhr"), day, 30)
    if rhr is not None and len(rhr_hist) >= 5:
        base = mean(rhr_hist)
        diff = rhr - base
        status = "high" if diff >= 3 else "low" if diff <= -3 else "normal"
        if status == "high":
            flags.append("rhr_high")
        metrics.append({"key": "rhr", "label": "Resting HR", "value": round(rhr), "unit": "bpm",
                        "baseline": round(base), "delta": round(diff), "status": status})
    elif rhr is not None:
        metrics.append({"key": "rhr", "label": "Resting HR", "value": round(rhr), "unit": "bpm"})

    # Sleep: last night against a 7.5 h target and your week.
    sleep = rec.get("sleep") or {}
    if sleep.get("asleep_min"):
        asleep = sleep["asleep_min"]
        week = _series(days, _sleep_min, day, 7)
        debt = sum(max(0, SLEEP_TARGET_MIN - v) for v in week + [asleep])
        status = "low" if asleep < 6 * 60 else "good" if asleep >= 7 * 60 else "ok"
        if status == "low":
            flags.append("sleep_short")
        deep_rem = sleep.get("deep_min", 0) + sleep.get("rem_min", 0)
        metrics.append({
            "key": "sleep", "label": "Sleep", "value": _fmt_hm(asleep), "minutes": asleep,
            "score": sleep.get("score"), "deep_min": sleep.get("deep_min"), "rem_min": sleep.get("rem_min"),
            "light_min": sleep.get("light_min"), "awake_min": sleep.get("awake_min"),
            "deep_rem_pct": round(deep_rem / asleep * 100) if asleep else None,
            "week_avg": _fmt_hm(mean(week)) if week else None,
            "debt_week": _fmt_hm(debt), "status": status,
        })

    if num(rec.get("readiness")) is not None:
        r = num(rec["readiness"])
        metrics.append({"key": "readiness", "label": "Readiness", "value": r, "unit": "/100",
                        "status": "low" if r < 50 else "good" if r >= 70 else "ok"})

    if rec.get("stress"):
        avg = num(rec["stress"].get("avg"))
        if avg is not None:
            metrics.append({"key": "stress", "label": "Stress", "value": avg, "unit": "avg",
                            "status": "high" if avg >= 60 else "normal"})
            if avg >= 60:
                flags.append("stress_high")

    spo2 = num(rec.get("spo2"))
    if spo2:
        metrics.append({"key": "spo2", "label": "SpO2", "value": spo2, "unit": "%",
                        "status": "low" if spo2 < 94 else "normal"})

    # Training load: last 7 days vs your average week over the previous 4 weeks.
    load = training_load(workouts, day)
    if load["acute_min"] or load["chronic_min"]:
        metrics.append({"key": "load", "label": "Training (7 days)", "value": f"{load['acute_min']} min",
                        "baseline": f"{load['chronic_min']} min/wk", "ratio": load["ratio"],
                        "status": load["status"]})
        if load["status"] == "high":
            flags.append("load_high")

    yesterday = (day - timedelta(days=1)).isoformat()
    steps = num((days.get(yesterday) or {}).get("steps"))
    if steps:
        metrics.append({"key": "steps", "label": "Steps yesterday", "value": steps,
                        "status": "good" if steps >= 8000 else "ok"})

    level, headline, advice = recommend(flags)
    recent = sorted((w for w in workouts if w.get("date", "") >= (day - timedelta(days=2)).isoformat()),
                    key=lambda w: w.get("start", ""), reverse=True)
    return {"date": day.isoformat(), "level": level, "headline": headline, "advice": advice,
            "metrics": metrics, "flags": flags, "recent_workouts": recent[:5]}


def training_load(workouts: list[dict], day: date) -> dict:
    def minutes(a: date, b: date) -> int:
        return int(sum((num(w.get("duration_s")) or 0) for w in workouts
                       if a.isoformat() <= w.get("date", "") <= b.isoformat()) / 60)

    acute = minutes(day - timedelta(days=6), day)
    chronic = minutes(day - timedelta(days=34), day - timedelta(days=7)) / 4
    ratio = round(acute / chronic, 2) if chronic else None
    status = "unknown" if ratio is None else "high" if ratio > 1.5 else "low" if ratio < 0.8 else "steady"
    return {"acute_min": acute, "chronic_min": round(chronic), "ratio": ratio, "status": status}


def recommend(flags: list[str]) -> tuple[str, str, str]:
    recovery = {"hrv_low", "rhr_high"}
    hits = recovery & set(flags)
    if len(hits) == 2 or (hits and "sleep_short" in flags):
        return ("rest", "Recovery day",
                "Your body shows strain (HRV down and heart rate or sleep off). Keep today easy: walk, mobility, early night.")
    if hits or "sleep_short" in flags or "load_high" in flags or "stress_high" in flags:
        reasons = {
            "hrv_low": "HRV is below your normal range",
            "rhr_high": "resting heart rate is up",
            "sleep_short": "sleep was short",
            "load_high": "training load jumped this week",
            "stress_high": "stress was high",
        }
        why = ", ".join(reasons[f] for f in flags if f in reasons)
        return ("caution", "Go easy", f"{why[0].upper() + why[1:]}. Light or moderate training is fine, skip max efforts.")
    return ("good", "Good to train", "Recovery markers are within your normal range. A hard session is fine today.")
