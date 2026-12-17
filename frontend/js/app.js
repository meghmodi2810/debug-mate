/* Shared Debug Mate frontend utilities, theme switcher, and API helpers. */

const DM = (() => {
  const THEME_KEY = "debug-mate-theme";

  function getSavedTheme() {
    const saved = localStorage.getItem(THEME_KEY);
    if (saved === "dark" || saved === "light") return saved;
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches
      ? "dark"
      : "light";
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-bs-theme", theme);
    localStorage.setItem(THEME_KEY, theme);
    const btn = document.getElementById("themeToggleBtn");
    if (btn) {
      btn.textContent = theme === "dark" ? "Light Mode" : "Dark Mode";
    }
    window.dispatchEvent(new CustomEvent("dm:theme-changed", { detail: { theme } }));
  }

  function initNavbar(activePage) {
    const navHtml = `
      <nav class="navbar navbar-expand-md dm-navbar py-2 sticky-top">
        <div class="container">
          <a class="dm-brand d-flex align-items-center gap-2 fs-5" href="/dashboard.html">
            <span class="badge text-bg-primary rounded-2 px-2 py-1">DM</span>
            <span>Debug Mate</span>
          </a>
          <button class="navbar-toggler" type="button" data-bs-toggle="collapse" data-bs-target="#dmNav">
            <span class="navbar-toggler-icon"></span>
          </button>
          <div class="collapse navbar-collapse" id="dmNav">
            <div class="navbar-nav ms-auto align-items-md-center gap-1 mt-2 mt-md-0">
              <a class="dm-nav-link ${activePage === "dashboard" ? "active" : ""}" href="/dashboard.html">Overview</a>
              <a class="dm-nav-link ${activePage === "analyze" ? "active" : ""}" href="/analyze.html">Scan Code</a>
              <a class="dm-nav-link ${activePage === "history" ? "active" : ""}" href="/history.html">History</a>
              <a class="dm-nav-link ${activePage === "settings" ? "active" : ""}" href="/settings.html">Settings</a>
              <button id="themeToggleBtn" class="btn btn-sm btn-outline-secondary ms-md-2" type="button"></button>
            </div>
          </div>
        </div>
      </nav>
    `;
    const host = document.getElementById("navbar-host");
    if (host) host.innerHTML = navHtml;

    applyTheme(getSavedTheme());
    const btn = document.getElementById("themeToggleBtn");
    if (btn) {
      btn.addEventListener("click", () => {
        const next = document.documentElement.getAttribute("data-bs-theme") === "dark" ? "light" : "dark";
        applyTheme(next);
      });
    }
  }

  function escapeHtml(text) {
    const div = document.createElement("div");
    div.textContent = text == null ? "" : String(text);
    return div.innerHTML;
  }

  function formatDate(isoStr) {
    if (!isoStr) return "-";
    const d = new Date(isoStr);
    return d.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function scoreTone(score) {
    if (score >= 85) return { cls: "text-bg-success", label: "Healthy" };
    if (score >= 60) return { cls: "text-bg-warning", label: "Needs Attention" };
    return { cls: "text-bg-danger", label: "High Risk" };
  }

  function severityBadge(sev) {
    const key = (sev || "low").toLowerCase();
    const label = key.charAt(0).toUpperCase() + key.slice(1);
    return `<span class="badge dm-badge-${escapeHtml(key)}">${escapeHtml(label)}</span>`;
  }

  function categoryLabel(cat) {
    const map = {
      bug: "Bug / Error",
      security: "Security",
      performance: "Speed",
      maintainability: "Cleanliness",
    };
    return map[cat] || cat;
  }

  function chartColors() {
    const dark = document.documentElement.getAttribute("data-bs-theme") === "dark";
    return {
      text: dark ? "#cbd5e1" : "#475569",
      grid: dark ? "rgba(148, 163, 184, 0.14)" : "rgba(15, 23, 42, 0.08)",
    };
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
    initNavbar,
    escapeHtml,
    formatDate,
    scoreTone,
    severityBadge,
    categoryLabel,
    chartColors,
    apiJson,
  };
})();
