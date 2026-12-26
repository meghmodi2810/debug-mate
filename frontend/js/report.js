/**
 * Debug Mate In-Conversation Report & Chart.js Visualizations.
 * Populates metrics, charts, and collapsible sections strictly from real backend data.
 */

import { api } from "/js/api.js";
import { escapeHtml, renderMarkdown } from "/js/highlight.js";

const chartPool = [];

export function destroyReportCharts() {
  while (chartPool.length > 0) {
    const ch = chartPool.pop();
    try {
      ch.destroy();
    } catch {
      // Ignore already disposed chart
    }
  }
}

function chartColors() {
  const isLight = document.documentElement.getAttribute("data-theme") === "light";
  return {
    text: isLight ? "#444444" : "#b8b8b8",
    grid: isLight ? "rgba(0,0,0,0.08)" : "rgba(255,255,255,0.08)",
  };
}

function scoreColor(score) {
  if (score >= 85) return "#10a37f";
  if (score >= 65) return "#eab308";
  if (score >= 40) return "#f97316";
  return "#ef4444";
}

function securityStatusBadge(detail) {
  const secFindings = (detail.findings || []).filter((f) => f.finding_category === "security");
  if (secFindings.some((f) => f.severity === "critical")) return { label: "Critical Risk", cls: "dm-sev-critical" };
  if (secFindings.some((f) => f.severity === "high")) return { label: "High Risk", cls: "dm-sev-high" };
  if (secFindings.length > 0) return { label: "Moderate", cls: "dm-sev-medium" };
  return { label: "Clean", cls: "tool" };
}

function renderFindingRow(finding, { isSecurity = false } = {}) {
  const sev = finding.severity || "low";
  const originTag = finding.confirmed_by_tool
    ? `<span class="dm-tag tool">Tool-Confirmed${finding.tool_reference ? ` (${escapeHtml(finding.tool_reference)})` : ""}</span>`
    : `<span class="dm-tag">AI-Inferred (${escapeHtml(finding.agent_type)})</span>`;

  const mlBadge = finding.ml_category
    ? `<span class="dm-tag" title="MLflow Classifier Cross-Check">ML: ${escapeHtml(finding.ml_category)} (${Math.round((finding.ml_confidence || 0) * 100)}%)</span>`
    : "";

  const links = (finding.citation_urls || [])
    .filter((u) => /^https?:\/\//i.test(u))
    .map(
      (u) =>
        `<a href="${escapeHtml(u)}" target="_blank" rel="noopener noreferrer" class="small me-2" style="color: var(--dm-accent);">${escapeHtml(u)}</a>`
    )
    .join("");

  const copyPayload = `${finding.title} (${finding.file_path}:${finding.line_number})\nFix: ${finding.recommendation}`;

  return `
    <article class="dm-finding-row" data-severity="${escapeHtml(sev)}">
      <div class="d-flex align-items-start justify-content-between gap-2 flex-wrap mb-1">
        <div class="d-flex align-items-center gap-2 flex-wrap">
          <span class="dm-sev dm-sev-${escapeHtml(sev)}">${escapeHtml(sev)}</span>
          <strong style="font-size: 13.5px;">${escapeHtml(finding.title)}</strong>
          ${isSecurity ? originTag : `<span class="dm-tag">${escapeHtml(finding.agent_type)}</span>`}
          ${mlBadge}
        </div>
        <div class="d-flex align-items-center gap-2">
          <code class="small">${escapeHtml(finding.file_path)}:${Number(finding.line_number) || 1}</code>
          <button type="button" class="dm-mini-text-btn dm-copy-btn" data-copy-text="${escapeHtml(copyPayload)}">Copy</button>
        </div>
      </div>
      <div class="small mb-2" style="color: var(--dm-text-muted);">${renderMarkdown(finding.description)}</div>
      <div class="small p-2 rounded" style="background: var(--dm-code-bg); border: 1px solid var(--dm-border);">
        <strong style="color: var(--dm-accent);">Suggested Fix:</strong>
        <div class="mt-1">${renderMarkdown(finding.recommendation)}</div>
      </div>
      ${links ? `<div class="mt-1">${links}</div>` : ""}
    </article>`;
}

function buildSection({ id, title, count, bodyHtml, open = true }) {
  return `
    <div class="dm-sec-card">
      <button
        class="dm-sec-toggle"
        type="button"
        data-bs-toggle="collapse"
        data-bs-target="#${escapeHtml(id)}"
        aria-expanded="${open ? "true" : "false"}"
      >
        <span class="d-inline-flex align-items-center gap-2">
          <span>${escapeHtml(title)}</span>
          <span class="dm-tag">${count}</span>
        </span>
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <polyline points="6 9 12 15 18 9"/>
        </svg>
      </button>
      <div id="${escapeHtml(id)}" class="collapse ${open ? "show" : ""}">
        <div class="dm-sec-body">${bodyHtml}</div>
      </div>
    </div>`;
}

function buildMaintainabilityBody(detail, maintFindings) {
  const chunks = [];
  const ca = detail.code_analysis;
  if (ca) {
    if (ca.architecture_summary) {
      chunks.push(`<div class="small mt-2 mb-2"><strong>Structure Summary:</strong> ${escapeHtml(ca.architecture_summary)}</div>`);
    }
    const concerns = Array.isArray(ca.maintainability_concerns) ? ca.maintainability_concerns : [];
    if (concerns.length) {
      chunks.push(
        `<div class="small mb-2"><strong>Maintainability Observations:</strong><ul class="mb-0 ps-3 mt-1">${concerns
          .map((c) => `<li>${escapeHtml(c)}</li>`)
          .join("")}</ul></div>`
      );
    }
    const hotspots = Array.isArray(ca.complexity_hotspots) ? ca.complexity_hotspots : [];
    if (hotspots.length) {
      chunks.push(
        `<div class="small mb-2"><strong>Complexity Hotspots:</strong><ul class="mb-0 ps-3 mt-1">${hotspots
          .map((h) => `<li><code>${escapeHtml(h)}</code></li>`)
          .join("")}</ul></div>`
      );
    }
  }
  if (maintFindings.length) {
    chunks.push(maintFindings.map((f) => renderFindingRow(f)).join(""));
  }
  return chunks.length
    ? chunks.join("")
    : '<div class="small py-2" style="color: var(--dm-text-muted);">No maintainability issues reported.</div>';
}

export function mountInChatReport(containerEl, detail, { isGuest = false } = {}) {
  destroyReportCharts();
  const suffix = (detail.analysis_id || "rep").replace(/[^a-zA-Z0-9]/g, "").slice(0, 8);
  const findings = detail.findings || [];
  const bugs = findings.filter((f) => f.finding_category === "bug");
  const sec = findings.filter((f) => f.finding_category === "security");
  const opt = findings.filter((f) => f.finding_category === "performance");
  const maint = findings.filter((f) => f.finding_category === "maintainability");

  const secBadge = securityStatusBadge(detail);
  const durationText = detail.duration_ms ? `${(detail.duration_ms / 1000).toFixed(1)}s` : "—";
  const toolCount = findings.filter((f) => f.confirmed_by_tool).length;
  const aiCount = findings.length - toolCount;
  const hasFindings = findings.length > 0;

  const plainSummary = [
    `Debug Mate Review — ${detail.title || detail.filename}`,
    `Score: ${detail.overall_score}/100 | Findings: ${detail.total_findings} | Status: ${detail.analysis_status}`,
    `Summary: ${detail.summary}`,
    ...findings.map(
      (f, i) => `${i + 1}. [${f.severity.toUpperCase()}] ${f.title} (${f.file_path}:${f.line_number}) — ${f.recommendation}`
    ),
  ].join("\n");

  const sevChartId = `dmSev_${suffix}`;
  const catChartId = `dmCat_${suffix}`;

  const refsHtml = (detail.citations || [])
    .filter((u) => /^https?:\/\//i.test(u))
    .map(
      (u) => `<li><a href="${escapeHtml(u)}" target="_blank" rel="noopener noreferrer" style="color: var(--dm-accent);">${escapeHtml(u)}</a></li>`
    )
    .join("");

  containerEl.innerHTML = `
    <div class="dm-report-wrap" data-report-root="${escapeHtml(suffix)}">
      <div class="dm-card">
        <div class="d-flex align-items-start justify-content-between gap-2 flex-wrap mb-2">
          <div>
            <div class="small" style="color: var(--dm-text-muted);">
              ${escapeHtml((detail.submission_type || "code").toUpperCase())} • ${escapeHtml(detail.programming_language)} • ${detail.used_ai ? "5-Agent AI + Static" : "Quick Static + ML"}
            </div>
            <div class="fw-semibold" style="font-size: 15px;">${escapeHtml(detail.title || detail.filename)}</div>
          </div>
          <div class="d-flex align-items-center gap-2 flex-wrap">
            <button type="button" class="dm-btn-secondary dm-copy-btn" data-copy-text="${escapeHtml(plainSummary)}">Copy Summary</button>
            ${
              isGuest
                ? `<button type="button" id="dm_pdf_ephemeral_${suffix}" class="dm-btn-primary">Download PDF</button>`
                : `<a class="dm-btn-primary text-decoration-none" href="${escapeHtml(api.getReportDownloadUrl(detail.analysis_id))}">Download PDF</a>`
            }
          </div>
        </div>

        <div class="small mb-3">${renderMarkdown(detail.summary)}</div>

        <div class="dm-stats-grid">
          <div class="dm-stat-tile">
            <div class="dm-stat-k">Quality Score</div>
            <div class="dm-stat-v" style="color: ${scoreColor(detail.overall_score)};">${detail.overall_score}<span class="small fw-normal" style="color:var(--dm-text-muted);">/100</span></div>
          </div>
          <div class="dm-stat-tile">
            <div class="dm-stat-k">Total Findings</div>
            <div class="dm-stat-v">${detail.total_findings}</div>
          </div>
          <div class="dm-stat-tile">
            <div class="dm-stat-k">Security</div>
            <div class="mt-1"><span class="dm-sev ${secBadge.cls === "tool" ? "dm-tag tool" : secBadge.cls}">${secBadge.label}</span></div>
          </div>
          <div class="dm-stat-tile">
            <div class="dm-stat-k">Evidence Origin</div>
            <div class="small fw-semibold mt-1">${toolCount} Tool • ${aiCount} AI</div>
          </div>
          <div class="dm-stat-tile">
            <div class="dm-stat-k">Duration</div>
            <div class="dm-stat-v">${escapeHtml(durationText)}</div>
          </div>
        </div>

        <div class="small mt-2" style="color: var(--dm-text-subtle);">
          Score starts at 100/file and deducts Critical −20, High −10, Medium −5, Low −2, Syntax Error −35.
        </div>
      </div>

      ${
        hasFindings
          ? `<div class="dm-charts-grid">
              <div class="dm-chart-box">
                <div class="small fw-semibold mb-2">Severity Distribution</div>
                <div class="dm-chart-canvas"><canvas id="${sevChartId}"></canvas></div>
              </div>
              <div class="dm-chart-box">
                <div class="small fw-semibold mb-2">Category Breakdown</div>
                <div class="dm-chart-canvas"><canvas id="${catChartId}"></canvas></div>
              </div>
            </div>`
          : `<div class="dm-card small" style="color: var(--dm-text-muted);">Clean scan — 0 findings detected across all tools and review agents.</div>`
      }

      <div class="d-flex align-items-center justify-content-between">
        <button
          id="dm_details_btn_${suffix}"
          class="dm-btn-secondary"
          type="button"
          data-bs-toggle="collapse"
          data-bs-target="#dm_details_wrap_${suffix}"
          aria-expanded="false"
          aria-controls="dm_details_wrap_${suffix}"
        >
          <span>Show details (${findings.length} finding${findings.length === 1 ? "" : "s"})</span>
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <polyline points="6 9 12 15 18 9"/>
          </svg>
        </button>
      </div>

      <div id="dm_details_wrap_${suffix}" class="collapse">
        <div class="d-flex flex-column gap-3">
          ${
            hasFindings
              ? `<div class="d-flex align-items-center justify-content-between gap-2 flex-wrap">
                  <span class="small fw-semibold">Detailed Findings</span>
                  <div class="dm-segmented" role="group" aria-label="Filter findings">
                    <button type="button" class="dm-seg-btn active" data-sev-filter="all">All (${findings.length})</button>
                    <button type="button" class="dm-seg-btn" data-sev-filter="critical">Critical (${detail.severity_counts?.critical || 0})</button>
                    <button type="button" class="dm-seg-btn" data-sev-filter="high">High (${detail.severity_counts?.high || 0})</button>
                    <button type="button" class="dm-seg-btn" data-sev-filter="medium">Medium (${detail.severity_counts?.medium || 0})</button>
                    <button type="button" class="dm-seg-btn" data-sev-filter="low">Low (${detail.severity_counts?.low || 0})</button>
                  </div>
                </div>`
              : ""
          }

          ${buildSection({
            id: `dm_bugs_${suffix}`,
            title: "Bug Detection Findings",
            count: bugs.length,
            open: bugs.length > 0,
            bodyHtml: bugs.length
              ? bugs.map((f) => renderFindingRow(f)).join("")
              : '<div class="small py-2" style="color: var(--dm-text-muted);">No bug findings reported.</div>',
          })}

          ${buildSection({
            id: `dm_sec_${suffix}`,
            title: "Security Analysis (Tool vs AI)",
            count: sec.length,
            open: sec.length > 0,
            bodyHtml: sec.length
              ? sec.map((f) => renderFindingRow(f, { isSecurity: true })).join("")
              : '<div class="small py-2" style="color: var(--dm-text-muted);">No security vulnerabilities detected.</div>',
          })}

          ${buildSection({
            id: `dm_opt_${suffix}`,
            title: "Optimization Recommendations",
            count: opt.length,
            open: opt.length > 0,
            bodyHtml: opt.length
              ? opt.map((f) => renderFindingRow(f)).join("")
              : '<div class="small py-2" style="color: var(--dm-text-muted);">No optimization issues reported.</div>',
          })}

          ${buildSection({
            id: `dm_maint_${suffix}`,
            title: "Maintainability & Code Quality",
            count: maint.length,
            open: maint.length > 0 || Boolean(detail.code_analysis),
            bodyHtml: buildMaintainabilityBody(detail, maint),
          })}

          ${
            refsHtml
              ? buildSection({
                  id: `dm_refs_${suffix}`,
                  title: "RAG Documentation & OWASP References",
                  count: detail.citations.length,
                  open: false,
                  bodyHtml: `<ul class="small mb-0 ps-3 pt-2">${refsHtml}</ul>`,
                })
              : ""
          }
        </div>
      </div>
    </div>
  `;

  const detailsWrap = document.getElementById(`dm_details_wrap_${suffix}`);
  const detailsBtn = document.getElementById(`dm_details_btn_${suffix}`);
  if (detailsWrap && detailsBtn) {
    const labelSpan = detailsBtn.querySelector("span");
    detailsWrap.addEventListener("shown.bs.collapse", (ev) => {
      if (ev.target === detailsWrap && labelSpan) labelSpan.textContent = "Hide details";
    });
    detailsWrap.addEventListener("hidden.bs.collapse", (ev) => {
      if (ev.target === detailsWrap && labelSpan) {
        labelSpan.textContent = `Show details (${findings.length} finding${findings.length === 1 ? "" : "s"})`;
      }
    });
  }

  const root = containerEl.querySelector(`[data-report-root="${suffix}"]`);
  const ephBtn = document.getElementById(`dm_pdf_ephemeral_${suffix}`);
  if (ephBtn) {
    ephBtn.addEventListener("click", async () => {
      ephBtn.disabled = true;
      const old = ephBtn.textContent;
      ephBtn.textContent = "Preparing PDF...";
      try {
        await api.downloadEphemeralPdf(detail);
      } catch (err) {
        alert(`PDF export failed: ${err.message}`);
      } finally {
        ephBtn.disabled = false;
        ephBtn.textContent = old;
      }
    });
  }
  root?.querySelectorAll("[data-sev-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.getAttribute("data-sev-filter");
      root.querySelectorAll("[data-sev-filter]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      root.querySelectorAll(".dm-finding-row").forEach((row) => {
        row.classList.toggle("d-none", target !== "all" && row.getAttribute("data-severity") !== target);
      });
    });
  });

  if (hasFindings && typeof window.Chart === "function") {
    const colors = chartColors();
    const sevCtx = document.getElementById(sevChartId);
    if (sevCtx) {
      chartPool.push(
        new window.Chart(sevCtx, {
          type: "doughnut",
          data: {
            labels: ["Critical", "High", "Medium", "Low"],
            datasets: [
              {
                data: [
                  detail.severity_counts?.critical || 0,
                  detail.severity_counts?.high || 0,
                  detail.severity_counts?.medium || 0,
                  detail.severity_counts?.low || 0,
                ],
                backgroundColor: ["#ef4444", "#f97316", "#eab308", "#3b82f6"],
                borderWidth: 0,
              },
            ],
          },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            cutout: "62%",
            plugins: {
              legend: { position: "right", labels: { color: colors.text, boxWidth: 11, font: { size: 11 } } },
            },
          },
        })
      );
    }

    const catCtx = document.getElementById(catChartId);
    if (catCtx) {
      chartPool.push(
        new window.Chart(catCtx, {
          type: "bar",
          data: {
            labels: ["Bugs", "Security", "Performance", "Maintainability"],
            datasets: [
              {
                label: "Findings",
                data: [
                  detail.category_counts?.bug || 0,
                  detail.category_counts?.security || 0,
                  detail.category_counts?.performance || 0,
                  detail.category_counts?.maintainability || 0,
                ],
                backgroundColor: ["#ef4444", "#f97316", "#10a37f", "#3b82f6"],
                borderRadius: 6,
              },
            ],
          },
          options: {
            indexAxis: "y",
            responsive: true,
            maintainAspectRatio: false,
            plugins: { legend: { display: false } },
            scales: {
              x: { beginAtZero: true, ticks: { precision: 0, color: colors.text }, grid: { color: colors.grid } },
              y: { ticks: { color: colors.text }, grid: { display: false } },
            },
          },
        })
      );
    }
  }
}
