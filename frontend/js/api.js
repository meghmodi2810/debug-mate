/**
 * Debug Mate API client layer.
 * Routes all requests cleanly through FastAPI /api/v1 without touching secret credentials.
 */

const API_BASE = "/api/v1";
let guestModeHeader = false;

export function setApiGuestMode(isGuest) {
  guestModeHeader = Boolean(isGuest);
}

function buildHeaders(extra = {}) {
  const headers = { ...extra };
  if (guestModeHeader) {
    headers["X-DebugMate-Guest"] = "1";
  }
  return headers;
}

async function parseErrorMessage(response) {
  try {
    const data = await response.json();
    if (typeof data?.detail === "string") return data.detail;
    if (Array.isArray(data?.detail)) {
      return data.detail.map((d) => d.msg || JSON.stringify(d)).join("; ");
    }
    return JSON.stringify(data);
  } catch {
    return response.statusText || `HTTP ${response.status}`;
  }
}

async function apiJson(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, {
    credentials: "same-origin",
    ...options,
    headers: buildHeaders(options.headers || {}),
  });
  if (!res.ok) {
    const msg = await parseErrorMessage(res);
    const err = new Error(msg);
    err.status = res.status;
    throw err;
  }
  return res.json();
}

export const api = {
  fetchAuthMe() {
    return apiJson("/auth/me");
  },

  register({ username, email, password }) {
    return apiJson("/auth/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, email, password }),
    });
  },

  login({ identifier, password }) {
    return apiJson("/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ identifier, password }),
    });
  },

  enterGuestMode() {
    return apiJson("/auth/guest", { method: "POST" });
  },

  logout() {
    return apiJson("/auth/logout", { method: "POST" });
  },

  fetchHistory(search = "") {
    const params = new URLSearchParams({ limit: "100" });
    if (search.trim()) params.set("search", search.trim());
    return apiJson(`/history?${params.toString()}`);
  },

  fetchAnalysis(analysisId) {
    return apiJson(`/analysis/${encodeURIComponent(analysisId)}`);
  },

  renameAnalysis(analysisId, title) {
    return apiJson(`/analysis/${encodeURIComponent(analysisId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title }),
    });
  },

  deleteAnalysis(analysisId) {
    return apiJson(`/analysis/${encodeURIComponent(analysisId)}`, {
      method: "DELETE",
    });
  },

  sendFollowUpQuestion(analysisId, question) {
    return apiJson(`/analysis/${encodeURIComponent(analysisId)}/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
    });
  },

  startRepositoryJob({ repositoryUrl, mode, maxFiles }) {
    return apiJson("/analyze/jobs/repository", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        repository_url: repositoryUrl,
        mode,
        max_files: Number(maxFiles) || 10,
      }),
    });
  },

  startFilesJob({ files, mode }) {
    const form = new FormData();
    files.forEach((file) => form.append("files", file));
    form.append("mode", mode);
    return apiJson("/analyze/jobs/file", {
      method: "POST",
      body: form,
    });
  },

  startCodeJob({ code, filename, mode }) {
    return apiJson("/analyze/jobs/code", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        code,
        filename,
        language: "python",
        mode,
      }),
    });
  },

  pollJob(jobId) {
    return apiJson(`/analyze/jobs/${encodeURIComponent(jobId)}`);
  },

  watchJob(jobId, onUpdate) {
    let closed = false;
    let pollTimer = null;
    let es = null;

    const cleanup = () => {
      closed = true;
      if (es) {
        es.close();
        es = null;
      }
      if (pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
      }
    };

    const startPolling = () => {
      if (closed || pollTimer) return;
      const tick = async () => {
        if (closed) return;
        try {
          const snapshot = await api.pollJob(jobId);
          onUpdate(snapshot);
          if (snapshot.status === "completed" || snapshot.status === "failed") {
            cleanup();
          }
        } catch (err) {
          onUpdate({
            job_id: jobId,
            status: "failed",
            error: err.message || "Lost connection to Debug Mate analysis job.",
            steps: [],
          });
          cleanup();
        }
      };
      tick();
      pollTimer = setInterval(tick, 900);
    };

    if (typeof EventSource !== "undefined") {
      es = new EventSource(`${API_BASE}/analyze/jobs/${encodeURIComponent(jobId)}/stream`);
      es.addEventListener("step", (event) => {
        if (closed) return;
        try {
          const snapshot = JSON.parse(event.data);
          onUpdate(snapshot);
          if (snapshot.status === "completed" || snapshot.status === "failed") {
            cleanup();
          }
        } catch {
          // Ignore malformed frame
        }
      });
      es.onerror = () => {
        if (closed) return;
        if (es) {
          es.close();
          es = null;
        }
        startPolling();
      };
    } else {
      startPolling();
    }

    return cleanup;
  },

  getReportDownloadUrl(analysisId) {
    return `${API_BASE}/reports/${encodeURIComponent(analysisId)}`;
  },

  async downloadEphemeralPdf(detail) {
    const res = await fetch(`${API_BASE}/reports/export`, {
      method: "POST",
      credentials: "same-origin",
      headers: buildHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(detail),
    });
    if (!res.ok) {
      throw new Error(await parseErrorMessage(res));
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `debug-mate-report-${(detail.analysis_id || "guest").slice(0, 8)}.pdf`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  },

  fetchSettings() {
    return apiJson("/settings");
  },

  updateSettings(payload) {
    return apiJson("/settings", {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
  },
};
