/**
 * Debug Mate — Interactive UI Controller
 * Handles auth/guest gating, sidebar profile & history, unified pill composer,
 * live SSE pipeline streaming, Chart.js reports, follow-up Q&A, and custom API keys.
 */

import { api, setApiGuestMode } from "/js/api.js";
import { escapeHtml, formatBytes, getDateBucket, highlightPython, renderMarkdown } from "/js/highlight.js";
import { destroyReportCharts, mountInChatReport } from "/js/report.js?v=5";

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
  user: null,
  isGuest: true,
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

  // Profile & Settings Footer
  sidebarUserAvatar: document.getElementById("sidebarUserAvatar"),
  sidebarUserName: document.getElementById("sidebarUserName"),
  sidebarUserSub: document.getElementById("sidebarUserSub"),
  menuProfileEmail: document.getElementById("menuProfileEmail"),
  menuOpenSettingsBtn: document.getElementById("menuOpenSettingsBtn"),
  menuLoginRow: document.getElementById("menuLoginRow"),
  menuLoginBtn: document.getElementById("menuLoginBtn"),
  menuLogoutRow: document.getElementById("menuLogoutRow"),
  menuLogoutBtn: document.getElementById("menuLogoutBtn"),
  openSettingsBtn: document.getElementById("openSettingsBtn"),
  sidebarProviderDot: document.getElementById("sidebarProviderDot"),

  // Topbar & Stages
  topbarTitle: document.getElementById("topbarTitle"),
  topbarScorePill: document.getElementById("topbarScorePill"),
  topbarAuthBtn: document.getElementById("topbarAuthBtn"),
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
  uploadLimitHint: document.getElementById("uploadLimitHint"),
  composerModeContextText: document.getElementById("composerModeContextText"),
  reviewModePillBtn: document.getElementById("reviewModePillBtn"),
  reviewModeLabel: document.getElementById("reviewModeLabel"),
  composerErrorMsg: document.getElementById("composerErrorMsg"),
  guestNoticeBar: document.getElementById("guestNoticeBar"),
  guestNoticeLoginBtn: document.getElementById("guestNoticeLoginBtn"),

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
  followupGuestBanner: document.getElementById("followupGuestBanner"),
  followupLoginBtn: document.getElementById("followupLoginBtn"),
  followupAuthControls: document.getElementById("followupAuthControls"),
  followupForm: document.getElementById("followupForm"),
  followupInput: document.getElementById("followupInput"),
  followupSendBtn: document.getElementById("followupSendBtn"),

  // Auth Modal
  authTabLogin: document.getElementById("authTabLogin"),
  authTabRegister: document.getElementById("authTabRegister"),
  authErrorBanner: document.getElementById("authErrorBanner"),
  loginForm: document.getElementById("loginForm"),
  loginIdentifier: document.getElementById("loginIdentifier"),
  loginPassword: document.getElementById("loginPassword"),
  loginSubmitBtn: document.getElementById("loginSubmitBtn"),
  registerForm: document.getElementById("registerForm"),
  regUsername: document.getElementById("regUsername"),
  regEmail: document.getElementById("regEmail"),
  regPassword: document.getElementById("regPassword"),
  registerSubmitBtn: document.getElementById("registerSubmitBtn"),
  continueGuestBtn: document.getElementById("continueGuestBtn"),

  // Settings / Rename / Delete Modals
  settingThemeSelect: document.getElementById("settingThemeSelect"),
  settingDefaultMode: document.getElementById("settingDefaultMode"),
  settingPrimaryLlm: document.getElementById("settingPrimaryLlm"),
  settingRedactSource: document.getElementById("settingRedactSource"),
  settingLangsmithTracing: document.getElementById("settingLangsmithTracing"),
  settingsProviderList: document.getElementById("settingsProviderList"),
  settingsRuntimeInfo: document.getElementById("settingsRuntimeInfo"),
  settingsStatusBanner: document.getElementById("settingsStatusBanner"),
  importEnvKeysBtn: document.getElementById("importEnvKeysBtn"),
  envKeyFileInput: document.getElementById("envKeyFileInput"),
  saveSettingsBtn: document.getElementById("saveSettingsBtn"),

  renameInput: document.getElementById("renameInput"),
  confirmRenameBtn: document.getElementById("confirmRenameBtn"),
  deleteTargetName: document.getElementById("deleteTargetName"),
  confirmDeleteBtn: document.getElementById("confirmDeleteBtn"),
};

const authModal = new window.bootstrap.Modal(document.getElementById("authModal"));
const settingsModal = new window.bootstrap.Modal(document.getElementById("settingsModal"));
const renameModal = new window.bootstrap.Modal(document.getElementById("renameModal"));
const deleteModal = new window.bootstrap.Modal(document.getElementById("deleteModal"));

/* ---------------- Helpers ---------------- */

function getUserInitials(name) {
  const parts = String(name || "")
    .trim()
    .split(/\s+/)
    .filter(Boolean);
  if (!parts.length) return "G";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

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
    if (mount) mountInChatReport(mount, state.activeDetail, { isGuest: state.isGuest });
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

/* ---------------- Auth & Guest Gating ---------------- */

function switchAuthTab(tab) {
  const isLogin = tab !== "register";
  el.authTabLogin.classList.toggle("active", isLogin);
  el.authTabRegister.classList.toggle("active", !isLogin);
  el.loginForm.classList.toggle("d-none", !isLogin);
  el.registerForm.classList.toggle("d-none", isLogin);
  el.authErrorBanner.classList.add("d-none");
}

function openAuthModal(tab = "login") {
  switchAuthTab(tab);
  authModal.show();
}

function syncAuthUI() {
  const isAuth = Boolean(state.user);
  state.isGuest = !isAuth;
  setApiGuestMode(state.isGuest);

  // Bottom sidebar profile
  if (isAuth) {
    const name = state.user.username || state.user.email;
    el.sidebarUserAvatar.textContent = getUserInitials(name);
    el.sidebarUserName.textContent = name;
    el.sidebarUserSub.textContent = state.user.email;
    el.menuProfileEmail.textContent = state.user.email;
    el.menuLoginRow.classList.add("d-none");
    el.menuLogoutRow.classList.remove("d-none");
    el.topbarAuthBtn.classList.add("d-none");
  } else {
    el.sidebarUserAvatar.textContent = "G";
    el.sidebarUserName.textContent = "Guest";
    el.sidebarUserSub.textContent = "Quick mode • Not saved";
    el.menuProfileEmail.textContent = "Guest session (not stored)";
    el.menuLoginRow.classList.remove("d-none");
    el.menuLogoutRow.classList.add("d-none");
    el.topbarAuthBtn.classList.remove("d-none");
  }

  // Enforce Guest limitations vs full authenticated mode
  el.guestNoticeBar.classList.toggle("d-none", isAuth);
  el.uploadLimitHint.textContent = isAuth
    ? "Up to 20 Python files • Safe in-memory extraction, never executed"
    : "Up to 10 Python files (Guest limit) • Safe in-memory extraction, never executed";

  Array.from(el.repoMaxFiles.options).forEach((opt) => {
    const val = Number(opt.value);
    if (!isAuth && val > 10) {
      opt.disabled = true;
    } else {
      opt.disabled = false;
    }
  });
  if (!isAuth) {
    el.repoMaxFiles.value = "10";
    setReviewMode("quick");
  } else {
    setReviewMode(state.defaultMode);
  }

  el.followupGuestBanner.classList.toggle("d-none", isAuth);
  el.followupAuthControls.classList.toggle("d-none", !isAuth);
}

/* ---------------- Mode & Pill Method Switching ---------------- */

function setReviewMode(mode) {
  if (state.isGuest && mode === "ai") {
    state.selectedMode = "quick";
  } else {
    state.selectedMode = mode === "quick" ? "quick" : "ai";
  }
  const isAi = state.selectedMode === "ai";
  el.reviewModePillBtn.classList.toggle("active", isAi);
  el.reviewModePillBtn.classList.toggle("locked", state.isGuest);
  el.reviewModeLabel.textContent = state.isGuest
    ? "Quick Only (Guest)"
    : isAi
      ? "5-Agent AI"
      : "Quick Static";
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
  if (state.isGuest) {
    state.historyItems = [];
    renderHistorySidebar();
    return;
  }
  try {
    const data = await api.fetchHistory(el.historySearchInput.value || "");
    state.historyItems = data.items || [];
    renderHistorySidebar();
  } catch (err) {
    el.historyGroups.innerHTML = `<div class="px-3 py-2 small text-danger">${escapeHtml(err.message)}</div>`;
  }
}

function renderHistorySidebar() {
  if (state.isGuest) {
    el.historyGroups.innerHTML = `
      <div class="px-3 py-3 small d-flex flex-column gap-2" style="color: var(--dm-text-subtle);">
        <div>Guest mode reviews are temporary and not stored.</div>
        <button type="button" id="sidebarGuestLoginBtn" class="dm-btn-secondary py-1 px-2 text-start">Log in to save history</button>
      </div>`;
    document.getElementById("sidebarGuestLoginBtn")?.addEventListener("click", () => openAuthModal("login"));
    return;
  }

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

function renderCompletedDetail(detail, { updateUrl = true } = {}) {
  destroyReportCharts();
  state.activeAnalysisId = detail.analysis_id;
  state.activeDetail = detail;

  const title = detail.title || detail.filename;
  el.topbarTitle.textContent = title;
  el.topbarScorePill.textContent = `${detail.overall_score}/100`;
  el.topbarScorePill.classList.remove("d-none");

  const modeBadge = `${(detail.submission_type || "code").toUpperCase()} • ${detail.used_ai ? "5-Agent AI" : "Quick Static"}`;
  const intro = detail.used_ai
    ? "I've completed the multi-agent review across structure, bugs, security, optimization, and supervisor verification:"
    : state.isGuest
      ? "I've completed the Guest quick static + ML check (not saved to history):"
      : "I've completed the quick static + ML check across your code:";

  el.welcomeScreen.classList.add("d-none");
  el.conversationThread.classList.remove("d-none");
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

  mountInChatReport(document.getElementById("activeReportMount"), detail, { isGuest: state.isGuest });
  el.followupDock.classList.remove("d-none");
  renderHistorySidebar();
  if (updateUrl && !state.isGuest) {
    window.history.replaceState({}, "", `/?analysis=${encodeURIComponent(detail.analysis_id)}`);
  }
  scrollToBottom();
}

async function loadConversation(analysisId) {
  if (!analysisId || state.isGuest) return;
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
    renderCompletedDetail(detail, { updateUrl: true });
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

      if (snap.status === "completed") {
        if (snap.persisted === false && snap.result) {
          renderCompletedDetail(snap.result, { updateUrl: false });
        } else if (snap.analysis_id) {
          await refreshHistory();
          await loadConversation(snap.analysis_id);
        }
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

  const effectiveMode = state.isGuest ? "quick" : state.selectedMode;

  if (state.inputMethod === "repository") {
    const url = (el.repoUrlInput.value || "").trim();
    if (!/^https:\/\/github\.com\/[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+/i.test(url)) {
      el.composerErrorMsg.textContent = "Enter a valid public GitHub URL (e.g. https://github.com/username/project-name).";
      el.composerErrorMsg.classList.remove("d-none");
      return;
    }
    const maxFiles = state.isGuest ? 10 : Number(el.repoMaxFiles.value) || 15;
    launchTrackedJob({
      label: url.replace(/^https?:\/\/github\.com\//i, "").replace(/\.git$/i, ""),
      badgeLabel: `REPOSITORY • ${effectiveMode.toUpperCase()}`,
      previewText: `Repository URL: ${url}\nMax inspected files: ${maxFiles}`,
      launcher: () => api.startRepositoryJob({ repositoryUrl: url, mode: effectiveMode, maxFiles }),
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
      badgeLabel: `${isZip ? "ZIP ARCHIVE" : "FILES"} • ${effectiveMode.toUpperCase()}`,
      previewText: files.map((f) => `- ${f.name} (${formatBytes(f.size)})`).join("\n"),
      launcher: () => api.startFilesJob({ files, mode: effectiveMode }),
    });
    return;
  }

  const code = el.codeTextarea.value || "";
  const filename = (el.pasteFilenameInput.value || "").trim() || "review_snippet.py";
  if (!code.trim()) {
    el.composerErrorMsg.textContent = "Paste Python code into the editor before submitting.";
    el.composerErrorMsg.classList.remove("d-none");
    return;
  }
  launchTrackedJob({
    label: filename,
    badgeLabel: `CODE • ${effectiveMode.toUpperCase()}`,
    previewText: code.split("\n").slice(0, 14).join("\n").slice(0, 700),
    launcher: () => api.startCodeJob({ code, filename, mode: effectiveMode }),
  });
});

/* ---------------- Follow-Up Q&A ---------------- */

async function submitFollowUp(questionText) {
  if (state.isGuest) {
    openAuthModal("login");
    return;
  }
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

/* ---------------- Settings & Custom API Key Upload ---------------- */

function renderProviderSourceBadge(p) {
  if (p.source === "custom") return '<span class="dm-tag tool">Custom Key Active</span>';
  if (p.configured) return '<span class="dm-tag tool">Server Default Ready</span>';
  return '<span class="dm-tag">Not Configured</span>';
}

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

    el.settingsProviderList.innerHTML = (cfg.providers || [])
      .map(
        (p) => `
        <div class="dm-key-row">
          <div class="d-flex align-items-center justify-content-between gap-2 flex-wrap">
            <div>
              <strong class="text-uppercase">${escapeHtml(p.provider)}</strong>
              <span class="ms-2" style="color: var(--dm-text-muted);">Primary: <code>${escapeHtml(p.primary_model)}</code> • Fast: <code>${escapeHtml(p.fast_model)}</code></span>
            </div>
            <div class="d-flex align-items-center gap-2">
              ${renderProviderSourceBadge(p)}
              ${
                p.source === "custom"
                  ? `<button type="button" class="dm-mini-text-btn text-danger" data-clear-key="${escapeHtml(p.provider)}">Remove Key</button>`
                  : ""
              }
            </div>
          </div>
          <input
            id="keyInput_${escapeHtml(p.provider)}"
            class="form-control form-control-sm"
            type="password"
            autocomplete="off"
            placeholder="${
              p.source === "custom"
                ? `Custom ${p.provider.toUpperCase()} key saved (enter new key to replace)`
                : `Paste your own ${p.provider.toUpperCase()} API key (optional)`
            }"
          />
        </div>`
      )
      .join("");

    el.settingsProviderList.querySelectorAll("[data-clear-key]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const provider = btn.getAttribute("data-clear-key");
        try {
          await api.updateSettings({ api_keys: { [provider]: "" } });
          await loadSettingsView();
          el.settingsStatusBanner.textContent = `Removed custom ${provider.toUpperCase()} key.`;
          el.settingsStatusBanner.className = "small text-success";
        } catch (err) {
          el.settingsStatusBanner.textContent = `Failed to remove key: ${err.message}`;
          el.settingsStatusBanner.className = "small text-danger";
        }
      });
    });

    el.settingsRuntimeInfo.textContent = `Database: ${cfg.database_backend} • Redis: ${cfg.redis_backend || "in-memory"} • MLflow: ${cfg.mlflow_model_name} (${cfg.mlflow_model_version}) • Env: ${cfg.environment}`;
  } catch (err) {
    el.settingsStatusBanner.textContent = `Failed to load settings: ${err.message}`;
    el.settingsStatusBanner.className = "small text-danger";
  }
}

el.importEnvKeysBtn.addEventListener("click", () => el.envKeyFileInput.click());

el.envKeyFileInput.addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  e.target.value = "";
  if (!file) return;
  try {
    const raw = await file.text();
    const lines = raw.split(/\r?\n/);
    let matched = 0;
    const keyMap = {
      GOOGLE_API_KEY: "keyInput_gemini",
      GEMINI_API_KEY: "keyInput_gemini",
      OPENAI_API_KEY: "keyInput_openai",
      GROQ_API_KEY: "keyInput_groq",
    };
    for (const line of lines) {
      const cleaned = line.trim();
      if (!cleaned || cleaned.startsWith("#")) continue;
      const eqIdx = cleaned.indexOf("=");
      if (eqIdx > 0) {
        const k = cleaned.slice(0, eqIdx).trim().toUpperCase();
        const v = cleaned.slice(eqIdx + 1).trim().replace(/^["']|["']$/g, "");
        const targetId = keyMap[k];
        if (targetId && v) {
          const inputEl = document.getElementById(targetId);
          if (inputEl) {
            inputEl.value = v;
            matched += 1;
          }
        }
      }
    }
    el.settingsStatusBanner.textContent = matched
      ? `Loaded ${matched} API key(s) from ${file.name}. Click "Save Preferences & Keys" to apply.`
      : `No GOOGLE_API_KEY, OPENAI_API_KEY, or GROQ_API_KEY entries found in ${file.name}.`;
    el.settingsStatusBanner.className = matched ? "small text-success" : "small text-warning";
  } catch (err) {
    el.settingsStatusBanner.textContent = `Could not read file: ${err.message}`;
    el.settingsStatusBanner.className = "small text-danger";
  }
});

el.saveSettingsBtn.addEventListener("click", async () => {
  applyTheme(el.settingThemeSelect.value);
  state.defaultMode = el.settingDefaultMode.value === "quick" ? "quick" : "ai";
  localStorage.setItem("dm_default_mode", state.defaultMode);
  if (!state.isGuest) setReviewMode(state.defaultMode);

  const apiKeysPayload = {};
  ["gemini", "openai", "groq"].forEach((provider) => {
    const inp = document.getElementById(`keyInput_${provider}`);
    if (inp && inp.value.trim()) {
      apiKeysPayload[provider] = inp.value.trim();
    }
  });

  const payload = {
    default_primary_llm: el.settingPrimaryLlm.value,
    redact_source_in_traces: el.settingRedactSource.checked,
    langsmith_tracing: el.settingLangsmithTracing.checked,
  };
  if (Object.keys(apiKeysPayload).length) {
    payload.api_keys = apiKeysPayload;
  }

  try {
    await api.updateSettings(payload);
    await loadSettingsView();
    el.settingsStatusBanner.textContent = "Preferences and keys saved securely.";
    el.settingsStatusBanner.className = "small text-success";
  } catch (err) {
    el.settingsStatusBanner.textContent = `Save failed: ${err.message}`;
    el.settingsStatusBanner.className = "small text-danger";
  }
});

/* ---------------- Auth Modal Handlers ---------------- */

el.authTabLogin.addEventListener("click", () => switchAuthTab("login"));
el.authTabRegister.addEventListener("click", () => switchAuthTab("register"));

async function handleAuthSuccess(authResp) {
  state.user = authResp.user;
  sessionStorage.removeItem("dm_guest_chosen");
  syncAuthUI();
  authModal.hide();
  resetToWelcome();
  await Promise.all([refreshHistory(), loadSettingsView()]);
}

el.loginForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  el.authErrorBanner.classList.add("d-none");
  el.loginSubmitBtn.disabled = true;
  try {
    const resp = await api.login({
      identifier: el.loginIdentifier.value,
      password: el.loginPassword.value,
    });
    el.loginPassword.value = "";
    await handleAuthSuccess(resp);
  } catch (err) {
    el.authErrorBanner.textContent = err.message || "Login failed.";
    el.authErrorBanner.classList.remove("d-none");
  } finally {
    el.loginSubmitBtn.disabled = false;
  }
});

el.registerForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  el.authErrorBanner.classList.add("d-none");
  el.registerSubmitBtn.disabled = true;
  try {
    const resp = await api.register({
      username: el.regUsername.value,
      email: el.regEmail.value,
      password: el.regPassword.value,
    });
    el.regPassword.value = "";
    await handleAuthSuccess(resp);
  } catch (err) {
    el.authErrorBanner.textContent = err.message || "Sign up failed.";
    el.authErrorBanner.classList.remove("d-none");
  } finally {
    el.registerSubmitBtn.disabled = false;
  }
});

el.continueGuestBtn.addEventListener("click", async () => {
  sessionStorage.setItem("dm_guest_chosen", "1");
  try {
    await api.enterGuestMode();
  } catch {
    // Client guest state still applies even if request fails
  }
  state.user = null;
  syncAuthUI();
  authModal.hide();
  await Promise.all([refreshHistory(), loadSettingsView()]);
});

async function handleLogout() {
  try {
    await api.logout();
  } catch {
    // Ignore logout network issue
  }
  state.user = null;
  sessionStorage.removeItem("dm_guest_chosen");
  syncAuthUI();
  resetToWelcome();
  await Promise.all([refreshHistory(), loadSettingsView()]);
  openAuthModal("login");
}

/* ---------------- Rename, Delete & Navigation Wiring ---------------- */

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
el.menuOpenSettingsBtn.addEventListener("click", () => {
  loadSettingsView();
  settingsModal.show();
});
el.menuLoginBtn.addEventListener("click", () => openAuthModal("login"));
el.topbarAuthBtn.addEventListener("click", () => openAuthModal("login"));
el.guestNoticeLoginBtn.addEventListener("click", () => openAuthModal("login"));
el.followupLoginBtn.addEventListener("click", () => openAuthModal("login"));
el.menuLogoutBtn.addEventListener("click", handleLogout);

el.reviewModePillBtn.addEventListener("click", () => {
  if (state.isGuest) {
    el.composerErrorMsg.textContent = "Sign in to unlock the 5-Agent AI workflow. Guests run Quick Static + ML reviews.";
    el.composerErrorMsg.classList.remove("d-none");
    openAuthModal("login");
    return;
  }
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
  setInputMethod("repository");
  syncCodeEditor();
  if (window.innerWidth <= 900) toggleSidebar(false);

  try {
    const me = await api.fetchAuthMe();
    state.user = me.authenticated ? me.user : null;
  } catch {
    state.user = null;
  }
  syncAuthUI();

  await Promise.all([refreshHistory(), loadSettingsView()]);

  const params = new URLSearchParams(window.location.search);
  const aid = params.get("analysis");
  if (aid && !state.isGuest) {
    await loadConversation(aid);
  } else if (params.get("open") === "settings") {
    settingsModal.show();
  } else if (state.isGuest && sessionStorage.getItem("dm_guest_chosen") !== "1") {
    openAuthModal("login");
  }
}

bootstrap();
