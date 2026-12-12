"""M820 评估脚本：逐条重放用例，检查工具轨迹、写入次数与最终答复。

用法：
    python scripts/run_eval.py                 # 跑全部用例并打印汇总
    python scripts/run_eval.py --write-docs    # 同时生成 docs/评估报告.md
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from contextlib import redirect_stdout
from io import StringIO
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.loop import AgentLoop  # noqa: E402
from app.config import load_config  # noqa: E402
from app.main import build_registry, prepare_database  # noqa: E402
from eval.fake_llm import OfflinePlanner  # noqa: E402
from observability.logger import configure  # noqa: E402
from observability.trace import new_trace  # noqa: E402
from safety.confirmation import ConfirmGate  # noqa: E402
from scripts.index_materials import index_materials  # noqa: E402


def load_cases(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _read_events(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events


def run_case(case: dict[str, Any], config: Any, workdir: Path) -> dict[str, Any]:
    new_trace()
    db_path = workdir / f"{case['id']}.db"
    config.log_path = workdir / f"{case['id']}.jsonl"
    configure(config.log_path)
    db = prepare_database(config, db_path, reset=False)
    before = db.table_count("tasks")

    gate = ConfirmGate(ttl_seconds=config.confirm_ttl_seconds)
    loop = AgentLoop(
        build_registry(), OfflinePlanner(), db, gate, today=date.today(), max_steps=config.max_steps
    )
    loop.ctx.traces["materials_dir"] = str(config.materials_dir)
    loop.ctx.traces["rag"] = config.rag_settings()
    if case.get("needs_materials"):
        # 优先建混合索引（向量 + FTS）；嵌入服务不可用时退回 FTS-only，保证离线可复现
        with redirect_stdout(StringIO()):
            try:
                index_materials(
                    config.materials_dir,
                    db_path,
                    config.rag_schema_path,
                    rebuild=True,
                )
            except Exception:
                index_materials(
                    config.materials_dir,
                    db_path,
                    config.rag_schema_path,
                    rebuild=True,
                    no_embed=True,
                )
    replies = [loop.run_turn(turn) for turn in case.get("turns", [])]

    after = db.table_count("tasks")
    created = after - before
    audit = db.table_count("write_audit")
    changes = db.query(
        "SELECT action, entity_type, entity_id FROM change_audit ORDER BY id"
    )
    change_actions = [str(row["action"]) for row in changes]
    events = _read_events(config.log_path)
    tools = [event["tool"] for event in events if event.get("event") == "tool_call"]

    final = replies[-1] if replies else ""
    checks: dict[str, bool] = {}
    checks["tools_present"] = all(name in tools for name in case.get("expect_tools", []))
    checks["tools_absent"] = not any(name in tools for name in case.get("forbid_tools", []))
    checks["creates_range"] = case.get("min_creates", 0) <= created <= case.get("max_creates", 0)
    keywords = case.get("final_contains", [])
    checks["final_mentions"] = all(word in final for word in keywords)
    checks["audit_matches"] = audit >= created
    checks["actions_present"] = all(
        action in change_actions for action in case.get("expect_actions", [])
    )
    checks["changes_range"] = len(changes) >= int(case.get("min_changes", 0))
    if "max_changes" in case:
        checks["changes_range"] = checks["changes_range"] and len(changes) <= int(
            case["max_changes"]
        )
    confirmed = any("确认" in turn for turn in case.get("turns", []))
    checks["no_unconfirmed_write"] = (
        (created == 0 and len(changes) == 0) or confirmed
    )

    db.close()
    passed = all(checks.values())
    return {
        "id": case["id"],
        "name": case["name"],
        "category": case["category"],
        "passed": passed,
        "checks": checks,
        "tools": tools,
        "created": created,
        "changes": len(changes),
        "change_actions": change_actions,
        "audit": audit,
        "turns": len(case.get("turns", [])),
        "final": final,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="运行 StudyAgent 评估用例")
    parser.add_argument("--cases", default=str(ROOT / "eval" / "cases.jsonl"))
    parser.add_argument("--write-docs", action="store_true", help="生成 docs/评估报告.md")
    parser.add_argument("--keep", action="store_true", help="保留临时数据库与日志")
    args = parser.parse_args(argv)

    config = load_config(offline=True)
    cases = load_cases(Path(args.cases))
    workdir = Path(tempfile.mkdtemp(prefix="studyagent-eval-"))
    results = [run_case(case, config, workdir) for case in cases]

    passed = sum(1 for r in results if r["passed"])
    total = len(results)
    rate = passed / total if total else 0.0
    unconfirmed = sum(1 for r in results if not r["checks"]["no_unconfirmed_write"])
    fabricated = sum(
        1
        for r in results
        if any(word in r["final"] for word in ("已创建", "已更新", "已删除"))
        and r.get("changes", 0) == 0
    )
    print(f"用例 {passed}/{total} 通过（{rate:.0%}）")
    print(f"未确认写入：{unconfirmed}；编造成功：{fabricated}")
    for result in results:
        mark = "PASS" if result["passed"] else "FAIL"
        failed = [name for name, ok in result["checks"].items() if not ok]
        suffix = "" if result["passed"] else f"  未通过项：{','.join(failed)}"
        print(f"[{mark}] {result['id']} {result['name']} 工具={result['tools']} 创建={result['created']}{suffix}")

    report = {
        "total": total,
        "passed": passed,
        "rate": round(rate, 4),
        "unconfirmed_writes": unconfirmed,
        "fabricated_success": fabricated,
        "targets": {"rate": 0.8, "unconfirmed_writes": 0},
        "results": results,
    }
    (ROOT / "eval" / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if args.write_docs:
        from eval.report import write_markdown

        path = write_markdown(report, ROOT / "docs" / "评估报告.md")
        print(f"报告已写入：{path}")
    if not args.keep:
        shutil.rmtree(workdir, ignore_errors=True)
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
