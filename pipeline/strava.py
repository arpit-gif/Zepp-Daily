"""Strava's official API, used as a second, stable source for workouts.

Auth: OAuth refresh token. Strava may rotate the refresh token, so the newest one
is returned to the caller and saved (encrypted) in the repo state.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import requests

log = logging.getLogger(__name__)
API = "https://www.strava.com/api/v3"


def refresh_access_token(client_id: str, client_secret: str, refresh_token: str) -> tuple[str, str]:
    r = requests.post(
        "https://www.strava.com/oauth/token",
        data={"client_id": client_id, "client_secret": client_secret,
              "grant_type": "refresh_token", "refresh_token": refresh_token},
        timeout=30,
    )
    r.raise_for_status()
    j = r.json()
    return j["access_token"], j["refresh_token"]


def activities(access_token: str, since: date, tz: str = "UTC") -> list[dict]:
    zone = ZoneInfo(tz)
    after = int(datetime.combine(since, time.min, zone).timestamp())
    out, page = [], 1
    while page <= 5:
        r = requests.get(f"{API}/athlete/activities", headers={"Authorization": f"Bearer {access_token}"},
                         params={"after": after, "per_page": 100, "page": page}, timeout=30)
        r.raise_for_status()
        batch = r.json()
        if not batch:
            break
        out.extend(normalize(a, zone) for a in batch)
        page += 1
    return out


def normalize(a: dict, zone: ZoneInfo) -> dict:
    start = datetime.fromisoformat(a["start_date"].replace("Z", "+00:00")).astimezone(zone)
    return {
        "id": f"strava-{a['id']}",
        "source": "strava",
        "date": start.date().isoformat(),
        "start": start.isoformat(timespec="minutes"),
        "type": a.get("sport_type") or a.get("type") or "Workout",
        "name": a.get("name"),
        "duration_s": a.get("moving_time"),
        "distance_m": round(a["distance"]) if a.get("distance") else None,
        "calories": a.get("calories") or (round(a["kilojoules"] / 4.184) if a.get("kilojoules") else None),
        "avg_hr": a.get("average_heartrate"),
        "max_hr": a.get("max_heartrate"),
        "elevation_gain_m": a.get("total_elevation_gain"),
        "suffer_score": a.get("suffer_score"),
        "url": f"https://www.strava.com/activities/{a['id']}",
    }
