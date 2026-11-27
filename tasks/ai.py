import calendar
import re
from datetime import date, datetime, timedelta

from django.conf import settings


class MissingLLMAPIKeyError(Exception):
    """Raised when LLM mode is enabled without LLM_API_KEY configured."""


_WEEKDAYS = {
    'monday': 0,
    'tuesday': 1,
    'wednesday': 2,
    'thursday': 3,
    'friday': 4,
    'saturday': 5,
    'sunday': 6,
}


def _next_day_of_month(today: date, day: int) -> date:
    """Return the next date (on or after today) matching the requested day of month."""
    day = max(1, min(day, 31))
    days_in_current_month = calendar.monthrange(today.year, today.month)[1]
    candidate_day = min(day, days_in_current_month)
    candidate = date(today.year, today.month, candidate_day)
    if candidate >= today:
        return candidate

    next_month = 1 if today.month == 12 else today.month + 1
    next_year = today.year + 1 if today.month == 12 else today.year
    days_in_next_month = calendar.monthrange(next_year, next_month)[1]
    return date(next_year, next_month, min(day, days_in_next_month))


def _next_weekday(today: date, target_weekday: int, force_next_week: bool = False) -> date:
    """Return the next date matching target_weekday (0=Monday..6=Sunday)."""
    days_ahead = (target_weekday - today.weekday()) % 7
    if days_ahead == 0 or force_next_week:
        if days_ahead == 0:
            days_ahead = 7
        elif force_next_week:
            days_ahead += 7
    return today + timedelta(days=days_ahead)


def _call_llm_parser(text: str, today: date) -> dict:
    """
    Placeholder wrapper for an external LLM call.

    Checks settings.LLM_API_KEY and raises MissingLLMAPIKeyError if missing so
    the API returns HTTP 503 instead of crashing.
    """
    api_key = getattr(settings, 'LLM_API_KEY', None)
    if not api_key or not str(api_key).strip():
        raise MissingLLMAPIKeyError('LLM_API_KEY environment variable is not set')
    # When integrating an actual LLM client (e.g. OpenAI / Gemini), invoke it here
    # and return {"title": ..., "description": ..., "due_date": "YYYY-MM-DD" | None, "recurrence": ...}.
    return _rule_based_parse_task_text(text, today)


def _rule_based_parse_task_text(text: str, today: date) -> dict:
    """Deterministic rule-based parser for natural-language task descriptions."""
    raw = text.strip()
    lower = raw.lower()

    due_date = None
    recurrence = None
    priority = None

    # 1. Detect recurrence
    if re.search(r'\b(every\s+month|monthly)\b', lower):
        recurrence = 'monthly'
    elif re.search(r'\b(every\s+week|weekly)\b', lower):
        recurrence = 'weekly'
    elif re.search(r'\b(every\s+day|daily)\b', lower):
        recurrence = 'daily'

    # 2. Detect priority hints
    if re.search(r'\b(high\s+priority|urgent|asap)\b', lower):
        priority = 'high'
    elif re.search(r'\b(low\s+priority)\b', lower):
        priority = 'low'

    # 3. Detect due_date
    iso_match = re.search(r'\b(\d{4}-\d{2}-\d{2})\b', lower)
    ordinal_match = re.search(r'\b(?:on\s+the\s+|the\s+)?(\d{1,2})(?:st|nd|rd|th)\b', lower)
    weekday_match = re.search(
        r'\b(?:(next|on)\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b',
        lower,
    )

    if iso_match:
        due_date = datetime.strptime(iso_match.group(1), '%Y-%m-%d').date()
    elif re.search(r'\btomorrow\b', lower):
        due_date = today + timedelta(days=1)
    elif re.search(r'\btoday\b', lower):
        due_date = today
    elif re.search(r'\bnext\s+week\b', lower):
        due_date = today + timedelta(days=7)
    elif ordinal_match:
        day_num = int(ordinal_match.group(1))
        due_date = _next_day_of_month(today, day_num)
    elif weekday_match:
        modifier = weekday_match.group(1)
        weekday_idx = _WEEKDAYS[weekday_match.group(2)]
        due_date = _next_weekday(today, weekday_idx, force_next_week=(modifier == 'next'))
    elif recurrence == 'daily':
        due_date = today + timedelta(days=1)
    elif recurrence == 'weekly':
        due_date = today + timedelta(days=7)
    elif recurrence == 'monthly':
        due_date = _next_day_of_month(today, today.day)
        if due_date == today:
            next_month = 1 if today.month == 12 else today.month + 1
            next_year = today.year + 1 if today.month == 12 else today.year
            days_in_next = calendar.monthrange(next_year, next_month)[1]
            due_date = date(next_year, next_month, min(today.day, days_in_next))

    # 4. Clean title from lead-in and temporal phrases
    title = raw
    lead_patterns = [
        r'^(?:please\s+)?remind\s+me\s+to\s+',
        r'^(?:i\s+)?need\s+to\s+',
        r'^remember\s+to\s+',
        r'^(?:todo|task)\s*:\s*',
        r'^(?:high|low)\s+priority\s*:\s*',
    ]
    for pattern in lead_patterns:
        title = re.sub(pattern, '', title, flags=re.IGNORECASE).strip()

    strip_patterns = [
        r'\b(?:on\s+the\s+)?\d{1,2}(?:st|nd|rd|th)\s+of\s+every\s+month\b',
        r'\bof\s+every\s+month\b',
        r'\bon\s+the\s+\d{1,2}(?:st|nd|rd|th)\b',
        r'\bby\s+\d{4}-\d{2}-\d{2}\b',
        r'\bon\s+\d{4}-\d{2}-\d{2}\b',
        r'\bevery\s+(?:month|week|day)\b',
        r'\b(?:monthly|weekly|daily)\b',
        r'\btomorrow\b',
        r'\btoday\b',
        r'\bnext\s+week\b',
        r'\b(?:next|on)\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b',
        r'\b(?:high|low)\s+priority\b',
    ]
    cleaned_title = title
    for pattern in strip_patterns:
        cleaned_title = re.sub(pattern, '', cleaned_title, flags=re.IGNORECASE)

    cleaned_title = re.sub(r'\s+', ' ', cleaned_title).strip(' ,.:;-')
    if not cleaned_title:
        cleaned_title = title.strip(' ,.:;-') or raw

    cleaned_title = cleaned_title[0].upper() + cleaned_title[1:]
    if len(cleaned_title) > 255:
        cleaned_title = cleaned_title[:255].rstrip()

    result = {
        'title': cleaned_title,
        'description': raw,
        'due_date': due_date.isoformat() if due_date else None,
    }
    if recurrence:
        result['recurrence'] = recurrence
    if priority:
        result['priority'] = priority
    return result


def parse_task_text(text: str, today: date | None = None) -> dict:
    """
    Parse a plain-English task description into structured task fields.

    Signature is intentionally simple so the rule-based implementation can be
    swapped for an LLM call without changing callers.

    Args:
        text: Natural-language task input string.
        today: Reference date for relative phrases such as "tomorrow" or "1st".

    Returns:
        Dictionary containing title, description, due_date (YYYY-MM-DD or None),
        and optional recurrence / priority keys.
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError('text must be a non-empty string')

    reference_date = today or date.today()
    if getattr(settings, 'USE_LLM', False):
        return _call_llm_parser(text, reference_date)
    return _rule_based_parse_task_text(text, reference_date)


def _split_clauses(source: str) -> list[str]:
    """Split text on common separators ('and', commas, semicolons, newlines)."""
    parts = re.split(r'\s*(?:,|;|\n|\band\b)\s*', source, flags=re.IGNORECASE)
    cleaned = []
    for part in parts:
        item = part.strip(' .:-•*')
        if item:
            cleaned.append(item[0].upper() + item[1:])
    return cleaned


def break_down_task(task) -> list[dict]:
    """
    Break a parent task into a list of subtask dictionaries.

    Tries splitting the title or description into discrete steps on separators
    ("and", commas, semicolons, newlines); falls back to standard workflow phases.
    """
    title_parts = _split_clauses(task.title)
    if len(title_parts) >= 2:
        steps = title_parts
    else:
        desc_parts = _split_clauses(task.description)
        if len(desc_parts) >= 2:
            steps = desc_parts
        else:
            steps = [
                f'Plan: {task.title}',
                f'Execute: {task.title}',
                f'Review and verify: {task.title}',
            ]

    due_date_str = task.due_date.isoformat() if task.due_date else None
    subtasks = []
    for step_title in steps:
        truncated_title = step_title[:255].rstrip()
        subtasks.append({
            'title': truncated_title,
            'description': f"Subtask of '{task.title}': {step_title}",
            'priority': task.priority,
            'due_date': due_date_str,
        })
    return subtasks
