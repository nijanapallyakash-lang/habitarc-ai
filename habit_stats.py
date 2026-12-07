"""Deterministic habit metrics: streaks, completion rates, activity history.

Timestamps are stored in UTC and bucketed into the server's local calendar day.
Every function takes an optional ``today`` so it can be tested with fixed dates.
"""
from collections import Counter
from datetime import date, datetime, timedelta, timezone


def local_day(ts: datetime) -> date:
    """Convert a naive UTC timestamp to the local calendar date."""
    return ts.replace(tzinfo=timezone.utc).astimezone().date()


def local_today() -> date:
    return datetime.now().astimezone().date()


def completed_days(habit) -> set:
    return {local_day(log.timestamp) for log in habit.logs if log.status and log.timestamp}


def log_for_day(habit, day: date):
    for log in habit.logs:
        if log.status and log.timestamp and local_day(log.timestamp) == day:
            return log
    return None


def current_streak(days: set, today: date) -> int:
    """Consecutive completed days ending today, or yesterday if today isn't done yet."""
    cursor = today if today in days else today - timedelta(days=1)
    streak = 0
    while cursor in days:
        streak += 1
        cursor -= timedelta(days=1)
    return streak


def best_streak(days: set) -> int:
    best = run = 0
    prev = None
    for d in sorted(days):
        run = run + 1 if prev and d - prev == timedelta(days=1) else 1
        best = max(best, run)
        prev = d
    return best


def completion_rate(days: set, start: date, today: date, window: int) -> int:
    """Percent of days completed in the last ``window`` days (not before the habit existed)."""
    first = max(start, today - timedelta(days=window - 1))
    span = (today - first).days + 1
    if span <= 0:
        return 0
    hits = sum(1 for d in days if first <= d <= today)
    return round(100 * hits / span)


def habit_metrics(habit, today: date = None) -> dict:
    today = today or local_today()
    days = completed_days(habit)
    start = local_day(habit.created_at) if habit.created_at else (min(days) if days else today)
    start = min(start, min(days)) if days else start
    last = max(days) if days else None
    week_start = today - timedelta(days=today.weekday())
    moods = [l.mood for l in habit.logs if l.mood and l.timestamp and local_day(l.timestamp) >= today - timedelta(days=13)]
    return {
        "id": habit.id,
        "name": habit.name,
        "category": habit.category,
        "done_today": today in days,
        "current_streak": current_streak(days, today),
        "best_streak": best_streak(days),
        "rate_7d": completion_rate(days, start, today, 7),
        "rate_30d": completion_rate(days, start, today, 30),
        "total": len(days),
        "days_tracked": (today - start).days + 1,
        "days_since_last": (today - last).days if last else None,
        "this_week": sum(1 for d in days if week_start <= d <= today),
        "weekly_target": habit.weekly_target,
        "avg_mood": round(sum(moods) / len(moods), 1) if moods else None,
        "last_7": [
            {"date": today - timedelta(days=i), "done": (today - timedelta(days=i)) in days}
            for i in range(6, -1, -1)
        ],
    }


def heatmap(habit, today: date = None, weeks: int = 12):
    """Weeks x 7 grid (Mon..Sun) of booleans/None for the habit detail page."""
    today = today or local_today()
    days = completed_days(habit)
    start = today - timedelta(days=today.weekday()) - timedelta(weeks=weeks - 1)
    grid = []
    for w in range(weeks):
        col = []
        for d in range(7):
            day = start + timedelta(days=w * 7 + d)
            col.append(None if day > today else {"date": day, "done": day in days})
        grid.append(col)
    return grid


def dashboard_summary(habits, metrics: list, today: date = None) -> dict:
    today = today or local_today()
    total = len(metrics)
    done = sum(1 for m in metrics if m["done_today"])
    daily = Counter()
    for h in habits:
        for d in completed_days(h):
            if (today - d).days < 30:
                daily[d] += 1
    activity = []
    for i in range(29, -1, -1):
        d = today - timedelta(days=i)
        activity.append({"date": d, "count": daily.get(d, 0)})
    peak = max([a["count"] for a in activity] + [total, 1])
    categories = Counter(m["category"] for m in metrics)
    return {
        "total": total,
        "done_today": done,
        "pct_today": round(100 * done / total) if total else 0,
        "best_active_streak": max([m["current_streak"] for m in metrics], default=0),
        "best_streak_name": max(metrics, key=lambda m: m["current_streak"])["name"] if metrics else None,
        "avg_rate_7d": round(sum(m["rate_7d"] for m in metrics) / total) if total else 0,
        "total_checkins": sum(m["total"] for m in metrics),
        "activity": activity,
        "activity_peak": peak,
        "categories": sorted(categories.items(), key=lambda kv: -kv[1]),
    }
