// api.js：fetch 封装、封套解包、错误类型与会话 ID 存取。
const API_BASE = "/api";
const SESSION_KEY = "studyagent_session_id";
const DEFAULT_TIMEOUT = 20 * 60 * 1000; // 与设计文档一致：前端最多等 20 分钟

export class ApiError extends Error {
  constructor(code, message, status = 0, field = null) {
    super(message || code);
    this.name = "ApiError";
    this.code = code;
    this.status = status;
    this.field = field;
  }
}

export function getStoredSession() {
  try {
    return sessionStorage.getItem(SESSION_KEY);
  } catch {
    return null;
  }
}

export function storeSession(id) {
  try {
    sessionStorage.setItem(SESSION_KEY, id);
  } catch {
    /* 隐私模式下可能不可用，忽略即可 */
  }
}

export function clearStoredSession() {
  try {
    sessionStorage.removeItem(SESSION_KEY);
  } catch {
    /* ignore */
  }
}

async function request(path, { method = "GET", body, sessionId, timeoutMs = DEFAULT_TIMEOUT } = {}) {
  const headers = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (sessionId) headers["X-Session-Id"] = sessionId;

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  let response;
  try {
    response = await fetch(API_BASE + path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: controller.signal,
      credentials: "omit",
      cache: "no-store",
    });
  } catch (err) {
    clearTimeout(timer);
    if (err && err.name === "AbortError") {
      throw new ApiError("E_TIMEOUT", "等待超时，请刷新会话查看结果", 0);
    }
    throw new ApiError("E_NETWORK", "无法连接本地服务，请确认 StudyAgent 仍在运行", 0);
  }
  clearTimeout(timer);

  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }

  if (!response.ok || !payload || payload.ok === false) {
    const error = (payload && payload.error) || {};
    throw new ApiError(
      error.code || `E_HTTP_${response.status}`,
      error.message || `请求失败（HTTP ${response.status}）`,
      response.status,
      error.field || null,
    );
  }
  return payload.data;
}

async function uploadAttachment(sessionId, file) {
  const form = new FormData();
  form.append("file", file, file.name || "attachment");
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 60000);
  let response;
  try {
    response = await fetch(API_BASE + `/sessions/${encodeURIComponent(sessionId)}/attachments`, {
      method: "POST",
      headers: { "X-Session-Id": sessionId },
      body: form,
      signal: controller.signal,
      credentials: "omit",
      cache: "no-store",
    });
  } catch (err) {
    clearTimeout(timer);
    if (err && err.name === "AbortError") {
      throw new ApiError("E_TIMEOUT", "上传超时，请重试", 0);
    }
    throw new ApiError("E_NETWORK", "无法连接本地服务，请确认 StudyAgent 仍在运行", 0);
  }
  clearTimeout(timer);
  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok || !payload || payload.ok === false) {
    const error = (payload && payload.error) || {};
    throw new ApiError(
      error.code || `E_HTTP_${response.status}`,
      error.message || `上传失败（HTTP ${response.status}）`,
      response.status,
      error.field || null,
    );
  }
  return payload.data;
}

export const api = {
  health: () => request("/health"),
  tools: () => request("/tools"),
  models: () => request("/models", { timeoutMs: 8000 }),
  history: (limit = 8) => request(`/history?limit=${encodeURIComponent(limit)}`),
  historySession: (historyId) =>
    request(`/history/sessions/${encodeURIComponent(historyId)}`),
  overviewTasks: (status = "open") =>
    request(`/overview/tasks?status=${encodeURIComponent(status)}`),
  overviewAssignments: () => request("/overview/assignments"),
  createSession: () => request("/sessions", { method: "POST" }),
  getSession: (sid) => request(`/sessions/${encodeURIComponent(sid)}`, { sessionId: sid }),
  setModel: (sid, model) =>
    request(`/sessions/${encodeURIComponent(sid)}/model`, {
      method: "POST",
      sessionId: sid,
      body: { model },
    }),
  getState: (sid) => request(`/sessions/${encodeURIComponent(sid)}/state`, { sessionId: sid }),
  imageCapability: (sid) =>
    request(`/sessions/${encodeURIComponent(sid)}/capability`, { sessionId: sid }),
  sendMessage: (sid, text, attachmentIds = [], largeTextAckIds = []) =>
    request(`/sessions/${encodeURIComponent(sid)}/messages`, {
      method: "POST",
      sessionId: sid,
      body: {
        text,
        attachment_ids: attachmentIds,
        large_text_ack_ids: largeTextAckIds,
      },
    }),
  uploadAttachment: (sid, file) => uploadAttachment(sid, file),
  deleteAttachment: (sid, attachmentId) =>
    request(
      `/sessions/${encodeURIComponent(sid)}/attachments/${encodeURIComponent(attachmentId)}`,
      { method: "DELETE", sessionId: sid },
    ),
  confirm: (sid, planId, planHash) =>
    request(`/sessions/${encodeURIComponent(sid)}/plans/${encodeURIComponent(planId)}/confirm`, {
      method: "POST",
      sessionId: sid,
      body: planHash ? { plan_hash: planHash } : {},
    }),
  reject: (sid, planId, reason) =>
    request(`/sessions/${encodeURIComponent(sid)}/plans/${encodeURIComponent(planId)}/reject`, {
      method: "POST",
      sessionId: sid,
      body: reason ? { reason } : {},
    }),
  reset: (sid) => request(`/sessions/${encodeURIComponent(sid)}/reset`, { method: "POST", sessionId: sid }),
};