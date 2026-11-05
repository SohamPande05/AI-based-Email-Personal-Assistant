"""Conservative resolution of supported email date and time phrases."""

import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from app.models.analysis import DateReference


ANALYSIS_TIMEZONE = ZoneInfo("Asia/Kolkata")
_WEEKDAYS = {
    name.casefold(): index
    for index, name in enumerate(
        ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
    )
}
_MONTHS = {
    name.casefold(): index
    for index, name in enumerate(
        (
            "",
            "January",
            "February",
            "March",
            "April",
            "May",
            "June",
            "July",
            "August",
            "September",
            "October",
            "November",
            "December",
        )
    )
    if name
}
_WEEKDAY_PATTERN = re.compile(
    r"\b(?P<next>next\s+)?(?P<weekday>"
    + "|".join(_WEEKDAYS)
    + r")\b",
    re.IGNORECASE,
)
_TIME_PATTERN = re.compile(
    r"\b(?:at\s*)?(?P<hour>1[0-2]|0?[1-9])"
    r"(?::(?P<minute>[0-5]\d))?\s*(?P<meridiem>a\.?m\.?|p\.?m\.?)\b"
    r"|\b(?:at\s*)?(?P<hour24>[01]?\d|2[0-3]):(?P<minute24>[0-5]\d)\b"
    r"|\b(?P<special_time>noon|midnight)\b",
    re.IGNORECASE,
)
_ISO_DATE_PATTERN = re.compile(r"\b(?P<year>20\d{2})-(?P<month>\d{1,2})-(?P<day>\d{1,2})\b")
_NUMERIC_DATE_PATTERN = re.compile(
    r"\b(?P<first>\d{1,2})/(?P<second>\d{1,2})/(?P<year>20\d{2})\b"
)
_MONTH_DATE_PATTERN = re.compile(
    r"\b(?P<month>"
    + "|".join(_MONTHS)
    + r")\.?\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?"
    r"(?:,?\s+(?P<year>20\d{2}))?\b"
    r"|\b(?P<day2>\d{1,2})(?:st|nd|rd|th)?\s+"
    r"(?P<month2>"
    + "|".join(_MONTHS)
    + r")\.?(?:,?\s+(?P<year2>20\d{2}))?\b",
    re.IGNORECASE,
)
_RELATIVE_DAY_PATTERN = re.compile(
    r"\b(?P<relative>day\s+after\s+tomorrow|tomorrow|today|tonight)\b",
    re.IGNORECASE,
)
_AMBIGUOUS_PATTERN = re.compile(
    r"\b(?:next\s+week|this\s+week|end\s+of\s+(?:the\s+)?week|"
    r"end\s+of\s+(?:the\s+)?month|soon|asap|shortly)\b",
    re.IGNORECASE,
)
_PAST_WEEKDAY_PATTERN = re.compile(
    r"\b(?:last|previous|past)\s+(?:"
    + "|".join(_WEEKDAYS)
    + r")\b",
    re.IGNORECASE,
)
_SENTENCE_SPLIT_PATTERN = re.compile(r"(?<=[.!?])\s+|\n+")
_ANCHOR_PATTERN = re.compile(
    r"\b20\d{2}-\d{1,2}-\d{1,2}\b"
    r"|\b\d{1,2}/\d{1,2}/20\d{2}\b"
    r"|\b(?:"
    + "|".join(_MONTHS)
    + r")\.?\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+20\d{2})?\b"
    r"|\b\d{1,2}(?:st|nd|rd|th)?\s+(?:"
    + "|".join(_MONTHS)
    + r")\.?(?:,?\s+20\d{2})?\b"
    r"|\b(?:day\s+after\s+tomorrow|tomorrow|today|tonight|next\s+week|"
    r"this\s+week|end\s+of\s+(?:the\s+)?week|end\s+of\s+(?:the\s+)?month|"
    r"soon|asap|shortly|noon|midnight)\b"
    r"|\b(?:"
    + "|".join(_WEEKDAYS)
    + r")\b",
    re.IGNORECASE,
)


def _find_evidence(phrase: str, source_text: str) -> str | None:
    normalized_phrase = " ".join(phrase.casefold().split())
    sentences = [
        sentence.strip()
        for sentence in _SENTENCE_SPLIT_PATTERN.split(source_text)
        if sentence.strip()
    ]
    for sentence in sentences:
        if normalized_phrase in " ".join(sentence.casefold().split()):
            return sentence

    anchors = [
        " ".join(match.group().casefold().split())
        for match in _ANCHOR_PATTERN.finditer(phrase)
    ]
    time_match = _TIME_PATTERN.search(phrase)
    phrase_time = _parse_time(phrase) if time_match else None
    for sentence in sentences:
        folded_sentence = " ".join(sentence.casefold().split())
        has_date_anchor = any(anchor in folded_sentence for anchor in anchors)
        has_time_anchor = (
            time_match is None
            or _parse_time(sentence) == phrase_time
        )
        if has_date_anchor and has_time_anchor:
            return sentence
    return None


def _parse_time(phrase: str) -> time | None:
    match = _TIME_PATTERN.search(phrase)
    if match is None:
        return None
    if match.group("special_time"):
        hour = 12 if match.group("special_time").casefold() == "noon" else 0
        return time(hour)
    if match.group("hour24") is not None:
        return time(int(match.group("hour24")), int(match.group("minute24")))

    hour = int(match.group("hour"))
    minute = int(match.group("minute") or 0)
    meridiem = match.group("meridiem").casefold().replace(".", "")
    hour %= 12
    if meridiem == "pm":
        hour += 12
    return time(hour, minute)


def _absolute_date(phrase: str) -> tuple[date | None, str | None]:
    match = _ISO_DATE_PATTERN.search(phrase)
    if match:
        try:
            return date(
                int(match.group("year")),
                int(match.group("month")),
                int(match.group("day")),
            ), None
        except ValueError:
            return None, "unresolved"

    match = _NUMERIC_DATE_PATTERN.search(phrase)
    if match:
        return None, "ambiguous"

    match = _MONTH_DATE_PATTERN.search(phrase)
    if match:
        month_name = match.group("month") or match.group("month2")
        day_number = int(match.group("day") or match.group("day2"))
        year_value = match.group("year") or match.group("year2")
        if year_value is None:
            return None, "ambiguous"
        month_number = _MONTHS[month_name.casefold()]
        try:
            return date(int(year_value), month_number, day_number), None
        except ValueError:
            return None, "unresolved"
    return None, None


def _resolve_supported_phrase(
    phrase: str,
    received_at: datetime,
) -> tuple[date | None, datetime | None, Literal["resolved", "ambiguous", "unresolved"]]:
    received_local = (
        received_at.replace(tzinfo=timezone.utc)
        if received_at.tzinfo is None
        else received_at
    ).astimezone(ANALYSIS_TIMEZONE)
    local_date = received_local.date()
    parsed_time = _parse_time(phrase)

    relative_match = _RELATIVE_DAY_PATTERN.search(phrase)
    if relative_match:
        relative = relative_match.group("relative").casefold()
        day_offset = {
            "today": 0,
            "tonight": 0,
            "tomorrow": 1,
            "day after tomorrow": 2,
        }[relative]
        target_date = local_date + timedelta(days=day_offset)
        if parsed_time is None:
            return target_date, None, "resolved"
        return (
            None,
            datetime.combine(target_date, parsed_time, tzinfo=ANALYSIS_TIMEZONE),
            "resolved",
        )

    target_date, date_status = _absolute_date(phrase)
    if date_status is not None:
        if date_status == "ambiguous":
            return None, None, "ambiguous"
        if target_date is None:
            return None, None, "unresolved"
    if target_date is not None:
        if parsed_time is None:
            return target_date, None, "resolved"
        return (
            None,
            datetime.combine(target_date, parsed_time, tzinfo=ANALYSIS_TIMEZONE),
            "resolved",
        )

    if _PAST_WEEKDAY_PATTERN.search(phrase):
        return None, None, "ambiguous"

    weekday_match = _WEEKDAY_PATTERN.search(phrase)
    if weekday_match:
        target_weekday = _WEEKDAYS[weekday_match.group("weekday").casefold()]
        days_ahead = (target_weekday - local_date.weekday()) % 7
        if weekday_match.group("next") and days_ahead == 0:
            days_ahead = 7
        target_date = local_date + timedelta(days=days_ahead)
        if parsed_time is None:
            return target_date, None, "resolved"
        target_datetime = datetime.combine(
            target_date,
            parsed_time,
            tzinfo=ANALYSIS_TIMEZONE,
        )
        if target_datetime <= received_local:
            target_datetime += timedelta(days=7)
        return None, target_datetime, "resolved"

    if _AMBIGUOUS_PATTERN.search(phrase):
        return None, None, "ambiguous"
    return None, None, "unresolved"


def resolve_date_reference(
    phrase: str,
    source_text: str,
    received_at: datetime,
) -> DateReference:
    """Resolve only supported phrases with matching source evidence."""
    evidence = _find_evidence(phrase, source_text)
    if evidence is None:
        return DateReference(
            original_phrase=phrase,
            resolution_status="unresolved",
        )

    normalized_date, normalized_datetime, status = _resolve_supported_phrase(
        phrase,
        received_at,
    )
    return DateReference(
        original_phrase=phrase,
        normalized_date=normalized_date,
        normalized_datetime=normalized_datetime,
        evidence=evidence,
        resolution_status=status,
    )
