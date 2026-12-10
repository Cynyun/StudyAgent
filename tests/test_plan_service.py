from datetime import date, timedelta

from services.plan_service import build_plan

TODAY = date.today()


def test_plan_respects_budget(db):
    result = build_plan(db, today=TODAY, budget_min_per_day=60, horizon_days=7)
    assert result["items"], "应该有可安排条目"
    per_day: dict[str, int] = {}
    for item in result["items"]:
        per_day[item["day"]] = per_day.get(item["day"], 0) + item["est_minutes"]
    assert all(minutes <= 60 for minutes in per_day.values())


def test_plan_excludes_duplicate_tasks(db):
    result = build_plan(db, today=TODAY, budget_min_per_day=120, horizon_days=7)
    titles = [item["title"] for item in result["items"]]
    assert "习题册 3.1-3.4" not in titles
    assert any("已有同名待办" in item["reason"] for item in result["excluded"])


def test_plan_excludes_weekday(db):
    target = (TODAY + timedelta(days=1)).weekday()
    result = build_plan(
        db, today=TODAY, budget_min_per_day=120, horizon_days=7, exclude_weekdays=[target]
    )
    assert all(date.fromisoformat(item["day"]).weekday() != target for item in result["items"])


def test_plan_never_past_due(db):
    result = build_plan(db, today=TODAY, budget_min_per_day=120, horizon_days=14)
    for item in result["items"]:
        assert date.fromisoformat(item["day"]) <= date.fromisoformat(item["due_date"])
