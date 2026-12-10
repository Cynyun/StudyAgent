from datetime import date

from agent.timeparse import (
    parse_budget_min,
    parse_date,
    parse_range,
    week_range,
)

TODAY = date(2026, 12, 3)  # 周四


def test_relative_days():
    assert parse_date("明天", TODAY) == date(2026, 12, 4)
    assert parse_date("三天后", TODAY) == date(2026, 12, 6)
    assert parse_date("2 周后", TODAY) == date(2026, 12, 17)


def test_week_words():
    assert parse_date("下周三", TODAY) == date(2026, 12, 9)
    assert parse_date("本周五", TODAY) == date(2026, 12, 4)
    assert parse_range("下周", TODAY) == (date(2026, 12, 7), date(2026, 12, 13))


def test_absolute_dates():
    assert parse_date("2026-12-25", TODAY) == date(2026, 12, 25)
    assert parse_date("12月25日", TODAY) == date(2026, 12, 25)
    assert parse_date("1月5日", TODAY) == date(2027, 1, 5)


def test_end_of_month():
    assert parse_date("月底", TODAY) == date(2026, 12, 31)
    assert parse_range("未来7天", TODAY) == (TODAY, date(2026, 12, 9))


def test_unknown_returns_none():
    assert parse_date("随便什么时候", TODAY) is None
    assert parse_range("", TODAY) is None


def test_budget():
    assert parse_budget_min("每天能学 2 小时") == 120
    assert parse_budget_min("半小时") == 30
    assert parse_budget_min("90 分钟") == 90
    assert parse_budget_min("两个小时") == 120
    assert parse_budget_min("没时间") is None


def test_week_range_monday():
    start, end = week_range(TODAY)
    assert start == date(2026, 11, 30)
    assert end == date(2026, 12, 6)
