"""Coach export: your recent data as compact Markdown that Claude (or any AI) can read.

Replaces sending screenshots. Paste it into a chat ("Copy for Claude" button in the
app), or give Claude the private coach link so it fetches the file itself.
"""

from __future__ import annotations

from datetime import date, timedelta


def _hm(m):
    return f"{int(m) // 60}h{int(m) % 60:02d}" if m else ""


def _v(x, suffix=""):
    return "" if x is None else f"{x}{suffix}"


def build(days: dict, workouts: list[dict], report: dict, today: date, n_days: int = 30) -> str:
    lines = [
        "# Training data export (Zepp watch + Strava)",
        "",
        f"Generated {today.isoformat()}. Units: HRV ms (nightly), RHR bpm, sleep h:mm, stress 0-100, readiness 0-100.",
        "Please act as my endurance/strength coach: review recovery and training load, then plan today and the week.",
        "",
        f"## Today's automatic summary ({report.get('date')})",
        f"**{report.get('headline', '')}**: {report.get('advice', '')}",
        "",
    ]
    for m in report.get("metrics", []):
        extra = []
        if m.get("baseline") is not None:
            extra.append(f"normal {m['baseline']}")
        if m.get("status"):
            extra.append(m["status"])
        lines.append(f"- {m['label']}: {m['value']}{m.get('unit', '') if isinstance(m['value'], (int, float)) else ''}"
                     + (f" ({', '.join(map(str, extra))})" if extra else ""))

    lines += ["", f"## Daily metrics, last {n_days} days (newest first)", "",
              "| Date | Sleep | Deep | REM | Awake | Sleep score | HRV | RHR | Readiness | Stress | SpO2 | Steps |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for i in range(n_days):
        d = (today - timedelta(days=i)).isoformat()
        r = days.get(d)
        if not r:
            continue
        s = r.get("sleep") or {}
        hrv = r.get("hrv_ms") or r.get("hrv_sdnn_ms")
        lines.append("| " + " | ".join([
            d, _hm(s.get("asleep_min")), _hm(s.get("deep_min")), _hm(s.get("rem_min")), _v(s.get("awake_min"), "m"),
            _v(s.get("score")), _v(hrv), _v(r.get("rhr")), _v(r.get("readiness")),
            _v((r.get("stress") or {}).get("avg")), _v(r.get("spo2")), _v(r.get("steps")),
        ]) + " |")

    since = (today - timedelta(days=n_days)).isoformat()
    ws = [w for w in workouts if w.get("date", "") >= since]
    lines += ["", f"## Workouts, last {n_days} days (newest first)", ""]
    if not ws:
        lines.append("No workouts recorded.")
    else:
        lines += ["| Start | Type | Name | Duration | Distance | Avg HR | Max HR | Elev gain | Calories | Source |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for w in ws:
            dist = f"{w['distance_m'] / 1000:.2f} km" if w.get("distance_m") else ""
            dur = _hm((w.get("duration_s") or 0) / 60) if w.get("duration_s") else ""
            lines.append("| " + " | ".join([
                w.get("start", w.get("date", "")), str(w.get("type", "")), str(w.get("name") or ""), dur, dist,
                _v(round(w["avg_hr"]) if w.get("avg_hr") else None), _v(round(w["max_hr"]) if w.get("max_hr") else None),
                _v(round(w["elevation_gain_m"]) if w.get("elevation_gain_m") else None, " m"),
                _v(w.get("calories")), w.get("source", ""),
            ]) + " |")
    return "\n".join(lines) + "\n"
