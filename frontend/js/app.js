/* Shared light-mode Bento navigation, search shortcut, tooltips, and API helpers. */

const DM = (() => {
  function initShell(activePage) {
    const shell = document.getElementById("shell-host");
    if (!shell) return;

    shell.innerHTML = `
      <header class="dm-topbar py-2">
        <div class="container d-flex flex-wrap align-items-center justify-content-between gap-2">
          <a class="dm-brand" href="/dashboard.html">
            <span class="dm-brand-mark">DM</span>
            <span>Debug Mate</span>
          </a>

          <form id="globalSearchForm" class="dm-search-wrap d-none d-sm-block">
            <input id="globalSearchInput" type="search" class="dm-search-input" placeholder="Search past scans..." />
            <span class="dm-kbd">Ctrl K</span>
          </form>

          <div class="d-flex align-items-center gap-2">
            <a href="/analyze.html" class="btn btn-dark btn-sm px-3 fw-medium">+ Scan Code</a>
          </div>
        </div>
      </header>

      <nav class="dm-tabs-bar">
        <div class="container">
          <div class="dm-tab-list">
            <a class="dm-tab ${activePage === "dashboard" ? "active" : ""}" href="/dashboard.html">High level summary</a>
            <a class="dm-tab ${activePage === "analyze" ? "active" : ""}" href="/analyze.html">Scan &amp; Analyze</a>
            <a class="dm-tab ${activePage === "history" ? "active" : ""}" href="/history.html">Reports &amp; History</a>
            <a class="dm-tab ${activePage === "settings" ? "active" : ""}" href="/settings.html">Settings</a>
          </div>
        </div>
      </nav>
    `;

    // Global Ctrl+K / Cmd+K search focus
    const searchInput = document.getElementById("globalSearchInput");
    const searchForm = document.getElementById("globalSearchForm");
    if (searchInput && searchForm) {
      document.addEventListener("keydown", (e) => {
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
          e.preventDefault();
          searchInput.focus();
        }
      });
      searchForm.addEventListener("submit", (e) => {
        e.preventDefault();
        const q = searchInput.value.trim();
        window.location.href = q
          ? `/history.html?search=${encodeURIComponent(q)}`
          : "/history.html";
      });
    }

    initTooltips();
  }

  function initTooltips() {
    if (!window.bootstrap || !window.bootstrap.Tooltip) return;
    document.querySelectorAll('[data-bs-toggle="tooltip"]').forEach((el) => {
      window.bootstrap.Tooltip.getOrCreateInstance(el);
    });
  }

  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text == null ? "" : String(text);
    return div.innerHTML;
  }

  function formatDate(isoStr) {
    if (!isoStr) return "-";
    return new Date(isoStr).toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function scoreInfo(score) {
    if (score >= 85) return { cls: "text-success", pill: "bg-success-subtle text-success border border-success-subtle", label: "Healthy" };
    if (score >= 60) return { cls: "text-warning", pill: "bg-warning-subtle text-warning-emphasis border border-warning-subtle", label: "Needs Attention" };
    return { cls: "text-danger", pill: "bg-danger-subtle text-danger border border-danger-subtle", label: "High Risk" };
  }

  function severityBadge(sev) {
    const key = (sev || "low").toLowerCase();
    const label = key.charAt(0).toUpperCase() + key.slice(1);
    return `<span class="badge dm-sev-${escapeHtml(key)} fw-semibold">${escapeHtml(label)}</span>`;
  }

  function categoryLabel(cat) {
    const map = {
      bug: "Bug / Defect",
      security: "Security Risk",
      performance: "Performance",
      maintainability: "Maintainability",
    };
    return map[cat] || cat;
  }

  async function apiJson(url, options = {}) {
    const resp = await fetch(url, options);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.detail || `Request failed (${resp.status})`);
    }
    return data;
  }

  return {
    initShell,
    initTooltips,
    escapeHtml,
    formatDate,
    scoreInfo,
    severityBadge,
    categoryLabel,
    apiJson,
  };
})();
