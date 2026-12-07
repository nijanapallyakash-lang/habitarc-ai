"""HabitArc AI: Flask application (app factory).

Run:  python app.py          -> http://127.0.0.1:5001
Test: python -m unittest -v
"""
import json
import logging
import os
import secrets
from flask import (Flask, abort, flash, jsonify, redirect, render_template,
                   request, session, url_for)

from ai_service import HabitInsightEngine, fallback_daily_brief
from database_models import (CATEGORIES, CoachingNote, Habit, HabitLog, User,
                             db, migrate_schema)
from habit_stats import (dashboard_summary, habit_metrics, heatmap, local_day,
                         local_today, log_for_day)

try:  # optional: load a .env file if python-dotenv is installed
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
log = logging.getLogger("habitarc")
logging.getLogger("apscheduler").setLevel(logging.WARNING)


def create_app(config=None, ai_engine=None):
    app = Flask(__name__)
    app.config.update(
        SQLALCHEMY_DATABASE_URI=os.getenv("HABITARC_DATABASE_URI", "sqlite:///habitarc.db"),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SECRET_KEY=os.getenv("SECRET_KEY") or _instance_secret(app),
        REMINDER_INTERVAL_SECONDS=int(os.getenv("REMINDER_INTERVAL_SECONDS", "30")),
        SCHEDULER_API_ENABLED=False,
        START_SCHEDULER=True,
    )
    if config:
        app.config.update(config)

    db.init_app(app)
    app.extensions["ai_engine"] = ai_engine or HabitInsightEngine()

    with app.app_context():
        migrate_schema()

    _register_scheduler(app)
    _register_security(app)
    _register_routes(app)
    _register_errors(app)
    return app


# ------------------------------------------------------------------ helpers

def _instance_secret(app):
    """Load (or create once) a secret key in instance/, so sessions survive restarts."""
    os.makedirs(app.instance_path, exist_ok=True)
    path = os.path.join(app.instance_path, "secret_key")
    try:
        with open(path) as f:
            key = f.read().strip()
            if key:
                return key
    except OSError:
        pass
    key = secrets.token_hex(32)
    try:
        with open(path, "w") as f:
            f.write(key)
    except OSError:
        pass
    return key


def ai():
    from flask import current_app
    return current_app.extensions["ai_engine"]


def current_user():
    user = User.query.order_by(User.id).first()
    if not user:
        user = User(username="demo_user", email="demo@habitarc.ai")
        db.session.add(user)
        db.session.commit()
    return user


def active_habits(user):
    return (Habit.query.filter_by(user_id=user.id)
            .filter((Habit.archived == False) | (Habit.archived.is_(None)))  # noqa: E712
            .order_by(Habit.created_at, Habit.id).all())


def get_habit_or_404(user, habit_id):
    habit = db.session.get(Habit, habit_id)
    if not habit or habit.user_id != user.id:
        abort(404)
    return habit


def save_note(user, result, habit=None, kind="habit"):
    note = CoachingNote(
        user_id=user.id, habit_id=habit.id if habit else None, kind=kind,
        headline=result["headline"], insight=result["insight"],
        actions_json=json.dumps(result["actions"]),
        encouragement=result.get("encouragement"), source=result.get("source", "fallback"),
    )
    db.session.add(note)
    db.session.commit()
    return note


def todays_brief(user, metrics, refresh=False):
    """Return today's cached daily brief, generating one only when needed."""
    today = local_today()
    note = (CoachingNote.query.filter_by(user_id=user.id, kind="daily")
            .order_by(CoachingNote.created_at.desc()).first())
    if note and not refresh and local_day(note.created_at) == today:
        if note.source != "ai":
            # Offline brief: recompute locally so counts stay current (no API call)
            result = fallback_daily_brief(metrics)
            note.headline, note.insight = result["headline"], result["insight"]
            note.actions_json = json.dumps(result["actions"])
            note.encouragement = result.get("encouragement")
            db.session.commit()
        return note
    return save_note(user, ai().daily_brief(metrics), kind="daily")


def clean_text(value, limit):
    return (value or "").strip()[:limit]


# ---------------------------------------------------------------- scheduler

def check_habit_reminders(app):
    """Background job: log a reminder for every habit not yet completed today."""
    with app.app_context():
        today = local_today()
        for user in User.query.all():
            habits = active_habits(user)
            pending = [h for h in habits if not log_for_day(h, today)]
            if not habits:
                continue
            if not pending:
                print(f"[HabitArc Reminder Bot] ✅ {user.username}: all {len(habits)} habits done today.")
                continue
            print(f"\n[HabitArc Reminder Bot] \U0001F514 {user.username}: "
                  f"{len(pending)} of {len(habits)} habits still to do today")
            for h in pending:
                m = habit_metrics(h, today)
                risk = " (streak at risk!)" if m["current_streak"] else ""
                print(f'   -> "{h.name}" ({h.category}), streak {m["current_streak"]}{risk}')


def _register_scheduler(app):
    from flask_apscheduler import APScheduler
    scheduler = APScheduler()
    scheduler.init_app(app)
    scheduler.add_job(
        id="habit_reminder_job", func=check_habit_reminders, args=[app],
        trigger="interval", seconds=app.config["REMINDER_INTERVAL_SECONDS"],
        replace_existing=True,
    )
    app.extensions["habitarc_scheduler"] = scheduler
    # Avoid starting twice under the debug reloader, and never in tests.
    in_reloader_parent = app.debug and os.environ.get("WERKZEUG_RUN_MAIN") != "true"
    if app.config["START_SCHEDULER"] and not app.testing and not in_reloader_parent:
        scheduler.start()


# ----------------------------------------------------------------- security

def _register_security(app):
    @app.before_request
    def csrf_protect():
        if request.method == "POST":
            token = session.get("csrf_token")
            sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
            if not token or not sent or not secrets.compare_digest(token, sent):
                abort(400, description="Your session expired. Please reload the page and try again.")

    @app.context_processor
    def inject_globals():
        if "csrf_token" not in session:
            session["csrf_token"] = secrets.token_urlsafe(32)
        return {
            "csrf_token": session["csrf_token"],
            "categories": CATEGORIES,
            "ai_online": ai().online,
            "today": local_today(),
        }


# ------------------------------------------------------------------- routes

def _register_routes(app):

    @app.route("/")
    def index():
        user = current_user()
        habits = active_habits(user)
        today = local_today()
        metrics = [habit_metrics(h, today) for h in habits]
        summary = dashboard_summary(habits, metrics, today)
        brief = todays_brief(user, metrics)
        archived = Habit.query.filter_by(user_id=user.id, archived=True).order_by(Habit.name).all()
        return render_template("dashboard.html", user=user, metrics=metrics,
                               summary=summary, brief=brief, archived=archived)

    @app.route("/habits", methods=["POST"])
    @app.route("/add_habit", methods=["POST"])  # original prototype route
    def add_habit():
        user = current_user()
        name = clean_text(request.form.get("name"), 120)
        category = request.form.get("category", "General")
        if category not in CATEGORIES:
            category = "General"
        try:
            target = min(7, max(1, int(request.form.get("target_per_week", 7))))
        except ValueError:
            target = 7
        if not name:
            flash("Give your habit a name.", "error")
        elif any(h.name.lower() == name.lower() for h in active_habits(user)):
            flash(f"You're already tracking “{name}”.", "error")
        else:
            db.session.add(Habit(name=name, category=category, user_id=user.id,
                                 description=clean_text(request.form.get("description"), 255) or None,
                                 target_per_week=target))
            db.session.commit()
            flash(f"Added “{name}”. Check in today to start your streak.", "success")
        return redirect(url_for("index"))

    @app.route("/habits/<int:habit_id>")
    def habit_detail(habit_id):
        user = current_user()
        habit = get_habit_or_404(user, habit_id)
        today = local_today()
        m = habit_metrics(habit, today)
        logs = sorted([l for l in habit.logs if l.status], key=lambda l: l.timestamp, reverse=True)[:30]
        notes = (CoachingNote.query.filter_by(habit_id=habit.id)
                 .order_by(CoachingNote.created_at.desc()).limit(5).all())
        return render_template("habit_detail.html", habit=habit, m=m, logs=logs,
                               grid=heatmap(habit, today), notes=notes, local_day=local_day)

    @app.route("/habits/<int:habit_id>/checkin", methods=["POST"])
    def checkin(habit_id):
        """Toggle today's completion. Optional note and mood (1-5)."""
        user = current_user()
        habit = get_habit_or_404(user, habit_id)
        today = local_today()
        existing = log_for_day(habit, today)
        undo = request.form.get("undo") == "1"
        if existing and undo:
            db.session.delete(existing)
            message = f"Unchecked “{habit.name}” for today."
        elif existing:
            existing.notes = clean_text(request.form.get("notes"), 255) or existing.notes
            existing.mood = _mood(request.form.get("mood")) or existing.mood
            message = f"Updated today's check-in for “{habit.name}”."
        else:
            db.session.add(HabitLog(habit_id=habit.id, status=True,
                                    notes=clean_text(request.form.get("notes"), 255) or None,
                                    mood=_mood(request.form.get("mood"))))
            message = None
        db.session.commit()
        db.session.refresh(habit)
        m = habit_metrics(habit, today)
        if message is None:
            message = f"✓ {habit.name}: {m['current_streak']}-day streak"
        if request.accept_mimetypes.best == "application/json" or request.is_json or request.headers.get("X-Requested-With"):
            return jsonify({"ok": True, "message": message, "metrics": _jsonable(m)})
        flash(message, "success")
        nxt = request.form.get("next", "")
        return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("index"))

    @app.route("/habits/<int:habit_id>/edit", methods=["POST"])
    def edit_habit(habit_id):
        user = current_user()
        habit = get_habit_or_404(user, habit_id)
        name = clean_text(request.form.get("name"), 120)
        if name and not any(h.id != habit.id and h.name.lower() == name.lower() for h in active_habits(user)):
            habit.name = name
        elif name:
            flash(f"Another habit is already called “{name}”.", "error")
        category = request.form.get("category")
        if category in CATEGORIES:
            habit.category = category
        habit.description = clean_text(request.form.get("description"), 255) or None
        try:
            habit.target_per_week = min(7, max(1, int(request.form.get("target_per_week", habit.weekly_target))))
        except ValueError:
            pass
        db.session.commit()
        flash("Habit updated.", "success")
        return redirect(url_for("habit_detail", habit_id=habit.id))

    @app.route("/habits/<int:habit_id>/archive", methods=["POST"])
    def archive_habit(habit_id):
        user = current_user()
        habit = get_habit_or_404(user, habit_id)
        habit.archived = not bool(habit.archived)
        db.session.commit()
        flash(f"“{habit.name}” {'archived' if habit.archived else 'restored'}.", "success")
        return redirect(url_for("index"))

    @app.route("/habits/<int:habit_id>/delete", methods=["POST"])
    def delete_habit(habit_id):
        user = current_user()
        habit = get_habit_or_404(user, habit_id)
        CoachingNote.query.filter_by(habit_id=habit.id).delete()
        db.session.delete(habit)
        db.session.commit()
        flash(f"Deleted “{habit.name}” and its history.", "success")
        return redirect(url_for("index"))

    @app.route("/api/habits/<int:habit_id>/coach", methods=["POST"])
    def coach_habit(habit_id):
        user = current_user()
        habit = get_habit_or_404(user, habit_id)
        focus = clean_text((request.get_json(silent=True) or {}).get("focus") or request.form.get("focus"), 200)
        result = ai().coach_habit(habit_metrics(habit), focus=focus or None)
        note = save_note(user, result, habit=habit)
        return jsonify(note.to_dict())

    @app.route("/coach/daily", methods=["POST"])
    def refresh_brief():
        user = current_user()
        metrics = [habit_metrics(h) for h in active_habits(user)]
        note = todays_brief(user, metrics, refresh=True)
        if request.headers.get("X-Requested-With"):
            return jsonify(note.to_dict())
        return redirect(url_for("index"))

    @app.route("/api/stats")
    def api_stats():
        user = current_user()
        habits = active_habits(user)
        metrics = [habit_metrics(h) for h in habits]
        summary = dashboard_summary(habits, metrics)
        return jsonify({"summary": _jsonable(summary), "habits": [_jsonable(m) for m in metrics]})


def _mood(value):
    try:
        v = int(value)
        return v if 1 <= v <= 5 else None
    except (TypeError, ValueError):
        return None


def _jsonable(obj):
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    return obj


# ------------------------------------------------------------------- errors

def _register_errors(app):
    @app.errorhandler(400)
    @app.errorhandler(404)
    @app.errorhandler(500)
    def handle_error(err):
        code = getattr(err, "code", 500) or 500
        if code == 500:
            log.exception("Unhandled error")  # details stay in the server log
        message = {404: "We couldn't find that page.",
                   500: "Something went wrong on our side. Your data is safe."}.get(
            code, getattr(err, "description", "Bad request."))
        if request.path.startswith("/api/") or request.headers.get("X-Requested-With"):
            return jsonify({"ok": False, "error": message}), code
        return render_template("error.html", code=code, message=message), code


if __name__ == "__main__":
    debug = os.getenv("FLASK_DEBUG") == "1"
    app = create_app()
    print("HabitArc AI running at http://127.0.0.1:5001  (Ctrl+C to stop)")
    app.run(debug=debug, use_reloader=False, port=5001, threaded=True)
