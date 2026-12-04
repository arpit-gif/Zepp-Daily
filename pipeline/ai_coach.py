"""Daily AI coaching note, written by the scheduled job so it is ready without opening any device.

Provider is picked from COACH_MODEL (repo variable):
  gemini-*  -> Google Gemini, key in GEMINI_API_KEY (free tier works)
  claude-*  -> Anthropic Claude, key in ANTHROPIC_API_KEY (paid API credit)
Default: gemini-3.8-flash, retrying once on gemini-3.5-flash-lite if its free quota is used up.
"""

from __future__ import annotations

import logging
import os
from datetime import date

import requests

log = logging.getLogger(__name__)

DEFAULT_MODEL = "gemini-3.8-flash"
GEMINI_BACKUP = "gemini-3.5-flash-lite"

SYSTEM = """You are an experienced running and endurance coach working one-to-one with an athlete.
You receive their watch data (sleep, HRV, resting heart rate, stress, readiness, workouts) as Markdown tables and their current training plan.
Coach like a thoughtful human coach: specific, encouraging, honest about risk.
- Base every recommendation on the data: compare today's HRV, resting HR and sleep with their own recent normal, and look at the last 7-14 days of load.
- Follow the plan by default. Adjust it when recovery data or missed sessions call for it, and say exactly what changes and why.
- Give concrete sessions: distance or duration, target pace or heart-rate zone, warm-up and cool-down.
- Flag illness or overtraining signs clearly, and suggest seeing a professional for pain or injury.
- Keep answers short and scannable: a few short paragraphs or bullets, no long preamble."""

DAILY_ASK = ("Give me today's coaching note: how recovered I am, what today's session should be (or rest), "
             "and any change to the rest of this week. Keep it under 200 words.")


class CoachError(RuntimeError):
    pass


def context(coach_md: str, plan: str, profile: str, today: date) -> str:
    return (f"Today is {today.strftime('%A, %d %B %Y')}.\n\n## Athlete notes\n{profile.strip() or '(none)'}\n\n"
            f"## Current training plan\n{plan.strip() or '(No plan saved yet. Suggest a sensible week and ask for their goal race.)'}\n\n"
            f"{coach_md}")


def _gemini(model: str, key: str, system: str, ask: str) -> str:
    r = requests.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        headers={"x-goog-api-key": key, "content-type": "application/json"},
        json={"systemInstruction": {"parts": [{"text": system}]},
              "contents": [{"role": "user", "parts": [{"text": ask}]}],
              "generationConfig": {"maxOutputTokens": 4000}},
        timeout=120,
    )
    if r.status_code in (404, 429):
        raise CoachError(f"retryable:{r.status_code}")
    if r.status_code != 200:
        raise CoachError(f"Gemini HTTP {r.status_code}: {r.text[:200]}")
    j = r.json()
    parts = ((j.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
    text = "\n".join(p["text"] for p in parts if p.get("text") and not p.get("thought")).strip()
    if not text:
        raise CoachError("Gemini returned no text")
    return text


def _claude(model: str, system: str, ask: str) -> str:
    import anthropic  # only needed when a Claude model is chosen

    client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY
    msg = client.messages.create(
        model=model,
        max_tokens=4000,
        output_config={"effort": "medium"},
        system=system,
        messages=[{"role": "user", "content": ask}],
    )
    if msg.stop_reason == "refusal":
        raise CoachError("Claude declined to write the note")
    return "\n".join(b.text for b in msg.content if b.type == "text").strip()


def daily_note(coach_md: str, plan: str, profile: str, today: date) -> dict | None:
    """Returns {"text", "model", "date"}, or None when no AI key is configured."""
    model = (os.environ.get("COACH_MODEL") or DEFAULT_MODEL).strip()
    system = SYSTEM + "\n\n" + context(coach_md, plan, profile, today)
    if model.startswith("claude"):
        if not os.environ.get("ANTHROPIC_API_KEY"):
            return None
        return {"text": _claude(model, system, DAILY_ASK), "model": model, "date": today.isoformat()}
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return None
    try:
        text = _gemini(model, key, system, DAILY_ASK)
    except CoachError as e:
        if not str(e).startswith("retryable") or model == GEMINI_BACKUP:
            raise
        log.warning("%s unavailable (%s), using %s", model, e, GEMINI_BACKUP)
        model = GEMINI_BACKUP
        text = _gemini(model, key, system, DAILY_ASK)
    return {"text": text, "model": model, "date": today.isoformat()}
