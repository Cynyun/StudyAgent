// render.js：安全 Markdown 子集、消息、计划卡与工具时间线。
// 所有用户/模型文本都通过 textContent 写入，禁止 innerHTML。

export function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

/* ------------------------------------------------------------ Markdown */
export function markdownFragment(text) {
  const frag = document.createDocumentFragment();
  const lines = String(text || "").replace(/\r\n/g, "\n").split("\n");
  let paragraph = [];
  let list = null;
  let listType = "";

  const flushParagraph = () => {
    if (!paragraph.length) return;
    const p = el("p");
    appendInline(p, paragraph.join(" "));
    frag.appendChild(p);
    paragraph = [];
  };
  const flushList = () => {
    if (list) frag.appendChild(list);
    list = null;
    listType = "";
  };

  for (const raw of lines) {
    const line = raw.replace(/\s+$/, "");
    if (!line.trim()) {
      flushParagraph();
      flushList();
      continue;
    }
    const ordered = line.match(/^\s*\d+[.)]\s+(.*)$/);
    const bullet = line.match(/^\s*[-*·]\s+(.*)$/);
    if (ordered || bullet) {
      flushParagraph();
      const type = ordered ? "ol" : "ul";
      if (!list || listType !== type) {
        flushList();
        list = el(type);
        listType = type;
      }
      const li = el("li");
      appendInline(li, ordered ? ordered[1] : bullet[1]);
      list.appendChild(li);
      continue;
    }
    flushList();
    paragraph.push(line.trim());
  }
  flushParagraph();
  flushList();
  return frag;
}

function appendInline(parent, text) {
  const pattern = /(\*\*[^*\n]+\*\*|`[^`\n]+`)/g;
  let last = 0;
  let match;
  while ((match = pattern.exec(text)) !== null) {
    if (match.index > last) parent.appendChild(document.createTextNode(text.slice(last, match.index)));
    const token = match[0];
    if (token.startsWith("**")) {
      parent.appendChild(el("strong", null, token.slice(2, -2)));
    } else {
      parent.appendChild(el("code", null, token.slice(1, -1)));
    }
    last = match.index + token.length;
  }
  if (last < text.length) parent.appendChild(document.createTextNode(text.slice(last)));
}

/* ------------------------------------------------------------ 时间 */
const WEEKDAYS = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];

export function formatDay(iso) {
  if (!iso) return "—";
  const parts = String(iso).slice(0, 10).split("-");
  if (parts.length !== 3) return String(iso);
  const [y, m, d] = parts.map((value) => parseInt(value, 10));
  const date = new Date(y, m - 1, d);
  return `${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")} ${WEEKDAYS[date.getDay()]}`;
}

export function formatClock(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return `${String(date.getHours()).padStart(2, "0")}:${String(date.getMinutes()).padStart(2, "0")}`;
}

const PLAN_STATES = {
  PENDING: ["待确认", "badge-pending"],
  APPROVED: ["已批准", "badge-approved"],
  PARTIAL: ["部分写入", "badge-partial"],
  CONSUMED: ["已写入", "badge-consumed"],
  REJECTED: ["已取消", "badge-rejected"],
  SUPERSEDED: ["已替代", "badge-superseded"],
  EXPIRED: ["已过期", "badge-expired"],
  EMPTY: ["空计划", "badge-rejected"],
  DRAFT: ["草案", "badge-rejected"],
};

export function planStateInfo(state) {
  return PLAN_STATES[state] || [state || "未知", "badge-rejected"];
}

const PRIORITY = { high: ["高", "prio-high"], medium: ["中", "prio-medium"], low: ["低", "prio-low"] };
const SOURCE = { db: "数据库", user: "你的条件", assumption: "假设" };

/* ------------------------------------------------------------ 消息 */
export function messageElement(message, handlers = {}) {
  const role = message.role || "assistant";
  if (role === "user") {
    const wrap = el("div", "message message-user");
    wrap.appendChild(el("div", "bubble", message.text || ""));
    const attachments = Array.isArray(message.attachments) ? message.attachments : [];
    if (attachments.length) wrap.appendChild(attachmentList(attachments));
    return wrap;
  }
  if (role === "system") {
    const wrap = el("div", "message message-system");
    wrap.appendChild(el("span", "system-line", message.text || ""));
    return wrap;
  }

  const wrap = el("div", "message message-assistant");
  const avatar = el("div", "assistant-avatar");
  avatar.appendChild(el("span", "mark", "学"));
  avatar.appendChild(el("span", null, "StudyAgent"));
  wrap.appendChild(avatar);

  const body = el("div", "assistant-body");
  body.appendChild(markdownFragment(message.text || ""));
  wrap.appendChild(body);

  const events = Array.isArray(message.tool_events) ? message.tool_events : [];
  if (events.length) wrap.appendChild(toolTimeline(events));
  if (message.plan) wrap.appendChild(planCard(message.plan, handlers));
  return wrap;
}

function attachmentList(attachments) {
  const list = el("div", "message-attachments");
  for (const attachment of attachments) {
    if (!attachment) continue;
    if (attachment.kind === "image" && attachment.preview_url) {
      const image = document.createElement("img");
      image.className = "message-attachment-image";
      image.src = attachment.preview_url;
      image.alt = attachment.filename || "上传的图片";
      image.loading = "lazy";
      list.appendChild(image);
      continue;
    }
    const file = el("span", "message-attachment-file");
    file.appendChild(el("strong", null, attachment.filename || "附件"));
    const size = attachment.kind === "image" ? "图片" : `${Number(attachment.char_count || 0)} 字`;
    file.appendChild(el("span", null, size));
    list.appendChild(file);
  }
  return list;
}

/* ------------------------------------------------------------ 工具时间线 */
export function toolTimeline(events) {
  const ends = events.filter((event) => event.phase === "end");
  const calls = ends.length || Math.ceil(events.length / 2);
  const details = el("details", "tool-timeline");
  const summary = el("summary", null, `执行过程 · ${calls} 次工具调用`);
  details.appendChild(summary);

  if (!calls) return details;
  const list = el("ol", "tool-events");
  if (!ends.length) {
    const item = el("li");
    item.appendChild(el("span", "tick", "…"));
    item.appendChild(el("span", "name", "正在调用工具"));
    list.appendChild(item);
    details.appendChild(list);
    return details;
  }

  for (const event of ends) {
    const item = el("li", event.ok ? "ok" : "fail");
    item.appendChild(el("span", "tick", event.ok ? "✓" : "✗"));
    item.appendChild(el("span", "name", event.tool || "tool"));
    const seconds = ((event.elapsed_ms || 0) / 1000).toFixed(2);
    const text = event.ok
      ? `成功（${seconds}s）`
      : `失败（${event.error || "E_UNKNOWN"}，${seconds}s）`;
    item.appendChild(el("span", null, text));
    list.appendChild(item);
  }
  details.appendChild(list);
  return details;
}

/* ------------------------------------------------------------ 计划卡 */
export function planCard(plan, handlers = {}) {
  const state = plan.state || "PENDING";
  const items = Array.isArray(plan.items) ? plan.items : [];
  const card = el("section", "plan-card");
  card.dataset.planId = plan.plan_id || "";
  card.dataset.state = state;

  const head = el("div", "plan-head");
  const headText = el("div");
  headText.appendChild(
    el("h3", null, plan.plan_id ? `学习计划 · 共 ${items.length} 条` : "学习计划"),
  );
  headText.appendChild(el("p", "plan-summary", planSummary(plan)));
  head.appendChild(headText);
  const [label, badgeClass] = planStateInfo(state);
  head.appendChild(el("span", `badge ${badgeClass}`, label));
  card.appendChild(head);

  if (plan.plan_id) {
    const meta = el("div", "plan-meta");
    meta.appendChild(el("span", null, "计划编号"));
    meta.appendChild(el("code", null, shortPlanId(plan.plan_id)));
    if (state === "PENDING" && plan.expires_at) {
      const countdown = el("span", "plan-countdown");
      countdown.dataset.expires = plan.expires_at;
      countdown.textContent = countdownText(plan.expires_at);
      meta.appendChild(countdown);
    }
    if (plan.approved_source) {
      meta.appendChild(el("span", null, `确认来源：${plan.approved_source}`));
    }
    card.appendChild(meta);
  }

  if (items.length) {
    card.appendChild(planTable(items));
  } else {
    card.appendChild(
      el("p", "plan-items-empty", plan.plan_id ? "这份计划没有条目。" : "这个时间窗口内没有需要新建的待办。"),
    );
  }

  const notes = planNotes(plan);
  if (notes) card.appendChild(notes);
  const results = planResults(plan);
  if (results) card.appendChild(results);

  const actions = planActions(plan, handlers);
  if (actions) card.appendChild(actions);
  return card;
}

function planSummary(plan) {
  const items = Array.isArray(plan.items) ? plan.items : [];
  if (!items.length) return "没有需要新建的待办";
  const budget = plan.budget_min_per_day ? `每天最多 ${plan.budget_min_per_day} 分钟` : "每日预算未设置";
  const horizon = plan.horizon_days ? `覆盖 ${plan.horizon_days} 天` : "";
  const due = items.map((item) => item.due_date).filter(Boolean).sort()[0];
  return [budget, horizon, due ? `截止最近 ${formatDay(due)}` : ""].filter(Boolean).join(" · ");
}

function shortPlanId(planId) {
  const raw = String(planId || "");
  return raw.length > 14 ? `${raw.slice(0, 12)}…` : raw;
}

export function countdownText(expiresAt) {
  const end = new Date(expiresAt).getTime();
  if (Number.isNaN(end)) return "";
  const left = end - Date.now();
  if (left <= 0) return "已过期";
  const total = Math.floor(left / 1000);
  const minutes = Math.floor(total / 60);
  const seconds = total % 60;
  if (minutes >= 60) {
    const hours = Math.floor(minutes / 60);
    return `剩余 ${hours} 小时 ${minutes % 60} 分`;
  }
  return `剩余 ${minutes}:${String(seconds).padStart(2, "0")}`;
}

function planTable(items) {
  const wrap = el("div", "plan-table-wrap");
  const table = el("table", "plan-table");
  const thead = el("thead");
  const headRow = el("tr");
  for (const label of ["序号", "日期", "待办", "课程", "分钟", "优先级", "截止", "来源"]) {
    headRow.appendChild(el("th", null, label));
  }
  thead.appendChild(headRow);
  table.appendChild(thead);

  const tbody = el("tbody");
  for (const item of items) {
    const row = el("tr");
    row.dataset.index = String(parseInt(item.index, 10) + 1);
    row.appendChild(cell("num", String(parseInt(item.index, 10) + 1), "序号"));
    row.appendChild(cell("day", formatDay(item.day), "日期"));
    row.appendChild(cell("title", item.title || "—", "待办"));
    row.appendChild(cell("course", item.course || "—", "课程"));
    row.appendChild(cell("minutes", String(item.est_minutes ?? "—"), "分钟"));
    const [priorityLabel, priorityClass] = PRIORITY[item.priority] || [item.priority || "—", ""];
    const priorityCell = el("td", "priority");
    priorityCell.dataset.label = "优先级";
    priorityCell.appendChild(el("span", `prio ${priorityClass}`, priorityLabel));
    row.appendChild(priorityCell);
    row.appendChild(cell("due", formatDay(item.due_date), "截止"));
    row.appendChild(cell("source", SOURCE[item.source] || item.source || "—", "来源"));
    tbody.appendChild(row);
  }
  table.appendChild(tbody);
  wrap.appendChild(table);
  return wrap;
}

function cell(className, text, label) {
  const td = el("td", className, text);
  if (label) td.dataset.label = label;
  return td;
}

function planNotes(plan) {
  const assumptions = Array.isArray(plan.assumptions) ? plan.assumptions : [];
  const excluded = Array.isArray(plan.excluded) ? plan.excluded : [];
  if (!assumptions.length && !excluded.length) return null;
  const wrap = el("div", "plan-notes");
  const details = el("details");
  details.appendChild(el("summary", null, "排除了什么 / 假设了什么"));
  const list = el("ul");
  for (const note of assumptions) list.appendChild(el("li", null, note));
  for (const item of excluded) {
    list.appendChild(el("li", null, `${item.title || "条目"}：${item.reason || "已排除"}`));
  }
  details.appendChild(list);
  wrap.appendChild(details);
  return wrap;
}

function planResults(plan) {
  const created = plan.created || {};
  const failed = plan.failed || {};
  const createdEntries = Object.entries(created);
  const failedEntries = Object.entries(failed);
  if (!createdEntries.length && !failedEntries.length) return null;

  const wrap = el("div", "plan-results");
  const items = Array.isArray(plan.items) ? plan.items : [];
  if (createdEntries.length) {
    const line = el("p", "ok", `已创建 ${createdEntries.length} 条待办`);
    wrap.appendChild(line);
    const list = el("ul");
    for (const [index, taskId] of createdEntries) {
      const item = items[parseInt(index, 10)] || {};
      list.appendChild(el("li", null, `#${taskId} ${item.title || `第 ${parseInt(index, 10) + 1} 条`}`));
    }
    wrap.appendChild(list);
  }
  if (failedEntries.length) {
    wrap.appendChild(el("p", "fail", `${failedEntries.length} 条未写入`));
    const list = el("ul");
    for (const [index, code] of failedEntries) {
      const item = items[parseInt(index, 10)] || {};
      list.appendChild(el("li", null, `${item.title || `第 ${parseInt(index, 10) + 1} 条`}：${code}`));
    }
    wrap.appendChild(list);
  }
  return wrap;
}

function planActions(plan, handlers) {
  const state = plan.state || "PENDING";
  const planId = plan.plan_id;
  const wrap = el("div", "plan-actions");
  const disabled = !handlers || typeof handlers.onAction !== "function";

  const add = (label, action, className, prompt) => {
    const button = el("button", `btn ${className}`, label);
    button.type = "button";
    button.dataset.action = action;
    button.dataset.planId = planId || "";
    if (prompt) button.dataset.prompt = prompt;
    button.disabled = disabled;
    wrap.appendChild(button);
  };

  if (state === "PENDING" && planId) {
    add("确认并创建", "confirm", "btn-primary");
    add("调整计划", "adjust", "btn-secondary");
    add("暂不创建", "reject", "btn-text");
  } else if (state === "PARTIAL") {
    add("让助理补写", "followup", "btn-secondary", "请让助理补写计划中还没写入的条目");
  } else if (state === "REJECTED" || state === "EXPIRED") {
    add("重新生成", "followup", "btn-secondary", "请重新生成一份学习计划");
  } else {
    return null;
  }
  return wrap;
}

/* ------------------------------------------------------------ 确认弹窗 */
export function confirmSummary(plan) {
  const list = el("ul", "confirm-list");
  const items = Array.isArray(plan.items) ? plan.items : [];
  for (const item of items) {
    const row = el("li");
    row.appendChild(el("span", "c-day", formatDay(item.day)));
    row.appendChild(el("span", "c-title", item.title || "—"));
    const [priorityLabel] = PRIORITY[item.priority] || [item.priority || ""];
    row.appendChild(
      el(
        "span",
        "c-meta",
        `${item.course || "无课程"} · ${item.est_minutes ?? "—"} 分钟 · 优先级 ${priorityLabel} · 截止 ${formatDay(item.due_date)}`,
      ),
    );
    list.appendChild(row);
  }
  return list;
}