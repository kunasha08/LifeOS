"""Plain-language input → structured drafts, for the user to confirm.

* `parse_goal("start taking Ferric Glow every morning")` → a draft with the
  action, item name, dose, time windows, days and dates. Anything assumed is
  listed in `assumptions` so the confirmation screen can show it.
* `parse_diet(text)` reads a weekly meal plan written as day headings and
  timed lines (see docs/ARCHITECTURE.md §5b) or JSON.
* `tags_for(text, vocab)` finds vocabulary tags by whole-word keywords.

No AI is needed for any of this; nothing here leaves the machine.
"""
from __future__ import annotations

import json
import re
from datetime import date, timedelta

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DAY_WORDS = {
    "monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3, "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5, "sunday": 6, "sun": 6,
}
ALL_DAYS = list(range(7))
MEAL_KINDS = {
    "early morning": "early_morning", "on waking": "early_morning", "breakfast": "breakfast",
    "mid morning": "mid_morning", "mid-morning": "mid_morning", "brunch": "breakfast", "lunch": "lunch",
    "evening snack": "snack", "snack": "snack", "evening": "snack", "pre workout": "snack",
    "post workout": "snack", "dinner": "dinner", "bedtime": "bedtime", "before bed": "bedtime",
}


def tags_for(text: str, vocab: dict[str, list[str]]) -> list[str]:
    t = " " + re.sub(r"[^a-z0-9+\- ]+", " ", (text or "").lower()) + " "
    found = []
    for tag, words in vocab.items():
        if any(re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", t) for w in words):
            found.append(tag)
    return found


def hhmm(minutes: int) -> str:
    minutes = max(0, int(minutes)) % (24 * 60)  # times after midnight wrap (bedtime at 1 am)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def to_min(value: str) -> int:
    """'7:30', '07:30', '7.30 pm', '7 am', '19:30' → minutes after midnight."""
    m = re.match(r"^\s*(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?\s*$", str(value).lower())
    if not m:
        raise ValueError(f"not a time: {value!r}")
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").replace(".", "")
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    if h > 23 or mi > 59:
        raise ValueError(f"not a time: {value!r}")
    return h * 60 + mi


# -- goals -------------------------------------------------------------------
STOP_RX = re.compile(r"\b(stop|quit|discontinue|no longer|don'?t take|end)\b")
VERB_RX = re.compile(r"^\s*(please\s+)?(i\s+(want|need|have)\s+to\s+|i'?ll\s+|i\s+will\s+)?"
                     r"(start(ed)?|begin|add|take|keep|stop|quit|discontinue|no longer|don'?t|end)"
                     r"(\s+(taking|take|having|using))?\b", re.I)
DOSE_RX = re.compile(r"\b(\d+(?:\.\d+)?\s*(?:mg|mcg|µg|iu|ml|g|gm|units?)|(?:\d+|one|two|half|1/2)\s*"
                     r"(?:tablets?|tabs?|capsules?|caps?|drops?|sachets?|scoops?|teaspoons?|tsp|spoons?))\b", re.I)


def parse_goal(text: str, rules: dict, today: date | None = None) -> dict:
    today = today or date.today()
    raw = text.strip()
    low = " " + raw.lower() + " "
    assumptions: list[str] = []
    action = "stop" if STOP_RX.search(low) else "start"

    windows: list[str] = []
    rest = low
    for phrase in sorted(rules["window_phrases"], key=len, reverse=True):
        rx = re.compile(r"(?<![a-z])" + re.escape(phrase) + r"(?![a-z])")
        if rx.search(rest):
            w = rules["window_phrases"][phrase]
            if w not in windows:
                windows.append(w)
            rest = rx.sub(" ", rest)

    if re.search(r"\b(twice|two times) (a|per|each) day\b|\btwice daily\b", rest):
        windows = windows or ["morning", "evening"]
        if len(windows) < 2:
            windows.append("evening")
        assumptions.append("Twice a day was set as morning and evening.")
    if re.search(r"\b(thrice|three times) (a|per|each) day\b", rest):
        windows = ["morning", "afternoon", "evening"]
        assumptions.append("Three times a day was set as morning, afternoon and evening.")

    days = None
    if re.search(r"\bweekdays?\b", rest):
        days = [0, 1, 2, 3, 4]
    elif re.search(r"\bweekends?\b", rest):
        days = [5, 6]
    elif re.search(r"\b(alternate|every other) days?\b", rest):
        days = [0, 2, 4, 6]
        assumptions.append("Alternate days was set as Mon, Wed, Fri, Sun. Change it if your doctor said otherwise.")
    else:
        named = [d for w, d in DAY_WORDS.items() if re.search(r"\bon\b.*\b" + w + r"s?\b", rest)]
        if named:
            days = sorted(set(named))

    start = today
    if re.search(r"\b(from )?tomorrow\b", rest):
        start = today + timedelta(days=1)
    m = re.search(r"\bfrom (\d{4}-\d{2}-\d{2})\b", rest)
    if m:
        start = date.fromisoformat(m.group(1))
    end = None
    m = re.search(r"\bfor (\d+) (day|week|month)s?\b", rest)
    if m:
        n = int(m.group(1)) * {"day": 1, "week": 7, "month": 30}[m.group(2)]
        end = start + timedelta(days=n - 1)
        if m.group(2) == "month":
            assumptions.append("A month was counted as 30 days.")

    dose = None
    m = DOSE_RX.search(raw)
    if m:
        dose = m.group(1)

    # whatever is left after removing the recognised parts is the item name
    name = VERB_RX.sub(" ", raw)
    for phrase in sorted(rules["window_phrases"], key=len, reverse=True):
        name = re.sub(r"(?i)(?<![a-z])" + re.escape(phrase) + r"(?![a-z])", " ", name)
    if dose:
        name = name.replace(dose, " ")
    name = re.sub(r"(?i)\b(every ?day|daily|each day|once a day|twice (a|per|each) day|twice daily|"
                  r"(two|three) times (a|per|each) day|thrice (a|per|each) day|on weekdays?|on weekends?|"
                  r"(on )?(alternate|every other) days?|from tomorrow|tomorrow|today|from \d{4}-\d{2}-\d{2}|"
                  r"for \d+ (days?|weeks?|months?)|from now( on)?|onwards|regularly)\b", " ", name)
    name = re.sub(r"(?i)\bon\s+(" + "|".join(DAY_WORDS) + r")s?\b(\s*(,|and)\s*(" + "|".join(DAY_WORDS) + r")s?\b)*",
                  " ", name)
    name = re.sub(r"(?i)\b(a|an|the|my|of|with|and|to|at|in|on)\s*$", " ", name.strip())
    name = re.sub(r"(?i)^\s*(a|an|the|my)\b", " ", name)
    name = re.sub(r"\s+", " ", name).strip(" ,.;:-")
    if name and name == name.lower():
        name = " ".join(w.capitalize() for w in name.split())

    if action == "start" and not windows:
        windows = ["morning"]
        assumptions.append("No time of day was given, so it was set to the morning.")
    tags = tags_for(name, rules["item_tags"])
    if tags:
        assumptions.append(f"Guessed from the name that it contains {', '.join(t.replace('_', ' ') for t in tags)}. "
                           "Check the label.")
    else:
        assumptions.append("LifeOS can't tell from the name what this contains, so no timing rules apply yet. "
                           "Add what's in it (for example iron or calcium) from the label.")
    kind = "medication" if "thyroid_hormone" in tags else "supplement"
    return {
        "action": action,
        "name": name,
        "kind": kind,
        "dose": dose,
        "windows": windows if action == "start" else [],
        "days": days if days is not None else ALL_DAYS,
        "start_date": start.isoformat(),
        "end_date": end.isoformat() if end else None,
        "tags": tags,
        "tags_basis": "name_match" if tags else "unknown",
        "instruction_source": "user",
        "assumptions": assumptions,
        "text": raw,
    }


# -- diet plan ---------------------------------------------------------------
DAY_HEAD_RX = re.compile(r"^\s*(?:day\s*\d+\s*[-:]?\s*)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
                         r"mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun|daily|every ?day|all days)\b"
                         r"(\s*(?:-|to|–|&|and|,)\s*(monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
                         r"mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun))?\s*:?\s*$", re.I)
MEAL_RX = re.compile(r"^\s*[-*•]?\s*(\d{1,2}(?:[:.]\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.)?)\s*[-–:|)]?\s*(.+)$", re.I)


def _day_range(a: str, b: str | None) -> list[int]:
    if a.lower().replace(" ", "") in ("daily", "everyday", "alldays"):
        return ALL_DAYS
    s = DAY_WORDS[a.lower()]
    if not b:
        return [s]
    e = DAY_WORDS[b.lower()]
    return list(range(s, e + 1)) if e >= s else list(range(s, 7)) + list(range(0, e + 1))


def _meal(time_txt: str, body: str, rules: dict) -> dict:
    kind, foods = None, body.strip()
    m = re.match(r"^([A-Za-z_ \-]{3,20})\s*:\s*(.+)$", foods) or re.match(r"^([A-Za-z_ \-]{3,20}?)\s+[\-–]\s+(.+)$", foods)
    label = m.group(1).strip().lower().replace("_", " ") if m else ""
    if m and label in MEAL_KINDS:
        kind, foods = MEAL_KINDS[label], m.group(2).strip()
    elif foods.strip().lower() in MEAL_KINDS:
        kind = MEAL_KINDS[foods.strip().lower()]
    t = to_min(time_txt)
    if not kind:
        kind = ("early_morning" if t < 7 * 60 else "breakfast" if t < 10 * 60 else "mid_morning" if t < 12 * 60
                else "lunch" if t < 15 * 60 + 30 else "snack" if t < 19 * 60 else "dinner" if t < 22 * 60 else "bedtime")
        kind_basis = "time"
    else:
        kind_basis = "label"
    return {"time": hhmm(t), "kind": kind, "kind_basis": kind_basis, "foods": foods,
            "tags": tags_for(foods, rules["food_tags"])}


def parse_diet(text: str, rules: dict) -> dict:
    """Returns {"days": {"mon": [meal, ...], ...}, "unparsed": [lines], "notes": [...]}.

    Accepts JSON ({"days": {"monday": [{"time", "foods", "kind"?}]}}) or text:

        Daily
        7:00 Warm water with lemon
        Monday
        8:30 Breakfast: besan chilla, mint chutney, green tea

    Lines under "Daily" apply to every day unless that day lists a meal at the same
    time, or its own breakfast, lunch or dinner.
    """
    days: dict[str, list[dict]] = {d: [] for d in DAYS}
    daily: list[dict] = []
    unparsed, notes = [], []
    s = text.strip()
    if s.startswith("{"):
        data = json.loads(s)
        for key, meals in (data.get("days") or {}).items():
            is_daily = key.lower() in ("daily", "everyday", "every day", "all")
            for m in meals:
                meal = _meal(m["time"], (m.get("kind", "") + ": " if m.get("kind") else "") + m.get("foods", ""), rules)
                if is_daily:
                    daily.append(meal)
                else:
                    days[DAYS[DAY_WORDS[key.lower()]]].append(meal)
    else:
        current: list[int] | None = None
        for line in s.splitlines():
            if not line.strip():
                continue
            h = DAY_HEAD_RX.match(line)
            if h:
                current = _day_range(h.group(1), h.group(3))
                continue
            m = MEAL_RX.match(line)
            if not m:
                unparsed.append(line.strip())
                continue
            try:
                meal = _meal(m.group(1), m.group(2), rules)
            except ValueError:
                unparsed.append(line.strip())
                continue
            if current is None or current == ALL_DAYS:
                daily.append(meal)
            else:
                for d in current:
                    days[DAYS[d]].append(dict(meal))
    for d in DAYS:
        own_times = {m["time"] for m in days[d]}
        own_kinds = {m["kind"] for m in days[d] if m["kind"] in ("breakfast", "lunch", "dinner")}
        # a daily line only gives way to the day's own meal of the same *labelled* kind
        days[d] = sorted(days[d] + [dict(m) for m in daily if m["time"] not in own_times
                                    and not (m["kind_basis"] == "label" and m["kind"] in own_kinds)],
                         key=lambda m: m["time"])
    if unparsed:
        notes.append(f"{len(unparsed)} line(s) had no time and were not used.")
    if not any(days.values()):
        notes.append("No timed meals were found. Write one meal per line starting with a time, e.g. '8:30 Breakfast: poha'.")
    return {"days": days, "unparsed": unparsed, "notes": notes}
