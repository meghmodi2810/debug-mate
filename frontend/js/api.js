/**
 * Centralized API service layer for CodeSentry AI.
 * Communicates strictly with FastAPI endpoints; never handles or stores raw API keys.
 */

const API_BASE = "/api/v1";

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
  const res = await fetch(`${API_BASE}${path}`, options);
  if (!res.ok) {
    const msg = await parseErrorMessage(res);
    const err = new Error(msg);
    err.status = res.status;
    throw err;
  }
  return res.json();
}

export const api = {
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
        max_files: Number(maxFiles) || 15,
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

  /**
   * Subscribe to real backend Server-Sent Events for a scan job,
   * falling back automatically to fast HTTP polling if EventSource disconnects.
   */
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
            error: err.message || "Lost connection while tracking analysis job.",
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
          // Ignore malformed SSE chunk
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
