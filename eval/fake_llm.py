"""M840 离线规则客户端：不调用真实模型也能跑通"查询→计划→确认→写入"。

它按确定性规则读最近一轮的消息，产出工具调用或最终回答，
用于演示、CI 与评估脚本；不参与线上路径。
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from typing import Any

from agent.llm_client import LLMReply, ToolCall
from agent.timeparse import parse_budget_min

_PLAN_WORDS = ("计划", "安排", "排一下", "怎么学", "每天", "时间表")
_ASSIGNMENT_WORDS = ("作业", "截止", "due", "要交")
_TASK_WORDS = ("待办", "任务", "做了", "完成情况", "todo")
_CREATE_WORDS = ("加一个", "新建", "创建", "添加", "记一个")
_CONFIRM_WORDS = ("确认", "确定", "同意", "就这样", "创建吧")
_UPDATE_WORDS = ("优先级", "改成", "改为", "标记为", "标记完成", "状态")
_DELETE_WORDS = ("删除", "删掉", "移除")
_WRITE_TOOL_NAMES = (
    "create_task",
    "update_task",
    "delete_task",
    "create_assignment",
    "update_assignment",
    "delete_assignment",
)
_MATERIAL_WORDS = ("资料", "讲义", "教材", "文档", "笔记", "课件", "查一下", "搜一下", "检索")


class OfflinePlanner:
    name = "offline"

    def chat(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None
    ) -> LLMReply:
        notices = [
            str(m.get("content", ""))
            for m in messages
            if str(m.get("content", "")).startswith("系统通知")
        ]
        last_user = max(
            (
                i
                for i, m in enumerate(messages)
                if m.get("role") == "user"
                and not str(m.get("content", "")).startswith("系统通知")
            ),
            default=0,
        )
        user_text = str(messages[last_user].get("content", ""))
        turn = messages[last_user + 1 :]
        tool_msgs = [m for m in turn if m.get("role") == "tool"]
        names = [m.get("name") for m in tool_msgs]

        confirm_notice = next(
            (n for n in notices if "用户刚刚明确确认了计划" in n), None
        )
        if confirm_notice is not None:
            if "create_task" not in names:
                return _create_from_notice(confirm_notice)
            return _summarize_creation(tool_msgs)

        if any("含糊回应" in n for n in notices):
            return LLMReply(content="需要我按上面这份计划创建待办吗？回复“确认”我就逐条写入。")

        if any("拒绝了计划" in n for n in notices):
            return LLMReply(content="好的，这份计划先不做。你想怎么调整？")

        if any("写工具已经" in n for n in notices):
            return _summarize_mutation(tool_msgs)
        if any("包含删除" in n or "确认删除" in n for n in notices):
            return LLMReply(content="删除需要你明确确认，请回复“确认删除”。")

        # 删除/更新：先尝试调用，被闸门拦下后由用户确认再重放
        if any(word in user_text for word in _DELETE_WORDS):
            target = "assignment" if "作业" in user_text else "task"
            tool = "delete_assignment" if target == "assignment" else "delete_task"
            if tool not in names:
                match = re.search(r"#(\d+)", user_text) or re.search(r"(\d+)", user_text)
                if match:
                    key = "assignment_id" if target == "assignment" else "task_id"
                    return _call(tool, {key: int(match.group(1))})
        if any(word in user_text for word in _UPDATE_WORDS) and (
            "待办" in user_text or "任务" in user_text
        ):
            if "update_task" not in names:
                calls: list[ToolCall] = []
                for index, clause in enumerate(re.split(r"[，,；;]|并", user_text)):
                    match = re.search(r"#(\d+)", clause) or re.search(r"(\d+)", clause)
                    if not match:
                        continue
                    args: dict[str, Any] = {"task_id": int(match.group(1))}
                    if "高" in clause:
                        args["priority"] = "high"
                    elif "中" in clause:
                        args["priority"] = "medium"
                    elif "低" in clause:
                        args["priority"] = "low"
                    if "完成" in clause:
                        args["status"] = "done"
                    if len(args) > 1:
                        calls.append(
                            ToolCall(
                                id=f"call_update_{index}",
                                name="update_task",
                                args=args,
                            )
                        )
                if calls:
                    return LLMReply(
                        content="我先把这几条变更登记下来，等你确认后一起执行。",
                        tool_calls=calls,
                    )

        # 手动建一条待办：先尝试调用，被闸门拦下后由用户确认再重放
        if any(word in user_text for word in _CREATE_WORDS) and "create_task" not in names:
            title = _extract_title(user_text)
            due = (datetime.now().astimezone() + timedelta(days=1)).date()
            return LLMReply(
                content="我理解你要新建一条待办，先写入数据库。",
                tool_calls=[
                    ToolCall(
                        id="call_create",
                        name="create_task",
                        args={
                            "title": title,
                            "due_at": f"{due.isoformat()}T23:59:00+08:00",
                            "priority": "medium",
                        },
                    )
                ],
            )
        if any(name in _WRITE_TOOL_NAMES for name in names) and any(
            "E_NOT_APPROVED" in (m.get("content") or "") for m in tool_msgs
        ):
            if "delete" in " ".join(str(name) for name in names):
                return LLMReply(content="删除需要你明确确认。请回复“确认删除”或点击界面按钮。")
            return LLMReply(
                content="这次变更还没有得到你的确认，我先不写入。确认后我再执行。"
            )

        wants_plan = any(word in user_text for word in _PLAN_WORDS)
        wants_assignment = any(word.lower() in user_text.lower() for word in _ASSIGNMENT_WORDS)
        wants_task = any(word in user_text for word in _TASK_WORDS)

        if wants_plan:
            budget = parse_budget_min(user_text) or 120
            excluded = [5] if ("周六" in user_text and ("没空" in user_text or "不行" in user_text)) else None
            if "get_assignments" not in names:
                return _call("get_assignments", {})
            if "get_tasks" not in names:
                return _call("get_tasks", {})
            if "draft_study_plan" not in names:
                args: dict[str, Any] = {"budget_min_per_day": budget, "horizon_days": 7}
                if excluded:
                    args["exclude_weekdays"] = excluded
                return _call("draft_study_plan", args)
            return _summarize_plan(tool_msgs)

        wants_material = any(word in user_text for word in _MATERIAL_WORDS)
        if wants_material:
            if "search_materials" not in names:
                return _call("search_materials", {"query": user_text[:60]})
            return _summarize_materials(tool_msgs)

        if wants_assignment:
            if "get_assignments" not in names:
                return _call("get_assignments", {})
            return _summarize_assignments(tool_msgs)

        if wants_task:
            if "get_tasks" not in names:
                return _call("get_tasks", {})
            return _summarize_tasks(tool_msgs)

        if any(word in user_text for word in _CONFIRM_WORDS):
            return LLMReply(content="现在没有待确认的计划。你可以先让我整理一份学习计划。")

        return LLMReply(
            content="我可以帮你查作业截止日期、查待办，或按你每天可用时间排学习计划。你想先做哪件事？"
        )


def _call(name: str, args: dict[str, Any]) -> LLMReply:
    return LLMReply(content="", tool_calls=[ToolCall(id=f"call_{name}", name=name, args=args)])


def _last_data(tool_msgs: list[dict[str, Any]], name: str | None = None) -> dict[str, Any] | None:
    for message in reversed(tool_msgs):
        if name and message.get("name") != name:
            continue
        try:
            envelope = json.loads(message.get("content") or "{}")
        except json.JSONDecodeError:
            continue
        if envelope.get("ok"):
            return envelope.get("data")
    return None


def _create_from_notice(notice: str) -> LLMReply:
    match = re.search(r"计划 (plan-[0-9a-f]+)", notice)
    plan_id = match.group(1) if match else ""
    payload = notice.split("计划条目（JSON）：", 1)[-1].strip()
    try:
        items = json.loads(payload)
    except json.JSONDecodeError:
        items = []
    calls = []
    for item in items:
        due = str(item.get("due_date") or "")[:10]
        calls.append(
            ToolCall(
                id=f"call_create_{item.get('index')}",
                name="create_task",
                args={
                    "title": item.get("title"),
                    "course": item.get("course"),
                    "due_at": f"{due}T23:59:00+08:00",
                    "priority": item.get("priority") or "medium",
                    "plan_id": plan_id,
                    "item_index": int(item.get("index", 0)),
                },
            )
        )
    return LLMReply(content="好的，我按计划逐条创建。", tool_calls=calls)


def _summarize_mutation(tool_msgs: list[dict[str, Any]]) -> LLMReply:
    rows: list[str] = []
    for message in tool_msgs:
        name = message.get("name")
        if name not in _WRITE_TOOL_NAMES:
            continue
        try:
            envelope = json.loads(message.get("content") or "{}")
        except json.JSONDecodeError:
            continue
        if not envelope.get("ok"):
            error = envelope.get("error") or {}
            rows.append(f"{name} 失败：{error.get('message') or error.get('code')}")
            continue
        data = envelope.get("data") or {}
        if name == "delete_task":
            rows.append(f"已删除任务 #{data.get('task_id')}，并保留审计记录。")
        elif name == "delete_assignment":
            rows.append(f"已删除作业 #{data.get('assignment_id')}，并保留审计记录。")
        elif name == "update_task":
            after = data.get("after") or {}
            rows.append(
                f"已更新任务 #{data.get('task_id')}：{after.get('title') or ''}"
                f"（优先级 {after.get('priority') or '-'}，状态 {after.get('status') or '-'}）。"
            )
        elif name == "update_assignment":
            after = data.get("after") or {}
            rows.append(f"已更新作业 #{data.get('assignment_id')}：{after.get('title') or ''}。")
        elif name == "create_assignment":
            rows.append(f"已创建作业 #{data.get('assignment_id')}。")
        elif name == "create_task":
            creation = _summarize_creation([message]).content
            if creation and creation not in rows:
                rows.append(creation)
    if not rows:
        return LLMReply(content="操作已执行。")
    if len(rows) == 1:
        return LLMReply(content=rows[0])
    return LLMReply(content="已按顺序执行 " + str(len(rows)) + " 项：\n" + "\n".join(
        str(i + 1) + ". " + row for i, row in enumerate(rows)
    ))


def _summarize_creation(tool_msgs: list[dict[str, Any]]) -> LLMReply:
    created: list[str] = []
    failed: list[str] = []
    duplicates: list[str] = []
    for message in tool_msgs:
        if message.get("name") != "create_task":
            continue
        envelope = json.loads(message.get("content") or "{}")
        if not envelope.get("ok"):
            failed.append(str(envelope.get("error", {}).get("message")))
            continue
        data = envelope.get("data") or {}
        if data.get("duplicate"):
            duplicates.append(f"第 {int(data.get('item_index') or 0) + 1} 条（已存在 #{data.get('existing_id')}）")
        else:
            created.append(f"#{data.get('task_id')} {data.get('plan_id') or '手动'}")
    lines = []
    if created:
        lines.append(f"已创建 {len(created)} 条待办：" + "、".join(created))
    if duplicates:
        lines.append(f"另有 {len(duplicates)} 条已存在，未重复写入：" + "、".join(duplicates))
    if failed:
        lines.append(f"有 {len(failed)} 条失败：" + "；".join(failed))
    if not lines:
        return LLMReply(content="本轮没有创建任何待办。")
    return LLMReply(content="\n".join(lines))


def _summarize_assignments(tool_msgs: list[dict[str, Any]]) -> LLMReply:
    data = _last_data(tool_msgs, "get_assignments")
    if data is None:
        return LLMReply(content="作业查询失败了，请稍后再试。")
    rows = data.get("assignments") or []
    if not rows:
        return LLMReply(content="没有查到符合条件的作业。")
    lines = [f"查到 {len(rows)} 项作业（来自数据库）："]
    for row in rows:
        flag = "（已过期）" if row.get("overdue") else f"（还剩 {row.get('days_left')} 天）"
        lines.append(f"- {row['course']}：{row['title']}，截止 {row['due_date']}{flag}")
    return LLMReply(content="\n".join(lines))


def _summarize_tasks(tool_msgs: list[dict[str, Any]]) -> LLMReply:
    data = _last_data(tool_msgs, "get_tasks")
    if data is None:
        return LLMReply(content="待办查询失败了，请稍后再试。")
    rows = data.get("tasks") or []
    if not rows:
        return LLMReply(content="目前没有待办。")
    status_map = {"todo": "未开始", "doing": "进行中", "done": "已完成"}
    lines = [f"共 {len(rows)} 条待办："]
    for row in rows:
        lines.append(
            f"- #{row['id']} {row['title']}（{row.get('course') or '无课程'}，"
            f"{status_map.get(row['status'], row['status'])}，截止 {row.get('due_date') or '无'}）"
        )
    return LLMReply(content="\n".join(lines))


def _summarize_plan(tool_msgs: list[dict[str, Any]]) -> LLMReply:
    data = _last_data(tool_msgs, "draft_study_plan")
    if data is None:
        return LLMReply(content="计划生成失败了，请稍后再试。")
    items = data.get("items") or []
    if not items:
        return LLMReply(content="窗口内没有需要新建的待办。")
    lines = [f"我按你每天可用的时间排了 {len(items)} 条（来源：数据库作业 + 你的时间条件）："]
    for item in items:
        lines.append(
            f"{int(item['index']) + 1}. {item['day']} · {item['title']}"
            f"（{item['course']}，{item['est_minutes']} 分钟，优先级 {item['priority']}，"
            f"截止 {item['due_date']}）"
        )
    for note in data.get("assumptions") or []:
        lines.append(f"- 说明：{note}")
    for item in data.get("excluded") or []:
        lines.append(f"- 跳过：{item['title']}（{item['reason']}）")
    lines.append("确认要按这份计划创建待办吗？回复“确认”我就逐条写入。")
    return LLMReply(content="\n".join(lines))


def _summarize_materials(tool_msgs: list[dict[str, Any]]) -> LLMReply:
    data = _last_data(tool_msgs, "search_materials")
    if data is None:
        return LLMReply(content="资料检索失败了，请稍后再试。")
    hits = data.get("hits") or []
    if not hits:
        return LLMReply(content="资料中未找到相关内容。可以换一个关键词，或告诉我课程名。")
    lines = ["根据检索到的课程资料："]
    for hit in hits[:2]:
        text = re.sub(r"^<data[^>]*>|</data>$", "", str(hit.get("source_text") or "")).strip()
        text = re.sub(r"\s+", " ", text)[:180]
        lines.append(f"- {text} [{hit.get('doc_id')} §{hit.get('section')}]")
    return LLMReply(content="\n".join(lines))


def _extract_title(text: str) -> str:
    for sep in ("：", ":"):
        if sep in text:
            return text.split(sep, 1)[1].strip()[:80] or "新待办"
    cleaned = re.sub(r"^(帮我)?(加|新建|创建|添加|记)(一个|一条)?", "", text).strip()
    return (cleaned or "新待办")[:80]


def build_offline_client(config: Any = None) -> OfflinePlanner:
    return OfflinePlanner()