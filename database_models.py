"""SQLAlchemy models for HabitArc AI.

Tables keep the names used by the original prototype (users, habits, habit_logs),
so an existing habitarc.db keeps working. New columns are added automatically
by ``migrate_schema`` the first time the upgraded app starts.
"""
import json
from datetime import datetime

from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import inspect, text

db = SQLAlchemy()

CATEGORIES = ["Health", "Productivity", "Mindfulness", "Learning", "Social", "General"]


def utcnow():
    return datetime.utcnow()


class User(db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=True)
    created_at = db.Column(db.DateTime, default=utcnow)
    habits = db.relationship("Habit", backref="user", lazy=True)


class Habit(db.Model):
    __tablename__ = "habits"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    category = db.Column(db.String(50), nullable=False, default="General")
    description = db.Column(db.String(255), nullable=True)
    target_per_week = db.Column(db.Integer, nullable=True, default=7)
    archived = db.Column(db.Boolean, nullable=True, default=False)
    created_at = db.Column(db.DateTime, nullable=True, default=utcnow)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    logs = db.relationship(
        "HabitLog", backref="habit", lazy=True, cascade="all, delete-orphan",
        order_by="HabitLog.timestamp",
    )

    @property
    def weekly_target(self):
        return self.target_per_week or 7


class HabitLog(db.Model):
    __tablename__ = "habit_logs"
    id = db.Column(db.Integer, primary_key=True)
    timestamp = db.Column(db.DateTime, default=utcnow)
    status = db.Column(db.Boolean, default=True)  # True = completed
    notes = db.Column(db.String(255), nullable=True)
    mood = db.Column(db.Integer, nullable=True)  # 1 (rough) .. 5 (great)
    habit_id = db.Column(db.Integer, db.ForeignKey("habits.id"), nullable=False)


class CoachingNote(db.Model):
    """A cached coaching message, so the AI is not called on every page load."""
    __tablename__ = "coaching_notes"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    habit_id = db.Column(db.Integer, db.ForeignKey("habits.id", ondelete="CASCADE"), nullable=True)
    kind = db.Column(db.String(20), nullable=False, default="habit")  # "habit" | "daily"
    headline = db.Column(db.String(160), nullable=False)
    insight = db.Column(db.Text, nullable=False)
    actions_json = db.Column(db.Text, nullable=False, default="[]")
    encouragement = db.Column(db.String(255), nullable=True)
    source = db.Column(db.String(20), nullable=False, default="fallback")  # "ai" | "fallback"
    created_at = db.Column(db.DateTime, default=utcnow)

    @property
    def actions(self):
        try:
            return json.loads(self.actions_json or "[]")
        except ValueError:
            return []

    def to_dict(self):
        return {
            "headline": self.headline,
            "insight": self.insight,
            "actions": self.actions,
            "encouragement": self.encouragement,
            "source": self.source,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


# Columns added after the first prototype; (table, column, SQL type + default)
_ADDED_COLUMNS = [
    ("users", "email", "VARCHAR(120)"),
    ("users", "created_at", "DATETIME"),
    ("habits", "description", "VARCHAR(255)"),
    ("habits", "target_per_week", "INTEGER DEFAULT 7"),
    ("habits", "archived", "BOOLEAN DEFAULT 0"),
    ("habits", "created_at", "DATETIME"),
    ("habit_logs", "mood", "INTEGER"),
]


def migrate_schema():
    """Create missing tables and add columns introduced after the first prototype."""
    db.create_all()
    insp = inspect(db.engine)
    with db.engine.begin() as conn:
        for table, column, ddl in _ADDED_COLUMNS:
            existing = {c["name"] for c in insp.get_columns(table)}
            if column not in existing:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}"))
        # Backfill creation dates for rows created before the column existed,
        # using the first log date (or now) so completion rates stay sensible.
        conn.execute(text(
            "UPDATE habits SET created_at = COALESCE("
            "(SELECT MIN(timestamp) FROM habit_logs WHERE habit_logs.habit_id = habits.id), "
            "CURRENT_TIMESTAMP) WHERE created_at IS NULL"
        ))
        conn.execute(text("UPDATE habits SET archived = 0 WHERE archived IS NULL"))
        conn.execute(text("UPDATE habits SET target_per_week = 7 WHERE target_per_week IS NULL"))
        conn.execute(text("UPDATE users SET created_at = CURRENT_TIMESTAMP WHERE created_at IS NULL"))
