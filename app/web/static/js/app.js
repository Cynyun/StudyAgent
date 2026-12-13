// app.js：状态机、事件绑定、轮询、确认弹窗与 Toast。
import { api, ApiError, getStoredSession, storeSession, clearStoredSession } from "./api.js";
import {
  el,
  messageElement,
  planCard,
  confirmSummary,
  countdownText,
  formatDay,
} from "./render.js";

const dom = {
  appShell: document.getElementById("app"),
  sidebar: document.getElementById("sidebar"),
  contextPanel: document.getElementById("context-panel"),
  sidebarToggle: document.getElementById("sidebar-toggle"),
  contextToggle: document.getElementById("context-toggle"),
  restoreLeft: document.getElementById("restore-left"),
  restoreRight: document.getElementById("restore-right"),
  resizerLeft: document.getElementById("resizer-left"),
  resizerRight: document.getElementById("resizer-right"),
  themeBtn: document.getElementById("theme-btn"),
  themeMenu: document.getElementById("theme-menu"),
  themeIcon: document.getElementById("theme-icon"),
  scrim: document.getElementById("scrim"),
  menuBtn: document.getElementById("menu-btn"),
  infoBtn: document.getElementById("info-btn"),
  closePanel: document.getElementById("close-panel"),
  newChat: document.getElementById("new-chat"),
  todayLabel: document.getElementById("today-label"),
  modelPicker: document.getElementById("model-picker"),
  modelTrigger: document.getElementById("model-trigger"),
  modelValue: document.getElementById("model-value"),
  modelMenu: document.getElementById("model-menu"),
  offlineBadge: document.getElementById("offline-badge"),
  connStatus: document.getElementById("conn-status"),
  netBanner: document.getElementById("net-banner"),
  retryConnect: document.getElementById("retry-connect"),
  messageList: document.getElementById("message-list"),
  emptyState: document.getElementById("empty-state"),
  examples: document.getElementById("examples"),
  chatMain: document.getElementById("chat-main"),
  statusBar: document.getElementById("status-bar"),
  statusText: document.getElementById("status-text"),
  statusSlow: document.getElementById("status-slow"),
  pendingBar: document.getElementById("pending-bar"),
  pendingText: document.getElementById("pending-text"),
  pendingCountdown: document.getElementById("pending-countdown"),
  pendingView: document.getElementById("pending-view"),
  pendingConfirm: document.getElementById("pending-confirm"),
  pendingChangeBar: document.getElementById("pending-change-bar"),
  pendingChangeText: document.getElementById("pending-change-text"),
  pendingChangeHint: document.getElementById("pending-change-hint"),
  pendingChangeConfirm: document.getElementById("pending-change-confirm"),
  pendingChangeCancel: document.getElementById("pending-change-cancel"),
  composer: document.getElementById("composer"),
  input: document.getElementById("composer-input"),
  sendBtn: document.getElementById("send-btn"),
  charCount: document.getElementById("char-count"),
  attachmentTray: document.getElementById("attachment-tray"),
  attachmentInput: document.getElementById("attachment-input"),
  attachBtn: document.getElementById("attach-btn"),
  attachmentConfirmDialog: document.getElementById("attachment-confirm-dialog"),
  attachmentConfirmBody: document.getElementById("attachment-confirm-body"),
  attachmentConfirmSubmit: document.getElementById("attachment-confirm-submit"),
  attachmentConfirmCancel: document.getElementById("attachment-confirm-cancel"),
  toolList: document.getElementById("tool-list"),
  historyList: document.getElementById("history-list"),
  historyRefresh: document.getElementById("history-refresh"),
  recentTaskList: document.getElementById("recent-task-list"),
  historyOpen: document.getElementById("history-open"),
  historyDone: document.getElementById("history-done"),
  historyAssignments: document.getElementById("history-assignments"),
  historyDialog: document.getElementById("history-dialog"),
  historyDialogTitle: document.getElementById("history-dialog-title"),
  historyMeta: document.getElementById("history-meta"),
  historyMessages: document.getElementById("history-messages"),
  historyClose: document.getElementById("history-close"),
  historyCancel: document.getElementById("history-cancel"),
  historyContinue: document.getElementById("history-continue"),
  overviewDialog: document.getElementById("overview-dialog"),
  overviewTitle: document.getElementById("overview-title"),
  overviewMeta: document.getElementById("overview-meta"),
  overviewList: document.getElementById("overview-list"),
  overviewClose: document.getElementById("overview-close"),
  overviewCancel: document.getElementById("overview-cancel"),
  statCreated: document.getElementById("stat-created"),
  statPending: document.getElementById("stat-pending"),
  statPhase: document.getElementById("stat-phase"),
  ctxCreated: document.getElementById("ctx-created"),
  ctxPending: document.getElementById("ctx-pending"),
  ctxPhase: document.getElementById("ctx-phase"),
  toastContainer: document.getElementById("toast-container"),
  confirmDialog: document.getElementById("confirm-dialog"),
  confirmTitle: document.getElementById("confirm-title"),
  confirmBody: document.getElementById("confirm-body"),
  confirmCheck: document.getElementById("confirm-check"),
  confirmCheckLabel: document.getElementById("confirm-check-label"),
  confirmError: document.getElementById("confirm-error"),
  confirmSubmit: document.getElementById("confirm-submit"),
  confirmCancel: document.getElementById("confirm-cancel"),
  resetDialog: document.getElementById("reset-dialog"),
  resetSubmit: document.getElementById("reset-submit"),
  resetCancel: document.getElementById("reset-cancel"),
};

const state = {
  sessionId: null,
  session: null,
  busy: false,
  stats: { messages: 0, plans: 0, created_tasks: 0 },
  pending: 0,
  pendingPlan: null,
  pendingChange: null,
  phase: "idle",
  plans: new Map(),
  pollTimer: null,
  pollFailures: 0,
  pollStartedAt: 0,
  sticks: true,
  confirmPlan: null,
  drawerTrigger: null,
  toolCatalog: [],
  models: [],
  model: "",
  modelsAvailable: false,
  attachments: [],
  attachmentUploading: false,
  pasteQueue: [],
  attachmentConfirmView: null,
  attachmentConfirmResolve: null,
  history: { sessions: [], recent_tasks: [], stats: null },
  historyDetail: null,
  historyLastUser: "",
  historyLoading: false,
  overviewKind: null,
};

let historyRefreshTimer = 0;

const handlers = { onAction: handlePlanAction };

/* ------------------------------------------------------------ 外观与栏宽 */
const THEME_KEY = "studyagent_theme";
const LEFT_COLLAPSED_KEY = "studyagent_sidebar_collapsed";
const RIGHT_COLLAPSED_KEY = "studyagent_right_collapsed";
const LEFT_WIDTH_KEY = "studyagent_sidebar_width";
const RIGHT_WIDTH_KEY = "studyagent_context_width";
const LEFT_WIDTH = { min: 200, max: 360, def: 240 };
const RIGHT_WIDTH = { min: 280, max: 520, def: 360 };
const THEME_META = {
  system: { label: "跟随系统", icon: "◐" },
  light: { label: "浅色", icon: "☀" },
  dark: { label: "深色", icon: "☾" },
};

function readFlag(key) {
  try {
    return localStorage.getItem(key) === "1";
  } catch {
    return false;
  }
}

function writeFlag(key, value) {
  try {
    localStorage.setItem(key, value ? "1" : "0");
  } catch {
    /* 存储不可用时只在本次生效 */
  }
}

function getStoredTheme() {
  try {
    const value = localStorage.getItem(THEME_KEY);
    return THEME_META[value] ? value : "system";
  } catch {
    return "system";
  }
}

function applyTheme(theme, { persist = true } = {}) {
  const value = THEME_META[theme] ? theme : "system";
  if (value === "system") {
    document.documentElement.removeAttribute("data-theme");
  } else {
    document.documentElement.setAttribute("data-theme", value);
  }
  if (persist) {
    try {
      localStorage.setItem(THEME_KEY, value);
    } catch {
      /* ignore */
    }
  }
  for (const button of dom.themeMenu.querySelectorAll("button[data-theme]")) {
    button.setAttribute("aria-checked", String(button.dataset.theme === value));
  }
  dom.themeIcon.textContent = THEME_META[value].icon;
  dom.themeBtn.title = `外观：${THEME_META[value].label}`;
  dom.themeBtn.setAttribute("aria-label", `外观：${THEME_META[value].label}`);
}

function toggleThemeMenu(open) {
  const shouldOpen = open === undefined ? dom.themeMenu.hidden : open;
  dom.themeMenu.hidden = !shouldOpen;
  dom.themeBtn.setAttribute("aria-expanded", String(shouldOpen));
  if (shouldOpen) {
    const checked = dom.themeMenu.querySelector('button[aria-checked="true"]');
    if (checked) checked.focus();
  }
}

function setLeftCollapsed(collapsed) {
  dom.appShell.classList.toggle("sidebar-collapsed", collapsed);
  dom.sidebar.classList.toggle("is-collapsed", collapsed);
  syncPanelButtons();
}

function setRightCollapsed(collapsed) {
  dom.appShell.classList.toggle("right-collapsed", collapsed);
  dom.contextPanel.classList.toggle("is-collapsed", collapsed);
  syncPanelButtons();
}

function syncPanelButtons() {
  const left = dom.appShell.classList.contains("sidebar-collapsed");
  dom.sidebarToggle.textContent = left ? "›" : "‹";
  dom.sidebarToggle.title = left ? "展开左侧栏" : "收起左侧栏";
  dom.sidebarToggle.setAttribute("aria-label", left ? "展开左侧栏" : "收起左侧栏");
  dom.sidebarToggle.setAttribute("aria-expanded", String(!left));

  dom.restoreLeft.hidden = !left;
  dom.restoreLeft.textContent = "›";
  dom.restoreLeft.setAttribute("aria-label", "展开左侧栏");
  dom.restoreLeft.title = "展开左侧栏";
  dom.restoreLeft.setAttribute("aria-expanded", "false");

  const right = dom.appShell.classList.contains("right-collapsed");
  dom.contextToggle.textContent = right ? "‹" : "›";
  dom.contextToggle.title = right ? "展开右侧栏" : "收起右侧栏";
  dom.contextToggle.setAttribute("aria-label", right ? "展开右侧栏" : "收起右侧栏");
  dom.contextToggle.setAttribute("aria-expanded", String(!right));

  dom.restoreRight.hidden = !right;
  dom.restoreRight.textContent = "‹";
  dom.restoreRight.setAttribute("aria-label", "展开右侧栏");
  dom.restoreRight.title = "展开右侧栏";
  dom.restoreRight.setAttribute("aria-expanded", "false");
}

function initPanels() {
  if (readFlag(LEFT_COLLAPSED_KEY)) setLeftCollapsed(true);
  if (readFlag(RIGHT_COLLAPSED_KEY)) setRightCollapsed(true);
  syncPanelButtons();
}

function toggleLeftPanel() {
  if (!window.matchMedia("(min-width: 1280px)").matches) {
    closeDrawers();
    return;
  }
  const next = !dom.appShell.classList.contains("sidebar-collapsed");
  setLeftCollapsed(next);
  writeFlag(LEFT_COLLAPSED_KEY, next);
}

function toggleRightPanel() {
  if (!window.matchMedia("(min-width: 1280px)").matches) {
    closeDrawers();
    return;
  }
  const next = !dom.appShell.classList.contains("right-collapsed");
  setRightCollapsed(next);
  writeFlag(RIGHT_COLLAPSED_KEY, next);
}

function readWidth(key, fallback, limits) {
  try {
    const raw = localStorage.getItem(key);
    if (raw === null || raw.trim() === "") return fallback;
    const value = Number(raw);
    if (Number.isFinite(value)) return Math.min(limits.max, Math.max(limits.min, value));
  } catch {
    /* ignore */
  }
  return fallback;
}

function applyPanelWidths(left, right, { persist = false } = {}) {
  const rightVisible = window.matchMedia("(min-width: 1280px)").matches;
  const maxLeft = Math.max(
    LEFT_WIDTH.min,
    Math.min(LEFT_WIDTH.max, window.innerWidth - (rightVisible ? right : 0) - 480),
  );
  const maxRight = Math.max(
    RIGHT_WIDTH.min,
    Math.min(RIGHT_WIDTH.max, window.innerWidth - left - 480),
  );
  const leftValue = Math.min(maxLeft, Math.max(LEFT_WIDTH.min, Math.round(left)));
  const rightValue = Math.min(maxRight, Math.max(RIGHT_WIDTH.min, Math.round(right)));
  dom.appShell.style.setProperty("--sidebar-w", leftValue + "px");
  dom.appShell.style.setProperty("--context-w", rightValue + "px");
  dom.sidebar.setAttribute("data-width", String(leftValue));
  dom.contextPanel.setAttribute("data-width", String(rightValue));
  if (persist) {
    try {
      localStorage.setItem(LEFT_WIDTH_KEY, String(leftValue));
      localStorage.setItem(RIGHT_WIDTH_KEY, String(rightValue));
    } catch {
      /* ignore */
    }
  }
  return { left: leftValue, right: rightValue };
}

function initResizers() {
  let left = readWidth(LEFT_WIDTH_KEY, LEFT_WIDTH.def, LEFT_WIDTH);
  let right = readWidth(RIGHT_WIDTH_KEY, RIGHT_WIDTH.def, RIGHT_WIDTH);
  applyPanelWidths(left, right);

  const startResize = (side, event) => {
    if (event.button !== undefined && event.button !== 0) return;
    if (side === "left" && !window.matchMedia("(min-width: 1280px)").matches) return;
    if (side === "right" && !window.matchMedia("(min-width: 1280px)").matches) return;
    event.preventDefault();
    const startX = event.clientX;
    const startLeft = Number(dom.sidebar.dataset.width) || LEFT_WIDTH.def;
    const startRight = Number(dom.contextPanel.dataset.width) || RIGHT_WIDTH.def;
    document.body.classList.add("is-resizing");
    const move = (moveEvent) => {
      const delta = moveEvent.clientX - startX;
      applyPanelWidths(
        side === "left" ? startLeft + delta : startLeft,
        side === "right" ? startRight - delta : startRight,
      );
    };
    const finish = () => {
      document.body.classList.remove("is-resizing");
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", finish);
      window.removeEventListener("pointercancel", finish);
      const current = {
        left: Number(dom.sidebar.dataset.width) || LEFT_WIDTH.def,
        right: Number(dom.contextPanel.dataset.width) || RIGHT_WIDTH.def,
      };
      applyPanelWidths(current.left, current.right, { persist: true });
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", finish);
    window.addEventListener("pointercancel", finish);
  };

  const bind = (node, side) => {
    if (!node) return;
    node.addEventListener("pointerdown", (event) => startResize(side, event));
    node.addEventListener("dblclick", () => {
      const current = {
        left: Number(dom.sidebar.dataset.width) || LEFT_WIDTH.def,
        right: Number(dom.contextPanel.dataset.width) || RIGHT_WIDTH.def,
      };
      applyPanelWidths(
        side === "left" ? LEFT_WIDTH.def : current.left,
        side === "right" ? RIGHT_WIDTH.def : current.right,
        { persist: true },
      );
    });
    node.addEventListener("keydown", (event) => {
      if (!["ArrowLeft", "ArrowRight", "Home"].includes(event.key)) return;
      event.preventDefault();
      const current = {
        left: Number(dom.sidebar.dataset.width) || LEFT_WIDTH.def,
        right: Number(dom.contextPanel.dataset.width) || RIGHT_WIDTH.def,
      };
      if (event.key === "Home") {
        applyPanelWidths(
          side === "left" ? LEFT_WIDTH.def : current.left,
          side === "right" ? RIGHT_WIDTH.def : current.right,
          { persist: true },
        );
        return;
      }
      const step = (event.shiftKey ? 24 : 8) * (event.key === "ArrowRight" ? 1 : -1);
      if (side === "left") {
        applyPanelWidths(current.left + step, current.right, { persist: true });
      } else {
        applyPanelWidths(current.left, current.right - step, { persist: true });
      }
    });
  };
  bind(dom.resizerLeft, "left");
  bind(dom.resizerRight, "right");
  window.addEventListener("resize", () => {
    const current = {
      left: Number(dom.sidebar.dataset.width) || LEFT_WIDTH.def,
      right: Number(dom.contextPanel.dataset.width) || RIGHT_WIDTH.def,
    };
    applyPanelWidths(current.left, current.right);
  });
}

/* ------------------------------------------------------------ 初始化 */
async function init() {
  bindEvents();
  applyTheme(getStoredTheme(), { persist: false });
  initPanels();
  initResizers();
  renderAttachments();
  updateAttachState();
  updateComposerState();
  await checkHealth();
  try {
    await ensureSession();
    focusInput();
  } catch (err) {
    markOffline();
    showFatal(err);
  }
  void loadModels();
  setInterval(refreshCountdowns, 1000);
}

function setModelValue(model) {
  state.model = model || "";
  const label = state.model || "未选择模型";
  dom.modelValue.textContent = label;
  dom.modelTrigger.title = state.model ? "当前模型：" + state.model : "选择模型";
  updateModelMenuSelection();
  updateModelSelectState();
}

function updateModelMenuSelection() {
  for (const option of dom.modelMenu.querySelectorAll("[data-model]")) {
    const selected = option.dataset.model === state.model;
    option.setAttribute("aria-selected", String(selected));
  }
}

function renderModelOptions() {
  const ids = [];
  const seen = new Set();
  for (const item of state.models) {
    const modelId = typeof item === "string" ? item : item && item.id;
    if (modelId && !seen.has(modelId)) {
      seen.add(modelId);
      ids.push(modelId);
    }
  }
  if (state.model && !seen.has(state.model)) ids.unshift(state.model);
  dom.modelMenu.replaceChildren();
  const title = document.createElement("p");
  title.className = "model-menu-title";
  title.textContent = "服务商模型";
  dom.modelMenu.appendChild(title);
  if (!ids.length) {
    const empty = document.createElement("div");
    empty.className = "model-empty";
    empty.textContent = "暂无可用模型";
    dom.modelMenu.appendChild(empty);
  }
  for (const modelId of ids) {
    const option = document.createElement("button");
    option.type = "button";
    option.className = "model-option";
    option.dataset.model = modelId;
    option.setAttribute("role", "option");
    option.setAttribute("aria-selected", String(modelId === state.model));
    option.title = modelId;
    const label = document.createElement("span");
    label.className = "model-option-label";
    label.textContent = modelId;
    option.appendChild(label);
    dom.modelMenu.appendChild(option);
  }
  updateModelSelectState();
}

function updateModelSelectState() {
  // 即使服务商只返回一个模型，也允许点开查看；只有会话未就绪或正在跑一轮时才禁用。
  const disabled = state.busy || !state.sessionId;
  dom.modelTrigger.disabled = disabled;
  dom.modelTrigger.setAttribute("aria-disabled", String(disabled));
  if (disabled) closeModelMenu();
}

function closeModelMenu() {
  dom.modelMenu.hidden = true;
  dom.modelTrigger.setAttribute("aria-expanded", "false");
}

function toggleModelMenu(force, focusSelected = false) {
  if (dom.modelTrigger.disabled) return;
  const open = force === undefined ? dom.modelMenu.hidden : force;
  if (!open) {
    closeModelMenu();
    return;
  }
  dom.modelMenu.hidden = false;
  dom.modelTrigger.setAttribute("aria-expanded", "true");
  if (!focusSelected) return;
  const selected =
    dom.modelMenu.querySelector('[aria-selected="true"]') ||
    dom.modelMenu.querySelector("[data-model]");
  if (selected) {
    requestAnimationFrame(() => selected.focus({ preventScroll: true }));
  }
}

async function loadModels() {
  try {
    const data = await api.models();
    state.models = data.available && Array.isArray(data.models) ? data.models : [];
    state.modelsAvailable = Boolean(data.available);
    if (!state.model && data.current) setModelValue(data.current);
    renderModelOptions();
    setModelValue(state.model || data.current || "");
  } catch {
    state.modelsAvailable = false;
    renderModelOptions();
  }
}

async function chooseModel(target) {
  closeModelMenu();
  const previous = state.model;
  if (!target || target === previous) return;
  if (!state.sessionId || state.busy) return;
  dom.modelTrigger.disabled = true;
  try {
    const data = await api.setModel(state.sessionId, target);
    const model = data.model || target;
    setModelValue(model);
    await refreshAttachmentCapability();
    toast("已切换模型：" + model, "ok");
  } catch (err) {
    toast(err instanceof ApiError ? err.message : "切换模型失败", "warn");
  } finally {
    updateModelSelectState();
  }
}

async function checkHealth() {
  try {
    const health = await api.health();
    if (health.model && !state.model) setModelValue(health.model);
    dom.offlineBadge.hidden = !health.offline;
    markOnline();
    return health;
  } catch (err) {
    markOffline();
    return null;
  }
}

async function ensureSession() {
  const stored = getStoredSession();
  if (stored) {
    try {
      const view = await api.getSession(stored);
      applySession(stored, view);
      return;
    } catch (err) {
      if (err instanceof ApiError && err.code === "E_NETWORK") throw err;
      if (err instanceof ApiError && err.code === "E_SESSION_NOT_FOUND") {
        toast("之前的会话已结束，已新建会话", "warn");
      }
      clearStoredSession();
    }
  }
  const view = await api.createSession();
  storeSession(view.session_id);
  applySession(view.session_id, view);
}

function applySession(sessionId, view) {
  state.sessionId = sessionId;
  state.session = view;
  state.stats = view.stats || { messages: 0, plans: 0, created_tasks: 0 };
  state.pending = view.pending_plan ? 1 : 0;
  state.pendingPlan = view.pending_plan || null;
  state.pendingChange = view.pending_change || null;
  state.phase = "idle";
  state.plans.clear();

  dom.todayLabel.textContent = formatToday(view.today);
  if (view.model) setModelValue(view.model);
  dom.offlineBadge.hidden = !view.offline;

  renderTools(view.tools || []);
  renderStats();
  renderPendingBar();
  renderPendingChange();
  renderMessages(view.messages || []);
  refreshHistory({ quiet: true });
  scrollToBottom(true);
}

/* ------------------------------------------------------------ 渲染 */
function renderMessages(messages) {
  dom.messageList.replaceChildren();
  for (const message of messages) appendMessage(message, false);
  updateEmptyState();
}

function appendMessage(message, scroll = true) {
  if (message.plan && message.plan.plan_id) {
    state.plans.set(message.plan.plan_id, message.plan);
  }
  dom.messageList.appendChild(messageElement(message, handlers));
  updateEmptyState();
  if (scroll) scrollToBottom();
}

function renderTools(tools) {
  state.toolCatalog = Array.isArray(tools) ? tools : [];
  dom.toolList.replaceChildren();
  if (!state.toolCatalog.length) {
    const empty = el("li", "side-empty", "工具信息暂不可用");
    dom.toolList.appendChild(empty);
    return;
  }
  for (const tool of state.toolCatalog) {
    const li = el("li");
    const button = el("button", "tool-item");
    button.type = "button";
    button.dataset.tool = tool.name || "";
    button.title = tool.description || "";
    if (!tool.prompt) button.disabled = true;

    const head = el("div", "tool-item-head");
    head.appendChild(el("span", "tool-title", tool.title || tool.name || "工具"));
    if (tool.write) head.appendChild(el("span", "write-flag", "可写"));
    button.appendChild(head);
    button.appendChild(el("span", "tool-name", tool.name || ""));
    button.appendChild(el("span", "tool-prompt", tool.prompt || "暂无示例提示词"));
    li.appendChild(button);
    dom.toolList.appendChild(li);
  }
}

/* ------------------------------------------------------------ 历史（只读） */
function formatHistoryTime(iso) {
  if (!iso) return "时间未知";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return String(iso).slice(0, 16);
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  const hour = String(date.getHours()).padStart(2, "0");
  const minute = String(date.getMinutes()).padStart(2, "0");
  return `${month}-${day} ${hour}:${minute}`;
}

function historyPreview(text) {
  const clean = String(text || "").replace(/\s+/g, " ").trim();
  return clean.length > 46 ? `${clean.slice(0, 46)}…` : clean;
}

function taskStatusLabel(status) {
  return { todo: "待办", doing: "进行中", done: "已完成" }[status] || status || "待办";
}

async function refreshHistory({ quiet = false } = {}) {
  if (state.historyLoading) return false;
  state.historyLoading = true;
  try {
    const data = await api.history(8);
    state.history = {
      sessions: Array.isArray(data.sessions) ? data.sessions : [],
      recent_tasks: Array.isArray(data.recent_tasks) ? data.recent_tasks : [],
      stats: data.stats || null,
    };
    renderHistory();
    return true;
  } catch (err) {
    if (!quiet) {
      toast(err instanceof ApiError ? err.message : "读取历史失败", "warn");
    }
    state.history = { sessions: [], recent_tasks: [], stats: null };
    renderHistory();
    return false;
  } finally {
    state.historyLoading = false;
  }
}

async function refreshHistoryWithFeedback() {
  if (state.historyLoading) return;
  const button = dom.historyRefresh;
  const glyph = button.querySelector(".refresh-glyph");
  if (!glyph) {
    await refreshHistory({ quiet: true });
    return;
  }
  window.clearTimeout(historyRefreshTimer);
  button.disabled = true;
  button.classList.remove("is-done", "is-error");
  button.classList.add("is-refreshing");
  button.setAttribute("aria-busy", "true");
  button.setAttribute("aria-label", "正在刷新历史");
  button.title = "正在刷新历史";
  glyph.textContent = "↻";

  let ok = false;
  const startedAt = performance.now();
  try {
    ok = await refreshHistory({ quiet: true });
    // 本地接口通常几毫秒返回；留一个最短旋转时间，避免动画一闪而过。
    const remaining = 260 - (performance.now() - startedAt);
    if (remaining > 0) {
      await new Promise((resolve) => window.setTimeout(resolve, remaining));
    }
  } finally {
    button.classList.remove("is-refreshing");
    button.removeAttribute("aria-busy");
    button.disabled = false;
    button.classList.add(ok ? "is-done" : "is-error");
    glyph.textContent = ok ? "✓" : "↻";
    const message = ok ? "历史已更新" : "刷新失败，请重试";
    button.setAttribute("aria-label", message);
    button.title = message;
    historyRefreshTimer = window.setTimeout(() => {
      button.classList.remove("is-done", "is-error");
      glyph.textContent = "↻";
      button.setAttribute("aria-label", "刷新历史对话");
      button.title = "刷新历史";
    }, 1200);
  }
}

function renderHistory() {
  const others = state.history.sessions.filter(
    (item) => item.session_id && item.session_id !== state.sessionId,
  );
  dom.historyList.replaceChildren();
  if (!others.length) {
    dom.historyList.appendChild(el("li", "side-empty", "还没有其他历史对话。新对话会归档到这里。"));
  } else {
    for (const item of others) {
      const li = el("li");
      const button = el("button", "history-item");
      button.type = "button";
      button.dataset.historyId = item.session_id;
      button.appendChild(el("span", "history-item-title", item.title || "历史对话"));
      const count = Number(item.message_count || 0);
      const created = Number(item.created_tasks || 0);
      button.appendChild(
        el(
          "span",
          "history-item-meta",
          `${formatHistoryTime(item.last_active)} · ${count} 条消息${created ? ` · 创建 ${created} 条` : ""}`,
        ),
      );
      if (item.preview) {
        button.appendChild(el("span", "history-item-preview", historyPreview(item.preview)));
      }
      li.appendChild(button);
      dom.historyList.appendChild(li);
    }
  }

  dom.recentTaskList.replaceChildren();
  if (!state.history.recent_tasks.length) {
    dom.recentTaskList.appendChild(el("li", "side-empty", "还没有待办。"));
  } else {
    for (const task of state.history.recent_tasks) {
      const li = el("li", "recent-item");
      const title = el("span", "recent-title", task.title || "未命名待办");
      li.appendChild(title);
      const bits = [`#${task.task_id}`, task.course, taskStatusLabel(task.status)];
      if (task.due_date) bits.push(formatDay(task.due_date));
      li.appendChild(el("span", "recent-meta", bits.filter(Boolean).join(" · ")));
      dom.recentTaskList.appendChild(li);
    }
  }

  const stats = state.history.stats || {};
  dom.historyOpen.textContent = `${Number(stats.open_tasks || 0)} 条`;
  dom.historyDone.textContent = `${Number(stats.done_tasks || 0)} 条`;
  dom.historyAssignments.textContent = `${Number(stats.assignments || 0)} 条`;
}

async function openHistory(historyId) {
  if (!historyId) return;
  try {
    const detail = await api.historySession(historyId);
    state.historyDetail = detail;
    state.historyLastUser = "";
    dom.historyDialogTitle.textContent = detail.title || "历史对话";
    dom.historyMeta.textContent = `${formatHistoryTime(detail.last_active)} · ${Number(
      detail.message_count || 0,
    )} 条消息 · 已创建 ${Number(detail.created_tasks || 0)} 条待办`;
    dom.historyMessages.replaceChildren();
    for (const message of detail.messages || []) {
      if (message.role === "user" && String(message.text || "").startsWith("系统通知：")) continue;
      const node = messageElement(message, {});
      node.classList.add("history-message");
      dom.historyMessages.appendChild(node);
      if (message.role === "user" && message.text) state.historyLastUser = message.text;
    }
    if (!detail.messages || !detail.messages.length) {
      dom.historyMessages.appendChild(el("p", "side-empty", "这条历史没有可显示的消息。"));
    }
    dom.historyContinue.disabled = !state.historyLastUser;
    if (!dom.historyDialog.open) dom.historyDialog.showModal();
    dom.historyMessages.scrollTop = 0;
  } catch (err) {
    toast(err instanceof ApiError ? err.message : "读取历史详情失败", "error");
  }
}

async function openOverview(kind) {
  if (!kind) return;
  const titleMap = { open: "待办", done: "已完成", assignments: "课程作业" };
  const priorityMap = { high: "高", medium: "中", low: "低" };
  try {
    const data =
      kind === "assignments" ? await api.overviewAssignments() : await api.overviewTasks(kind);
    const items = Array.isArray(data.items) ? data.items : [];
    state.overviewKind = kind;
    dom.overviewTitle.textContent = titleMap[kind] || "学习概览";
    dom.overviewMeta.textContent = "共 " + items.length + " 条，数据来自本机 SQLite（只读）。";
    dom.overviewList.replaceChildren();
    if (!items.length) {
      dom.overviewList.appendChild(el("p", "side-empty", "暂时没有记录。"));
    } else {
      for (const item of items) {
        const card = el("div", "overview-item");
        card.setAttribute("role", "listitem");
        if (kind === "assignments") {
          card.appendChild(el("span", "overview-title", item.title || "未命名作业"));
          const kindLabel = item.kind === "exam" ? "考试" : item.kind === "project" ? "项目" : "作业";
          const bits = [item.course, kindLabel];
          if (item.due_date) bits.push("截止 " + formatDay(item.due_date));
          if (item.overdue) bits.push("已过期");
          card.appendChild(el("span", "overview-meta", bits.filter(Boolean).join(" · ")));
        } else {
          card.appendChild(el("span", "overview-title", item.title || "未命名待办"));
          const bits = ["#" + item.id, item.course || "无课程", taskStatusLabel(item.status)];
          if (item.due_date) bits.push("截止 " + formatDay(item.due_date));
          if (item.priority) bits.push("优先级 " + (priorityMap[item.priority] || item.priority));
          card.appendChild(el("span", "overview-meta", bits.filter(Boolean).join(" · ")));
        }
        dom.overviewList.appendChild(card);
      }
    }
    if (!dom.overviewDialog.open) dom.overviewDialog.showModal();
  } catch (err) {
    toast(err instanceof ApiError ? err.message : "读取学习概览失败", "error");
  }
}

function renderStats() {
  const created = `${state.stats.created_tasks || 0} 条`;
  const pending = state.pending ? `${state.pending} 份` : "无";
  const phase = phaseLabel(state.phase);
  dom.statCreated.textContent = created;
  dom.statPending.textContent = pending;
  dom.statPhase.textContent = phase;
  dom.ctxCreated.textContent = created;
  dom.ctxPending.textContent = pending;
  dom.ctxPhase.textContent = phase;
}

function updateEmptyState() {
  const hasMessages = dom.messageList.childElementCount > 0;
  dom.emptyState.hidden = hasMessages;
}

function phaseLabel(phase) {
  return (
    {
      idle: "空闲",
      thinking: "正在思考",
      tool: "正在调用工具",
      confirming: "正在创建待办",
      done: "上一轮已完成",
      error: "上一轮出错",
    }[phase] || phase
  );
}

function renderPendingBar() {
  const plan = state.pendingPlan;
  if (!plan || plan.state !== "PENDING" || !plan.plan_id) {
    dom.pendingBar.hidden = true;
    return;
  }
  const count = Array.isArray(plan.items) ? plan.items.length : 0;
  dom.pendingBar.hidden = false;
  dom.pendingText.textContent = `有 ${count} 条学习计划待确认`;
  dom.pendingCountdown.dataset.expires = plan.expires_at || "";
  dom.pendingCountdown.textContent = plan.expires_at ? countdownText(plan.expires_at) : "";
}

function renderPendingChange() {
  const change = state.pendingChange;
  if (!change || !change.summary) {
    dom.pendingChangeBar.hidden = true;
    return;
  }
  dom.pendingChangeBar.hidden = false;
  dom.pendingChangeText.textContent = change.summary;
  const count = Number(change.count || 1);
  dom.pendingChangeHint.textContent = change.requires_phrase
    ? `这批变更包含 ${count} 项，删除不可撤销：请点击“确认删除”，或回复“确认删除”。`
    : count > 1
      ? `将按顺序执行 ${count} 项变更；请核对后点击按钮，或回复“确认”。`
      : "请核对后点击按钮，或回复“确认”。";
  let label = "确认修改";
  if (change.kind === "delete" || change.requires_phrase) label = "确认删除";
  else if (count > 1) label = `确认执行 ${count} 项`;
  else if (change.kind === "create") label = "确认创建";
  dom.pendingChangeConfirm.textContent = label;
  dom.pendingChangeConfirm.disabled = state.busy;
  dom.pendingChangeCancel.disabled = state.busy;
  dom.pendingChangeConfirm.classList.toggle("btn-danger", label === "确认删除");
  dom.pendingChangeConfirm.classList.toggle("btn-primary", label !== "确认删除");
}

function formatToday(iso) {
  if (!iso) return "今天";
  return `${iso} ${formatDay(iso).split(" ")[1] || ""}`;
}

/* ------------------------------------------------------------ 附件 */
function attachmentCounts() {
  return state.attachments.reduce(
    (acc, item) => {
      if (item.kind === "image") acc.images += 1;
      else acc.texts += 1;
      return acc;
    },
    { texts: 0, images: 0 },
  );
}

const PASTE_MIME_EXT = {
  "image/png": "png",
  "image/jpeg": "jpg",
  "image/webp": "webp",
  "image/gif": "gif",
  "image/bmp": "bmp",
  "image/tiff": "tiff",
  "application/pdf": "pdf",
  "text/plain": "txt",
  "text/markdown": "md",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
};

function pastedFile(file) {
  const name = String(file.name || "").trim();
  if (name) return file;
  const type = String(file.type || "application/octet-stream");
  const ext = PASTE_MIME_EXT[type.toLowerCase()] || "bin";
  const stamp = new Date().toISOString().replace(/[-:T]/g, "").slice(0, 14);
  return new File([file], `paste-${stamp}.${ext}`, {
    type,
    lastModified: file.lastModified || Date.now(),
  });
}

function clipboardFiles(event) {
  const data = event.clipboardData;
  if (!data) return [];
  const files = [];
  for (const item of Array.from(data.items || [])) {
    if (item.kind !== "file") continue;
    const file = item.getAsFile();
    if (file) files.push(pastedFile(file));
  }
  if (!files.length) {
    for (const file of Array.from(data.files || [])) files.push(pastedFile(file));
  }
  return files;
}

function handlePaste(event) {
  const files = clipboardFiles(event);
  if (!files.length) return;
  event.preventDefault();
  if (state.busy || state.attachmentUploading) {
    state.pasteQueue.push(...files);
    toast("已加入附件队列，当前任务结束后上传", "ok");
    return;
  }
  toast(`已从剪贴板添加 ${files.length} 个附件`, "ok");
  uploadFiles(files);
}

function drainPasteQueue() {
  if (state.busy || state.attachmentUploading || !state.pasteQueue.length) return;
  const files = state.pasteQueue.splice(0);
  setTimeout(() => uploadFiles(files), 0);
}

function attachmentSubText(item) {
  if (item.kind === "image") {
    return item.sendable === false ? "当前模型不可发送" : "图片 · 多模态";
  }
  const bits = [`${Number(item.char_count || 0)} 字`];
  if (item.page_count) bits.push(`${item.page_count} 页`);
  return bits.join(" · ");
}

function renderAttachments() {
  dom.attachmentTray.replaceChildren();
  dom.attachmentTray.hidden = state.attachments.length === 0;
  for (const item of state.attachments) {
    const chip = el("div", "attachment-chip");
    if (item.sendable === false) chip.classList.add("is-unsupported");
    chip.title = item.filename || "附件";
    if (item.kind === "image" && item.preview_url) {
      const image = document.createElement("img");
      image.className = "attachment-thumb";
      image.src = item.preview_url;
      image.alt = item.filename || "图片";
      image.loading = "lazy";
      chip.appendChild(image);
    } else {
      const ext = String(item.filename || "").split(".").pop().toUpperCase().slice(0, 4) || "FILE";
      chip.appendChild(el("span", "attachment-file-icon", ext));
    }
    const meta = el("div", "attachment-meta");
    meta.appendChild(el("span", "attachment-name", item.filename || "附件"));
    const sub = el("span", "attachment-sub", attachmentSubText(item));
    if (item.sendable === false) sub.classList.add("is-warn");
    meta.appendChild(sub);
    chip.appendChild(meta);
    const remove = el("button", "attachment-remove", "×");
    remove.type = "button";
    remove.setAttribute("aria-label", `移除附件 ${item.filename || ""}`);
    remove.addEventListener("click", () => removeAttachment(item.attachment_id));
    chip.appendChild(remove);
    dom.attachmentTray.appendChild(chip);
  }
  updateComposerState();
}

function askLargeAttachment(view) {
  state.attachmentConfirmView = view;
  dom.attachmentConfirmBody.textContent =
    `${view.filename} 提取出 ${Number(view.char_count || 0)} 字，超过 1000 字。` +
    "继续加入本轮模型上下文可能占用较多 Token；文件仍会保留在本地缓存。";
  dom.attachmentConfirmDialog.showModal();
  return new Promise((resolve) => {
    state.attachmentConfirmResolve = resolve;
  });
}

function resolveAttachmentConfirm(value) {
  const resolve = state.attachmentConfirmResolve;
  state.attachmentConfirmResolve = null;
  state.attachmentConfirmView = null;
  if (dom.attachmentConfirmDialog.open) dom.attachmentConfirmDialog.close();
  if (resolve) resolve(Boolean(value));
}

async function uploadFiles(fileList) {
  if (state.busy || state.attachmentUploading) return;
  const files = Array.from(fileList || []);
  if (!files.length) return;
  if (!state.sessionId) {
    try {
      await ensureSession();
    } catch (err) {
      showFatal(err);
      return;
    }
  }
  state.attachmentUploading = true;
  updateAttachState();
  try {
    for (const file of files) {
      try {
        const view = await api.uploadAttachment(state.sessionId, file);
        if (view.requires_confirmation) {
          const ok = await askLargeAttachment(view);
          if (!ok) continue;
          view.large_ack = true;
        }
        if (state.attachments.some((item) => item.attachment_id === view.attachment_id)) {
          toast("这个附件已经添加过了", "warn");
          continue;
        }
        const counts = attachmentCounts();
        if (view.kind === "image" && counts.images >= 10) {
          toast("单条消息最多 10 张图片", "warn");
          await api.deleteAttachment(state.sessionId, view.attachment_id).catch(() => {});
          continue;
        }
        if (view.kind !== "image" && counts.texts >= 5) {
          toast("单条消息最多 5 个文本附件", "warn");
          await api.deleteAttachment(state.sessionId, view.attachment_id).catch(() => {});
          continue;
        }
        state.attachments.push(view);
        renderAttachments();
        if (view.kind === "image" && view.sendable === false) {
          toast(view.capability_message || "当前模型不支持图片，图片已保存但不会发送", "warn");
        }
      } catch (err) {
        toast(err instanceof ApiError ? err.message : "上传附件失败", "error");
      }
    }
  } finally {
    state.attachmentUploading = false;
    updateAttachState();
    dom.attachmentInput.value = "";
    drainPasteQueue();
  }
}

async function removeAttachment(attachmentId) {
  if (!attachmentId || state.attachmentUploading) return;
  try {
    await api.deleteAttachment(state.sessionId, attachmentId);
  } catch (err) {
    if (!(err instanceof ApiError && err.code === "E_ATTACHMENT_NOT_FOUND")) {
      toast(err instanceof ApiError ? err.message : "移除附件失败", "warn");
      return;
    }
  }
  state.attachments = state.attachments.filter((item) => item.attachment_id !== attachmentId);
  renderAttachments();
}

function clearAttachments() {
  state.attachments = [];
  renderAttachments();
}

async function refreshAttachmentCapability() {
  if (!state.sessionId) return;
  if (!state.attachments.some((item) => item.kind === "image")) return;
  try {
    const capability = await api.imageCapability(state.sessionId);
    for (const item of state.attachments) {
      if (item.kind !== "image") continue;
      item.sendable = Boolean(capability.sendable);
      item.capability_message = capability.message || null;
    }
    renderAttachments();
    if (!capability.sendable) {
      toast(capability.message || "当前模型不支持图片", "warn");
    }
  } catch {
    /* 能力刷新失败不阻塞切换模型 */
  }
}

function updateAttachState() {
  const busy = state.busy || state.attachmentUploading;
  dom.attachBtn.disabled = busy;
  dom.attachmentInput.disabled = busy;
  dom.attachmentConfirmSubmit.disabled = false;
  updateComposerState();
}

/* ------------------------------------------------------------ 发送 */
async function sendMessage(text, { appendUser = true, retryNode = null } = {}) {
  if (state.busy) return;
  const clean = String(text || "").trim();
  if (!clean) return;
  if (clean.length > 2000) {
    toast("消息不能超过 2000 个字", "error");
    return;
  }
  if (!state.sessionId) {
    try {
      await ensureSession();
    } catch (err) {
      markOffline();
      showFatal(err);
      return;
    }
  }

  const pendingAttachments = [...state.attachments];
  if (pendingAttachments.some((item) => item.sendable === false)) {
    toast("当前模型不支持其中一张图片，请切换模型或移除该图片", "warn");
    return;
  }
  if (state.attachmentUploading) {
    toast("附件仍在上传，请稍候", "warn");
    return;
  }

  if (retryNode) retryNode.remove();
  state.busy = true;
  state.phase = "thinking";
  setComposerValue("");
  if (appendUser) {
    appendMessage({
      role: "user",
      text: clean,
      tool_events: [],
      plan: null,
      attachments: pendingAttachments,
    });
  }
  updateEmptyState();
  setBusyUI(true);
  renderStats();
  startPolling();

  try {
    const attachmentIds = pendingAttachments.map((item) => item.attachment_id);
    const ackIds = pendingAttachments
      .filter((item) => item.large_ack)
      .map((item) => item.attachment_id);
    const turn = await api.sendMessage(state.sessionId, clean, attachmentIds, ackIds);
    stopPolling();
    clearAttachments();
    appendTurn(turn, { withPlan: true });
    if (turn.pending_change !== undefined) {
      state.pendingChange = turn.pending_change || null;
      renderPendingChange();
    }
    if (turn.created_tasks && turn.created_tasks.length) {
      toast(createdSummary(turn), "ok");
    }
    if (turn.errors && turn.errors.length && !turn.pending_change) {
      toast(`有 ${turn.errors.length} 次工具调用失败：${turn.errors[0].code}`, "warn");
    }
    markOnline();
  } catch (err) {
    stopPolling();
    onSendError(err, clean);
  } finally {
    state.busy = false;
    setBusyUI(false);
    renderStatus({ phase: "idle", busy: false });
    focusInput();
    refreshSessionMeta();
    drainPasteQueue();
  }
}

function appendTurn(turn, { withPlan = true } = {}) {
  const plan = turn.plan;
  const exists = Boolean(plan && plan.plan_id && state.plans.has(plan.plan_id));
  appendMessage({
    role: "assistant",
    text: turn.reply || "",
    tool_events: turn.tool_events || [],
    plan: withPlan && !exists ? plan : null,
  });
  if (plan) {
    if (plan.plan_id) state.plans.set(plan.plan_id, plan);
    if (plan.state === "PENDING") {
      state.pendingPlan = plan;
    } else if (state.pendingPlan && state.pendingPlan.plan_id === plan.plan_id) {
      state.pendingPlan = null;
    }
    state.pending = state.pendingPlan ? 1 : 0;
    renderStats();
    renderPendingBar();
    if (!withPlan || exists) updatePlanCard(plan);
  }
}

function onSendError(err, text) {
  if (!(err instanceof ApiError)) {
    toast("发送失败，请稍后重试", "error");
    return;
  }
  if (err.code === "E_SESSION_NOT_FOUND") {
    handleSessionLost(text);
    return;
  }
  if (err.code === "E_NETWORK" || err.code === "E_TIMEOUT") {
    markOffline();
    appendRetryCard(text, err.code === "E_TIMEOUT" ? "等待超时，请刷新会话查看结果" : err.message);
    return;
  }
  if (err.code === "E_BUSY") {
    toast("上一轮还在处理，请稍候", "warn");
    return;
  }
  if (err.code === "E_MODEL") {
    toast("模型服务暂时不可用，我没有执行任何操作", "error");
    return;
  }
  if (err.code === "E_VALIDATION") {
    toast(err.message || "输入不合法", "error");
    return;
  }
  toast(err.message || "发送失败，请稍后重试", "error");
}

function appendRetryCard(text, message) {
  const card = el("div", "retry-card");
  card.appendChild(el("span", null, message || "发送失败"));
  const retry = el("button", "btn btn-ghost", "重试");
  retry.type = "button";
  retry.addEventListener("click", () => sendMessage(text, { appendUser: false, retryNode: card }));
  const refresh = el("button", "btn btn-ghost", "刷新会话");
  refresh.type = "button";
  refresh.addEventListener("click", () => {
    card.remove();
    reloadSession();
  });
  card.appendChild(retry);
  card.appendChild(refresh);
  dom.messageList.appendChild(card);
  scrollToBottom(true);
}

async function handleSessionLost(text) {
  clearStoredSession();
  clearAttachments();
  state.pasteQueue = [];
  state.sessionId = null;
  toast("会话已过期，已新建会话", "warn");
  try {
    await ensureSession();
    if (text) appendRetryCard(text, "会话已恢复，可以重试刚才的消息");
  } catch (err) {
    markOffline();
    showFatal(err);
  }
}

/* ------------------------------------------------------------ 轮询 */
function startPolling() {
  stopPolling();
  state.pollFailures = 0;
  state.pollStartedAt = Date.now();
  dom.statusBar.hidden = false;
  dom.statusSlow.hidden = true;
  dom.statusText.textContent = "正在处理…";
  pollTick();
}

function stopPolling() {
  if (state.pollTimer) {
    clearTimeout(state.pollTimer);
    state.pollTimer = null;
  }
}

async function pollTick() {
  if (!state.busy) return;
  if (document.hidden) {
    state.pollTimer = setTimeout(pollTick, 1200);
    return;
  }
  try {
    const status = await api.getState(state.sessionId);
    state.pollFailures = 0;
    renderStatus(status);
    state.pollTimer = setTimeout(pollTick, 500);
  } catch (err) {
    state.pollFailures += 1;
    if (err instanceof ApiError && err.code === "E_SESSION_NOT_FOUND") {
      stopPolling();
      return;
    }
    const delays = [500, 1000, 2000, 5000];
    const delay = delays[Math.min(state.pollFailures, delays.length - 1)];
    state.pollTimer = setTimeout(pollTick, delay);
  }
}

function renderStatus(status) {
  const busy = Boolean(status && status.busy);
  if (!busy) {
    dom.statusBar.hidden = true;
    state.phase = status && status.phase ? status.phase : "idle";
    renderStats();
    return;
  }
  dom.statusBar.hidden = false;
  const phase = status.phase || "thinking";
  state.phase = phase;
  const elapsedMs = status.elapsed_ms || Date.now() - state.pollStartedAt;
  const seconds = Math.max(0, Math.floor(elapsedMs / 1000));
  if (phase === "tool" && status.current_tool) {
    dom.statusText.textContent = `正在调用 ${status.current_tool}…（已等待 ${seconds}s）`;
  } else if (phase === "confirming") {
    dom.statusText.textContent = `正在按计划逐条创建…（已等待 ${seconds}s）`;
  } else {
    dom.statusText.textContent = `正在思考…（已等待 ${seconds}s）`;
  }
  dom.statusSlow.hidden = seconds < 20;
  renderStats();
}

/* ------------------------------------------------------------ 计划操作 */
function handlePlanAction(button) {
  const action = button.dataset.action;
  const planId = button.dataset.planId;
  const plan = planId ? state.plans.get(planId) : null;
  if (action === "confirm") {
    if (plan) openConfirmDialog(plan);
    return;
  }
  if (action === "adjust") {
    prefill("请调整计划：");
    return;
  }
  if (action === "reject") {
    if (plan) rejectPlan(plan, button);
    return;
  }
  if (action === "followup") {
    prefill(button.dataset.prompt || "请重新生成一份学习计划");
  }
}

async function rejectPlan(plan, button) {
  if (state.busy) {
    toast("上一轮还在处理，请稍候", "warn");
    return;
  }
  button.disabled = true;
  try {
    const updated = await api.reject(state.sessionId, plan.plan_id, "web:reject");
    patchPlan(updated);
    if (state.pendingPlan && state.pendingPlan.plan_id === updated.plan_id) {
      state.pendingPlan = null;
    }
    state.pending = state.pendingPlan ? 1 : 0;
    renderStats();
    renderPendingBar();
    refreshHistory({ quiet: true });
    toast("已取消，本次没有写入任何待办", "ok");
  } catch (err) {
    button.disabled = false;
    if (err instanceof ApiError && err.code === "E_SESSION_NOT_FOUND") {
      handleSessionLost("");
      return;
    }
    toast(err.message || "取消失败，请稍后重试", "error");
  }
}

function patchPlan(plan) {
  if (!plan || !plan.plan_id) return;
  state.plans.set(plan.plan_id, plan);
  updatePlanCard(plan);
}

function updatePlanCard(plan) {
  if (!plan || !plan.plan_id) return;
  const cards = dom.messageList.querySelectorAll(`[data-plan-id="${plan.plan_id}"]`);
  for (const card of cards) {
    if (card.classList.contains("plan-card")) card.replaceWith(planCard(plan, handlers));
  }
}

function scrollToPlan(planId) {
  const card = Array.from(dom.messageList.querySelectorAll(".plan-card")).find(
    (node) => node.dataset.planId === planId,
  );
  if (!card) return false;
  card.scrollIntoView({ behavior: "smooth", block: "center" });
  card.classList.add("is-flash");
  setTimeout(() => card.classList.remove("is-flash"), 1400);
  return true;
}

/* ------------------------------------------------------------ 确认弹窗 */
function openConfirmDialog(plan) {
  if (!plan || plan.state !== "PENDING" || state.busy) {
    if (state.busy) toast("上一轮还在处理，请稍候", "warn");
    return;
  }
  state.confirmPlan = plan;
  const count = (plan.items || []).length;
  dom.confirmTitle.textContent = `确认创建 ${count} 条待办？`;
  dom.confirmBody.replaceChildren(confirmSummary(plan));
  dom.confirmCheck.checked = false;
  dom.confirmCheckLabel.textContent = `我已核对以上 ${count} 条待办`;
  dom.confirmSubmit.disabled = true;
  dom.confirmSubmit.textContent = "确认并创建";
  dom.confirmError.hidden = true;
  dom.confirmError.textContent = "";
  dom.confirmDialog.showModal();
  dom.confirmCheck.focus();
}

async function submitConfirm() {
  const plan = state.confirmPlan;
  if (!plan || !dom.confirmCheck.checked || state.busy) return;

  state.busy = true;
  state.phase = "confirming";
  setConfirmBusy(true);
  setBusyUI(true);
  renderStats();
  startPolling();

  try {
    const turn = await api.confirm(state.sessionId, plan.plan_id, plan.plan_hash);
    dom.confirmDialog.close();
    appendTurn(turn, { withPlan: false });
    toast(createdSummary(turn) || "已按计划完成写入", "ok");
    if (turn.errors && turn.errors.length) {
      toast(`有 ${turn.errors.length} 条未写入：${turn.errors[0].code}`, "warn");
    }
    markOnline();
  } catch (err) {
    onConfirmError(err, plan);
  } finally {
    state.busy = false;
    stopPolling();
    setConfirmBusy(false);
    setBusyUI(false);
    renderStatus({ phase: "idle", busy: false });
    focusInput();
    refreshSessionMeta();
  }
}

function onConfirmError(err, plan) {
  if (!(err instanceof ApiError)) {
    showConfirmError("确认失败，请稍后重试");
    return;
  }
  if (err.code === "E_EXPIRED") {
    dom.confirmDialog.close();
    patchPlan({ ...plan, state: "EXPIRED" });
    state.pending = 0;
    renderStats();
    toast("这份计划已过期，请让助理重新生成后再确认", "error");
    return;
  }
  if (err.code === "E_PLAN_MISMATCH") {
    dom.confirmDialog.close();
    toast("计划已更新，请重新核对", "warn");
    reloadSession();
    return;
  }
  if (err.code === "E_BUSY") {
    showConfirmError("上一轮还在处理，请稍候再试");
    return;
  }
  if (err.code === "E_NOT_APPROVED") {
    dom.confirmDialog.close();
    patchPlan({ ...plan, state: "APPROVED" });
    state.pending = 0;
    renderStats();
    toast("该计划当前不能确认，请刷新会话核对", "warn");
    reloadSession();
    return;
  }
  if (err.code === "E_SESSION_NOT_FOUND") {
    dom.confirmDialog.close();
    handleSessionLost("");
    return;
  }
  showConfirmError(err.message || "确认失败，请稍后重试");
}

function showConfirmError(message) {
  dom.confirmError.textContent = message;
  dom.confirmError.hidden = false;
}

function setConfirmBusy(busy) {
  dom.confirmSubmit.disabled = busy || !dom.confirmCheck.checked;
  dom.confirmCancel.disabled = busy;
  dom.confirmCheck.disabled = busy;
  dom.confirmSubmit.textContent = busy ? "正在按计划逐条创建…" : "确认并创建";
}

function createdSummary(turn) {
  const tasks = turn && Array.isArray(turn.created_tasks) ? turn.created_tasks : [];
  if (!tasks.length) return "";
  const names = tasks.slice(0, 6).map((task) => `#${task.task_id} ${task.title}`).join("、");
  const more = tasks.length > 6 ? ` 等 ${tasks.length} 条` : "";
  return `已创建 ${tasks.length} 条待办：${names}${more}`;
}

/* ------------------------------------------------------------ 新对话 */
async function resetConversation() {
  if (state.busy) {
    toast("上一轮还在处理，请稍候", "warn");
    return;
  }
  dom.resetSubmit.disabled = true;
  try {
    const view = await api.reset(state.sessionId);
    storeSession(view.session_id);
    clearAttachments();
    state.pasteQueue = [];
    applySession(view.session_id, view);
    dom.resetDialog.close();
    toast("已把当前对话归档到历史，并开始新对话；待办没有被删除", "ok");
    refreshHistory({ quiet: true });
    refreshCountdowns();
  } catch (err) {
    if (err instanceof ApiError && err.code === "E_SESSION_NOT_FOUND") {
      dom.resetDialog.close();
      handleSessionLost("");
      return;
    }
    toast(err.message || "重置失败，请稍后重试", "error");
  } finally {
    dom.resetSubmit.disabled = false;
    focusInput();
  }
}

/* ------------------------------------------------------------ 会话刷新 */
async function reloadSession() {
  if (!state.sessionId) return;
  try {
    const view = await api.getSession(state.sessionId);
    applySession(state.sessionId, view);
    markOnline();
  } catch (err) {
    if (err instanceof ApiError && err.code === "E_SESSION_NOT_FOUND") {
      handleSessionLost("");
      return;
    }
    markOffline();
    toast("刷新会话失败，请检查本地服务", "error");
  }
}

async function refreshSessionMeta() {
  if (!state.sessionId) return;
  try {
    const view = await api.getSession(state.sessionId);
    state.session = view;
    if (view.model && view.model !== state.model) setModelValue(view.model);
    state.stats = view.stats || state.stats;
    state.pendingPlan = view.pending_plan || null;
    state.pending = state.pendingPlan ? 1 : 0;
    state.pendingChange = view.pending_change || null;
    renderTools(view.tools || []);
    renderStats();
    renderPendingBar();
    renderPendingChange();
    refreshHistory({ quiet: true });
  } catch {
    /* 统计刷新失败不打扰用户 */
  }
}

/* ------------------------------------------------------------ 连接状态 */
function markOnline() {
  dom.connStatus.textContent = "连接正常";
  dom.connStatus.classList.remove("is-down");
  dom.netBanner.hidden = true;
}

function markOffline() {
  dom.connStatus.textContent = "连接断开";
  dom.connStatus.classList.add("is-down");
  dom.netBanner.hidden = false;
}

function showFatal(err) {
  const message = err instanceof ApiError ? err.message : "无法初始化会话，请刷新页面重试";
  toast(message, "error");
}

/* ------------------------------------------------------------ 输入区 */
function setComposerValue(value) {
  dom.input.value = value;
  autoGrow();
  updateCharCount();
  updateComposerState();
}

function autoGrow() {
  dom.input.style.height = "auto";
  dom.input.style.height = `${Math.min(dom.input.scrollHeight, 180)}px`;
}

function updateCharCount() {
  const length = dom.input.value.length;
  dom.charCount.textContent = `${length}/2000`;
  dom.charCount.classList.toggle("is-over", length > 2000);
}

function updateComposerState() {
  const length = dom.input.value.trim().length;
  const unsupported = state.attachments.some((item) => item.sendable === false);
  dom.sendBtn.disabled =
    state.busy ||
    state.attachmentUploading ||
    unsupported ||
    length === 0 ||
    dom.input.value.length > 2000;
}

function setBusyUI(busy) {
  dom.input.disabled = busy;
  dom.sendBtn.textContent = busy ? "处理中…" : "发送";
  updateAttachState();
  updateModelSelectState();
  if (dom.pendingChangeConfirm) dom.pendingChangeConfirm.disabled = busy;
  if (dom.pendingChangeCancel) dom.pendingChangeCancel.disabled = busy;
  if (busy) dom.statusBar.hidden = false;
}

function focusInput() {
  if (!dom.input.disabled) dom.input.focus();
}

function prefill(text) {
  setComposerValue(text);
  focusInput();
  dom.input.setSelectionRange(text.length, text.length);
}

/* ------------------------------------------------------------ 抽屉 */
function openDrawer(panel, trigger) {
  closeDrawers();
  state.drawerTrigger = trigger || null;
  panel.classList.add("is-open");
  dom.scrim.hidden = false;
  if (trigger) trigger.setAttribute("aria-expanded", "true");
}

function closeDrawers() {
  dom.sidebar.classList.remove("is-open");
  dom.contextPanel.classList.remove("is-open");
  dom.scrim.hidden = true;
  dom.menuBtn.setAttribute("aria-expanded", "false");
  dom.infoBtn.setAttribute("aria-expanded", "false");
  if (state.drawerTrigger) {
    state.drawerTrigger.focus();
    state.drawerTrigger = null;
  }
}

/* ------------------------------------------------------------ Toast */
function toast(message, kind = "info") {
  if (!message) return;
  const node = el("div", `toast toast-${kind}`, message);
  node.setAttribute("role", kind === "error" ? "alert" : "status");
  dom.toastContainer.appendChild(node);
  const remove = () => node.remove();
  node.addEventListener("click", remove);
  setTimeout(remove, 5000);
}

/* ------------------------------------------------------------ 滚动与倒计时 */
function nearBottom() {
  return dom.chatMain.scrollHeight - dom.chatMain.scrollTop - dom.chatMain.clientHeight < 120;
}

function scrollToBottom(force = false) {
  if (!force && !state.sticks) return;
  // 这里需要立即到顶：CSS 的 smooth 会让连续追加的消息互相打断，
  // 最终停在半途；用户手动滚动仍保留 CSS 的平滑效果。
  const previous = dom.chatMain.style.scrollBehavior;
  dom.chatMain.style.scrollBehavior = "auto";
  dom.chatMain.scrollTop = dom.chatMain.scrollHeight;
  dom.chatMain.style.scrollBehavior = previous;
}

function refreshCountdowns() {
  for (const node of document.querySelectorAll(".plan-countdown[data-expires]")) {
    const text = countdownText(node.dataset.expires);
    node.textContent = text;
    node.classList.toggle("is-expired", text === "已过期");
  }
}

/* ------------------------------------------------------------ 事件绑定 */
function bindEvents() {
  dom.composer.addEventListener("submit", (event) => {
    event.preventDefault();
    sendMessage(dom.input.value);
  });

  dom.attachBtn.addEventListener("click", () => dom.attachmentInput.click());
  dom.attachmentInput.addEventListener("change", () => uploadFiles(dom.attachmentInput.files));
  dom.input.addEventListener("paste", handlePaste);
  dom.attachmentConfirmSubmit.addEventListener("click", () => resolveAttachmentConfirm(true));
  dom.attachmentConfirmCancel.addEventListener("click", () => resolveAttachmentConfirm(false));
  dom.attachmentConfirmDialog.addEventListener("close", () => {
    if (state.attachmentConfirmResolve) resolveAttachmentConfirm(false);
  });
  dom.composer.addEventListener("dragover", (event) => {
    if (![...(event.dataTransfer?.types || [])].includes("Files")) return;
    event.preventDefault();
    dom.composer.classList.add("is-dragover");
  });
  dom.composer.addEventListener("dragleave", () => dom.composer.classList.remove("is-dragover"));
  dom.composer.addEventListener("drop", (event) => {
    if (!event.dataTransfer?.files?.length) return;
    event.preventDefault();
    dom.composer.classList.remove("is-dragover");
    uploadFiles(event.dataTransfer.files);
  });

  dom.input.addEventListener("input", () => {
    autoGrow();
    updateCharCount();
    updateComposerState();
  });

  dom.input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      sendMessage(dom.input.value);
    }
  });

  dom.examples.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-text]");
    if (!button) return;
    prefill(button.dataset.text);
  });

  dom.toolList.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-tool]");
    if (!button) return;
    const tool = state.toolCatalog.find((item) => item.name === button.dataset.tool);
    if (!tool || !tool.prompt) return;
    prefill(tool.prompt);
    toast(`已填入「${tool.title || tool.name}」的提示词，可修改后发送`, "ok");
  });

  dom.historyList.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-history-id]");
    if (button) openHistory(button.dataset.historyId);
  });
  dom.historyRefresh.addEventListener("click", () => refreshHistoryWithFeedback());
  dom.historyClose.addEventListener("click", () => dom.historyDialog.close());
  dom.historyCancel.addEventListener("click", () => dom.historyDialog.close());
  dom.historyContinue.addEventListener("click", () => {
    if (!state.historyLastUser) return;
    dom.historyDialog.close();
    prefill(state.historyLastUser);
    toast("已填入这条历史的最后一句，不会自动发送", "ok");
  });
  dom.historyDialog.addEventListener("close", () => {
    state.historyDetail = null;
    state.historyLastUser = "";
  });

  for (const row of document.querySelectorAll("[data-overview]")) {
    row.addEventListener("click", () => openOverview(row.dataset.overview));
  }
  dom.overviewClose.addEventListener("click", () => dom.overviewDialog.close());
  dom.overviewCancel.addEventListener("click", () => dom.overviewDialog.close());
  dom.overviewDialog.addEventListener("close", () => {
    state.overviewKind = null;
  });

  dom.messageList.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-action]");
    if (button) handlePlanAction(button);
  });

  dom.newChat.addEventListener("click", () => {
    closeDrawers();
    dom.resetDialog.showModal();
  });

  dom.pendingView.addEventListener("click", async () => {
    const plan = state.pendingPlan;
    if (!plan) return;
    if (!scrollToPlan(plan.plan_id)) {
      await reloadSession();
      scrollToPlan(plan.plan_id);
    }
  });
  dom.pendingConfirm.addEventListener("click", () => {
    if (state.pendingPlan) openConfirmDialog(state.pendingPlan);
  });
  dom.pendingChangeConfirm.addEventListener("click", () => {
    const change = state.pendingChange;
    if (!change) return;
    sendMessage(change.requires_phrase ? "确认删除" : "确认");
  });
  dom.pendingChangeCancel.addEventListener("click", () => {
    if (state.pendingChange) sendMessage("取消");
  });
  dom.resetCancel.addEventListener("click", () => dom.resetDialog.close());
  dom.resetSubmit.addEventListener("click", resetConversation);
  dom.resetDialog.addEventListener("close", () => {
    dom.resetSubmit.disabled = false;
  });

  dom.confirmCancel.addEventListener("click", () => dom.confirmDialog.close());
  dom.confirmCheck.addEventListener("change", () => {
    dom.confirmSubmit.disabled = state.busy || !dom.confirmCheck.checked;
  });
  dom.confirmSubmit.addEventListener("click", submitConfirm);
  dom.confirmDialog.addEventListener("close", () => {
    state.confirmPlan = null;
    dom.confirmCheck.checked = false;
    dom.confirmCheck.disabled = false;
    dom.confirmError.hidden = true;
  });

  dom.menuBtn.addEventListener("click", () => openDrawer(dom.sidebar, dom.menuBtn));
  dom.infoBtn.addEventListener("click", () => openDrawer(dom.contextPanel, dom.infoBtn));
  dom.closePanel.addEventListener("click", closeDrawers);
  dom.scrim.addEventListener("click", () => {
    state.drawerTrigger = null;
    closeDrawers();
  });

  dom.themeBtn.addEventListener("click", (event) => {
    event.stopPropagation();
    toggleThemeMenu();
  });
  dom.themeMenu.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-theme]");
    if (!button) return;
    applyTheme(button.dataset.theme);
    toggleThemeMenu(false);
    dom.themeBtn.focus();
  });
  document.addEventListener("click", (event) => {
    if (dom.themeMenu.hidden) return;
    if (!event.target.closest(".theme-wrap")) toggleThemeMenu(false);
  });
  document.addEventListener("click", (event) => {
    if (dom.modelMenu.hidden) return;
    if (!event.target.closest(".model-picker")) closeModelMenu();
  });

  dom.sidebarToggle.addEventListener("click", toggleLeftPanel);
  dom.contextToggle.addEventListener("click", toggleRightPanel);
  dom.restoreLeft.addEventListener("click", toggleLeftPanel);
  dom.restoreRight.addEventListener("click", toggleRightPanel);
  dom.modelTrigger.addEventListener("click", (event) => {
    // 鼠标展开不抢焦点，避免出现键盘 focus 描边；键盘 Enter/Space 展开时聚焦当前项。
    toggleModelMenu(undefined, event.detail === 0);
  });
  dom.modelMenu.addEventListener("click", (event) => {
    const option = event.target.closest("[data-model]");
    if (option) chooseModel(option.dataset.model);
  });

  dom.retryConnect.addEventListener("click", async () => {
    dom.retryConnect.disabled = true;
    await checkHealth();
    await reloadSession();
    if (!state.sessionId) {
      try {
        await ensureSession();
      } catch (err) {
        showFatal(err);
      }
    }
    dom.retryConnect.disabled = false;
  });

  dom.chatMain.addEventListener("scroll", () => {
    state.sticks = nearBottom();
  });

  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    if (!dom.themeMenu.hidden) {
      toggleThemeMenu(false);
      dom.themeBtn.focus();
    }
    if (!dom.modelMenu.hidden) {
      closeModelMenu();
      dom.modelTrigger.focus();
    }
    closeDrawers();
  });

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && state.busy) {
      stopPolling();
      pollTick();
    }
  });

  window.addEventListener("online", () => checkHealth());
  window.addEventListener("offline", markOffline);
}

init();