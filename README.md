# Daily Health

A personal training dashboard and AI coach fed by an Amazfit watch (Zepp) and Strava.

- **Every morning** a free GitHub Actions job pulls sleep stages, HRV, resting heart rate, stress, readiness, SpO2 and workouts from Zepp (and workouts from Strava), then writes a rule-based recovery summary.
- **Your data stays private.** It is AES-256 encrypted with your passphrase before it is committed or published. The public site only serves the encrypted file, and it is decrypted in your browser or phone.
- **AI coach.** In the app, a coach reads your data and your training plan, writes a daily note and answers questions in chat. It runs on Google Gemini's free tier by default, and can be upgraded to paid Gemini or a Claude model in settings. It does not use any Claude subscription. The rule-based summary keeps working without it.
- **Android app.** A sideloaded APK built by GitHub Actions, with a daily reminder notification. The same dashboard opens in any browser at `https://<user>.github.io/zepp-daily/`.

## One-time setup

1. **Secrets** (repo Settings > Secrets and variables > Actions > New repository secret):

   | Secret | What |
   | --- | --- |
   | `DATA_PASSPHRASE` | A long passphrase you choose. You type it once in the app to unlock your data. It also encrypts the app's signing key, which the first Android build creates and saves in `data/signing.enc`. |
   | `ZEPP_EMAIL`, `ZEPP_PASSWORD` | Your Zepp account login. If you sign in to Zepp with Google or Apple, set a password first via "Forgot password" in the Zepp app. |
   | `STRAVA_CLIENT_ID`, `STRAVA_CLIENT_SECRET` | Optional, see Strava below. |
   | `COACH_LINK_TOKEN` | Optional. 24+ random letters/digits. Publishes an unencrypted `c/<token>/coach.md` that you can give to Claude as a link. Anyone with the link can read it. |

2. **Variable** (same page, Variables tab): `TIMEZONE`, for example `Asia/Kolkata`.
3. **Pages**: Settings > Pages > Source: GitHub Actions.
4. Run **Actions > Daily update > Run workflow** once. The first run back-fills 60 days.
5. On your phone, open the **Latest Android app** release, download `DailyHealth.apk` and install it (allow "Install unknown apps" for your browser when asked).
6. Add a repository secret `GEMINI_API_KEY` with a free key from [Google AI Studio](https://aistudio.google.com) (Get API key). The daily job then writes your coaching note every morning, with no device open.
7. In the app, enter your passphrase. Open **Coach settings**, paste your training plan, and add a [fine-grained GitHub token](https://github.com/settings/personal-access-tokens/new) limited to this repository with **Contents: read and write** and **Actions: read and write**. It saves your plan and strength weights (encrypted, in `data/plan.enc`) for all your devices and the daily job, and powers the **Refresh** button, which runs the update on demand (about 2 minutes) and gets coach feedback on the workout you just finished. Add the Gemini key there too if you want to chat from that device.

### Upgrading the coach

- **Paid Gemini:** enable billing on the Google Cloud project behind your AI Studio key. Same key, same app, higher limits, and Google stops using your prompts to improve its products. You pay per use.
- **Claude:** add credit and create a key at [platform.claude.com](https://platform.claude.com). For the daily note, add it as the `ANTHROPIC_API_KEY` repository secret and set the repository variable `COACH_MODEL` to e.g. `claude-sonnet-5-5`. For chat, paste it as the Anthropic key in the app and pick a Claude model. About $1-2 a month on Sonnet 5.5.

Privacy: on Gemini's free tier, Google may use prompts and answers to improve its products and human reviewers may read them ([Gemini API terms](https://ai.google.dev/gemini/terms)). On paid Gemini they are not used for that ([logging policy](https://ai.google.dev/gemini-api/docs/logs-policy)). On the Claude API, conversation content is not retained by default ([API data retention](https://platform.claude.com/docs/en/build-with-claude/api-and-data-retention)).

### Strava (optional, recommended for workouts)

1. Create an API app at <https://www.strava.com/settings/api>. Set **Authorization Callback Domain** to `localhost`.
2. Save its Client ID and Client Secret as the `STRAVA_CLIENT_ID` and `STRAVA_CLIENT_SECRET` secrets.
3. Open this URL with your Client ID filled in and click **Authorize**:
   `https://www.strava.com/oauth/authorize?client_id=YOUR_ID&response_type=code&redirect_uri=http://localhost&approval_prompt=force&scope=activity:read_all`
4. Your browser lands on a `http://localhost/...` page that fails to load. Copy that whole address, then run **Actions > Connect Strava (one time)** and paste it. Do this within a few minutes, because the code expires.

## How it works

```
watch -> Zepp app -> Zepp cloud --\
                     Strava ------+-> GitHub Actions (daily) -> encrypted data -> GitHub Pages -> app / browser
                                                                                         \-> AI coach (your API key, on your device)
```

- `pipeline/zepp.py` reads Zepp's cloud through its **unofficial** API (it signs in as Zepp's web client, like user.zepp.com, so the Zepp phone app stays signed in; the token is kept encrypted in `data/zepp.enc` and reused, so it only signs in again when Zepp expires it). Endpoints follow what the open-source projects [zepp-mcp](https://github.com/hrishikeshmane/zepp-mcp) and [zepp-mcp-go](https://github.com/kondratjev/zepp-mcp-go) documented. Zepp can change this API at any time; when that happens the job fails, GitHub emails you, and the dashboard keeps the last good data and shows that it is stale.
- `pipeline/strava.py` uses Strava's official API.
- `pipeline/summary.py` compares last night with your own 30-day normal (HRV, resting HR), checks sleep and training load, and picks "Good to train", "Go easy" or "Recovery day".
- `pipeline/coach.py` builds a compact Markdown export of 30 days of data for the AI coach and the "Copy for Claude" button.
- `pipeline/ai_coach.py` writes the daily coaching note during the scheduled run (`COACH_MODEL`, default `gemini-3.8-flash`), using your saved plan from `data/plan.enc`.
- `web/` is the dashboard; `web/coach.js` shows the note and runs chat. Chat keys and the GitHub token stay in the device's local storage, and chat requests go straight to Google or Anthropic. If the free quota of the main Gemini model runs out, it retries once on Gemini Flash-Lite.
- `app/` wraps `web/` as an Android app with Capacitor.

## What is kept

- Daily health data (sleep, HRV, resting HR, stress, readiness, lactate threshold): 2 years. Older days are filled in 120 days per run after the first.
- Workouts: summaries for 1 year, full detail (per-km splits, heart rate, route, strength sets) for 90 days.
- Kept forever as small data points: personal records (fastest 1/5/10 km and half, longest run, biggest week, best VO2 max, heaviest lifts), weekly totals and monthly trends.

Route maps use CARTO map tiles, so the tile server sees which map area your phone or laptop loads.

## Costs

Everything is free by default: GitHub Actions minutes (a run takes about a minute), GitHub Pages, Strava's API and Gemini's free tier. Optional upgrades: paid Gemini (per use), or Claude, roughly $1-2 a month on Sonnet 5.5 for a daily note plus regular chat, about $0.10 on Haiku 5.5.

## Development

```
pip install -r requirements.txt pytest
python -m pytest -q
DATA_PASSPHRASE=test python -m pipeline.run   # builds public/ without credentials
```
