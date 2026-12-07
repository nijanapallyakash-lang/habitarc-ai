"""HabitArc AI test suite. Run with:  python -m unittest -v

Test names map to the verification IDs in the capstone report (DB-01, AI-02, ...).
Every test uses an in-memory database and a fake AI client, so no network or
API key is needed and your real habitarc.db is never touched.
"""
import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy.exc import IntegrityError

from ai_service import HabitInsightEngine, fallback_habit_coaching, parse_coaching
from app import check_habit_reminders, create_app
from database_models import CoachingNote, Habit, HabitLog, User, db
from habit_stats import best_streak, current_streak, habit_metrics, local_today


# ---------------------------------------------------------------- fakes

class FakeCompletions:
    def __init__(self, content=None, error=None):
        self.content, self.error, self.calls = content, error, []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        msg = SimpleNamespace(content=self.content)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


def fake_client(content=None, error=None):
    completions = FakeCompletions(content, error)
    return SimpleNamespace(chat=SimpleNamespace(completions=completions)), completions


GOOD_JSON = json.dumps({
    "headline": "Seven days strong",
    "insight": "You completed it every day this week. That is a solid base.",
    "actions": ["Keep the same time", "Prepare tonight", "Add a two-minute stretch"],
    "encouragement": "Keep going!",
})


def utc_for_local_day(day):
    """A naive UTC timestamp that falls on the given local calendar day (noon local)."""
    local_noon = datetime(day.year, day.month, day.day, 12).astimezone()
    return local_noon.astimezone(timezone.utc).replace(tzinfo=None)


class BaseCase(unittest.TestCase):
    ai_content = GOOD_JSON
    ai_error = None

    def setUp(self):
        client, self.completions = fake_client(self.ai_content, self.ai_error)
        self.engine = HabitInsightEngine(api_key="test", client=client)
        self.app = create_app(
            {"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:", "SECRET_KEY": "test"},
            ai_engine=self.engine,
        )
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.user = User(username="alice", email="alice@example.com")
        db.session.add(self.user)
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def csrf(self):
        self.client.get("/")
        with self.client.session_transaction() as s:
            return s["csrf_token"]

    def add_habit(self, name="Read", category="Learning", days_ago=()):
        h = Habit(name=name, category=category, user_id=self.user.id,
                  created_at=utc_for_local_day(local_today() - timedelta(days=30)))
        db.session.add(h)
        db.session.commit()
        for d in days_ago:
            db.session.add(HabitLog(habit_id=h.id, timestamp=utc_for_local_day(local_today() - timedelta(days=d))))
        db.session.commit()
        return h


# ------------------------------------------------------------- database

class DatabaseTests(BaseCase):
    def test_DB01_unique_user_and_duplicates_rejected(self):
        db.session.add(User(username="alice"))
        with self.assertRaises(IntegrityError):
            db.session.commit()
        db.session.rollback()

    def test_DB02_habit_links_to_user(self):
        h = self.add_habit()
        self.assertEqual(db.session.get(Habit, h.id).user.username, "alice")

    def test_DB03_habitlog_persists_timestamp_and_status(self):
        h = self.add_habit(days_ago=[0])
        log = HabitLog.query.filter_by(habit_id=h.id).one()
        self.assertTrue(log.status)
        self.assertIsNotNone(log.timestamp)


# ---------------------------------------------------------------- stats

class StatsTests(BaseCase):
    def test_streak_counts_consecutive_days(self):
        t = local_today()
        days = {t, t - timedelta(1), t - timedelta(2), t - timedelta(5)}
        self.assertEqual(current_streak(days, t), 3)
        self.assertEqual(best_streak(days), 3)

    def test_streak_survives_until_end_of_today(self):
        t = local_today()
        self.assertEqual(current_streak({t - timedelta(1), t - timedelta(2)}, t), 2)
        self.assertEqual(current_streak({t - timedelta(2)}, t), 0)

    def test_metrics(self):
        h = self.add_habit(days_ago=[0, 1, 2, 3, 4, 5, 6])
        m = habit_metrics(h)
        self.assertTrue(m["done_today"])
        self.assertEqual(m["current_streak"], 7)
        self.assertEqual(m["rate_7d"], 100)
        self.assertEqual(len(m["last_7"]), 7)


# -------------------------------------------------------------- routes

class RouteTests(BaseCase):
    def test_dashboard_loads(self):
        self.add_habit(days_ago=[0, 1])
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Read", r.data)
        self.assertIn(b"Seven days strong", r.data)  # daily brief rendered

    def test_add_habit_and_reject_duplicate(self):
        token = self.csrf()
        self.client.post("/habits", data={"name": "Meditate", "category": "Mindfulness", "csrf_token": token})
        self.client.post("/habits", data={"name": "meditate", "category": "Mindfulness", "csrf_token": token})
        self.assertEqual(Habit.query.filter_by(user_id=self.user.id).count(), 1)

    def test_original_add_habit_route_still_works(self):
        token = self.csrf()
        self.client.post("/add_habit", data={"name": "Jog", "category": "Health", "csrf_token": token})
        self.assertEqual(Habit.query.count(), 1)

    def test_checkin_toggle_one_log_per_day(self):
        h = self.add_habit()
        token = self.csrf()
        hdr = {"X-Requested-With": "fetch"}
        r = self.client.post(f"/habits/{h.id}/checkin", data={"csrf_token": token, "mood": "4"}, headers=hdr)
        self.assertTrue(r.get_json()["metrics"]["done_today"])
        self.client.post(f"/habits/{h.id}/checkin", data={"csrf_token": token}, headers=hdr)
        self.assertEqual(HabitLog.query.filter_by(habit_id=h.id).count(), 1)
        self.assertEqual(HabitLog.query.first().mood, 4)
        r = self.client.post(f"/habits/{h.id}/checkin", data={"csrf_token": token, "undo": "1"}, headers=hdr)
        self.assertFalse(r.get_json()["metrics"]["done_today"])

    def test_edit_archive_delete(self):
        h = self.add_habit(days_ago=[1])
        token = self.csrf()
        self.client.post(f"/habits/{h.id}/edit", data={"csrf_token": token, "name": "Read 20 pages",
                                                       "category": "Learning", "target_per_week": "5"})
        self.assertEqual(db.session.get(Habit, h.id).name, "Read 20 pages")
        self.client.post(f"/habits/{h.id}/archive", data={"csrf_token": token})
        self.assertTrue(db.session.get(Habit, h.id).archived)
        self.client.post(f"/habits/{h.id}/delete", data={"csrf_token": token})
        self.assertIsNone(db.session.get(Habit, h.id))
        self.assertEqual(HabitLog.query.count(), 0)

    def test_detail_page_and_404(self):
        h = self.add_habit(days_ago=[0])
        self.assertEqual(self.client.get(f"/habits/{h.id}").status_code, 200)
        self.assertEqual(self.client.get("/habits/999").status_code, 404)


# ------------------------------------------------------------------- AI

class AITests(BaseCase):
    def test_AI01_structured_nudge_returned(self):
        h = self.add_habit(days_ago=[0, 1])
        r = self.client.post(f"/api/habits/{h.id}/coach", headers={"X-CSRF-Token": self.csrf()})
        data = r.get_json()
        self.assertEqual(data["source"], "ai")
        self.assertEqual(len(data["actions"]), 3)
        self.assertEqual(self.completions.calls[-1]["model"], "llama-3.1-8b-instant")
        self.assertEqual(CoachingNote.query.filter_by(habit_id=h.id).count(), 1)

    def test_daily_brief_is_cached(self):
        self.add_habit(days_ago=[0])
        self.client.get("/")
        self.client.get("/")
        self.assertEqual(len(self.completions.calls), 1)

    def test_SEC01_prompt_has_no_pii(self):
        h = self.add_habit(days_ago=[0])
        db.session.add(HabitLog(habit_id=h.id, notes="secret diary text", mood=2))
        db.session.commit()
        self.client.post(f"/api/habits/{h.id}/coach", headers={"X-CSRF-Token": self.csrf()})
        sent = json.dumps(self.completions.calls[-1]["messages"])
        for private in ("alice", "alice@example.com", "secret diary text"):
            self.assertNotIn(private, sent)
        self.assertIn("Read", sent)

    def test_bad_json_falls_back(self):
        with self.assertRaises(ValueError):
            parse_coaching('{"headline": ""}')


class AIFailureTests(BaseCase):
    ai_error = RuntimeError("401 invalid api key sk-SECRET")

    def test_AI02_api_failure_shows_fallback_without_500(self):
        h = self.add_habit(days_ago=[3])
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(b"sk-SECRET", r.data)
        self.assertNotIn(b"invalid api key", r.data)
        r = self.client.post(f"/api/habits/{h.id}/coach", headers={"X-CSRF-Token": self.csrf()})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["source"], "fallback")
        self.assertIn("restart", r.get_json()["headline"].lower())  # lapse-aware fallback

    def test_offline_engine_without_key(self):
        engine = HabitInsightEngine(api_key=None)
        engine.client = None
        self.assertEqual(engine.coach_habit({"name": "Walk", "total": 0})["source"], "fallback")
        self.assertIn("Start small", fallback_habit_coaching({"name": "Walk", "total": 0})["headline"])


# ----------------------------------------------------------- automation

class AutomationTests(BaseCase):
    def test_AUTO01_reminder_job_scheduled_every_30s(self):
        job = self.app.extensions["habitarc_scheduler"].get_job("habit_reminder_job")
        self.assertIsNotNone(job)
        self.assertEqual(job.trigger.interval, timedelta(seconds=30))

    def test_reminder_lists_only_pending_habits(self):
        self.add_habit("Read", days_ago=[0])
        self.add_habit("Stretch", "Health", days_ago=[1])
        from io import StringIO
        from contextlib import redirect_stdout
        out = StringIO()
        with redirect_stdout(out):
            check_habit_reminders(self.app)
        self.assertIn("1 of 2 habits", out.getvalue())
        self.assertIn("Stretch", out.getvalue())
        self.assertNotIn('"Read"', out.getvalue())


# ------------------------------------------------------------- security

class SecurityTests(BaseCase):
    def test_post_without_csrf_token_rejected(self):
        r = self.client.post("/habits", data={"name": "Hack"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(Habit.query.count(), 0)

    def test_html_is_escaped(self):
        token = self.csrf()
        self.client.post("/habits", data={"name": "<script>alert(1)</script>", "category": "General", "csrf_token": token})
        self.assertNotIn(b"<script>alert(1)</script>", self.client.get("/").data)


if __name__ == "__main__":
    unittest.main()
