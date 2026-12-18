/**
 * In-conversation code review report and Chart.js visualizations.
 * Uses strictly real backend data from AnalysisDetailResponse; never fabricates metrics.
 */

import { api } from "/js/api.js";
import { escapeHtml, renderMarkdown } from "/js/highlight.js";

const activeChartInstances = [];

export function destroyReportCharts() {
  while (activeChartInstances.length > 0) {
    const ch = activeChartInstances.pop();
    try {
      ch.destroy();
    } catch {
      // Ignore already-destroyed canvas
    }
  }
}

function chartThemeColors() {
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

function securityAssessmentLabel(detail) {
  const secFindings = (detail.findings || []).filter((f) => f.finding_category === "security");
  const hasCritical = secFindings.some((f) => f.severity === "critical");
  const hasHigh = secFindings.some((f) => f.severity === "high");
  if (hasCritical) return { text: "Critical Risk", cls: "cs-sev-critical" };
  if (hasHigh) return { text: "High Risk", cls: "cs-sev-high" };
  if (secFindings.length > 0) return { text: "Moderate", cls: "cs-sev-medium" };
  return { text: "No Security Flags", cls: "cs-origin-tool" };
}

function renderFindingCard(finding, { isSecurity = false } = {}) {
  const sev = finding.severity || "low";
  const originBadge = finding.confirmed_by_tool
    ? `<span class="cs-origin-badge cs-origin-tool">Tool-Confirmed${finding.tool_reference ? ` (${escapeHtml(finding.tool_reference)})` : ""}</span>`
    : `<span class="cs-origin-badge">AI-Inferred (${escapeHtml(finding.agent_type)})</span>`;

  const mlTag = finding.ml_category
    ? `<span class="cs-origin-badge" title="MLflow classifier sanity-check">ML: ${escapeHtml(finding.ml_category)} (${Math.round((finding.ml_confidence || 0) * 100)}%)</span>`
    : "";

  const safeCitations = (finding.citation_urls || [])
    .filter((u) => /^https?:\/\//i.test(u))
    .map(
      (u) =>
        `<a href="${escapeHtml(u)}" target="_blank" rel="noopener noreferrer" class="small me-2" style="color: var(--cs-accent);">${escapeHtml(u)}</a>`
    )
    .join("");

  const copyPayload = `${finding.title} (${finding.file_path}:${finding.line_number})\nFix: ${finding.recommendation}`;

  return `
    <article class="cs-finding-item" data-severity="${escapeHtml(sev)}">
      <div class="d-flex align-items-start justify-content-between gap-2 flex-wrap mb-1">
        <div class="d-flex align-items-center gap-2 flex-wrap">
          <span class="cs-sev-badge cs-sev-${escapeHtml(sev)}">${escapeHtml(sev)}</span>
          <strong style="font-size: 13.5px;">${escapeHtml(finding.title)}</strong>
          ${isSecurity ? originBadge : `<span class="cs-origin-badge">${escapeHtml(finding.agent_type)}</span>`}
          ${mlTag}
        </div>
        <div class="d-flex align-items-center gap-2">
          <code class="small">${escapeHtml(finding.file_path)}:${Number(finding.line_number) || 1}</code>
          <button type="button" class="cs-mini-action cs-copy-code-btn" data-copy-text="${escapeHtml(copyPayload)}" title="Copy finding">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <rect x="9" y="9" width="13" height="13" rx="2"/>
              <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>
            </svg>
          </button>
        </div>
      </div>
      <div class="small mb-2" style="color: var(--cs-text-muted);">${renderMarkdown(finding.description)}</div>
      <div class="small p-2 rounded" style="background-color: var(--cs-code-bg); border: 1px solid var(--cs-border);">
        <strong style="color: var(--cs-accent);">Recommended Fix:</strong>
        <div class="mt-1">${renderMarkdown(finding.recommendation)}</div>
      </div>
      ${safeCitations ? `<div class="mt-1">${safeCitations}</div>` : ""}
    </article>`;
}

function buildCollapsibleSection({ id, title, count, bodyHtml, openByDefault = true }) {
  return `
    <div class="cs-section-card">
      <button
        class="cs-section-toggle"
        type="button"
        data-bs-toggle="collapse"
        data-bs-target="#${escapeHtml(id)}"
        aria-expanded="${openByDefault ? "true" : "false"}"
      >
        <span class="d-inline-flex align-items-center gap-2">
          <span>${escapeHtml(title)}</span>
          <span class="cs-origin-badge">${count}</span>
        </span>
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <polyline points="6 9 12 15 18 9"/>
        </svg>
      </button>
      <div id="${escapeHtml(id)}" class="collapse ${openByDefault ? "show" : ""}">
        <div class="cs-section-body">
          ${bodyHtml}
        </div>
      </div>
    </div>`;
}

function buildMaintainabilityHtml(detail, maintFindings) {
  const parts = [];
  const ca = detail.code_analysis;
  if (ca) {
    if (ca.architecture_summary) {
      parts.push(`<div class="small mt-2 mb-2"><strong>Structure Overview:</strong> ${escapeHtml(ca.architecture_summary)}</div>`);
    }
    const concerns = Array.isArray(ca.maintainability_concerns) ? ca.maintainability_concerns : [];
    if (concerns.length) {
      parts.push(
        `<div class="small mb-2"><strong>Maintainability Observations:</strong><ul class="mb-0 ps-3 mt-1">${concerns
          .map((c) => `<li>${escapeHtml(c)}</li>`)
          .join("")}</ul></div>`
      );
    }
    const hotspots = Array.isArray(ca.complexity_hotspots) ? ca.complexity_hotspots : [];
    if (hotspots.length) {
      parts.push(
        `<div class="small mb-2"><strong>Complexity Hotspots:</strong><ul class="mb-0 ps-3 mt-1">${hotspots
          .map((h) => `<li><code>${escapeHtml(h)}</code></li>`)
          .join("")}</ul></div>`
      );
    }
  }
  if (maintFindings.length) {
    parts.push(maintFindings.map((f) => renderFindingCard(f)).join(""));
  }
  if (!parts.length) {
    return '<div class="small py-2" style="color: var(--cs-text-muted);">No maintainability concerns reported in this review.</div>';
  }
  return parts.join("");
}

/**
 * Render complete in-conversation analysis report and mount Chart.js charts.
 */
export function mountInChatReport(containerEl, detail) {
  destroyReportCharts();
  const suffix = (detail.analysis_id || "rep").replace(/[^a-zA-Z0-9]/g, "").slice(0, 8);
  const findings = detail.findings || [];
  const bugs = findings.filter((f) => f.finding_category === "bug");
  const sec = findings.filter((f) => f.finding_category === "security");
  const opt = findings.filter((f) => f.finding_category === "performance");
  const maint = findings.filter((f) => f.finding_category === "maintainability");

  const secBadge = securityAssessmentLabel(detail);
  const durationText = detail.duration_ms ? `${(detail.duration_ms / 1000).toFixed(1)}s` : "—";
  const toolConfirmedCount = findings.filter((f) => f.confirmed_by_tool).length;
  const aiInferredCount = findings.length - toolConfirmedCount;
  const hasAnyFindings = findings.length > 0;

  const summaryPlainText = [
    `CodeSentry AI Review — ${detail.title || detail.filename}`,
    `Score: ${detail.overall_score}/100 | Findings: ${detail.total_findings} | Status: ${detail.analysis_status}`,
    `Summary: ${detail.summary}`,
    ...findings.map(
      (f, i) => `${i + 1}. [${f.severity.toUpperCase()}] ${f.title} (${f.file_path}:${f.line_number}) — ${f.recommendation}`
    ),
  ].join("\n");

  const sevChartId = `csChartSev_${suffix}`;
  const catChartId = `csChartCat_${suffix}`;

  const citationsList = (detail.citations || [])
    .filter((u) => /^https?:\/\//i.test(u))
    .map(
      (u) => `<li><a href="${escapeHtml(u)}" target="_blank" rel="noopener noreferrer" style="color:var(--cs-accent);">${escapeHtml(u)}</a></li>`
    )
    .join("");

  containerEl.innerHTML = `
    <div class="cs-report-wrap" data-report-root="${escapeHtml(suffix)}">
      <!-- Top Summary + Actions -->
      <div class="cs-progress-card mb-0">
        <div class="d-flex align-items-start justify-content-between gap-2 flex-wrap mb-2">
          <div>
            <div class="small" style="color: var(--cs-text-muted);">
              ${escapeHtml((detail.submission_type || "code").toUpperCase())} • ${escapeHtml(detail.programming_language)} • ${detail.used_ai ? "5-Agent AI + Static" : "Quick Static + ML"}
            </div>
            <div class="fw-semibold" style="font-size: 15px;">${escapeHtml(detail.title || detail.filename)}</div>
          </div>
          <div class="d-flex align-items-center gap-2 flex-wrap">
            <button type="button" class="cs-btn-secondary cs-copy-code-btn" data-copy-text="${escapeHtml(summaryPlainText)}">
              Copy Summary
            </button>
            <a class="cs-btn-primary text-decoration-none" href="${escapeHtml(api.getReportDownloadUrl(detail.analysis_id))}">
              Download PDF
            </a>
          </div>
        </div>

        <div class="small mb-3">${renderMarkdown(detail.summary)}</div>

        <div class="cs-summary-strip">
          <div class="cs-stat-box">
            <div class="cs-stat-label">Quality Score</div>
            <div class="cs-stat-val" style="color:${scoreColor(detail.overall_score)};">${detail.overall_score}<span class="fs-6 fw-normal" style="color:var(--cs-text-muted);">/100</span></div>
          </div>
          <div class="cs-stat-box">
            <div class="cs-stat-label">Total Findings</div>
            <div class="cs-stat-val">${detail.total_findings}</div>
          </div>
          <div class="cs-stat-box">
            <div class="cs-stat-label">Security Posture</div>
            <div><span class="cs-sev-badge ${secBadge.cls}">${secBadge.text}</span></div>
          </div>
          <div class="cs-stat-box">
            <div class="cs-stat-label">Verification Mix</div>
            <div class="small fw-semibold">${toolConfirmedCount} Tool • ${aiInferredCount} AI</div>
          </div>
          <div class="cs-stat-box">
            <div class="cs-stat-label">Duration</div>
            <div class="cs-stat-val">${escapeHtml(durationText)}</div>
          </div>
        </div>
        <div class="small mt-2" style="color: var(--cs-text-subtle);">
          Scoring formula: starts at 100 per file; deducts Critical −20, High −10, Medium −5, Low −2, Syntax Error −35 (averaged across files).
        </div>
      </div>

      <!-- Interactive Charts (Real Backend Data Only) -->
      ${
        hasAnyFindings
          ? `<div class="cs-charts-grid">
              <div class="cs-chart-box">
                <div class="cs-chart-title">Findings by Severity</div>
                <div class="cs-chart-canvas-wrap"><canvas id="${sevChartId}"></canvas></div>
              </div>
              <div class="cs-chart-box">
                <div class="cs-chart-title">Category Distribution</div>
                <div class="cs-chart-canvas-wrap"><canvas id="${catChartId}"></canvas></div>
              </div>
            </div>`
          : `<div class="cs-chart-box small" style="color: var(--cs-text-muted);">No issues detected across static scanners or review agents — severity and category charts omitted cleanly.</div>`
      }

      <!-- Severity Filter Pills -->
      ${
        hasAnyFindings
          ? `<div class="d-flex align-items-center justify-content-between gap-2 flex-wrap">
              <div class="small fw-semibold">Detailed Findings</div>
              <div class="cs-segmented" role="group" aria-label="Filter findings by severity">
                <button type="button" class="cs-seg-btn active" data-sev-filter="all">All (${findings.length})</button>
                <button type="button" class="cs-seg-btn" data-sev-filter="critical">Critical (${detail.severity_counts?.critical || 0})</button>
                <button type="button" class="cs-seg-btn" data-sev-filter="high">High (${detail.severity_counts?.high || 0})</button>
                <button type="button" class="cs-seg-btn" data-sev-filter="medium">Medium (${detail.severity_counts?.medium || 0})</button>
                <button type="button" class="cs-seg-btn" data-sev-filter="low">Low (${detail.severity_counts?.low || 0})</button>
              </div>
            </div>`
          : ""
      }

      <!-- Structured Collapsible Report Sections -->
      ${buildCollapsibleSection({
        id: `sec_bugs_${suffix}`,
        title: "Bug Detection Findings",
        count: bugs.length,
        openByDefault: bugs.length > 0,
        bodyHtml: bugs.length
          ? bugs.map((f) => renderFindingCard(f)).join("")
          : '<div class="small py-2" style="color: var(--cs-text-muted);">No bug findings reported.</div>',
      })}

      ${buildCollapsibleSection({
        id: `sec_sec_${suffix}`,
        title: "Security Analysis (Tool-Confirmed vs AI-Inferred)",
        count: sec.length,
        openByDefault: sec.length > 0,
        bodyHtml: sec.length
          ? sec.map((f) => renderFindingCard(f, { isSecurity: true })).join("")
          : '<div class="small py-2" style="color: var(--cs-text-muted);">No security vulnerabilities detected.</div>',
      })}

      ${buildCollapsibleSection({
        id: `sec_opt_${suffix}`,
        title: "Optimization Recommendations",
        count: opt.length,
        openByDefault: opt.length > 0,
        bodyHtml: opt.length
          ? opt.map((f) => renderFindingCard(f)).join("")
          : '<div class="small py-2" style="color: var(--cs-text-muted);">No optimization issues reported.</div>',
      })}

      ${buildCollapsibleSection({
        id: `sec_maint_${suffix}`,
        title: "Maintainability & Code Quality",
        count: maint.length,
        openByDefault: maint.length > 0 || Boolean(detail.code_analysis),
        bodyHtml: buildMaintainabilityHtml(detail, maint),
      })}

      ${
        citationsList
          ? buildCollapsibleSection({
              id: `sec_refs_${suffix}`,
              title: "RAG Documentation & OWASP References",
              count: detail.citations.length,
              openByDefault: false,
              bodyHtml: `<ul class="small mb-0 ps-3 pt-2">${citationsList}</ul>`,
            })
          : ""
      }
    </div>
  `;

  // Wire Severity Filters
  const root = containerEl.querySelector(`[data-report-root="${suffix}"]`);
  root?.querySelectorAll("[data-sev-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.getAttribute("data-sev-filter");
      root.querySelectorAll("[data-sev-filter]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      root.querySelectorAll(".cs-finding-item").forEach((card) => {
        const cardSev = card.getAttribute("data-severity");
        card.classList.toggle("d-none", target !== "all" && cardSev !== target);
      });
    });
  });

  // Render Chart.js visualizations
  if (hasAnyFindings && typeof window.Chart === "function") {
    const colors = chartThemeColors();
    const sevCtx = document.getElementById(sevChartId);
    if (sevCtx) {
      activeChartInstances.push(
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
              legend: {
                position: "right",
                labels: { color: colors.text, boxWidth: 12, font: { size: 11 } },
              },
            },
          },
        })
      );
    }

    const catCtx = document.getElementById(catChartId);
    if (catCtx) {
      activeChartInstances.push(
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
              x: {
                beginAtZero: true,
                ticks: { precision: 0, color: colors.text },
                grid: { color: colors.grid },
              },
              y: {
                ticks: { color: colors.text },
                grid: { display: false },
              },
            },
          },
        })
      );
    }
  }
}
