/**
 * CodeSentry AI — ChatGPT-Inspired Application Controller
 * Connects sidebar history, welcome composers (GitHub/Files+ZIP/Code Editor),
 * real backend SSE step streaming, inline reports, charts, follow-up Q&A, and Settings.
 */

import { api } from "/js/api.js";
import { escapeHtml, formatBytes, getDateBucket, highlightPython, renderMarkdown } from "/js/highlight.js";
import { destroyReportCharts, mountInChatReport } from "/js/report.js";

const SAMPLE_PYTHON = `import sqlite3
import subprocess

def run_user_lookup(user_id, cmd):
    conn = sqlite3.connect("users.db")
    cur = conn.cursor()
    # Vulnerability: SQL injection via string formatting
    cur.execute(f"SELECT name, role FROM users WHERE id = '{user_id}'")
    rows = cur.fetchall()
    if cmd:
        subprocess.run(cmd, shell=True)
    total = 0
    for r in rows:
        for ch in str(r):
            total += len(ch)
    return rows, total
`;

const state = {
  theme: localStorage.getItem("cs_theme") || "dark",
  defaultMode: localStorage.getItem("cs_default_mode") || "ai",
  selectedMode: localStorage.getItem("cs_default_mode") || "ai",
  selectedFiles: [],
  historyItems: [],
  activeAnalysisId: null,
  activeDetail: null,
  stopJobWatcher: null,
  lastSubmissionPayload: null, // Used for Retry failed analysis
  renameTargetId: null,
  deleteTargetId: null,
};

// DOM References
const el = {
  shell: document.getElementById("appShell"),
  backdrop: document.getElementById("sidebarBackdrop"),
  collapseSidebarBtn: document.getElementById("collapseSidebarBtn"),
  openSidebarBtn: document.getElementById("openSidebarBtn"),
  newAnalysisBtn: document.getElementById("newAnalysisBtn"),
  historySearchInput: document.getElementById("historySearchInput"),
  historyGroups: document.getElementById("historyGroups"),
  openSettingsBtn: document.getElementById("openSettingsBtn"),
  sidebarProviderDot: document.getElementById("sidebarProviderDot"),
  sidebarProviderText: document.getElementById("sidebarProviderText"),
  topbarTitle: document.getElementById("topbarTitle"),
  topbarMetaPill: document.getElementById("topbarMetaPill"),
  themeQuickToggleBtn: document.getElementById("themeQuickToggleBtn"),
  themeIconSun: document.getElementById("themeIconSun"),
  themeIconMoon: document.getElementById("themeIconMoon"),
  scrollCanvas: document.getElementById("scrollCanvas"),
  welcomeScreen: document.getElementById("welcomeScreen"),
  conversationThread: document.getElementById("conversationThread"),
  followupDock: document.getElementById("followupDock"),
  followupForm: document.getElementById("followupForm"),
  followupInput: document.getElementById("followupInput"),
  followupSendBtn: document.getElementById("followupSendBtn"),

  // Method 1: GitHub
  repoSubmitForm: document.getElementById("repoSubmitForm"),
  repoUrlInput: document.getElementById("repoUrlInput"),
  repoMaxFiles: document.getElementById("repoMaxFiles"),
  analyzeRepoBtn: document.getElementById("analyzeRepoBtn"),
  repoValidationMsg: document.getElementById("repoValidationMsg"),

  // Method 2 & 3 Tabs + Controls
  tabUploadBtn: document.getElementById("tabUploadBtn"),
  tabPasteBtn: document.getElementById("tabPasteBtn"),
  panelUpload: document.getElementById("panelUpload"),
  panelPaste: document.getElementById("panelPaste"),
  filePickerInput: document.getElementById("filePickerInput"),
  fileDropzone: document.getElementById("fileDropzone"),
  selectedFilesList: document.getElementById("selectedFilesList"),
  uploadErrorMsg: document.getElementById("uploadErrorMsg"),
  analyzeFilesBtn: document.getElementById("analyzeFilesBtn"),

  pasteFilenameInput: document.getElementById("pasteFilenameInput"),
  codeTextarea: document.getElementById("codeTextarea"),
  editorHighlight: document.getElementById("editorHighlight"),
  editorGutter: document.getElementById("editorGutter"),
  loadSampleBtn: document.getElementById("loadSampleBtn"),
  clearCodeBtn: document.getElementById("clearCodeBtn"),
  pasteErrorMsg: document.getElementById("pasteErrorMsg"),
  analyzeCodeBtn: document.getElementById("analyzeCodeBtn"),

  // Settings Modal controls
  settingThemeSelect: document.getElementById("settingThemeSelect"),
  settingDefaultMode: document.getElementById("settingDefaultMode"),
  settingPrimaryLlm: document.getElementById("settingPrimaryLlm"),
  settingRedactSource: document.getElementById("settingRedactSource"),
  settingLangsmithTracing: document.getElementById("settingLangsmithTracing"),
  settingsProviderList: document.getElementById("settingsProviderList"),
  settingsRuntimeInfo: document.getElementById("settingsRuntimeInfo"),
  settingsStatusBanner: document.getElementById("settingsStatusBanner"),
  saveSettingsBtn: document.getElementById("saveSettingsBtn"),

  // Rename & Delete Modals
  renameInput: document.getElementById("renameInput"),
  confirmRenameBtn: document.getElementById("confirmRenameBtn"),
  deleteTargetName: document.getElementById("deleteTargetName"),
  confirmDeleteBtn: document.getElementById("confirmDeleteBtn"),
};

// Bootstrap Modals
const settingsModal = new window.bootstrap.Modal(document.getElementById("settingsModal"));
const renameModal = new window.bootstrap.Modal(document.getElementById("renameModal"));
const deleteModal = new window.bootstrap.Modal(document.getElementById("deleteModal"));

/* ---------------- Theme & Layout ---------------- */

function applyTheme(theme) {
  const normalized = theme === "light" ? "light" : "dark";
  state.theme = normalized;
  localStorage.setItem("cs_theme", normalized);
  document.documentElement.setAttribute("data-theme", normalized);
  el.themeIconSun.classList.toggle("d-none", normalized === "light");
  el.themeIconMoon.classList.toggle("d-none", normalized === "dark");
  if (el.settingThemeSelect) el.settingThemeSelect.value = normalized;
  // Re-render open report so Chart.js label contrast updates cleanly
  if (state.activeDetail) {
    const host = document.getElementById("activeReportMount");
    if (host) mountInChatReport(host, state.activeDetail);
  }
}

function toggleSidebar(forceState) {
  if (typeof forceState === "boolean") {
    el.shell.classList.toggle("sidebar-collapsed", !forceState);
  } else {
    el.shell.classList.toggle("sidebar-collapsed");
  }
}

function closeMobileSidebarIfNarrow() {
  if (window.innerWidth <= 900) {
    toggleSidebar(false);
  }
}

function scrollToBottom() {
  el.scrollCanvas.scrollTo({ top: el.scrollCanvas.scrollHeight, behavior: "smooth" });
}

/* ---------------- Review Mode & Submission Tabs ---------------- */

function setReviewMode(mode) {
  state.selectedMode = mode === "quick" ? "quick" : "ai";
  document.querySelectorAll("[data-review-mode]").forEach((btn) => {
    btn.classList.toggle("active", btn.getAttribute("data-review-mode") === state.selectedMode);
  });
}

function switchSecondaryTab(tab) {
  const isUpload = tab === "upload";
  el.tabUploadBtn.classList.toggle("active", isUpload);
  el.tabPasteBtn.classList.toggle("active", !isUpload);
  el.tabUploadBtn.setAttribute("aria-selected", isUpload ? "true" : "false");
  el.tabPasteBtn.setAttribute("aria-selected", isUpload ? "false" : "true");
  el.panelUpload.classList.toggle("d-none", !isUpload);
  el.panelPaste.classList.toggle("d-none", isUpload);
}

/* ---------------- Line-Numbered Syntax Editor ---------------- */

function syncCodeEditor() {
  const text = el.codeTextarea.value || "";
  el.editorHighlight.innerHTML = highlightPython(text);
  const lines = Math.max(1, text.split("\n").length);
  el.editorGutter.innerHTML = Array.from({ length: lines }, (_, i) => `<div>${i + 1}</div>`).join("");
  el.editorHighlight.scrollTop = el.codeTextarea.scrollTop;
  el.editorHighlight.scrollLeft = el.codeTextarea.scrollLeft;
  el.editorGutter.scrollTop = el.codeTextarea.scrollTop;
}

/* ---------------- File / ZIP Upload Queue ---------------- */

function renderSelectedFiles() {
  el.uploadErrorMsg.classList.add("d-none");
  if (!state.selectedFiles.length) {
    el.selectedFilesList.classList.add("d-none");
    el.selectedFilesList.innerHTML = "";
    el.analyzeFilesBtn.disabled = true;
    return;
  }
  el.selectedFilesList.classList.remove("d-none");
  el.analyzeFilesBtn.disabled = false;
  el.selectedFilesList.innerHTML = state.selectedFiles
    .map(
      (file, idx) => `
      <div class="cs-file-chip">
        <div class="d-flex align-items-center gap-2 text-truncate">
          <span class="cs-origin-badge">${file.name.toLowerCase().endsWith(".zip") ? "ZIP" : "PY"}</span>
          <span class="text-truncate">${escapeHtml(file.name)}</span>
          <span class="small" style="color: var(--cs-text-muted);">${formatBytes(file.size)}</span>
        </div>
        <button type="button" class="cs-mini-action danger" data-remove-file="${idx}" aria-label="Remove file">✕</button>
      </div>`
    )
    .join("");

  el.selectedFilesList.querySelectorAll("[data-remove-file]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.getAttribute("data-remove-file"));
      state.selectedFiles.splice(idx, 1);
      renderSelectedFiles();
    });
  });
}

function addFilesToQueue(fileList) {
  const incoming = Array.from(fileList || []);
  const invalid = incoming.filter((f) => !/\.(py|zip)$/i.test(f.name));
  if (invalid.length) {
    el.uploadErrorMsg.textContent = `Unsupported file type: ${invalid.map((f) => f.name).join(", ")}. Upload .py or .zip files only.`;
    el.uploadErrorMsg.classList.remove("d-none");
    return;
  }
  for (const f of incoming) {
    if (!state.selectedFiles.some((existing) => existing.name === f.name && existing.size === f.size)) {
      state.selectedFiles.push(f);
    }
  }
  renderSelectedFiles();
}

/* ---------------- Sidebar History Rendering ---------------- */

function iconForSubmissionType(type) {
  if (type === "repository") {
    return `<svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M12 .5C5.65.5.5 5.65.5 12a11.5 11.5 0 0 0 7.86 10.91c.58.11.79-.25.79-.55v-2.16c-3.2.7-3.87-1.36-3.87-1.36-.52-1.33-1.28-1.69-1.28-1.69-1.05-.72.08-.7.08-.7 1.16.08 1.77 1.19 1.77 1.19 1.03 1.77 2.71 1.26 3.37.96.1-.75.4-1.26.73-1.55-2.55-.29-5.24-1.28-5.24-5.68 0-1.25.45-2.28 1.18-3.08-.12-.29-.51-1.46.11-3.05 0 0 .97-.31 3.17 1.18a11 11 0 0 1 5.78 0c2.2-1.49 3.17-1.18 3.17-1.18.62 1.59.23 2.76.11 3.05.74.8 1.18 1.83 1.18 3.08 0 4.41-2.69 5.39-5.25 5.67.41.36.78 1.06.78 2.14v3.18c0 .31.21.67.8.55A11.5 11.5 0 0 0 23.5 12C23.5 5.65 18.35.5 12 .5z"/></svg>`;
  }
  if (type === "zip" || type === "file") {
    return `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M13 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><polyline points="13 2 13 9 20 9"/></svg>`;
  }
  return `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/></svg>`;
}

async function refreshHistory() {
  try {
    const data = await api.fetchHistory(el.historySearchInput.value || "");
    state.historyItems = data.items || [];
    renderHistorySidebar();
  } catch (err) {
    el.historyGroups.innerHTML = `<div class="px-2 py-3 small text-danger">Failed to load history: ${escapeHtml(err.message)}</div>`;
  }
}

function renderHistorySidebar() {
  if (!state.historyItems.length) {
    el.historyGroups.innerHTML = `<div class="px-2 py-3 small" style="color: var(--cs-text-subtle);">No previous analyses yet.</div>`;
    return;
  }

  const order = ["Today", "Yesterday", "Previous 7 Days", "Older"];
  const buckets = new Map(order.map((k) => [k, []]));
  state.historyItems.forEach((item) => {
    const b = getDateBucket(item.created_at);
    buckets.get(b).push(item);
  });

  let html = "";
  order.forEach((groupName) => {
    const items = buckets.get(groupName);
    if (!items || !items.length) return;
    html += `<div class="cs-history-group-label">${groupName}</div>`;
    items.forEach((item) => {
      const displayTitle = item.title || item.filename;
      const isActive = item.analysis_id === state.activeAnalysisId;
      html += `
        <div class="cs-history-item ${isActive ? "active" : ""}" data-open-id="${escapeHtml(item.analysis_id)}">
          <span class="cs-history-icon">${iconForSubmissionType(item.submission_type)}</span>
          <span class="cs-history-title" title="${escapeHtml(displayTitle)}">${escapeHtml(displayTitle)}</span>
          <span class="cs-history-score">${Math.round(item.overall_score)}</span>
          <span class="cs-history-actions">
            <button type="button" class="cs-mini-action" data-rename-id="${escapeHtml(item.analysis_id)}" data-rename-title="${escapeHtml(displayTitle)}" title="Rename">✎</button>
            <button type="button" class="cs-mini-action danger" data-delete-id="${escapeHtml(item.analysis_id)}" data-delete-title="${escapeHtml(displayTitle)}" title="Delete">✕</button>
          </span>
        </div>`;
    });
  });

  el.historyGroups.innerHTML = html;

  el.historyGroups.querySelectorAll("[data-open-id]").forEach((row) => {
    row.addEventListener("click", (e) => {
      if (e.target.closest("[data-rename-id]") || e.target.closest("[data-delete-id]")) return;
      const id = row.getAttribute("data-open-id");
      loadConversation(id);
      closeMobileSidebarIfNarrow();
    });
  });

  el.historyGroups.querySelectorAll("[data-rename-id]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      state.renameTargetId = btn.getAttribute("data-rename-id");
      el.renameInput.value = btn.getAttribute("data-rename-title") || "";
      renameModal.show();
    });
  });

  el.historyGroups.querySelectorAll("[data-delete-id]").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      state.deleteTargetId = btn.getAttribute("data-delete-id");
      el.deleteTargetName.textContent = btn.getAttribute("data-delete-title") || "this analysis";
      deleteModal.show();
    });
  });
}

/* ---------------- View Switching & Conversation Rendering ---------------- */

function resetToWelcome() {
  if (state.stopJobWatcher) {
    state.stopJobWatcher();
    state.stopJobWatcher = null;
  }
  destroyReportCharts();
  state.activeAnalysisId = null;
  state.activeDetail = null;
  el.topbarTitle.textContent = "New Analysis";
  el.topbarMetaPill.classList.add("d-none");
  el.welcomeScreen.classList.remove("d-none");
  el.conversationThread.classList.add("d-none");
  el.conversationThread.innerHTML = "";
  el.followupDock.classList.add("d-none");
  renderHistorySidebar();
  window.history.replaceState({}, "", "/");
}

function buildUserContextHtml(title, metaLabel, previewCodeOrFiles) {
  const previewBlock = previewCodeOrFiles
    ? `<details class="mt-2">
         <summary class="small" style="cursor:pointer; color: var(--cs-text-muted);">Submitted input context</summary>
         <div class="cs-code-block mt-1"><pre><code>${escapeHtml(previewCodeOrFiles)}</code></pre></div>
       </details>`
    : "";
  return `
    <div class="cs-msg cs-msg-user">
      <div class="cs-user-bubble">
        <div class="d-flex align-items-center gap-2 flex-wrap">
          <span class="cs-origin-badge">${escapeHtml(metaLabel)}</span>
          <strong>${escapeHtml(title)}</strong>
        </div>
        ${previewBlock}
      </div>
    </div>`;
}

function assistantAvatarHtml() {
  return `
    <div class="cs-avatar" aria-hidden="true">
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2">
        <path d="M12 2L4 5v6.09c0 5.05 3.41 9.76 8 10.91 4.59-1.15 8-5.86 8-10.91V5l-8-3z"/>
      </svg>
    </div>`;
}

function renderFollowupMessages(messages) {
  const chatTurns = (messages || []).filter((m) => m.message_kind === "chat");
  return chatTurns
    .map((m) => {
      if (m.role === "user") {
        return `
          <div class="cs-msg cs-msg-user">
            <div class="cs-user-bubble">${escapeHtml(m.content)}</div>
          </div>`;
      }
      return `
        <div class="cs-msg cs-msg-assistant">
          <div class="cs-assistant-row">
            ${assistantAvatarHtml()}
            <div class="cs-assistant-body">
              <div class="d-flex justify-content-end mb-1">
                <button type="button" class="cs-btn-secondary btn-sm cs-copy-code-btn" data-copy-text="${escapeHtml(m.content)}" style="padding:3px 9px;font-size:11.5px;">Copy response</button>
              </div>
              <div>${renderMarkdown(m.content)}</div>
            </div>
          </div>
        </div>`;
    })
    .join("");
}

async function loadConversation(analysisId) {
  if (!analysisId) return;
  if (state.stopJobWatcher) {
    state.stopJobWatcher();
    state.stopJobWatcher = null;
  }
  destroyReportCharts();

  el.welcomeScreen.classList.add("d-none");
  el.conversationThread.classList.remove("d-none");
  el.conversationThread.innerHTML = `<div class="py-5 text-center small" style="color:var(--cs-text-muted);">Loading conversation...</div>`;

  try {
    const detail = await api.fetchAnalysis(analysisId);
    state.activeAnalysisId = detail.analysis_id;
    state.activeDetail = detail;

    const displayTitle = detail.title || detail.filename;
    el.topbarTitle.textContent = displayTitle;
    el.topbarMetaPill.textContent = `${detail.overall_score}/100`;
    el.topbarMetaPill.classList.remove("d-none");

    const modeBadge = `${(detail.submission_type || "code").toUpperCase()} • ${detail.used_ai ? "AI Review" : "Static Check"}`;
    const introMsg = detail.used_ai
      ? "Analysis complete. Here is the full multi-agent CodeSentry review report grounded in static scanners, RAG references, and supervisor verification."
      : "Quick static and ML check complete. Here are the verified findings and quality metrics.";

    el.conversationThread.innerHTML = `
      ${buildUserContextHtml(displayTitle, modeBadge, detail.input_preview || "")}
      <div class="cs-msg cs-msg-assistant">
        <div class="cs-assistant-row">
          ${assistantAvatarHtml()}
          <div class="cs-assistant-body">
            <p class="mb-2">${escapeHtml(introMsg)}</p>
            <div id="activeReportMount"></div>
          </div>
        </div>
      </div>
      <div id="followupThreadHost" class="d-flex flex-column gap-4">
        ${renderFollowupMessages(detail.messages)}
      </div>
    `;

    const reportMount = document.getElementById("activeReportMount");
    mountInChatReport(reportMount, detail);
    el.followupDock.classList.remove("d-none");
    renderHistorySidebar();
    window.history.replaceState({}, "", `/?analysis=${encodeURIComponent(analysisId)}`);
    scrollToBottom();
  } catch (err) {
    el.conversationThread.innerHTML = `
      <div class="cs-progress-card border-danger">
        <div class="fw-semibold text-danger mb-1">Could not open analysis</div>
        <div class="small mb-2">${escapeHtml(err.message)}</div>
        <button type="button" class="cs-btn-secondary" id="backToWelcomeBtn">Back to New Analysis</button>
      </div>`;
    document.getElementById("backToWelcomeBtn")?.addEventListener("click", resetToWelcome);
  }
}

/* ---------------- Live Job Execution & Real Streaming Progress ---------------- */

function renderLiveSteps(steps) {
  return (steps || [])
    .map((s) => {
      const logsHtml = (s.logs || []).length
        ? `<ul class="cs-step-logs">${s.logs.map((l) => `<li>${escapeHtml(l)}</li>`).join("")}</ul>`
        : "";
      const dur = s.duration_ms > 0 ? `${(s.duration_ms / 1000).toFixed(1)}s` : s.status;
      return `
        <div class="cs-step-row">
          <div class="d-flex gap-2 align-items-start">
            <span class="cs-step-dot ${escapeHtml(s.status)}"></span>
            <div>
              <div class="fw-semibold">${escapeHtml(s.name)}</div>
              <div class="small" style="color: var(--cs-text-subtle);">${escapeHtml(s.description)}</div>
              ${logsHtml}
            </div>
          </div>
          <span class="cs-origin-badge">${escapeHtml(dur)}</span>
        </div>`;
    })
    .join("");
}

async function launchTrackedJob({ label, badgeLabel, previewText, launcher }) {
  if (state.stopJobWatcher) {
    state.stopJobWatcher();
    state.stopJobWatcher = null;
  }
  destroyReportCharts();
  state.activeAnalysisId = null;
  state.activeDetail = null;
  state.lastSubmissionPayload = { label, badgeLabel, previewText, launcher };

  el.topbarTitle.textContent = label;
  el.topbarMetaPill.textContent = "Analyzing...";
  el.topbarMetaPill.classList.remove("d-none");
  el.welcomeScreen.classList.add("d-none");
  el.followupDock.classList.add("d-none");
  el.conversationThread.classList.remove("d-none");

  el.conversationThread.innerHTML = `
    ${buildUserContextHtml(label, badgeLabel, previewText)}
    <div class="cs-msg cs-msg-assistant">
      <div class="cs-assistant-row">
        ${assistantAvatarHtml()}
        <div class="cs-assistant-body">
          <p class="mb-2" id="liveIntroText">Starting real-time inspection pipeline for <strong>${escapeHtml(label)}</strong>...</p>
          <div id="liveProgressCard" class="cs-progress-card">
            <div class="d-flex justify-content-between align-items-center mb-2">
              <strong class="small">Live Pipeline Execution</strong>
              <span id="liveElapsedBadge" class="cs-origin-badge">0.0s</span>
            </div>
            <div id="liveStepsHost" class="small" style="color:var(--cs-text-muted);">Connecting to workflow stream...</div>
            <div id="liveFailureActions" class="d-none mt-3 pt-2 border-top" style="border-color: var(--cs-border) !important;">
              <div id="liveErrorDetail" class="small text-danger mb-2"></div>
              <div class="d-flex gap-2">
                <button type="button" id="retryAnalysisBtn" class="cs-btn-primary">Retry Analysis</button>
                <button type="button" id="cancelBackBtn" class="cs-btn-secondary">Back to New Analysis</button>
              </div>
            </div>
          </div>
          <div id="liveReportHost"></div>
        </div>
      </div>
    </div>
  `;
  scrollToBottom();

  try {
    const { job_id } = await launcher();
    state.stopJobWatcher = api.watchJob(job_id, async (snapshot) => {
      const elapsedEl = document.getElementById("liveElapsedBadge");
      const stepsHost = document.getElementById("liveStepsHost");
      if (elapsedEl && typeof snapshot.elapsed_ms === "number") {
        elapsedEl.textContent = `${(snapshot.elapsed_ms / 1000).toFixed(1)}s`;
      }
      if (stepsHost && Array.isArray(snapshot.steps)) {
        stepsHost.innerHTML = renderLiveSteps(snapshot.steps);
      }

      if (snapshot.status === "completed" && snapshot.analysis_id) {
        await refreshHistory();
        await loadConversation(snapshot.analysis_id);
      } else if (snapshot.status === "failed") {
        el.topbarMetaPill.textContent = "Failed";
        document.getElementById("liveIntroText").textContent = "The analysis could not be completed.";
        const failBox = document.getElementById("liveFailureActions");
        const errDetail = document.getElementById("liveErrorDetail");
        if (errDetail) errDetail.textContent = snapshot.error || "Analysis pipeline failed.";
        if (failBox) failBox.classList.remove("d-none");
        document.getElementById("retryAnalysisBtn")?.addEventListener("click", () => {
          if (state.lastSubmissionPayload) launchTrackedJob(state.lastSubmissionPayload);
        });
        document.getElementById("cancelBackBtn")?.addEventListener("click", resetToWelcome);
      }
    });
  } catch (err) {
    el.topbarMetaPill.textContent = "Validation Error";
    const failBox = document.getElementById("liveFailureActions");
    const errDetail = document.getElementById("liveErrorDetail");
    const stepsHost = document.getElementById("liveStepsHost");
    if (stepsHost) stepsHost.innerHTML = "";
    if (errDetail) errDetail.textContent = err.message || "Request rejected before execution.";
    if (failBox) failBox.classList.remove("d-none");
    document.getElementById("retryAnalysisBtn")?.addEventListener("click", () => {
      if (state.lastSubmissionPayload) launchTrackedJob(state.lastSubmissionPayload);
    });
    document.getElementById("cancelBackBtn")?.addEventListener("click", resetToWelcome);
  }
}

/* ---------------- Submissions ---------------- */

el.repoSubmitForm.addEventListener("submit", (e) => {
  e.preventDefault();
  el.repoValidationMsg.classList.add("d-none");
  const url = (el.repoUrlInput.value || "").trim();
  if (!/^https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+/i.test(url)) {
    el.repoValidationMsg.textContent = "Enter a valid public GitHub repository URL (e.g. https://github.com/owner/repo).";
    el.repoValidationMsg.classList.remove("d-none");
    return;
  }
  const maxFiles = el.repoMaxFiles.value;
  launchTrackedJob({
    label: url.replace(/^https?:\/\/github\.com\//i, "").replace(/\.git$/i, ""),
    badgeLabel: `REPOSITORY • ${state.selectedMode.toUpperCase()}`,
    previewText: `Repository URL: ${url}\nMax inspected Python files: ${maxFiles}`,
    launcher: () =>
      api.startRepositoryJob({
        repositoryUrl: url,
        mode: state.selectedMode,
        maxFiles,
      }),
  });
});

el.analyzeFilesBtn.addEventListener("click", () => {
  if (!state.selectedFiles.length) return;
  const files = [...state.selectedFiles];
  const label = files.length === 1 ? files[0].name : `${files[0].name} (+${files.length - 1} files)`;
  const isZip = files.some((f) => f.name.toLowerCase().endsWith(".zip"));
  const preview = files.map((f) => `- ${f.name} (${formatBytes(f.size)})`).join("\n");
  launchTrackedJob({
    label,
    badgeLabel: `${isZip ? "ZIP ARCHIVE" : "FILES"} • ${state.selectedMode.toUpperCase()}`,
    previewText: preview,
    launcher: () => api.startFilesJob({ files, mode: state.selectedMode }),
  });
});

el.analyzeCodeBtn.addEventListener("click", () => {
  el.pasteErrorMsg.classList.add("d-none");
  const code = el.codeTextarea.value || "";
  const filename = (el.pasteFilenameInput.value || "").trim() || "review_snippet.py";
  if (!code.trim()) {
    el.pasteErrorMsg.textContent = "Paste Python code before starting an analysis.";
    el.pasteErrorMsg.classList.remove("d-none");
    return;
  }
  const preview = code.split("\n").slice(0, 14).join("\n").slice(0, 700);
  launchTrackedJob({
    label: filename,
    badgeLabel: `CODE • ${state.selectedMode.toUpperCase()}`,
    previewText: preview,
    launcher: () => api.startCodeJob({ code, filename, mode: state.selectedMode }),
  });
});

/* ---------------- Contextual Follow-up Q&A ---------------- */

async function submitFollowUp(questionText) {
  const question = (questionText || "").trim();
  if (!question || !state.activeAnalysisId) return;

  const host = document.getElementById("followupThreadHost");
  if (!host) return;

  el.followupInput.value = "";
  el.followupInput.disabled = true;
  el.followupSendBtn.disabled = true;

  const tempId = `pending_${Date.now()}`;
  host.insertAdjacentHTML(
    "beforeend",
    `
    <div class="cs-msg cs-msg-user">
      <div class="cs-user-bubble">${escapeHtml(question)}</div>
    </div>
    <div id="${tempId}" class="cs-msg cs-msg-assistant">
      <div class="cs-assistant-row">
        ${assistantAvatarHtml()}
        <div class="cs-assistant-body">
          <div class="cs-typing" aria-label="Thinking"><span></span><span></span><span></span></div>
        </div>
      </div>
    </div>`
  );
  scrollToBottom();

  try {
    const resp = await api.sendFollowUpQuestion(state.activeAnalysisId, question);
    const pendingEl = document.getElementById(tempId);
    if (pendingEl) {
      pendingEl.innerHTML = `
        <div class="cs-assistant-row">
          ${assistantAvatarHtml()}
          <div class="cs-assistant-body">
            <div class="d-flex justify-content-between align-items-center mb-1">
              <span class="small" style="color:var(--cs-text-subtle);">${escapeHtml(resp.provider)} • ${escapeHtml(resp.model)}</span>
              <button type="button" class="cs-btn-secondary btn-sm cs-copy-code-btn" data-copy-text="${escapeHtml(resp.assistant_message.content)}" style="padding:3px 9px;font-size:11.5px;">Copy response</button>
            </div>
            <div>${renderMarkdown(resp.assistant_message.content)}</div>
          </div>
        </div>`;
    }
  } catch (err) {
    const pendingEl = document.getElementById(tempId);
    if (pendingEl) {
      pendingEl.innerHTML = `
        <div class="cs-assistant-row">
          ${assistantAvatarHtml()}
          <div class="cs-assistant-body">
            <div class="cs-progress-card border-danger mb-0">
              <div class="small fw-semibold text-danger">Unable to answer follow-up</div>
              <div class="small mt-1">${escapeHtml(err.message)}</div>
            </div>
          </div>
        </div>`;
    }
  } finally {
    el.followupInput.disabled = false;
    el.followupSendBtn.disabled = false;
    el.followupInput.focus();
    scrollToBottom();
  }
}

el.followupForm.addEventListener("submit", (e) => {
  e.preventDefault();
  submitFollowUp(el.followupInput.value);
});

el.followupInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    submitFollowUp(el.followupInput.value);
  }
});

document.querySelectorAll("[data-prompt]").forEach((chip) => {
  chip.addEventListener("click", () => submitFollowUp(chip.getAttribute("data-prompt")));
});

/* ---------------- Settings Modal ---------------- */

async function loadSettingsView() {
  el.settingsStatusBanner.classList.add("d-none");
  el.settingThemeSelect.value = state.theme;
  el.settingDefaultMode.value = state.defaultMode;
  try {
    const cfg = await api.fetchSettings();
    el.settingPrimaryLlm.value = cfg.default_primary_llm || "gemini";
    el.settingRedactSource.checked = Boolean(cfg.redact_source_in_traces);
    el.settingLangsmithTracing.checked = Boolean(cfg.langsmith_tracing);

    const anyConfigured = (cfg.providers || []).some((p) => p.configured);
    el.sidebarProviderDot.classList.toggle("warn", !anyConfigured);
    const activeProvider = (cfg.providers || []).find((p) => p.provider === cfg.default_primary_llm);
    el.sidebarProviderText.textContent = activeProvider?.configured
      ? `${cfg.default_primary_llm}`
      : "No LLM";

    el.settingsProviderList.innerHTML = (cfg.providers || [])
      .map(
        (p) => `
        <div class="d-flex align-items-center justify-content-between p-2 rounded" style="background: var(--cs-bg); border: 1px solid var(--cs-border);">
          <div>
            <strong class="text-uppercase">${escapeHtml(p.provider)}</strong>
            <span class="ms-2" style="color: var(--cs-text-muted);">Primary: <code>${escapeHtml(p.primary_model)}</code> • Fast: <code>${escapeHtml(p.fast_model)}</code></span>
          </div>
          <span class="cs-sev-badge ${p.configured ? "cs-origin-tool" : "cs-sev-medium"}">
            ${p.configured ? "Configured (.env)" : "Not Configured"}
          </span>
        </div>`
      )
      .join("");

    el.settingsRuntimeInfo.textContent = `Database: ${cfg.database_backend} • MLflow Model: ${cfg.mlflow_model_name} (${cfg.mlflow_model_version}) • Env: ${cfg.environment}`;
  } catch (err) {
    el.settingsStatusBanner.textContent = `Could not load backend settings: ${err.message}`;
    el.settingsStatusBanner.className = "small text-danger";
  }
}

el.saveSettingsBtn.addEventListener("click", async () => {
  applyTheme(el.settingThemeSelect.value);
  state.defaultMode = el.settingDefaultMode.value === "quick" ? "quick" : "ai";
  localStorage.setItem("cs_default_mode", state.defaultMode);
  setReviewMode(state.defaultMode);

  try {
    await api.updateSettings({
      default_primary_llm: el.settingPrimaryLlm.value,
      redact_source_in_traces: el.settingRedactSource.checked,
      langsmith_tracing: el.settingLangsmithTracing.checked,
    });
    await loadSettingsView();
    el.settingsStatusBanner.textContent = "Preferences saved.";
    el.settingsStatusBanner.className = "small text-success";
  } catch (err) {
    el.settingsStatusBanner.textContent = `Failed to save: ${err.message}`;
    el.settingsStatusBanner.className = "small text-danger";
  }
});

/* ---------------- Modals: Rename & Delete ---------------- */

el.confirmRenameBtn.addEventListener("click", async () => {
  const newTitle = (el.renameInput.value || "").trim();
  if (!state.renameTargetId || !newTitle) return;
  try {
    const updated = await api.renameAnalysis(state.renameTargetId, newTitle);
    renameModal.hide();
    await refreshHistory();
    if (state.activeAnalysisId === state.renameTargetId) {
      el.topbarTitle.textContent = updated.title || updated.filename;
    }
  } catch (err) {
    alert(`Rename failed: ${err.message}`);
  }
});

el.confirmDeleteBtn.addEventListener("click", async () => {
  if (!state.deleteTargetId) return;
  const target = state.deleteTargetId;
  try {
    await api.deleteAnalysis(target);
    deleteModal.hide();
    if (state.activeAnalysisId === target) resetToWelcome();
    await refreshHistory();
  } catch (err) {
    alert(`Delete failed: ${err.message}`);
  }
});

/* ---------------- Global Event Wiring & Initialization ---------------- */

document.addEventListener("click", async (e) => {
  const copyBtn = e.target.closest(".cs-copy-code-btn");
  if (!copyBtn) return;
  const payload = copyBtn.getAttribute("data-copy-text") || "";
  try {
    await navigator.clipboard.writeText(payload);
    const prev = copyBtn.textContent;
    if (prev && prev.trim()) {
      copyBtn.textContent = "Copied!";
      setTimeout(() => { copyBtn.textContent = prev; }, 1200);
    }
  } catch {
    // Clipboard unavailable in insecure context
  }
});

el.collapseSidebarBtn.addEventListener("click", () => toggleSidebar(false));
el.openSidebarBtn.addEventListener("click", () => toggleSidebar());
el.backdrop.addEventListener("click", () => toggleSidebar(false));
el.newAnalysisBtn.addEventListener("click", () => {
  resetToWelcome();
  closeMobileSidebarIfNarrow();
});
el.themeQuickToggleBtn.addEventListener("click", () => {
  applyTheme(state.theme === "dark" ? "light" : "dark");
});
el.openSettingsBtn.addEventListener("click", () => {
  loadSettingsView();
  settingsModal.show();
});

let searchDebounce = null;
el.historySearchInput.addEventListener("input", () => {
  clearTimeout(searchDebounce);
  searchDebounce = setTimeout(refreshHistory, 220);
});

document.querySelectorAll("[data-review-mode]").forEach((btn) => {
  btn.addEventListener("click", () => setReviewMode(btn.getAttribute("data-review-mode")));
});

el.tabUploadBtn.addEventListener("click", () => switchSecondaryTab("upload"));
el.tabPasteBtn.addEventListener("click", () => switchSecondaryTab("paste"));

el.fileDropzone.addEventListener("click", () => el.filePickerInput.click());
el.fileDropzone.addEventListener("keydown", (e) => {
  if (e.key === "Enter" || e.key === " ") {
    e.preventDefault();
    el.filePickerInput.click();
  }
});
el.fileDropzone.addEventListener("dragover", (e) => {
  e.preventDefault();
  el.fileDropzone.classList.add("dragover");
});
el.fileDropzone.addEventListener("dragleave", () => el.fileDropzone.classList.remove("dragover"));
el.fileDropzone.addEventListener("drop", (e) => {
  e.preventDefault();
  el.fileDropzone.classList.remove("dragover");
  addFilesToQueue(e.dataTransfer.files);
});
el.filePickerInput.addEventListener("change", (e) => addFilesToQueue(e.target.files));

el.codeTextarea.addEventListener("input", syncCodeEditor);
el.codeTextarea.addEventListener("scroll", syncCodeEditor);
el.codeTextarea.addEventListener("keydown", (e) => {
  if (e.key === "Tab") {
    e.preventDefault();
    const start = el.codeTextarea.selectionStart;
    const end = el.codeTextarea.selectionEnd;
    el.codeTextarea.value =
      el.codeTextarea.value.slice(0, start) + "    " + el.codeTextarea.value.slice(end);
    el.codeTextarea.selectionStart = el.codeTextarea.selectionEnd = start + 4;
    syncCodeEditor();
  }
});

el.loadSampleBtn.addEventListener("click", () => {
  el.pasteFilenameInput.value = "vulnerable_sample.py";
  el.codeTextarea.value = SAMPLE_PYTHON;
  syncCodeEditor();
});

el.clearCodeBtn.addEventListener("click", () => {
  el.codeTextarea.value = "";
  syncCodeEditor();
});

async function bootstrap() {
  if (window.location.pathname !== "/") {
    const cleanQuery = window.location.pathname === "/settings.html" ? "?open=settings" : window.location.search;
    window.history.replaceState({}, "", "/" + cleanQuery);
  }
  applyTheme(state.theme);
  setReviewMode(state.selectedMode);
  syncCodeEditor();
  if (window.innerWidth <= 900) toggleSidebar(false);

  await Promise.all([refreshHistory(), loadSettingsView()]);

  const params = new URLSearchParams(window.location.search);
  const analysisId = params.get("analysis");
  if (analysisId) {
    await loadConversation(analysisId);
  } else if (params.get("open") === "settings") {
    settingsModal.show();
  }
}

bootstrap();
