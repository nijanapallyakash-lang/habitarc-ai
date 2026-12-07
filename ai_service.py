"""AI coaching engine for HabitArc AI.

Builds a privacy-safe prompt from habit metrics, asks Groq (Llama-3.1 8B Instant)
for a structured JSON coaching response, validates it, and falls back to a
rule-based coach whenever the API is unavailable, slow or returns bad output.

The prompt never contains usernames, emails, passwords or free-text notes:
only the habit name, category and numeric metrics.
"""
import json
import logging
import os

log = logging.getLogger("habitarc.ai")

MODEL = "llama-3.1-8b-instant"

SYSTEM_PROMPT = (
    "You are HabitArc, a warm, evidence-based habit coach. You use behavior-change "
    "techniques such as implementation intentions (if-then plans), habit stacking, "
    "reducing friction, the two-minute rule, and self-compassion after lapses. "
    "Base every suggestion on the metrics you are given; never invent numbers. "
    "Be specific and practical, never preachy, never give medical advice. "
    "Reply ONLY with a JSON object with exactly these keys: "
    '"headline" (max 10 words), "insight" (2 sentences interpreting the metrics), '
    '"actions" (array of exactly 3 short, concrete steps, each under 20 words), '
    '"encouragement" (one short sentence).'
)

# Fields from habit_metrics() that are safe to send to the model.
_SAFE_FIELDS = (
    "name", "category", "done_today", "current_streak", "best_streak", "rate_7d",
    "rate_30d", "total", "days_tracked", "days_since_last", "this_week",
    "weekly_target", "avg_mood",
)


def build_habit_context(m: dict) -> dict:
    """Strip a metrics dict down to non-identifying fields for the prompt."""
    return {k: m.get(k) for k in _SAFE_FIELDS}


def _get_groq_client(api_key):
    try:
        from groq import Groq
    except ImportError:  # SDK not installed: run in offline-coach mode
        log.warning("groq package not installed; using offline coach")
        return None
    return Groq(api_key=api_key, timeout=10.0, max_retries=1)


class HabitInsightEngine:
    def __init__(self, api_key=None, client=None):
        self.api_key = api_key or os.getenv("GROQ_API_KEY")
        if client is not None:
            self.client = client
        else:
            self.client = _get_groq_client(self.api_key) if self.api_key else None
        self.last_prompt = None  # kept for tests / debugging (contains no PII)

    @property
    def online(self):
        return self.client is not None

    # ---------- public API ----------
    def coach_habit(self, metrics: dict, focus: str = None) -> dict:
        ctx = build_habit_context(metrics)
        prompt = (
            "Coach the user on this habit. Metrics (JSON):\n"
            + json.dumps(ctx)
            + ("\nThe user says they are struggling with: " + focus[:200] if focus else "")
            + "\nTailor the advice to the situation: a new habit, a growing streak, a recent "
              "lapse, or a milestone. Celebrate real progress; if the streak broke, help them restart today."
        )
        return self._ask(prompt) or fallback_habit_coaching(metrics, focus)

    def daily_brief(self, all_metrics: list) -> dict:
        if not all_metrics:
            return fallback_daily_brief(all_metrics)
        ctx = [build_habit_context(m) for m in all_metrics]
        prompt = (
            "Write today's coaching brief across all of the user's habits. Metrics (JSON):\n"
            + json.dumps(ctx)
            + "\nPoint out the strongest habit, the one most at risk, and what to do today."
        )
        return self._ask(prompt) or fallback_daily_brief(all_metrics)

    # Backwards-compatible helper used by the first prototype
    def get_intervention(self, habit_name, craving_trigger):
        result = self.coach_habit({"name": habit_name, "category": "General"}, focus=craving_trigger)
        return result["insight"]

    # ---------- internals ----------
    def _ask(self, prompt):
        self.last_prompt = prompt
        if not self.client:
            return None
        try:
            resp = self.client.chat.completions.create(
                model=MODEL,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": prompt},
                ],
                response_format={"type": "json_object"},
                temperature=0.6,
                max_tokens=400,
            )
            return parse_coaching(resp.choices[0].message.content)
        except Exception as exc:  # network, auth, rate limit, bad JSON...
            log.warning("AI coaching unavailable, using fallback: %s", type(exc).__name__)
            return None


def parse_coaching(raw: str) -> dict:
    """Validate the model's JSON. Raises ValueError if it is unusable."""
    data = json.loads(raw)
    headline = str(data.get("headline", "")).strip()
    insight = str(data.get("insight", "")).strip()
    actions = data.get("actions") or []
    if isinstance(actions, str):
        actions = [actions]
    actions = [str(a).strip() for a in actions if str(a).strip()][:4]
    if not headline or not insight or not actions:
        raise ValueError("incomplete coaching response")
    return {
        "headline": headline[:160],
        "insight": insight[:800],
        "actions": [a[:200] for a in actions],
        "encouragement": str(data.get("encouragement", "")).strip()[:255] or None,
        "source": "ai",
    }


# ---------------- Rule-based fallback coach ----------------

def _result(headline, insight, actions, encouragement):
    return {"headline": headline, "insight": insight, "actions": actions,
            "encouragement": encouragement, "source": "fallback"}


_BARRIER_TIPS = [
    (("tired", "energy", "exhausted", "sleep"), "Tired? Do it earlier in the day, or do a two-minute version when energy is low."),
    (("time", "busy", "schedule", "work", "class"), "Short on time? Attach it to a fixed daily event and cap it at 5 minutes."),
    (("forget", "forgot", "remember"), "Forgetting? Put a visible cue where you'll see it at the right moment."),
    (("motivat", "bored", "boring", "lazy"), "Low motivation? Pair it with something you enjoy, like a favourite playlist."),
    (("stress", "anx", "overwhelm"), "Stressed? Shrink the goal for this week; showing up matters more than size."),
]


def barrier_tip(focus):
    text = (focus or "").lower()
    for keys, tip in _BARRIER_TIPS:
        if any(k in text for k in keys):
            return tip
    return None


def fallback_habit_coaching(m: dict, focus: str = None) -> dict:
    result = _habit_rule(m)
    tip = barrier_tip(focus)
    if tip:
        result["actions"] = [tip] + result["actions"][:2]
    return result


def _habit_rule(m: dict) -> dict:
    name = m.get("name", "this habit")
    streak = m.get("current_streak") or 0
    best = m.get("best_streak") or 0
    rate = m.get("rate_7d") or 0
    total = m.get("total") or 0
    since = m.get("days_since_last")
    done = m.get("done_today")

    if total == 0:
        return _result(
            "Start small and make day one easy",
            f"You haven't logged “{name}” yet. The first few repetitions matter more than intensity.",
            ["Shrink it to a two-minute version you can't fail at.",
             f"Write an if-then plan: “After I ___, I will {name.lower()}.”",
             "Check it off here right after you do it."],
            "Every streak starts with a single day.")
    if since is not None and since >= 2 and not done:
        return _result(
            "Lapses are normal, so restart today",
            f"It's been {since} days since you last completed “{name}”. "
            f"Your best run was {best} day{'s' if best != 1 else ''}, so you've done this before.",
            ["Do a minimum version today; it still counts.",
             "Identify what got in the way and remove one point of friction.",
             "Never miss twice: protect tomorrow on your calendar."],
            "Restarting is a skill, and you're practising it right now.")
    if streak >= 7 and streak in (7, 14, 21, 30, 50, 100) or (streak and streak == best and streak >= 5):
        return _result(
            f"{streak}-day streak: this is becoming automatic",
            f"You're at {streak} days in a row on “{name}” with a {rate}% completion rate this week. "
            "Repetition at this level is where habits start to feel automatic.",
            ["Keep the cue and time consistent; don't change what works.",
             "Plan ahead for your next disruption (travel, busy days).",
             "Consider stacking a small new habit right after this one."],
            "Momentum is on your side. Keep showing up.")
    if rate < 50:
        return _result(
            "Lower the bar and raise consistency",
            f"“{name}” is at {rate}% over the last week. Consistency beats intensity, so "
            "a smaller daily version is likely to stick better than an ambitious one.",
            ["Cut the habit to its smallest useful version for the next 7 days.",
             "Attach it to something you already do every day.",
             "Prepare the night before so starting takes no decisions."],
            "Small wins compound. Aim for done, not perfect.")
    if done:
        return _result(
            "Done for today. Nice work",
            f"You've completed “{name}” today and you're on a {streak}-day streak "
            f"with {rate}% this week.",
            ["Note what made today easy so you can repeat it.",
             "Set up tomorrow's cue now (lay out what you need).",
             "Reward yourself with something small and immediate."],
            "Each check-in is a vote for the person you're becoming.")
    return _result(
        "Keep the chain going today",
        f"You're on a {streak}-day streak with “{name}” and {rate}% completion this week. "
        "Today's check-in keeps that momentum alive.",
        ["Pick a specific time today and set a reminder.",
         "If time is tight, do the two-minute version.",
         "Check it off here as soon as you finish."],
        "You don't need motivation, just the next small step.")


def fallback_daily_brief(all_metrics: list) -> dict:
    if not all_metrics:
        return _result(
            "Welcome! Let's build your first habit",
            "Add one habit you want to practise daily. Start with something small enough to do on your busiest day.",
            ["Add a habit using the form.", "Choose a category and weekly target.",
             "Check in today to start your streak."],
            "The best time to start is now.")
    done = [m for m in all_metrics if m["done_today"]]
    pending = [m for m in all_metrics if not m["done_today"]]
    strongest = max(all_metrics, key=lambda m: (m["current_streak"], m["rate_7d"]))
    at_risk = min(pending or all_metrics, key=lambda m: (m["rate_7d"], m["current_streak"]))
    if not pending:
        return _result(
            "Everything done today. Excellent",
            f"You've completed all {len(all_metrics)} habits today. "
            f"“{strongest['name']}” leads with a {strongest['current_streak']}-day streak.",
            ["Take a moment to notice how it feels to finish.",
             "Prepare tomorrow's cues tonight.",
             "Log a short note about what worked."],
            "Consistency like this is how habits become identity.")
    return _result(
        f"{len(done)} of {len(all_metrics)} done, {len(pending)} to go",
        f"Your strongest habit is “{strongest['name']}” ({strongest['current_streak']}-day streak). "
        f"“{at_risk['name']}” needs the most attention at {at_risk['rate_7d']}% this week.",
        [f"Do “{at_risk['name']}” first, even a two-minute version.",
         "Block a specific time today for the remaining habits.",
         "Check off each habit as soon as you finish it."],
        "Progress, not perfection.")
