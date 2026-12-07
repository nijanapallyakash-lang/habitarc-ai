# HabitArc AI: Behavioral Co-Pilot (v2)

A Flask habit tracker with streak analytics and an AI coach powered by Groq (Llama-3.1 8B Instant).

## Run it (Windows, from this folder)

```powershell
python -m venv venv                 # skip if you already have venv/
venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env              # then paste your Groq key into .env
python app.py                       # open http://127.0.0.1:5001
```

Without a `GROQ_API_KEY` the app still works fully and uses the built-in offline coach.
The top bar shows **AI coach online** or **Offline coach**.

Run the tests (no API key or network needed):

```powershell
python -m unittest -v
```

## What's new in v2

**Tracking**
- One-tap daily check-in (tap again to undo), one log per habit per day
- Current streak, best streak, 7-day and 30-day completion rates, weekly target progress
- Optional mood (Rough → Great) and a private note on each check-in
- Habit detail page: 12-week heatmap, history, mood average, edit / archive / delete
- Categories (Health, Productivity, Mindfulness, Learning, Social, General) with filter chips
- Duplicate habit names are rejected

**AI coaching**
- Structured coaching: headline, insight, 3 concrete action steps, encouragement
- Uses real metrics (streak, completion rate, days since last check-in, mood) and evidence-based
  techniques (if-then plans, habit stacking, two-minute rule, "never miss twice")
- "Coach me" on any habit, plus an optional "what's getting in the way?" prompt on the detail page
- Daily brief across all habits, cached once per day, so Groq is **not** called on every page load
- Rule-based offline coach that adapts to new habits, lapses, milestones and low consistency
- AI responses are validated JSON; bad output, timeouts or API errors fall back silently

**Dashboard**
- Progress ring, stat tiles, 30-day activity chart, consistency-by-habit bars
- Responsive layout for phones

**Reliability & security**
- App factory (`create_app`) with isolated in-memory test databases
- CSRF protection on every form and API call
- Secrets from environment variables (`GROQ_API_KEY`, `SECRET_KEY`)
- Prompts contain only habit name, category and numbers. No username, email or notes are sent.
- API error text is never shown to users; friendly 404/500 pages
- Reminder job now lists only habits **not yet done today**, and doesn't double-start under the debug reloader

## Existing data

Your existing `instance/habitarc.db` keeps working. New columns and the `coaching_notes`
table are added automatically on first start. You can archive or delete the duplicate
"Evening meditation" / "Eat Healthy" habits from the habit detail page.

## Files

| File | Purpose |
|---|---|
| `app.py` | Flask app factory, routes, scheduler, CSRF, error pages |
| `database_models.py` | User, Habit, HabitLog, CoachingNote + automatic schema upgrade |
| `habit_stats.py` | Streaks, completion rates, heatmap, dashboard summary |
| `ai_service.py` | Groq prompt + JSON validation + offline fallback coach |
| `templates/`, `static/` | Dashboard UI (Jinja, CSS, vanilla JS) |
| `test_app.py` | 22 tests, named after the report's test IDs (DB-01 … SEC-01) |
| `patch.py` | Your original SQLAlchemy C-extension workaround (unchanged) |

## Routes

| Method | Path | |
|---|---|---|
| GET | `/` | Dashboard |
| POST | `/habits` (also `/add_habit`) | Create habit |
| GET | `/habits/<id>` | Habit detail |
| POST | `/habits/<id>/checkin` | Toggle today's check-in (`undo=1`, `mood`, `notes`) |
| POST | `/habits/<id>/edit`, `/archive`, `/delete` | Manage habit |
| POST | `/api/habits/<id>/coach` | AI coaching for one habit (JSON) |
| POST | `/coach/daily` | Regenerate today's brief |
| GET | `/api/stats` | All metrics as JSON |
