"""M871 检索评估：Recall@K / MRR@K / 空查询误召回，不依赖 LLM。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import load_config  # noqa: E402
from services.material_service import search_materials  # noqa: E402


def load_cases(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def evaluate(
    cases: list[dict[str, Any]],
    db_path: Path,
    config: Any,
    *,
    skip_embed: bool = False,
    embed_timeout: float | None = None,
) -> dict[str, Any]:
    settings = dict(config.rag_settings())
    if embed_timeout is not None:
        settings["embed_timeout"] = float(embed_timeout)
    if skip_embed:
        settings["skip_embed"] = True
    results = []
    for case in cases:
        data = search_materials(
            config.materials_dir,
            case["query"],
            db_path=db_path,
            settings=settings,
        )
        # 嵌入服务不可用时，第一条就会降级为 fts_only；后续查询不再反复等超时。
        if not skip_embed and data.get("mode") == "fts_only":
            skip_embed = True
            settings["skip_embed"] = True
        hits = data.get("hits") or []
        expected_doc = case.get("doc_id")
        expected_section = case.get("section")
        if expected_doc is None:
            rank = None
            hit = not hits
        else:
            rank = None
            for index, item in enumerate(hits, start=1):
                if item.get("doc_id") == expected_doc and (
                    not expected_section or expected_section in str(item.get("section") or "")
                ):
                    rank = index
                    break
            hit = rank is not None
        results.append(
            {
                "id": case["id"],
                "query": case["query"],
                "expected_doc": expected_doc,
                "expected_section": expected_section,
                "hit": hit,
                "rank": rank,
                "mode": data.get("mode"),
                "top": [
                    {"doc_id": item.get("doc_id"), "section": item.get("section")}
                    for item in hits[:5]
                ],
            }
        )

    answerable = [item for item in results if item["expected_doc"] is not None]
    empty_cases = [item for item in results if item["expected_doc"] is None]
    recall = sum(1 for item in answerable if item["hit"]) / len(answerable) if answerable else 0.0
    mrr = (
        sum(1.0 / item["rank"] for item in answerable if item["rank"]) / len(answerable)
        if answerable
        else 0.0
    )
    false_positive = sum(1 for item in empty_cases if not item["hit"])
    modes = sorted({str(item.get("mode") or "") for item in results})
    return {
        "total": len(results),
        "answerable": len(answerable),
        "modes": modes,
        "embedding_skipped": bool(skip_embed),
        "embed_timeout": embed_timeout,
        "empty_cases": len(empty_cases),
        "recall_at_5": round(recall, 4),
        "mrr_at_5": round(mrr, 4),
        "empty_false_positive": false_positive,
        "targets": {"recall_at_5": 0.8, "mrr_at_5": 0.65, "empty_false_positive": 0},
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="评估课程资料检索质量")
    parser.add_argument("--cases", default=str(ROOT / "eval" / "retrieval_cases.jsonl"))
    parser.add_argument("--db", default=None)
    parser.add_argument("--no-embed", action="store_true", help="只跑 FTS5/双字词通道，跳过嵌入（嵌入服务未启动时推荐）")
    parser.add_argument(
        "--embed-timeout",
        type=float,
        default=1.0,
        help="单次嵌入探测超时秒数，默认 1.0；失败后本进程自动降级",
    )
    args = parser.parse_args(argv)

    config = load_config()
    db_path = Path(args.db) if args.db else config.db_path
    cases = load_cases(Path(args.cases))
    report = evaluate(
        cases,
        db_path,
        config,
        skip_embed=args.no_embed,
        embed_timeout=args.embed_timeout,
    )
    (ROOT / "eval" / "retrieval_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        f"检索用例 {report['total']} 条：Recall@5 {report['recall_at_5']:.0%}，"
        f"MRR@5 {report['mrr_at_5']:.2f}，空查询误召回 {report['empty_false_positive']}"
    )
    print(f"检索模式：{', '.join(report['modes']) or 'none'}")
    if "fts_only" in report["modes"]:
        print(
            "提示：嵌入服务不可用，本次已自动降级为 FTS5/双字词通道（只探测一次，不再逐条等待）；"
            "需要语义指标请先启动嵌入服务或去掉 --no-embed。"
        )
    for item in report["results"]:
        mark = "PASS" if item["hit"] else "FAIL"
        top = item["top"][0] if item["top"] else {}
        print(
            f"[{mark}] {item['id']} {item['query']} -> "
            f"{top.get('doc_id')} §{top.get('section')} rank={item['rank']}"
        )
    ok = (
        report["recall_at_5"] >= 0.8
        and report["mrr_at_5"] >= 0.65
        and report["empty_false_positive"] == 0
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
