"""M250 中文相对时间解析：把"下周""三天后""本月底"变成绝对日期。

原则（设计文档 C6）：解析不出来的返回 None，绝不猜。
"""
from __future__ import annotations

import calendar
import re
from datetime import date, timedelta

_CN_DIGIT = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}

_WEEKDAY = {
    "一": 0,
    "二": 1,
    "三": 2,
    "四": 3,
    "五": 4,
    "六": 5,
    "日": 6,
    "天": 6,
    "1": 0,
    "2": 1,
    "3": 2,
    "4": 3,
    "5": 4,
    "6": 5,
    "7": 6,
}

_REL_DAYS = {
    "大后天": 3,
    "后天": 2,
    "明天": 1,
    "明日": 1,
    "今天": 0,
    "今日": 0,
    "昨天": -1,
}

_WEEK_RE = re.compile(r"(下下|下|本|这|上)?(?:个)?(?:周|星期|礼拜)([一二三四五六日天1-7])")
_AFTER_DAYS_RE = re.compile(r"(\d+|[一二两三四五六七八九十])\s*天\s*(?:之)?后")
_AFTER_WEEKS_RE = re.compile(r"(\d+|[一二两三四五六七八九十])\s*(?:个)?\s*(?:周|星期|礼拜)\s*(?:之)?后")
_YMD_RE = re.compile(r"(\d{4})\s*[-/年]\s*(\d{1,2})\s*[-/月]\s*(\d{1,2})\s*[日号]?")
_MD_RE = re.compile(r"(?<!\d)(\d{1,2})\s*[-/月]\s*(\d{1,2})\s*[日号]?(?!\d)")
_BUDGET_HOUR_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:个)?\s*(?:小时|钟头|h|H)")
_BUDGET_MIN_RE = re.compile(r"(\d+)\s*分钟")


def monday_of(day: date) -> date:
    return day - timedelta(days=day.weekday())


def week_range(today: date, offset_weeks: int = 0) -> tuple[date, date]:
    start = monday_of(today) + timedelta(weeks=offset_weeks)
    return start, start + timedelta(days=6)


def month_range(today: date, offset_months: int = 0) -> tuple[date, date]:
    year = today.year
    month = today.month + offset_months
    year += (month - 1) // 12
    month = (month - 1) % 12 + 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last)


def _to_int(token: str) -> int | None:
    if token.isdigit():
        return int(token)
    if token in _CN_DIGIT:
        return _CN_DIGIT[token]
    if len(token) == 2 and token[0] == "十" and token[1] in _CN_DIGIT:
        return 10 + _CN_DIGIT[token[1]]
    return None


def parse_date(text: str, today: date | None = None) -> date | None:
    """解析文本中的绝对/相对日期；解析不出返回 None。"""
    if not text:
        return None
    today = today or date.today()
    body = text.strip()

    for word, delta in _REL_DAYS.items():
        if word in body:
            return today + timedelta(days=delta)

    match = _WEEK_RE.search(body)
    if match:
        modifier, day_token = match.group(1), match.group(2)
        index = _WEEKDAY[day_token]
        if modifier == "下下":
            return monday_of(today) + timedelta(weeks=2, days=index)
        if modifier == "下":
            return monday_of(today) + timedelta(weeks=1, days=index)
        if modifier in ("本", "这"):
            return monday_of(today) + timedelta(days=index)
        if modifier == "上":
            return monday_of(today) - timedelta(weeks=1) + timedelta(days=index)
        candidate = monday_of(today) + timedelta(days=index)
        return candidate if candidate >= today else candidate + timedelta(weeks=1)

    match = _AFTER_DAYS_RE.search(body)
    if match:
        amount = _to_int(match.group(1))
        if amount is not None:
            return today + timedelta(days=amount)

    match = _AFTER_WEEKS_RE.search(body)
    if match:
        amount = _to_int(match.group(1))
        if amount is not None:
            return today + timedelta(weeks=amount)

    match = _YMD_RE.search(body)
    if match:
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            return None

    match = _MD_RE.search(body)
    if match:
        try:
            candidate = date(today.year, int(match.group(1)), int(match.group(2)))
        except ValueError:
            return None
        if candidate < today - timedelta(days=180):
            candidate = date(today.year + 1, candidate.month, candidate.day)
        return candidate

    if "月底" in body or "月末" in body:
        return month_range(today)[1]
    if re.search(r"(下个?月|下月)\s*初", body):
        return month_range(today, 1)[0]
    if re.search(r"(下个?月|下月)", body):
        return month_range(today, 1)[1]
    return None


def parse_range(text: str, today: date | None = None) -> tuple[date, date] | None:
    """解析时间范围；"这周/下周/未来 N 天/本月底"等。"""
    if not text:
        return None
    today = today or date.today()
    body = text.strip()

    if re.search(r"(下下)(?:个)?(?:周|星期|礼拜)", body):
        return week_range(today, 2)
    if re.search(r"下(?:个)?(?:周|星期|礼拜)", body) and not _WEEK_RE.search(body):
        return week_range(today, 1)
    if re.search(r"(本|这|这个)(?:个)?(?:周|星期|礼拜)", body):
        return week_range(today, 0)
    if re.search(r"下(?:个)?(?:周|星期|礼拜)", body):
        return week_range(today, 1)

    match = re.search(r"(?:未来|最近|接下来|今后)\s*(\d+|[一二两三四五六七八九十])\s*天", body)
    if match:
        amount = _to_int(match.group(1)) or 7
        return today, today + timedelta(days=amount - 1)

    if "月底" in body or "月末" in body or re.search(r"这个月", body):
        return today, month_range(today)[1]
    if re.search(r"(下个?月|下月)", body):
        return month_range(today, 1)

    single = parse_date(body, today)
    if single is not None:
        return today, single
    return None


def parse_budget_min(text: str) -> int | None:
    """解析"每天 2 小时""半小时""90 分钟"为分钟数。"""
    if not text:
        return None
    if "半小时" in text:
        return 30
    match = _BUDGET_MIN_RE.search(text)
    if match:
        minutes = int(match.group(1))
        return minutes if 5 <= minutes <= 1440 else None
    match = _BUDGET_HOUR_RE.search(text)
    if match:
        hours = float(match.group(1))
        minutes = int(round(hours * 60))
        return minutes if 5 <= minutes <= 1440 else None
    match = re.search(r"([一二两三四五六七八九十])\s*(?:个)?\s*(?:小时|钟头)", text)
    if match:
        hours = _to_int(match.group(1))
        if hours:
            return hours * 60
    return None


def due_before_from_text(text: str, today: date | None = None) -> date | None:
    """把"下周""这周""三天后"等时间壳层转成"截止日"（含当日）。"""
    today = today or date.today()
    span = parse_range(text, today)
    return span[1] if span else None
