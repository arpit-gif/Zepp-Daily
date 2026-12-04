"""Long-term data points: personal records, weekly and monthly totals, fitness trends.

Full workouts are only kept for a limited window. Before they age out, everything worth keeping
long term is folded into these small aggregates, which are kept forever:

  records  {key: {"value", "date", "id", ...}}   best efforts and other personal bests
  weeks    {"YYYY-MM-DD" (Monday): totals}        weekly distance and time by sport
  months   {"YYYY-MM": values}                    monthly totals and fitness markers
"""

from __future__ import annotations

from datetime import date, timedelta

from .summary import num

RUN_TYPES = {"Run", "Treadmill", "Trail run"}
RIDE_TYPES = {"Ride", "Indoor ride"}
# Best efforts are computed from per-km splits, so they are whole-km windows of a longer run.
EFFORTS = {"best_1k": 1, "best_5k": 5, "best_10k": 10, "best_half": 21.0975}


def is_run(w: dict) -> bool:
    return w.get("type") in RUN_TYPES


def monday(iso: str) -> str:
    d = date.fromisoformat(iso[:10])
    return (d - timedelta(days=d.weekday())).isoformat()


def best_effort(w: dict, km: float) -> int | None:
    """Fastest time (s) for `km` within a run: the best window of consecutive km splits, or the
    whole run when its distance is just over the target."""
    best = None
    dist = num(w.get("distance_m")) or 0
    dur = num(w.get("duration_s")) or 0
    if dist and dur and km * 1000 <= dist <= km * 1000 * 1.03:
        best = round(dur * km * 1000 / dist)
    splits = [s["s"] for s in (w.get("detail") or {}).get("splits", []) if num(s.get("s"))]
    # Only full kilometres; a short final split would make the window look faster than it was.
    if dist:
        splits = splits[: int(dist // 1000)]
    n = int(km)
    if n and len(splits) >= n and (km == n or dist >= km * 1000):
        window = min(sum(splits[i:i + n]) for i in range(len(splits) - n + 1))
        t = round(window * km / n)
        best = t if best is None else min(best, t)
    return best


def _better(records: dict, key: str, value, w: dict, lower_is_better: bool, **extra) -> None:
    if value is None:
        return
    cur = records.get(key)
    if cur is None or (value < cur["value"] if lower_is_better else value > cur["value"]):
        records[key] = {"value": value, "date": w.get("date"), "id": w.get("id"),
                        "name": w.get("name") or w.get("type"), **extra}


def update_records(records: dict, workouts: list[dict], weeks: dict, exercise_names: dict | None = None) -> dict:
    names = exercise_names or {}
    for w in workouts:
        if is_run(w):
            for key, km in EFFORTS.items():
                _better(records, key, best_effort(w, km), w, True)
            _better(records, "longest_run_m", num(w.get("distance_m")), w, False)
            _better(records, "max_vo2", num(w.get("vo2_max")), w, False)
        elif w.get("type") in RIDE_TYPES:
            _better(records, "longest_ride_m", num(w.get("distance_m")), w, False)
        for s in (w.get("detail") or {}).get("sets") or []:
            kg = num(s.get("kg"))
            if kg:
                ex = str(s.get("exercise", "?"))
                _better(records, f"lift_{ex}", kg, w, False, reps=s.get("reps"), exercise=names.get(ex, f"Exercise {ex}"))
    for wk, t in weeks.items():
        _better(records, "biggest_week_m", t.get("run_m") or None, {"date": wk, "id": None, "name": "Week of " + wk}, False)
    return records


def update_weeks(weeks: dict, workouts: list[dict]) -> dict:
    """Recompute totals for every week that still has workouts; older weeks stay as they were."""
    fresh: dict[str, dict] = {}
    for w in workouts:
        if not w.get("date"):
            continue
        t = fresh.setdefault(monday(w["date"]), {"run_m": 0, "run_s": 0, "runs": 0, "ride_m": 0,
                                                 "strength": 0, "workouts": 0, "active_s": 0, "load": 0})
        dur = num(w.get("duration_s")) or 0
        t["workouts"] += 1
        t["active_s"] += dur
        t["load"] += num(w.get("training_load")) or 0
        if is_run(w):
            t["runs"] += 1
            t["run_m"] += num(w.get("distance_m")) or 0
            t["run_s"] += dur
        elif w.get("type") in RIDE_TYPES:
            t["ride_m"] += num(w.get("distance_m")) or 0
        elif w.get("type") == "Strength":
            t["strength"] += 1
    if workouts:
        oldest = monday(min(w["date"] for w in workouts if w.get("date")))
        # The oldest week may be partly aged out already; keep whichever total is larger.
        for wk, t in fresh.items():
            if wk == oldest and wk in weeks and weeks[wk].get("workouts", 0) > t["workouts"]:
                continue
            weeks[wk] = {k: round(v) for k, v in t.items()}
    return dict(sorted(weeks.items()))


def update_months(months: dict, days: dict, workouts: list[dict]) -> dict:
    fresh: dict[str, dict] = {}
    for w in workouts:
        m = fresh.setdefault(w.get("date", "")[:7], {})
        if is_run(w):
            m["run_m"] = m.get("run_m", 0) + (num(w.get("distance_m")) or 0)
            v = num(w.get("vo2_max"))
            if v:
                m["vo2_max"] = max(m.get("vo2_max", 0), v)
    for d, rec in days.items():
        m = fresh.setdefault(d[:7], {})
        lt = rec.get("lactate_threshold") or {}
        if num(lt.get("hr")):
            m["lt_hr"] = lt["hr"]          # days are in date order, so the month keeps its latest value
        if num(lt.get("pace_s_km")):
            m["lt_pace_s_km"] = lt["pace_s_km"]
        for key, src in (("hrv", rec.get("hrv_ms") or rec.get("hrv_sdnn_ms")), ("rhr", rec.get("rhr"))):
            if num(src):
                m.setdefault("_" + key, []).append(num(src))
    for k, m in fresh.items():
        if not k:
            continue
        for key in ("hrv", "rhr"):
            vals = m.pop("_" + key, None)
            if vals:
                m[key + "_avg"] = round(sum(vals) / len(vals), 1)
        if "run_m" in m:
            m["run_m"] = round(m["run_m"])
        old = months.get(k, {})
        if old.get("run_m", 0) > m.get("run_m", 0):  # part of this month has aged out of the workouts
            m["run_m"] = old["run_m"]
        months[k] = {**old, **m}
    return dict(sorted(months.items()))
