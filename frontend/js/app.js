/**
 * Debug Mate — ChatGPT-Matched UI Controller
 * Manages sidebar history, unified pill composer (GitHub/Upload+ZIP/Paste Code),
 * real SSE streaming, inline Chart.js reports, follow-up Q&A, and Settings.
 */

import { api } from "/js/api.js";
import { escapeHtml, formatBytes, getDateBucket, highlightPython, renderMarkdown } from "/js/highlight.js";
import { destroyReportCharts, mountInChatReport } from "/js/report.js?v=4";

const SAMPLE_PYTHON = `import sqlite3
import subprocess

def run_user_lookup(user_id, cmd):
    conn = sqlite3.connect("users.db")
    cur = conn.cursor()
    cur.execute(f"SELECT name, role FROM users WHERE id = '{user_id}'")
    rows = cur.fetchall()
    if cmd:
        subprocess.run(cmd, shell=True)
    return rows
`;

const state = {
  theme: localStorage.getItem("dm_theme") || "dark",
  defaultMode: localStorage.getItem("dm_default_mode") || "ai",
  selectedMode: localStorage.getItem("dm_default_mode") || "ai",
  inputMethod: "repository", // "repository" | "upload" | "paste"
  selectedFiles: [],
  historyItems: [],
  activeAnalysisId: null,
  activeDetail: null,
  stopJobWatcher: null,
  lastSubmissionPayload: null,
  renameTargetId: null,
  deleteTargetId: null,
};

const el = {
  shell: document.getElementById("appShell"),
  backdrop: document.getElementById("sidebarBackdrop"),
  toggleSearchBtn: document.getElementById("toggleSearchBtn"),
  sidebarSearchWrap: document.getElementById("sidebarSearchWrap"),
  historySearchInput: document.getElementById("historySearchInput"),
  collapseSidebarBtn: document.getElementById("collapseSidebarBtn"),
  openSidebarBtn: document.getElementById("openSidebarBtn"),
  newAnalysisBtn: document.getElementById("newAnalysisBtn"),
  historyGroups: document.getElementById("historyGroups"),
  openSettingsBtn: document.getElementById("openSettingsBtn"),
  sidebarProviderLabel: document.getElementById("sidebarProviderLabel"),
  sidebarProviderDot: document.getElementById("sidebarProviderDot"),

  topbarTitle: document.getElementById("topbarTitle"),
  topbarScorePill: document.getElementById("topbarScorePill"),
  themeQuickToggleBtn: document.getElementById("themeQuickToggleBtn"),
  themeIconSun: document.getElementById("themeIconSun"),
  themeIconMoon: document.getElementById("themeIconMoon"),
  scrollCanvas: document.getElementById("scrollCanvas"),
  welcomeScreen: document.getElementById("welcomeScreen"),
  conversationThread: document.getElementById("conversationThread"),

  // Unified Welcome Pill & Drawers
  primaryComposerForm: document.getElementById("primaryComposerForm"),
  repoUrlInput: document.getElementById("repoUrlInput"),
  repoMaxFiles: document.getElementById("repoMaxFiles"),
  composerModeContextText: document.getElementById("composerModeContextText"),
  reviewModePillBtn: document.getElementById("reviewModePillBtn"),
  reviewModeLabel: document.getElementById("reviewModeLabel"),
  composerErrorMsg: document.getElementById("composerErrorMsg"),

  drawerUpload: document.getElementById("drawerUpload"),
  drawerPaste: document.getElementById("drawerPaste"),
  filePickerInput: document.getElementById("filePickerInput"),
  fileDropzone: document.getElementById("fileDropzone"),
  selectedFilesList: document.getElementById("selectedFilesList"),

  pasteFilenameInput: document.getElementById("pasteFilenameInput"),
  codeTextarea: document.getElementById("codeTextarea"),
  editorHighlight: document.getElementById("editorHighlight"),
  editorGutter: document.getElementById("editorGutter"),
  loadSampleBtn: document.getElementById("loadSampleBtn"),
  clearCodeBtn: document.getElementById("clearCodeBtn"),

  // Follow-up Composer
  followupDock: document.getElementById("followupDock"),
  followupForm: document.getElementById("followupForm"),
  followupInput: document.getElementById("followupInput"),
  followupSendBtn: document.getElementById("followupSendBtn"),

  // Settings / Modals
  settingThemeSelect: document.getElementById("settingThemeSelect"),
  settingDefaultMode: document.getElementById("settingDefaultMode"),
  settingPrimaryLlm: document.getElementById("settingPrimaryLlm"),
  settingRedactSource: document.getElementById("settingRedactSource"),
  settingLangsmithTracing: document.getElementById("settingLangsmithTracing"),
  settingsProviderList: document.getElementById("settingsProviderList"),
  settingsRuntimeInfo: document.getElementById("settingsRuntimeInfo"),
  settingsStatusBanner: document.getElementById("settingsStatusBanner"),
  saveSettingsBtn: document.getElementById("saveSettingsBtn"),

  renameInput: document.getElementById("renameInput"),
  confirmRenameBtn: document.getElementById("confirmRenameBtn"),
  deleteTargetName: document.getElementById("deleteTargetName"),
  confirmDeleteBtn: document.getElementById("confirmDeleteBtn"),
};

const settingsModal = new window.bootstrap.Modal(document.getElementById("settingsModal"));
const renameModal = new window.bootstrap.Modal(document.getElementById("renameModal"));
const deleteModal = new window.bootstrap.Modal(document.getElementById("deleteModal"));

/* ---------------- Theme & Sidebar ---------------- */

function applyTheme(theme) {
  const normalized = theme === "light" ? "light" : "dark";
  state.theme = normalized;
  localStorage.setItem("dm_theme", normalized);
  document.documentElement.setAttribute("data-theme", normalized);
  el.themeIconSun.classList.toggle("d-none", normalized === "light");
  el.themeIconMoon.classList.toggle("d-none", normalized === "dark");
  if (el.settingThemeSelect) el.settingThemeSelect.value = normalized;
  if (state.activeDetail) {
    const mount = document.getElementById("activeReportMount");
    if (mount) mountInChatReport(mount, state.activeDetail);
  }
}

function toggleSidebar(forceOpen) {
  if (typeof forceOpen === "boolean") {
    el.shell.classList.toggle("sidebar-collapsed", !forceOpen);
  } else {
    el.shell.classList.toggle("sidebar-collapsed");
  }
}

function closeMobileSidebar() {
  if (window.innerWidth <= 900) toggleSidebar(false);
}

function scrollToBottom() {
  el.scrollCanvas.scrollTo({ top: el.scrollCanvas.scrollHeight, behavior: "smooth" });
}

/* ---------------- Mode & Pill Method Switching ---------------- */

function setReviewMode(mode) {
  state.selectedMode = mode === "quick" ? "quick" : "ai";
  const isAi = state.selectedMode === "ai";
  el.reviewModePillBtn.classList.toggle("active", isAi);
  el.reviewModeLabel.textContent = isAi ? "5-Agent AI" : "Quick Static";
}

function setInputMethod(method) {
  state.inputMethod = method;
  el.composerErrorMsg.classList.add("d-none");

  const isRepo = method === "repository";
  const isUpload = method === "upload";
  const isPaste = method === "paste";

  el.drawerUpload.classList.toggle("d-none", !isUpload);
  el.drawerPaste.classList.toggle("d-none", !isPaste);
  el.repoUrlInput.classList.toggle("d-none", !isRepo);
  el.repoMaxFiles.classList.toggle("d-none", !isRepo);
  el.composerModeContextText.classList.toggle("d-none", isRepo);

  if (isUpload) {
    updateUploadContextText();
  } else if (isPaste) {
    el.composerModeContextText.textContent = `Ready to review ${el.pasteFilenameInput.value || "review_snippet.py"} — click ↑ to start`;
    setTimeout(() => el.codeTextarea.focus(), 40);
  } else {
    setTimeout(() => el.repoUrlInput.focus(), 40);
  }

  document.querySelectorAll(".dm-action-link[data-select-method]").forEach((btn) => {
    btn.classList.toggle("active", btn.getAttribute("data-select-method") === method);
  });
}

function updateUploadContextText() {
  if (state.inputMethod !== "upload") return;
  el.composerModeContextText.textContent = state.selectedFiles.length
    ? `${state.selectedFiles.length} file(s) staged — click ↑ to analyze`
    : "Drop .py or .zip files above (or anywhere on page)";
}

/* ---------------- Syntax Editor & File Queue ---------------- */

function syncCodeEditor() {
  const text = el.codeTextarea.value || "";
  el.editorHighlight.innerHTML = highlightPython(text);
  const lines = Math.max(1, text.split("\n").length);
  el.editorGutter.innerHTML = Array.from({ length: lines }, (_, i) => `<div>${i + 1}</div>`).join("");
  el.editorHighlight.scrollTop = el.codeTextarea.scrollTop;
  el.editorHighlight.scrollLeft = el.codeTextarea.scrollLeft;
  el.editorGutter.scrollTop = el.codeTextarea.scrollTop;
}

function renderSelectedFiles() {
  if (!state.selectedFiles.length) {
    el.selectedFilesList.classList.add("d-none");
    el.selectedFilesList.innerHTML = "";
    updateUploadContextText();
    return;
  }
  el.selectedFilesList.classList.remove("d-none");
  el.selectedFilesList.innerHTML = state.selectedFiles
    .map(
      (f, idx) => `
      <span class="dm-file-chip">
        <span class="dm-tag">${f.name.toLowerCase().endsWith(".zip") ? "ZIP" : "PY"}</span>
        <span>${escapeHtml(f.name)}</span>
        <span style="color: var(--dm-text-muted);">${formatBytes(f.size)}</span>
        <button type="button" class="dm-mini-btn danger" data-remove-file="${idx}" aria-label="Remove file">✕</button>
      </span>`
    )
    .join("");

  el.selectedFilesList.querySelectorAll("[data-remove-file]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.selectedFiles.splice(Number(btn.getAttribute("data-remove-file")), 1);
      renderSelectedFiles();
    });
  });
  updateUploadContextText();
}

function addFilesToQueue(fileList) {
  const incoming = Array.from(fileList || []);
  if (!incoming.length) return;
  const bad = incoming.filter((f) => !/\.(py|zip)$/i.test(f.name));
  if (bad.length) {
    el.composerErrorMsg.textContent = `Unsupported file type: ${bad.map((f) => f.name).join(", ")}. Only .py and .zip files are allowed.`;
    el.composerErrorMsg.classList.remove("d-none");
    return;
  }
  el.composerErrorMsg.classList.add("d-none");
  for (const f of incoming) {
    if (!state.selectedFiles.some((ex) => ex.name === f.name && ex.size === f.size)) {
      state.selectedFiles.push(f);
    }
  }
  setInputMethod("upload");
  renderSelectedFiles();
}

/* ---------------- Sidebar History ---------------- */

async function refreshHistory() {
  try {
    const data = await api.fetchHistory(el.historySearchInput.value || "");
    state.historyItems = data.items || [];
    renderHistorySidebar();
  } catch (err) {
    el.historyGroups.innerHTML = `<div class="px-3 py-2 small text-danger">${escapeHtml(err.message)}</div>`;
  }
}

function renderHistorySidebar() {
  if (!state.historyItems.length) {
    el.historyGroups.innerHTML = `<div class="px-3 py-2 small" style="color: var(--dm-text-subtle);">No previous reviews yet.</div>`;
    return;
  }

  const order = ["Today", "Yesterday", "Previous 7 Days", "Older"];
  const buckets = new Map(order.map((k) => [k, []]));
  state.historyItems.forEach((item) => buckets.get(getDateBucket(item.created_at)).push(item));

  let html = "";
  order.forEach((group) => {
    const rows = buckets.get(group);
    if (!rows || !rows.length) return;
    html += `<div class="dm-history-group">${group}</div>`;
    rows.forEach((item) => {
      const title = item.title || item.filename;
      const active = item.analysis_id === state.activeAnalysisId;
      html += `
        <div class="dm-history-item ${active ? "active" : ""}" data-open-id="${escapeHtml(item.analysis_id)}">
          <span class="dm-history-label" title="${escapeHtml(title)}">${escapeHtml(title)}</span>
          <span class="dm-history-actions">
            <button type="button" class="dm-mini-btn" data-rename-id="${escapeHtml(item.analysis_id)}" data-rename-title="${escapeHtml(title)}" title="Rename">✎</button>
            <button type="button" class="dm-mini-btn danger" data-delete-id="${escapeHtml(item.analysis_id)}" data-delete-title="${escapeHtml(title)}" title="Delete">✕</button>
          </span>
        </div>`;
    });
  });

  el.historyGroups.innerHTML = html;

  el.historyGroups.querySelectorAll("[data-open-id]").forEach((row) => {
    row.addEventListener("click", (e) => {
      if (e.target.closest("[data-rename-id]") || e.target.closest("[data-delete-id]")) return;
      loadConversation(row.getAttribute("data-open-id"));
      closeMobileSidebar();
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
      el.deleteTargetName.textContent = btn.getAttribute("data-delete-title") || "this review";
      deleteModal.show();
    });
  });
}

/* ---------------- Conversations & Live SSE Pipeline ---------------- */

function resetToWelcome() {
  if (state.stopJobWatcher) {
    state.stopJobWatcher();
    state.stopJobWatcher = null;
  }
  destroyReportCharts();
  state.activeAnalysisId = null;
  state.activeDetail = null;
  el.topbarTitle.textContent = "Debug Mate";
  el.topbarScorePill.classList.add("d-none");
  el.welcomeScreen.classList.remove("d-none");
  el.conversationThread.classList.add("d-none");
  el.conversationThread.innerHTML = "";
  el.followupDock.classList.add("d-none");
  renderHistorySidebar();
  window.history.replaceState({}, "", "/");
}

function buildUserBubbleHtml(title, metaLabel, preview) {
  const ctx = preview
    ? `<details class="mt-2">
         <summary class="small" style="cursor:pointer; color: var(--dm-text-muted);">Submitted input context</summary>
         <div class="dm-code-block mt-1"><pre><code>${escapeHtml(preview)}</code></pre></div>
       </details>`
    : "";
  return `
    <div class="dm-msg-user">
      <div class="dm-user-bubble">
        <div class="d-flex align-items-center gap-2 flex-wrap">
          <span class="dm-tag">${escapeHtml(metaLabel)}</span>
          <strong>${escapeHtml(title)}</strong>
        </div>
        ${ctx}
      </div>
    </div>`;
}

function assistantAvatarHtml() {
  return `<div class="dm-avatar" aria-hidden="true">DM</div>`;
}

function renderFollowupHistory(messages) {
  return (messages || [])
    .filter((m) => m.message_kind === "chat")
    .map((m) => {
      if (m.role === "user") {
        return `<div class="dm-msg-user"><div class="dm-user-bubble">${escapeHtml(m.content)}</div></div>`;
      }
      return `
        <div class="dm-assistant-row">
          ${assistantAvatarHtml()}
          <div class="dm-assistant-body">
            <div class="d-flex justify-content-end mb-1">
              <button type="button" class="dm-mini-text-btn dm-copy-btn" data-copy-text="${escapeHtml(m.content)}">Copy</button>
            </div>
            <div>${renderMarkdown(m.content)}</div>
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
  el.conversationThread.innerHTML = `<div class="py-5 text-center small" style="color:var(--dm-text-muted);">Loading conversation...</div>`;

  try {
    const detail = await api.fetchAnalysis(analysisId);
    state.activeAnalysisId = detail.analysis_id;
    state.activeDetail = detail;

    const title = detail.title || detail.filename;
    el.topbarTitle.textContent = title;
    el.topbarScorePill.textContent = `${detail.overall_score}/100`;
    el.topbarScorePill.classList.remove("d-none");

    const modeBadge = `${(detail.submission_type || "code").toUpperCase()} • ${detail.used_ai ? "5-Agent AI" : "Quick Static"}`;
    const intro = detail.used_ai
      ? "I've completed the multi-agent review across structure, bugs, security, optimization, and supervisor verification:"
      : "I've completed the quick static + ML check across your code:";

    el.conversationThread.innerHTML = `
      ${buildUserBubbleHtml(title, modeBadge, detail.input_preview || "")}
      <div class="dm-assistant-row">
        ${assistantAvatarHtml()}
        <div class="dm-assistant-body">
          <p class="mb-2">${escapeHtml(intro)}</p>
          <div id="activeReportMount"></div>
        </div>
      </div>
      <div id="followupThreadHost" class="d-flex flex-column gap-4">
        ${renderFollowupHistory(detail.messages)}
      </div>
    `;

    mountInChatReport(document.getElementById("activeReportMount"), detail);
    el.followupDock.classList.remove("d-none");
    renderHistorySidebar();
    window.history.replaceState({}, "", `/?analysis=${encodeURIComponent(analysisId)}`);
    scrollToBottom();
  } catch (err) {
    el.conversationThread.innerHTML = `
      <div class="dm-card border-danger">
        <div class="fw-semibold text-danger mb-1">Could not open review</div>
        <div class="small mb-2">${escapeHtml(err.message)}</div>
        <button type="button" class="dm-btn-secondary" id="backHomeBtn">Back to New Analysis</button>
      </div>`;
    document.getElementById("backHomeBtn")?.addEventListener("click", resetToWelcome);
  }
}

function renderLiveSteps(steps) {
  return (steps || [])
    .map((s) => {
      const logs = (s.logs || []).length
        ? `<div class="small mt-1" style="color: var(--dm-text-muted);">${s.logs.map((l) => `<div>${escapeHtml(l)}</div>`).join("")}</div>`
        : "";
      const dur = s.duration_ms > 0 ? `${(s.duration_ms / 1000).toFixed(1)}s` : s.status;
      return `
        <div class="dm-step-row">
          <div class="d-flex gap-2 align-items-start">
            <span class="dm-step-dot ${escapeHtml(s.status)}"></span>
            <div>
              <div class="fw-semibold">${escapeHtml(s.name)}</div>
              <div class="small" style="color: var(--dm-text-subtle);">${escapeHtml(s.description)}</div>
              ${logs}
            </div>
          </div>
          <span class="dm-tag">${escapeHtml(dur)}</span>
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
  el.topbarScorePill.textContent = "Analyzing...";
  el.topbarScorePill.classList.remove("d-none");
  el.welcomeScreen.classList.add("d-none");
  el.followupDock.classList.add("d-none");
  el.conversationThread.classList.remove("d-none");

  el.conversationThread.innerHTML = `
    ${buildUserBubbleHtml(label, badgeLabel, previewText)}
    <div class="dm-assistant-row">
      ${assistantAvatarHtml()}
      <div class="dm-assistant-body">
        <p class="mb-2" id="liveIntroText">I've received <strong>${escapeHtml(label)}</strong> and started Debug Mate's live inspection pipeline.</p>
        <div class="dm-card">
          <div class="d-flex justify-content-between align-items-center mb-2">
            <span class="small fw-semibold">Workflow Execution</span>
            <span id="liveElapsedBadge" class="dm-tag">0.0s</span>
          </div>
          <div id="liveStepsHost" class="small" style="color: var(--dm-text-muted);">Connecting to stream...</div>
          <div id="liveFailureActions" class="d-none mt-3 pt-2 border-top" style="border-color: var(--dm-border) !important;">
            <div id="liveErrorDetail" class="small text-danger mb-2"></div>
            <div class="d-flex gap-2">
              <button type="button" id="retryBtn" class="dm-btn-primary">Retry Analysis</button>
              <button type="button" id="cancelBtn" class="dm-btn-secondary">New Analysis</button>
            </div>
          </div>
        </div>
      </div>
    </div>
  `;
  scrollToBottom();

  try {
    const { job_id } = await launcher();
    state.stopJobWatcher = api.watchJob(job_id, async (snap) => {
      const elapsedEl = document.getElementById("liveElapsedBadge");
      const stepsHost = document.getElementById("liveStepsHost");
      if (elapsedEl && typeof snap.elapsed_ms === "number") {
        elapsedEl.textContent = `${(snap.elapsed_ms / 1000).toFixed(1)}s`;
      }
      if (stepsHost && Array.isArray(snap.steps)) {
        stepsHost.innerHTML = renderLiveSteps(snap.steps);
      }

      if (snap.status === "completed" && snap.analysis_id) {
        await refreshHistory();
        await loadConversation(snap.analysis_id);
      } else if (snap.status === "failed") {
        el.topbarScorePill.textContent = "Failed";
        document.getElementById("liveIntroText").textContent = "The analysis failed to complete.";
        document.getElementById("liveErrorDetail").textContent = snap.error || "Pipeline error.";
        document.getElementById("liveFailureActions").classList.remove("d-none");
        document.getElementById("retryBtn")?.addEventListener("click", () => {
          if (state.lastSubmissionPayload) launchTrackedJob(state.lastSubmissionPayload);
        });
        document.getElementById("cancelBtn")?.addEventListener("click", resetToWelcome);
      }
    });
  } catch (err) {
    el.topbarScorePill.textContent = "Error";
    document.getElementById("liveStepsHost").innerHTML = "";
    document.getElementById("liveErrorDetail").textContent = err.message || "Request rejected.";
    document.getElementById("liveFailureActions").classList.remove("d-none");
    document.getElementById("retryBtn")?.addEventListener("click", () => {
      if (state.lastSubmissionPayload) launchTrackedJob(state.lastSubmissionPayload);
    });
    document.getElementById("cancelBtn")?.addEventListener("click", resetToWelcome);
  }
}

/* ---------------- Primary Pill Submission ---------------- */

el.primaryComposerForm.addEventListener("submit", (e) => {
  e.preventDefault();
  el.composerErrorMsg.classList.add("d-none");

  if (state.inputMethod === "repository") {
    const url = (el.repoUrlInput.value || "").trim();
    if (!/^https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+/i.test(url)) {
      el.composerErrorMsg.textContent = "Enter a valid public GitHub URL (e.g. https://github.com/username/project-name).";
      el.composerErrorMsg.classList.remove("d-none");
      return;
    }
    const maxFiles = el.repoMaxFiles.value;
    launchTrackedJob({
      label: url.replace(/^https?:\/\/github\.com\//i, "").replace(/\.git$/i, ""),
      badgeLabel: `REPOSITORY • ${state.selectedMode.toUpperCase()}`,
      previewText: `Repository URL: ${url}\nMax inspected files: ${maxFiles}`,
      launcher: () => api.startRepositoryJob({ repositoryUrl: url, mode: state.selectedMode, maxFiles }),
    });
    return;
  }

  if (state.inputMethod === "upload") {
    if (!state.selectedFiles.length) {
      el.composerErrorMsg.textContent = "Select or drop at least one .py or .zip file first.";
      el.composerErrorMsg.classList.remove("d-none");
      return;
    }
    const files = [...state.selectedFiles];
    const label = files.length === 1 ? files[0].name : `${files[0].name} (+${files.length - 1} files)`;
    const isZip = files.some((f) => f.name.toLowerCase().endsWith(".zip"));
    launchTrackedJob({
      label,
      badgeLabel: `${isZip ? "ZIP ARCHIVE" : "FILES"} • ${state.selectedMode.toUpperCase()}`,
      previewText: files.map((f) => `- ${f.name} (${formatBytes(f.size)})`).join("\n"),
      launcher: () => api.startFilesJob({ files, mode: state.selectedMode }),
    });
    return;
  }

  // Paste code mode
  const code = el.codeTextarea.value || "";
  const filename = (el.pasteFilenameInput.value || "").trim() || "review_snippet.py";
  if (!code.trim()) {
    el.composerErrorMsg.textContent = "Paste Python code into the editor before submitting.";
    el.composerErrorMsg.classList.remove("d-none");
    return;
  }
  launchTrackedJob({
    label: filename,
    badgeLabel: `CODE • ${state.selectedMode.toUpperCase()}`,
    previewText: code.split("\n").slice(0, 14).join("\n").slice(0, 700),
    launcher: () => api.startCodeJob({ code, filename, mode: state.selectedMode }),
  });
});

/* ---------------- Follow-Up Q&A ---------------- */

async function submitFollowUp(questionText) {
  const question = (questionText || "").trim();
  const host = document.getElementById("followupThreadHost");
  if (!question || !state.activeAnalysisId || !host) return;

  el.followupInput.value = "";
  el.followupInput.disabled = true;
  el.followupSendBtn.disabled = true;

  const tempId = `pending_${Date.now()}`;
  host.insertAdjacentHTML(
    "beforeend",
    `
    <div class="dm-msg-user"><div class="dm-user-bubble">${escapeHtml(question)}</div></div>
    <div id="${tempId}" class="dm-assistant-row">
      ${assistantAvatarHtml()}
      <div class="dm-assistant-body"><div class="dm-typing"><span></span><span></span><span></span></div></div>
    </div>`
  );
  scrollToBottom();

  try {
    const resp = await api.sendFollowUpQuestion(state.activeAnalysisId, question);
    const pending = document.getElementById(tempId);
    if (pending) {
      pending.innerHTML = `
        ${assistantAvatarHtml()}
        <div class="dm-assistant-body">
          <div class="d-flex justify-content-between align-items-center mb-1">
            <span class="small" style="color: var(--dm-text-subtle);">${escapeHtml(resp.provider)} • ${escapeHtml(resp.model)}</span>
            <button type="button" class="dm-mini-text-btn dm-copy-btn" data-copy-text="${escapeHtml(resp.assistant_message.content)}">Copy</button>
          </div>
          <div>${renderMarkdown(resp.assistant_message.content)}</div>
        </div>`;
    }
  } catch (err) {
    const pending = document.getElementById(tempId);
    if (pending) {
      pending.innerHTML = `
        ${assistantAvatarHtml()}
        <div class="dm-assistant-body">
          <div class="dm-card border-danger">
            <div class="small fw-semibold text-danger">Follow-up unavailable</div>
            <div class="small mt-1">${escapeHtml(err.message)}</div>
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

/* ---------------- Settings, Rename, Delete ---------------- */

async function loadSettingsView() {
  el.settingsStatusBanner.classList.add("d-none");
  el.settingThemeSelect.value = state.theme;
  el.settingDefaultMode.value = state.defaultMode;
  try {
    const cfg = await api.fetchSettings();
    el.settingPrimaryLlm.value = cfg.default_primary_llm || "gemini";
    el.settingRedactSource.checked = Boolean(cfg.redact_source_in_traces);
    el.settingLangsmithTracing.checked = Boolean(cfg.langsmith_tracing);

    const anyOk = (cfg.providers || []).some((p) => p.configured);
    el.sidebarProviderDot.classList.toggle("warn", !anyOk);
    const activeP = (cfg.providers || []).find((p) => p.provider === cfg.default_primary_llm);
    el.sidebarProviderLabel.textContent = activeP?.configured
      ? `${cfg.default_primary_llm.toUpperCase()} ready`
      : "No LLM key";

    el.settingsProviderList.innerHTML = (cfg.providers || [])
      .map(
        (p) => `
        <div class="d-flex align-items-center justify-content-between p-2 rounded" style="background: var(--dm-bg); border: 1px solid var(--dm-border);">
          <div>
            <strong class="text-uppercase">${escapeHtml(p.provider)}</strong>
            <span class="ms-2" style="color: var(--dm-text-muted);">Primary: <code>${escapeHtml(p.primary_model)}</code> • Fast: <code>${escapeHtml(p.fast_model)}</code></span>
          </div>
          <span class="dm-tag ${p.configured ? "tool" : ""}">${p.configured ? "Configured (.env)" : "Not Configured"}</span>
        </div>`
      )
      .join("");
    el.settingsRuntimeInfo.textContent = `Database: ${cfg.database_backend} • Redis: ${cfg.redis_backend || "in-memory"} • MLflow: ${cfg.mlflow_model_name} (${cfg.mlflow_model_version}) • Env: ${cfg.environment}`;
  } catch (err) {
    el.settingsStatusBanner.textContent = `Failed to load settings: ${err.message}`;
    el.settingsStatusBanner.className = "small text-danger";
  }
}

el.saveSettingsBtn.addEventListener("click", async () => {
  applyTheme(el.settingThemeSelect.value);
  state.defaultMode = el.settingDefaultMode.value === "quick" ? "quick" : "ai";
  localStorage.setItem("dm_default_mode", state.defaultMode);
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
    el.settingsStatusBanner.textContent = `Save failed: ${err.message}`;
    el.settingsStatusBanner.className = "small text-danger";
  }
});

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

/* ---------------- Event Wiring & Bootstrap ---------------- */

document.addEventListener("click", async (e) => {
  const btn = e.target.closest(".dm-copy-btn");
  if (!btn) return;
  try {
    await navigator.clipboard.writeText(btn.getAttribute("data-copy-text") || "");
    const old = btn.textContent;
    btn.textContent = "Copied!";
    setTimeout(() => { btn.textContent = old; }, 1200);
  } catch {
    // Ignore clipboard error
  }
});

el.collapseSidebarBtn.addEventListener("click", () => toggleSidebar(false));
el.openSidebarBtn.addEventListener("click", () => toggleSidebar());
el.backdrop.addEventListener("click", () => toggleSidebar(false));
el.newAnalysisBtn.addEventListener("click", () => {
  resetToWelcome();
  closeMobileSidebar();
});
el.toggleSearchBtn.addEventListener("click", () => {
  const hidden = el.sidebarSearchWrap.classList.toggle("d-none");
  if (!hidden) el.historySearchInput.focus();
});

let searchTimer = null;
el.historySearchInput.addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(refreshHistory, 220);
});

el.themeQuickToggleBtn.addEventListener("click", () => {
  applyTheme(state.theme === "dark" ? "light" : "dark");
});
el.openSettingsBtn.addEventListener("click", () => {
  loadSettingsView();
  settingsModal.show();
});

el.reviewModePillBtn.addEventListener("click", () => {
  setReviewMode(state.selectedMode === "ai" ? "quick" : "ai");
});

document.querySelectorAll("[data-select-method]").forEach((btn) => {
  btn.addEventListener("click", () => setInputMethod(btn.getAttribute("data-select-method")));
});

document.querySelectorAll("[data-close-drawer]").forEach((btn) => {
  btn.addEventListener("click", () => setInputMethod("repository"));
});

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

// Allow dropping files anywhere onto welcome screen
el.welcomeScreen.addEventListener("dragover", (e) => e.preventDefault());
el.welcomeScreen.addEventListener("drop", (e) => {
  if (e.target.closest("#fileDropzone")) return;
  if (e.dataTransfer?.files?.length) {
    e.preventDefault();
    addFilesToQueue(e.dataTransfer.files);
  }
});

el.codeTextarea.addEventListener("input", syncCodeEditor);
el.codeTextarea.addEventListener("scroll", syncCodeEditor);
el.codeTextarea.addEventListener("keydown", (e) => {
  if (e.key === "Tab") {
    e.preventDefault();
    const s = el.codeTextarea.selectionStart;
    const end = el.codeTextarea.selectionEnd;
    el.codeTextarea.value = el.codeTextarea.value.slice(0, s) + "    " + el.codeTextarea.value.slice(end);
    el.codeTextarea.selectionStart = el.codeTextarea.selectionEnd = s + 4;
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
  const path = window.location.pathname;
  if (path !== "/") {
    const cleanQuery = path === "/settings.html" ? "?open=settings" : window.location.search;
    window.history.replaceState({}, "", "/" + cleanQuery);
  }

  applyTheme(state.theme);
  setReviewMode(state.selectedMode);
  setInputMethod("repository");
  syncCodeEditor();
  if (window.innerWidth <= 900) toggleSidebar(false);

  await Promise.all([refreshHistory(), loadSettingsView()]);

  const params = new URLSearchParams(window.location.search);
  const aid = params.get("analysis");
  if (aid) {
    await loadConversation(aid);
  } else if (params.get("open") === "settings") {
    settingsModal.show();
  }
}

bootstrap();
