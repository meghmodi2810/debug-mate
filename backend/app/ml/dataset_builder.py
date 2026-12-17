"""Curated + synthetic 400-example labeled dataset generator for Phase 6 ML training."""

import csv
from dataclasses import dataclass
from pathlib import Path

DEFAULT_DATASET_DIR = Path(__file__).resolve().parents[3] / "data" / "ml_dataset"
DATASET_FILENAME = "findings_dataset.csv"
DATASET_VERSION = "v1.0.0"

CONTEXT_MODULES = [
    ("auth_service", "session_token", "user_id"),
    ("billing_worker", "invoice_total", "account_id"),
    ("order_router", "cart_items", "order_ref"),
    ("profile_api", "payload_data", "profile_key"),
    ("report_exporter", "export_rows", "report_id"),
    ("webhook_handler", "event_body", "signature"),
    ("search_indexer", "query_terms", "doc_batch"),
    ("cache_manager", "cache_entry", "ttl_seconds"),
    ("upload_parser", "file_stream", "chunk_name"),
    ("scheduler_job", "task_queue", "worker_id"),
    ("metrics_collector", "latency_bins", "service_tag"),
    ("inventory_sync", "sku_records", "warehouse_id"),
    ("email_notifier", "recipient_list", "template_key"),
    ("token_verifier", "jwt_claims", "issuer_url"),
    ("audit_logger", "audit_events", "actor_name"),
    ("feature_store", "feature_map", "entity_key"),
    ("migration_runner", "schema_steps", "revision_id"),
    ("rate_limiter", "window_counts", "client_ip"),
    ("config_loader", "env_overrides", "section_key"),
    ("checkout_flow", "discount_code", "subtotal"),
    ("analytics_aggregator", "metric_series", "bucket_ts"),
    ("tenant_resolver", "org_domains", "tenant_slug"),
    ("archive_extractor", "member_paths", "dest_folder"),
    ("webhook_signer", "header_bytes", "hmac_digest"),
    ("batch_processor", "input_records", "cursor_pos"),
]


@dataclass(frozen=True)
class FindingTemplate:
    """Archetype template representing one realistic code-review finding family."""

    tool: str
    rule_id: str
    confirmed_by_tool: bool
    category: str
    severity: str
    title_tmpl: str
    desc_tmpl: str
    snippet_tmpl: str


TEMPLATES: list[FindingTemplate] = [
    # --- BUG (100 examples = 4 templates x 25 contexts) ---
    FindingTemplate(
        tool="ast_parser",
        rule_id="SYNTAX-ERROR",
        confirmed_by_tool=True,
        category="bug",
        severity="critical",
        title_tmpl="SyntaxError in {mod} handler",
        desc_tmpl=(
            "Unclosed parenthesis or missing colon in {mod} prevents Python parsing "
            "and stops module execution before {var} can be evaluated."
        ),
        snippet_tmpl="def handle_{mod}({arg}: str -> dict:",
    ),
    FindingTemplate(
        tool="ruff",
        rule_id="F821",
        confirmed_by_tool=True,
        category="bug",
        severity="high",
        title_tmpl="Undefined variable referenced in {mod}",
        desc_tmpl=(
            "Name '{var}' is referenced inside {mod} without prior assignment or import, "
            "raising NameError at runtime when {arg} is processed."
        ),
        snippet_tmpl="result = compute_{mod}({arg}) + {var}",
    ),
    FindingTemplate(
        tool="pylint",
        rule_id="W0702",
        confirmed_by_tool=True,
        category="bug",
        severity="medium",
        title_tmpl="Bare except clause swallows failures in {mod}",
        desc_tmpl=(
            "Bare except block in {mod} catches KeyboardInterrupt and SystemExit alongside "
            "parsing errors on {var}, masking real runtime faults."
        ),
        snippet_tmpl="except: return fallback_{var}",
    ),
    FindingTemplate(
        tool="ruff",
        rule_id="F401",
        confirmed_by_tool=True,
        category="bug",
        severity="low",
        title_tmpl="Unused import statement in {mod}",
        desc_tmpl=(
            "Imported symbol for {var} in {mod} is never referenced anywhere in the module."
        ),
        snippet_tmpl="import {var}_helper",
    ),
    # --- SECURITY (100 examples = 4 templates x 25 contexts) ---
    FindingTemplate(
        tool="bandit",
        rule_id="B608",
        confirmed_by_tool=True,
        category="security",
        severity="critical",
        title_tmpl="SQL injection via formatted query string in {mod}",
        desc_tmpl=(
            "User-supplied {arg} is interpolated directly into a SQL statement in {mod} "
            "using an f-string instead of parameterized query bindings."
        ),
        snippet_tmpl='cursor.execute(f"SELECT * FROM {mod} WHERE id = \'{{{arg}}}\'")',
    ),
    FindingTemplate(
        tool="bandit",
        rule_id="B105",
        confirmed_by_tool=True,
        category="security",
        severity="high",
        title_tmpl="Hardcoded credential literal found in {mod}",
        desc_tmpl=(
            "Static secret value assigned to {var} in {mod} exposes production authentication "
            "material in source control instead of loading from environment or secret vault."
        ),
        snippet_tmpl='{var}_secret = "prod_key_9f8a7b6c_{mod}"',
    ),
    FindingTemplate(
        tool="bandit",
        rule_id="B324",
        confirmed_by_tool=True,
        category="security",
        severity="medium",
        title_tmpl="Weak MD5 cryptographic hash usage in {mod}",
        desc_tmpl=(
            "hashlib.md5 is used on {var} in {mod}; MD5 is collision-prone and unsuitable for "
            "credential or integrity protection."
        ),
        snippet_tmpl="digest = hashlib.md5({arg}.encode()).hexdigest()",
    ),
    FindingTemplate(
        tool="bandit",
        rule_id="B101",
        confirmed_by_tool=True,
        category="security",
        severity="low",
        title_tmpl="Assert statement used for runtime check in {mod}",
        desc_tmpl=(
            "Using assert to validate {arg} in {mod} is stripped when Python runs with -O "
            "optimization flags."
        ),
        snippet_tmpl="assert {arg} is not None, 'missing {var}'",
    ),
    # --- PERFORMANCE (100 examples = 4 templates x 25 contexts) ---
    FindingTemplate(
        tool="llm_review",
        rule_id="LLM-INFERRED",
        confirmed_by_tool=False,
        category="performance",
        severity="critical",
        title_tmpl="Unbounded triple-nested scan over {var} in {mod}",
        desc_tmpl=(
            "Triple nested loop over {var} and {arg} in {mod} causes cubic O(n^3) latency "
            "and stalls worker threads on production batch sizes."
        ),
        snippet_tmpl="for a in {var}: for b in {var}: for c in {arg}: match(a, b, c)",
    ),
    FindingTemplate(
        tool="ast_parser",
        rule_id="NESTED-LOOP",
        confirmed_by_tool=True,
        category="performance",
        severity="high",
        title_tmpl="Quadratic nested loop scanning {var} in {mod}",
        desc_tmpl=(
            "Inner loop compares {arg} against every item of {var} repeatedly in {mod}; "
            "indexing into a set or dict reduces lookup from O(n^2) to O(n)."
        ),
        snippet_tmpl="for item in {var}: if item in {arg}_list: matches.append(item)",
    ),
    FindingTemplate(
        tool="ruff",
        rule_id="PERF401",
        confirmed_by_tool=True,
        category="performance",
        severity="medium",
        title_tmpl="Repeated string concatenation inside loop in {mod}",
        desc_tmpl=(
            "Appending strings with += over {var} inside a loop in {mod} allocates intermediate "
            "copies; collect fragments and call ''.join() once."
        ),
        snippet_tmpl="for part in {var}: output += format_part(part)",
    ),
    FindingTemplate(
        tool="llm_review",
        rule_id="LLM-INFERRED",
        confirmed_by_tool=False,
        category="performance",
        severity="low",
        title_tmpl="Unnecessary list conversion before iteration in {mod}",
        desc_tmpl=(
            "Wrapping {var}.keys() in list() before iterating in {mod} allocates an extra "
            "temporary list unnecessarily."
        ),
        snippet_tmpl="for key in list({var}.keys()): process(key)",
    ),
    # --- MAINTAINABILITY (100 examples = 4 templates x 25 contexts) ---
    FindingTemplate(
        tool="radon",
        rule_id="CC-F",
        confirmed_by_tool=True,
        category="maintainability",
        severity="critical",
        title_tmpl="Extreme cyclomatic complexity in {mod} dispatcher",
        desc_tmpl=(
            "Function dispatching {var} and {arg} in {mod} exceeds 30 branch paths (rank F), "
            "making regression testing and safe refactoring impractical."
        ),
        snippet_tmpl="def dispatch_{mod}({arg}, {var}, mode, flags, retry, strict):",
    ),
    FindingTemplate(
        tool="radon",
        rule_id="MI-C",
        confirmed_by_tool=True,
        category="maintainability",
        severity="high",
        title_tmpl="Low maintainability index in {mod} module",
        desc_tmpl=(
            "Module {mod} scored rank C on Radon maintainability index due to dense nested "
            "conditionals over {var} and lack of modular helper functions."
        ),
        snippet_tmpl="# 220 lines of deeply nested logic handling {var} in {mod}",
    ),
    FindingTemplate(
        tool="radon",
        rule_id="CC-C",
        confirmed_by_tool=True,
        category="maintainability",
        severity="medium",
        title_tmpl="Moderate-high branch complexity in {mod} validator",
        desc_tmpl=(
            "Branch count in {mod} when validating {arg} reaches rank C; extract early "
            "guard clauses to simplify control flow."
        ),
        snippet_tmpl="if {arg}: if {var}: elif check_mode(): ...",
    ),
    FindingTemplate(
        tool="ruff",
        rule_id="E501",
        confirmed_by_tool=True,
        category="maintainability",
        severity="low",
        title_tmpl="Line exceeds maximum character width in {mod}",
        desc_tmpl=(
            "Statement formatting {var} and {arg} in {mod} exceeds 100 characters, reducing "
            "side-by-side diff readability."
        ),
        snippet_tmpl="return build_payload(module='{mod}', item={var}, ref={arg}, verbose=True)",
    ),
]


def build_ml_dataset_rows() -> list[dict[str, str]]:
    """Generate 400 balanced, non-leaking labeled finding examples."""
    rows: list[dict[str, str]] = []
    idx = 1
    for tmpl in TEMPLATES:
        for mod, var, arg in CONTEXT_MODULES:
            rows.append(
                {
                    "id": f"ml_{idx:04d}",
                    "tool": tmpl.tool,
                    "rule_id": tmpl.rule_id,
                    "title": tmpl.title_tmpl.format(mod=mod, var=var, arg=arg),
                    "description": tmpl.desc_tmpl.format(mod=mod, var=var, arg=arg),
                    "code_snippet": tmpl.snippet_tmpl.format(mod=mod, var=var, arg=arg),
                    "confirmed_by_tool": "true" if tmpl.confirmed_by_tool else "false",
                    "category": tmpl.category,
                    "severity": tmpl.severity,
                }
            )
            idx += 1
    return rows


def write_dataset_files(output_dir: Path | None = None) -> Path:
    """Write findings_dataset.csv and dataset card README.md to data/ml_dataset/."""
    target_dir = output_dir or DEFAULT_DATASET_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    csv_path = target_dir / DATASET_FILENAME
    rows = build_ml_dataset_rows()

    fieldnames = [
        "id",
        "tool",
        "rule_id",
        "title",
        "description",
        "code_snippet",
        "confirmed_by_tool",
        "category",
        "severity",
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)

    readme_path = target_dir / "README.md"
    readme_path.write_text(
        "# Debug Mate — Traditional ML Finding Dataset\n\n"
        f"- **Dataset version:** `{DATASET_VERSION}`\n"
        f"- **Total labeled examples:** {len(rows)}\n"
        "- **Categories (100 each):** `bug`, `security`, `performance`, `maintainability`\n"
        "- **Severities (100 each):** `low`, `medium`, `high`, `critical`\n\n"
        "## Purpose\n\n"
        "Provides structured finding examples to train and benchmark the supporting "
        "TF-IDF + scikit-learn finding classifier tracked in MLflow.\n\n"
        "## Dataset Limitations\n\n"
        "- Examples are curated and synthetically generated from 16 representative Python "
        "finding archetypes across 25 module/domain contexts.\n"
        "- This dataset is designed for reproducible MLOps experimentation, baseline model "
        "comparison, and supporting Supervisor cross-checks—not standalone production "
        "generalization across unseen languages or enterprise repositories.\n"
        "- Static-analysis tools (`Bandit`, `Ruff`, `Pylint`, `Radon`, `AST`) remain the "
        "primary source of truth for confirmed findings.\n",
        encoding="utf-8",
    )
    return csv_path
