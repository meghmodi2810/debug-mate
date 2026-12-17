"""PDF code-review report generator powered by ReportLab."""

from io import BytesIO
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.schemas.persistence import AnalysisDetailResponse


def _score_rating_label(score: float) -> str:
    if score >= 85.0:
        return "Healthy"
    if score >= 60.0:
        return "Needs Attention"
    return "High Risk"


def generate_pdf_report(detail: AnalysisDetailResponse) -> bytes:
    """Render a clean, readable PDF code-review report from persisted analysis details."""
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        leftMargin=0.65 * inch,
        rightMargin=0.65 * inch,
        topMargin=0.65 * inch,
        bottomMargin=0.65 * inch,
        title=f"Debug Mate Report - {detail.filename}",
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "DMTitle",
        parent=styles["Heading1"],
        fontSize=18,
        spaceAfter=4,
        textColor=colors.HexColor("#111827"),
    )
    subtitle_style = ParagraphStyle(
        "DMSubtitle",
        parent=styles["Normal"],
        fontSize=9.5,
        textColor=colors.HexColor("#4B5563"),
        spaceAfter=12,
    )
    section_style = ParagraphStyle(
        "DMSection",
        parent=styles["Heading2"],
        fontSize=12.5,
        spaceBefore=12,
        spaceAfter=6,
        textColor=colors.HexColor("#1F2937"),
    )
    body_style = ParagraphStyle(
        "DMBody",
        parent=styles["Normal"],
        fontSize=9.5,
        leading=13.5,
        textColor=colors.HexColor("#1F2937"),
    )

    story: list[object] = []
    story.append(Paragraph("Debug Mate — Code Review Report", title_style))
    meta_line = (
        f"<b>File:</b> {escape(detail.filename)} &nbsp;|&nbsp; "
        f"<b>Review Mode:</b> {'Full AI Team' if detail.used_ai else 'Quick Check'} &nbsp;|&nbsp; "
        f"<b>Date:</b> {detail.created_at.strftime('%Y-%m-%d %H:%M UTC')}"
    )
    story.append(Paragraph(meta_line, subtitle_style))

    rating = _score_rating_label(detail.overall_score)
    summary_table = Table(
        [
            ["Quality Score", "Rating", "Total Issues", "Status"],
            [
                f"{detail.overall_score:.1f} / 100",
                rating,
                str(detail.total_findings),
                detail.analysis_status.replace("_", " ").title(),
            ],
        ],
        colWidths=[1.7 * inch, 1.7 * inch, 1.5 * inch, 2.2 * inch],
    )
    summary_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E293B")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 9.5),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("BACKGROUND", (0, 1), (-1, 1), colors.HexColor("#F8FAFC")),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                ("TOPPADDING", (0, 0), (-1, -1), 7),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    story.append(summary_table)
    story.append(Spacer(1, 10))

    story.append(Paragraph("Executive Summary", section_style))
    story.append(
        Paragraph(
            escape(detail.summary or "Code review completed successfully."),
            body_style,
        )
    )

    story.append(Paragraph("Issues Breakdown", section_style))
    sev = detail.severity_counts
    cat = detail.category_counts
    breakdown_table = Table(
        [
            ["Severity", "Count", "Category", "Count"],
            ["Critical", str(sev.get("critical", 0)), "Bugs & Errors", str(cat.get("bug", 0))],
            ["High", str(sev.get("high", 0)), "Security", str(cat.get("security", 0))],
            [
                "Medium",
                str(sev.get("medium", 0)),
                "Performance",
                str(cat.get("performance", 0)),
            ],
            [
                "Low",
                str(sev.get("low", 0)),
                "Maintainability",
                str(cat.get("maintainability", 0)),
            ],
        ],
        colWidths=[1.8 * inch, 1.5 * inch, 2.2 * inch, 1.6 * inch],
    )
    breakdown_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E2E8F0")),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                ("ALIGN", (1, 0), (1, -1), "CENTER"),
                ("ALIGN", (3, 0), (3, -1), "CENTER"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(breakdown_table)

    story.append(Paragraph("Detailed Findings", section_style))
    if not detail.findings:
        story.append(
            Paragraph(
                "No bugs, security risks, or complexity issues were found in this scan.",
                body_style,
            )
        )
    else:
        for idx, finding in enumerate(detail.findings, start=1):
            source_label = (
                f"Confirmed by {finding.tool_reference or 'static tool'}"
                if finding.confirmed_by_tool
                else "AI review suggestion"
            )
            header = (
                f"<b>{idx}. [{escape(finding.severity.upper())}] {escape(finding.title)}</b> "
                f"(Line {finding.line_number} &bull; {escape(finding.finding_category)} &bull; "
                f"{escape(source_label)})"
            )
            story.append(Paragraph(header, body_style))
            story.append(
                Paragraph(
                    f"<b>What happened:</b> {escape(finding.description)}",
                    body_style,
                )
            )
            story.append(
                Paragraph(
                    f"<b>How to fix:</b> {escape(finding.recommendation)}",
                    body_style,
                )
            )
            if finding.citation_urls:
                urls_text = ", ".join(escape(u) for u in finding.citation_urls[:2])
                story.append(Paragraph(f"<b>Reference:</b> {urls_text}", body_style))
            story.append(Spacer(1, 7))

    if detail.citations:
        story.append(Paragraph("Documentation References", section_style))
        for cit in detail.citations[:10]:
            story.append(Paragraph(f"&bull; {escape(cit)}", body_style))

    doc.build(story)  # type: ignore[arg-type]
    return buffer.getvalue()
