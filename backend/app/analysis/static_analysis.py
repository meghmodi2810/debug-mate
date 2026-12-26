"""Static analysis integration and finding normalization for Python code."""

import asyncio
import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

from app.core.logging import get_logger
from app.schemas.analysis import (
    CodeStructure,
    FindingCategory,
    FindingSource,
    NormalizedFinding,
    SeverityLevel,
    ToolExecutionStatus,
)

logger = get_logger(__name__)

DEFAULT_TOOL_TIMEOUT_SECONDS = 30.0
SEVERITY_ORDER: dict[SeverityLevel, int] = {
    "critical": 0,
    "high": 1,
    "medium": 2,
    "low": 3,
}

CRITICAL_BANDIT_RULES = frozenset({"B102", "B301", "B307", "B602", "B605", "B608"})
HIGH_BANDIT_RULES = frozenset({"B105", "B106", "B107", "B324", "B501", "B506"})
BANDIT_FRIENDLY_TITLES: dict[str, str] = {
    "B101": "Assert statement in production code",
    "B102": "Unsafe exec() dynamic execution",
    "B105": "Hardcoded secret or password string",
    "B106": "Hardcoded password in function call",
    "B107": "Hardcoded default password parameter",
    "B301": "Unsafe pickle deserialization",
    "B307": "Unsafe eval() dynamic execution",
    "B324": "Weak cryptographic hash (MD5/SHA-1)",
    "B403": "Import of insecure pickle module",
    "B404": "Import of subprocess module",
    "B501": "TLS certificate verification disabled",
    "B506": "Unsafe yaml.load() without SafeLoader",
    "B602": "Command injection risk (shell=True)",
    "B605": "Command injection via os.system/shell",
    "B608": "SQL injection via string formatting",
}
HIGH_RUFF_RULES = frozenset({"E999", "F821", "F822", "F823", "B006", "B008", "B012"})
RUFF_STYLE_BUG_EXCLUSIONS = frozenset({"F401", "F841", "B007"})
RUFF_IGNORE_CODES = "E501,W291,W292,W293,W391"
PYLINT_DISABLE_CODES = "C0114,C0115,C0116,C0301,C0303,C0304,C0305,C0411,C0413"

# Shared canonical groups for cross-tool deduplication (AST vs Ruff vs Pylint on same line)
CANONICAL_RULE_GROUP: dict[str, str] = {
    "ast_parser:SYNTAX-ERROR": "syntax-error",
    "ruff:E999": "syntax-error",
    "ruff:invalid-syntax": "syntax-error",
    "pylint:E0001": "syntax-error",
    "ruff:F401": "unused-import",
    "pylint:W0611": "unused-import",
    "ruff:F841": "unused-variable",
    "pylint:W0612": "unused-variable",
    "ruff:F821": "undefined-variable",
    "pylint:E0602": "undefined-variable",
    "ruff:E722": "bare-except",
    "pylint:W0702": "bare-except",
    "ruff:B006": "mutable-default",
    "pylint:W0102": "mutable-default",
    "ruff:A001": "redefined-builtin",
    "ruff:A002": "redefined-builtin",
    "pylint:W0622": "redefined-builtin",
    "ruff:F541": "f-string-no-placeholder",
    "pylint:W1309": "f-string-no-placeholder",
}

PYLINT_BUG_SYMBOLS = frozenset(
    {
        "undefined-variable",
        "used-before-assignment",
        "undefined-loop-variable",
        "dangerous-default-value",
        "unreachable",
        "no-member",
        "not-callable",
        "too-many-function-args",
        "no-value-for-parameter",
        "unexpected-keyword-arg",
        "cell-var-from-loop",
        "using-constant-test",
    }
)


def _make_finding_id(
    tool: str,
    rule_id: str,
    file_path: str,
    line_number: int,
    index: int,
) -> str:
    """Create a deterministic short identifier for a normalized finding."""
    raw = f"{tool}:{rule_id}:{file_path}:{line_number}:{index}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def _extract_line_snippet(lines: list[str], line_number: int) -> str | None:
    """Safely extract a single source line (1-indexed) for finding context."""
    if 1 <= line_number <= len(lines):
        snippet = lines[line_number - 1].strip()
        return snippet[:240] if snippet else None
    return None


async def _run_tool_subprocess(
    args: list[str],
    *,
    timeout_seconds: float = DEFAULT_TOOL_TIMEOUT_SECONDS,
) -> tuple[int, str, str, float]:
    """Execute a static analysis CLI tool safely without shell invocation."""
    started = time.perf_counter()

    def _exec() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=timeout_seconds,
            shell=False,
            check=False,
        )

    proc = await asyncio.to_thread(_exec)
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    return proc.returncode, proc.stdout, proc.stderr, elapsed_ms


def _classify_ruff_rule(rule_id: str) -> tuple[FindingCategory, SeverityLevel]:
    """Map a Ruff rule code to a normalized category and severity."""
    if rule_id in HIGH_RUFF_RULES:
        return "bug", "high"
    if rule_id in RUFF_STYLE_BUG_EXCLUSIONS:
        return "maintainability", "low"
    if rule_id.startswith("PERF"):
        return "performance", "medium"
    if rule_id.startswith("S"):
        return "security", "medium"
    if rule_id.startswith(("F", "B")):
        return "bug", "medium"
    if rule_id.startswith(("E9",)):
        return "bug", "high"
    return "maintainability", "low"


def _build_ruff_args(target_path: str) -> list[str]:
    """Shared Ruff CLI invocation ignoring formatting nitpicks like E501/W292."""
    return [
        sys.executable,
        "-m",
        "ruff",
        "check",
        "--isolated",
        "--output-format",
        "json",
        "--no-fix",
        "--select",
        "E,F,W,B,UP,SIM,PERF",
        "--ignore",
        RUFF_IGNORE_CODES,
        target_path,
    ]


def _build_pylint_args(*target_paths: str) -> list[str]:
    """Shared Pylint CLI invocation ignoring formatting/docstring pedantry."""
    return [
        sys.executable,
        "-m",
        "pylint",
        "--output-format=json",
        "--score=n",
        "--persistent=n",
        f"--disable={PYLINT_DISABLE_CODES}",
        *target_paths,
    ]


def _canonical_static_key(finding: NormalizedFinding) -> tuple[str, int, str] | None:
    """Return canonical dedup key across equivalent AST/Ruff/Pylint findings on the same line."""
    raw_code = finding.rule_id.split(" ", 1)[0]
    group = CANONICAL_RULE_GROUP.get(f"{finding.tool}:{raw_code}")
    if not group:
        return None
    return (finding.file_path, finding.line_number, group)


def deduplicate_static_findings(findings: list[NormalizedFinding]) -> list[NormalizedFinding]:
    """Collapse equivalent AST/Ruff/Pylint findings on the same line deterministically."""
    tool_priority: dict[str, int] = {
        "ast_parser": 4,
        "bandit": 4,
        "pyright": 3,
        "radon": 3,
        "ruff": 2,
        "pylint": 1,
    }
    by_key: dict[tuple[str, int, str], NormalizedFinding] = {}
    passthrough: list[NormalizedFinding] = []

    for item in findings:
        key = _canonical_static_key(item)
        if key is None:
            passthrough.append(item)
            continue
        existing = by_key.get(key)
        if existing is None:
            by_key[key] = item
            continue
        existing_rank = (
            -SEVERITY_ORDER[existing.severity],
            tool_priority.get(existing.tool, 0),
        )
        incoming_rank = (
            -SEVERITY_ORDER[item.severity],
            tool_priority.get(item.tool, 0),
        )
        if incoming_rank > existing_rank:
            by_key[key] = item

    merged = [*passthrough, *by_key.values()]
    merged.sort(key=lambda f: (f.line_number, SEVERITY_ORDER[f.severity], f.tool, f.rule_id))
    return merged


def _normalize_ruff_output(
    stdout: str,
    filename: str,
    lines: list[str],
) -> list[NormalizedFinding]:
    """Parse Ruff JSON output into NormalizedFinding items."""
    if not stdout.strip():
        return []
    items = json.loads(stdout)
    findings: list[NormalizedFinding] = []
    for idx, item in enumerate(items):
        rule_id = str(item.get("code") or "RUFF")
        location = item.get("location") or {}
        end_location = item.get("end_location") or {}
        line_number = max(1, int(location.get("row") or 1))
        end_line = end_location.get("row")
        column = location.get("column")
        end_column = end_location.get("column")
        message = str(item.get("message") or "Ruff rule violation")
        fix = item.get("fix") or {}
        fix_message = fix.get("message")
        recommendation = (
            str(fix_message)
            if fix_message
            else f"Review and resolve Ruff rule {rule_id}: {message}"
        )
        category, severity = _classify_ruff_rule(rule_id)

        findings.append(
            NormalizedFinding(
                id=_make_finding_id("ruff", rule_id, filename, line_number, idx),
                tool="ruff",
                rule_id=rule_id,
                category=category,
                severity=severity,
                confidence=0.92,
                file_path=filename,
                line_number=line_number,
                end_line_number=int(end_line) if end_line and int(end_line) >= 1 else None,
                column=int(column) if column and int(column) >= 1 else None,
                end_column=int(end_column) if end_column and int(end_column) >= 1 else None,
                title=f"Ruff {rule_id}",
                description=message,
                code_snippet=_extract_line_snippet(lines, line_number),
                recommendation=recommendation,
            )
        )
    return findings


def _classify_pylint_message(msg_type: str, symbol: str) -> tuple[FindingCategory, SeverityLevel]:
    """Map Pylint message type and symbol to normalized category and severity."""
    norm_type = msg_type.lower()
    if norm_type == "fatal":
        return "bug", "critical"
    if norm_type == "error":
        return "bug", "high"
    if symbol in {"unused-import", "unused-variable", "unused-argument"}:
        return "maintainability", "low"
    if norm_type == "warning":
        category: FindingCategory = "bug" if symbol in PYLINT_BUG_SYMBOLS else "maintainability"
        return category, "medium"
    return "maintainability", "low"


def _normalize_pylint_output(
    stdout: str,
    filename: str,
    lines: list[str],
) -> list[NormalizedFinding]:
    """Parse Pylint JSON output into NormalizedFinding items."""
    if not stdout.strip():
        return []
    items = json.loads(stdout)
    findings: list[NormalizedFinding] = []
    for idx, item in enumerate(items):
        rule_id = str(item.get("message-id") or "PYLINT")
        symbol = str(item.get("symbol") or "pylint-issue")
        msg_type = str(item.get("type") or "convention")
        line_number = max(1, int(item.get("line") or 1))
        end_line = item.get("endLine")
        column = item.get("column")
        end_column = item.get("endColumn")
        message = str(item.get("message") or symbol)
        category, severity = _classify_pylint_message(msg_type, symbol)

        if symbol == "invalid-name":
            if "UPPER_CASE" in message:
                friendly_title = "Naming convention (UPPER_CASE constant)"
            elif "snake_case" in message:
                friendly_title = "Naming convention (snake_case)"
            else:
                friendly_title = "Naming convention"
        else:
            friendly_title = f"Pylint {symbol}"
        findings.append(
            NormalizedFinding(
                id=_make_finding_id("pylint", rule_id, filename, line_number, idx),
                tool="pylint",
                rule_id=f"{rule_id} ({symbol})",
                category=category,
                severity=severity,
                confidence=0.88,
                file_path=filename,
                line_number=line_number,
                end_line_number=int(end_line) if end_line and int(end_line) >= 1 else None,
                column=int(column) + 1 if isinstance(column, int) and column >= 0 else None,
                end_column=(
                    int(end_column) + 1 if isinstance(end_column, int) and end_column >= 0 else None
                ),
                title=friendly_title,
                description=message,
                code_snippet=_extract_line_snippet(lines, line_number),
                recommendation=f"Address Pylint {rule_id} ({symbol}): {message}",
            )
        )
    return findings


def _map_bandit_confidence(raw_conf: str) -> float:
    """Convert Bandit confidence string to a numeric 0-1 score."""
    mapping = {"HIGH": 0.95, "MEDIUM": 0.75, "LOW": 0.5}
    return mapping.get(raw_conf.upper(), 0.7)


def _map_bandit_severity(rule_id: str, raw_sev: str, raw_conf: str) -> SeverityLevel:
    """Map Bandit severity and confidence to unified severity levels."""
    sev = raw_sev.upper()
    conf = raw_conf.upper()
    if rule_id in CRITICAL_BANDIT_RULES and sev in {"HIGH", "MEDIUM"} and conf == "HIGH":
        return "critical"
    if rule_id in HIGH_BANDIT_RULES:
        return "high"
    if sev == "HIGH":
        return "high"
    if sev == "MEDIUM":
        return "medium"
    return "low"


def _normalize_bandit_output(
    stdout: str,
    filename: str,
    lines: list[str],
) -> list[NormalizedFinding]:
    """Parse Bandit JSON output into NormalizedFinding items."""
    if not stdout.strip():
        return []
    payload = json.loads(stdout)
    results = payload.get("results") or []
    findings: list[NormalizedFinding] = []
    for idx, item in enumerate(results):
        rule_id = str(item.get("test_id") or "BANDIT")
        test_name = str(item.get("test_name") or "security_issue")
        line_number = max(1, int(item.get("line_number") or 1))
        line_range = item.get("line_range") or []
        end_line = max(line_range) if line_range else None
        raw_sev = str(item.get("issue_severity") or "MEDIUM")
        raw_conf = str(item.get("issue_confidence") or "MEDIUM")
        cwe_info = item.get("issue_cwe") or {}
        cwe_id_num = cwe_info.get("id")
        cwe_id = f"CWE-{cwe_id_num}" if cwe_id_num else None
        issue_text = str(item.get("issue_text") or "Potential security vulnerability")
        more_info = item.get("more_info")
        recommendation = f"Mitigate {test_name} ({rule_id})."
        if more_info:
            recommendation = f"{recommendation} Reference: {more_info}"

        friendly_name = BANDIT_FRIENDLY_TITLES.get(rule_id, test_name.replace("_", " "))
        findings.append(
            NormalizedFinding(
                id=_make_finding_id("bandit", rule_id, filename, line_number, idx),
                tool="bandit",
                rule_id=rule_id,
                category="security",
                severity=_map_bandit_severity(rule_id, raw_sev, raw_conf),
                confidence=_map_bandit_confidence(raw_conf),
                file_path=filename,
                line_number=line_number,
                end_line_number=int(end_line) if end_line and int(end_line) >= 1 else None,
                title=f"Bandit {rule_id}: {friendly_name}",
                description=issue_text,
                code_snippet=_extract_line_snippet(lines, line_number),
                recommendation=recommendation,
                cwe_id=cwe_id,
            )
        )
    return findings


def _normalize_pyright_output(
    stdout: str,
    filename: str,
    lines: list[str],
) -> list[NormalizedFinding]:
    """Parse Pyright JSON output into NormalizedFinding items."""
    if not stdout.strip():
        return []
    payload = json.loads(stdout)
    diagnostics = payload.get("generalDiagnostics") or []
    findings: list[NormalizedFinding] = []
    for idx, diag in enumerate(diagnostics):
        rule_id = str(diag.get("rule") or "pyright")
        raw_sev = str(diag.get("severity") or "error").lower()
        diag_range = diag.get("range") or {}
        start = diag_range.get("start") or {}
        end = diag_range.get("end") or {}
        line_number = max(1, int(start.get("line", 0)) + 1)
        end_line = int(end.get("line", 0)) + 1
        column = int(start.get("character", 0)) + 1
        end_column = int(end.get("character", 0)) + 1
        message = str(diag.get("message") or "Type checking issue")

        severity: SeverityLevel = "high" if raw_sev == "error" else "low"
        category: FindingCategory = "bug" if raw_sev == "error" else "maintainability"

        findings.append(
            NormalizedFinding(
                id=_make_finding_id("pyright", rule_id, filename, line_number, idx),
                tool="pyright",
                rule_id=rule_id,
                category=category,
                severity=severity,
                confidence=0.9,
                file_path=filename,
                line_number=line_number,
                end_line_number=end_line if end_line >= 1 else None,
                column=column if column >= 1 else None,
                end_column=end_column if end_column >= 1 else None,
                title=f"Pyright {rule_id}",
                description=message,
                code_snippet=_extract_line_snippet(lines, line_number),
                recommendation=f"Resolve type check issue ({rule_id}): {message}",
            )
        )
    return findings


def _generate_radon_and_ast_findings(
    code_structure: CodeStructure,
    filename: str,
    lines: list[str],
) -> tuple[list[NormalizedFinding], ToolExecutionStatus]:
    """Generate deterministic normalized findings from AST syntax checks and Radon metrics."""
    started = time.perf_counter()
    findings: list[NormalizedFinding] = []

    for idx, syntax_err in enumerate(code_structure.syntax_errors):
        findings.append(
            NormalizedFinding(
                id=_make_finding_id(
                    "ast_parser", "SYNTAX-ERROR", filename, syntax_err.line_number, idx
                ),
                tool="ast_parser",
                rule_id="SYNTAX-ERROR",
                category="bug",
                severity="critical",
                confidence=1.0,
                file_path=filename,
                line_number=syntax_err.line_number,
                column=syntax_err.offset,
                title="Python SyntaxError",
                description=syntax_err.message,
                code_snippet=_extract_line_snippet(lines, syntax_err.line_number),
                recommendation=(
                    "Fix the Python syntax error before running or deploying this module."
                ),
            )
        )

    radon_count = 0
    for idx, func in enumerate(code_structure.functions):
        cc = func.cyclomatic_complexity or 0
        if cc >= 11:
            severity: SeverityLevel
            if cc >= 21:
                severity = "high"
            else:
                severity = "medium"
            findings.append(
                NormalizedFinding(
                    id=_make_finding_id("radon", "RADON-CC", filename, func.lineno, idx),
                    tool="radon",
                    rule_id=f"CC-{func.complexity_rank or 'C'}",
                    category="maintainability",
                    severity=severity,
                    confidence=0.95,
                    file_path=filename,
                    line_number=func.lineno,
                    end_line_number=func.end_lineno,
                    title=f"High cyclomatic complexity in '{func.name}' (CC={cc})",
                    description=(
                        f"Function '{func.name}' has cyclomatic complexity {cc} "
                        f"(rank {func.complexity_rank}), making it harder to test and maintain."
                    ),
                    code_snippet=_extract_line_snippet(lines, func.lineno),
                    recommendation=(
                        "Split complex branches into smaller helper functions or use early returns."
                    ),
                )
            )
            radon_count += 1

    mi = code_structure.metrics.maintainability_index
    if code_structure.syntax_valid and mi < 20.0:
        findings.append(
            NormalizedFinding(
                id=_make_finding_id("radon", "RADON-MI", filename, 1, radon_count),
                tool="radon",
                rule_id="MI-C",
                category="maintainability",
                severity="high",
                confidence=0.9,
                file_path=filename,
                line_number=1,
                title=f"Low Maintainability Index ({mi}/100)",
                description=(
                    f"Module maintainability index is {mi} (rank C), indicating high density or "
                    "branch complexity."
                ),
                code_snippet=_extract_line_snippet(lines, 1),
                recommendation="Refactor large blocks into modular functions and add docstrings.",
            )
        )
        radon_count += 1

    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    return findings, ToolExecutionStatus(
        tool="radon",
        status="completed",
        findings_count=radon_count,
        duration_ms=elapsed_ms,
    )


async def _execute_cli_tool(
    tool: FindingSource,
    args: list[str],
    normalizer: Any,
    filename: str,
    lines: list[str],
    *,
    allowed_exit_codes: set[int],
    timeout_seconds: float,
) -> tuple[list[NormalizedFinding], ToolExecutionStatus]:
    """Run a CLI static analysis tool and normalize its JSON output with error handling."""
    if importlib.util.find_spec(tool) is None:
        return [], ToolExecutionStatus(
            tool=tool,
            status="skipped",
            findings_count=0,
            duration_ms=0.0,
            error=f"{tool} is not installed in the active environment.",
        )

    try:
        returncode, stdout, stderr, elapsed_ms = await _run_tool_subprocess(
            args, timeout_seconds=timeout_seconds
        )
    except subprocess.TimeoutExpired:
        logger.warning("static_tool_timeout", tool=tool, filename=filename)
        return [], ToolExecutionStatus(
            tool=tool,
            status="timeout",
            findings_count=0,
            duration_ms=round(timeout_seconds * 1000.0, 2),
            error=f"{tool} timed out after {timeout_seconds:.0f}s.",
        )
    except Exception as exc:
        logger.warning("static_tool_execution_error", tool=tool, filename=filename, error=str(exc))
        return [], ToolExecutionStatus(
            tool=tool,
            status="failed",
            findings_count=0,
            duration_ms=0.0,
            error=str(exc),
        )

    if returncode not in allowed_exit_codes and not stdout.strip():
        err_msg = (stderr or f"{tool} exited with code {returncode}").strip()[:400]
        logger.warning(
            "static_tool_failed", tool=tool, returncode=returncode, filename=filename, error=err_msg
        )
        return [], ToolExecutionStatus(
            tool=tool,
            status="failed",
            findings_count=0,
            duration_ms=elapsed_ms,
            error=err_msg,
        )

    try:
        findings = normalizer(stdout, filename, lines)
    except json.JSONDecodeError as exc:
        err_msg = f"Failed to parse {tool} JSON output: {exc}"
        logger.warning("static_tool_parse_error", tool=tool, filename=filename, error=err_msg)
        return [], ToolExecutionStatus(
            tool=tool,
            status="failed",
            findings_count=0,
            duration_ms=elapsed_ms,
            error=err_msg,
        )

    return findings, ToolExecutionStatus(
        tool=tool,
        status="completed",
        findings_count=len(findings),
        duration_ms=elapsed_ms,
    )


async def run_static_analysis(
    source: str,
    filename: str,
    code_structure: CodeStructure,
    *,
    include_pyright: bool = False,
    include_semgrep: bool = False,
    timeout_seconds: float = DEFAULT_TOOL_TIMEOUT_SECONDS,
) -> tuple[list[NormalizedFinding], list[ToolExecutionStatus]]:
    """Run Ruff, Pylint, Bandit, Radon (+ optional Pyright/Semgrep) on submitted code.

    All CLI tools run in an isolated temporary directory and never execute submitted code.
    """
    lines = source.splitlines()
    radon_ast_findings, radon_status = _generate_radon_and_ast_findings(
        code_structure, filename, lines
    )

    with tempfile.TemporaryDirectory(prefix="debugmate_sa_") as tmp_dir:
        base_dir = Path(tmp_dir).resolve()
        target_path = (base_dir / filename).resolve()
        if not target_path.is_relative_to(base_dir):
            raise ValueError(f"Unsafe relative path: {filename}")
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(source, encoding="utf-8")

        ruff_args = _build_ruff_args(str(target_path))
        pylint_args = _build_pylint_args(str(target_path))
        bandit_args = [
            sys.executable,
            "-m",
            "bandit",
            "-f",
            "json",
            "-q",
            str(target_path),
        ]

        tasks = [
            _execute_cli_tool(
                "ruff",
                ruff_args,
                _normalize_ruff_output,
                filename,
                lines,
                allowed_exit_codes={0, 1},
                timeout_seconds=timeout_seconds,
            ),
            _execute_cli_tool(
                "pylint",
                pylint_args,
                _normalize_pylint_output,
                filename,
                lines,
                # Pylint uses bitmask exit codes 1..31 when issues exist; 32 is usage error.
                allowed_exit_codes=set(range(0, 32)),
                timeout_seconds=timeout_seconds,
            ),
            _execute_cli_tool(
                "bandit",
                bandit_args,
                _normalize_bandit_output,
                filename,
                lines,
                allowed_exit_codes={0, 1},
                timeout_seconds=timeout_seconds,
            ),
        ]

        if include_pyright:
            pyright_args = [
                sys.executable,
                "-m",
                "pyright",
                "--outputjson",
                str(target_path),
            ]
            tasks.append(
                _execute_cli_tool(
                    "pyright",
                    pyright_args,
                    _normalize_pyright_output,
                    filename,
                    lines,
                    allowed_exit_codes={0, 1},
                    timeout_seconds=timeout_seconds,
                )
            )

        results = await asyncio.gather(*tasks)

    all_findings: list[NormalizedFinding] = list(radon_ast_findings)
    statuses: list[ToolExecutionStatus] = [radon_status]

    for tool_findings, tool_status in results:
        all_findings.extend(tool_findings)
        statuses.append(tool_status)

    if not include_pyright:
        statuses.append(
            ToolExecutionStatus(
                tool="pyright",
                status="skipped",
                findings_count=0,
                duration_ms=0.0,
                error="Skipped (set include_pyright=true to enable type checking).",
            )
        )

    if include_semgrep:
        statuses.append(
            ToolExecutionStatus(
                tool="semgrep",
                status="skipped",
                findings_count=0,
                duration_ms=0.0,
                error=(
                    "Semgrep is optional on Windows and not installed in this environment; "
                    "use Bandit or Docker/Linux runtime for Semgrep."
                ),
            )
        )

    return deduplicate_static_findings(all_findings), statuses


def _rel_path_from_item(raw_path: str, base_dir: Path, fallback: str) -> str:
    """Resolve relative POSIX path inside base_dir for batch tool outputs."""
    if not raw_path:
        return fallback
    try:
        return Path(raw_path).resolve().relative_to(base_dir.resolve()).as_posix()
    except Exception:
        return Path(raw_path).name or fallback


def _normalize_batch_tool(
    tool: FindingSource,
    stdout: str,
    base_dir: Path,
    lines_by_file: dict[str, list[str]],
) -> dict[str, list[NormalizedFinding]]:
    """Group batch JSON findings by relative file path."""
    grouped: dict[str, list[NormalizedFinding]] = {rel: [] for rel in lines_by_file}
    if not stdout.strip():
        return grouped

    items: list[dict[str, Any]]
    if tool == "bandit":
        items = list((json.loads(stdout).get("results")) or [])
    else:
        items = list(json.loads(stdout) or [])

    fallback_name = next(iter(lines_by_file), "submitted_code.py")
    for item in items:
        raw_file = str(item.get("filename") or item.get("path") or "")
        rel_path = _rel_path_from_item(raw_file, base_dir, fallback_name)
        if rel_path not in lines_by_file:
            continue
        lines = lines_by_file[rel_path]
        if tool == "ruff":
            grouped[rel_path].extend(
                _normalize_ruff_output(json.dumps([item]), rel_path, lines)
            )
        elif tool == "pylint":
            grouped[rel_path].extend(
                _normalize_pylint_output(json.dumps([item]), rel_path, lines)
            )
        elif tool == "bandit":
            grouped[rel_path].extend(
                _normalize_bandit_output(json.dumps({"results": [item]}), rel_path, lines)
            )
    return grouped


async def run_batch_static_analysis(
    files: list[tuple[str, str, CodeStructure]],
    *,
    timeout_seconds: float = 45.0,
) -> tuple[dict[str, list[NormalizedFinding]], list[ToolExecutionStatus]]:
    """Run Ruff, Pylint, Bandit, and Radon in a single batch pass across multiple repo files."""
    if not files:
        return {}, []

    lines_by_file: dict[str, list[str]] = {}
    findings_by_file: dict[str, list[NormalizedFinding]] = {}
    radon_total_count = 0
    radon_started = time.perf_counter()

    for rel_path, source, structure in files:
        lines = source.splitlines()
        lines_by_file[rel_path] = lines
        radon_findings, _ = _generate_radon_and_ast_findings(structure, rel_path, lines)
        findings_by_file[rel_path] = list(radon_findings)
        radon_total_count += len(radon_findings)

    statuses: list[ToolExecutionStatus] = [
        ToolExecutionStatus(
            tool="radon",
            status="completed",
            findings_count=radon_total_count,
            duration_ms=round((time.perf_counter() - radon_started) * 1000.0, 2),
        )
    ]

    with tempfile.TemporaryDirectory(prefix="debugmate_repo_sa_") as tmp_dir:
        base_dir = Path(tmp_dir).resolve()
        written_paths: list[str] = []
        for rel_path, source, _ in files:
            dest = (base_dir / rel_path).resolve()
            if not dest.is_relative_to(base_dir):
                raise ValueError(f"Unsafe relative path: {rel_path}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(source, encoding="utf-8")
            written_paths.append(str(dest))

        ruff_args = _build_ruff_args(str(base_dir))
        pylint_args = _build_pylint_args(*written_paths)
        bandit_args = [
            sys.executable,
            "-m",
            "bandit",
            "-r",
            "-f",
            "json",
            "-q",
            str(base_dir),
        ]

        async def _run_batch(
            tool: FindingSource, args: list[str], allowed: set[int]
        ) -> tuple[FindingSource, dict[str, list[NormalizedFinding]], ToolExecutionStatus]:
            if importlib.util.find_spec(tool) is None:
                return (
                    tool,
                    {},
                    ToolExecutionStatus(tool=tool, status="skipped", error=f"{tool} missing"),
                )
            try:
                rc, stdout, stderr, ms = await _run_tool_subprocess(
                    args, timeout_seconds=timeout_seconds
                )
            except subprocess.TimeoutExpired:
                return (
                    tool,
                    {},
                    ToolExecutionStatus(tool=tool, status="timeout", error="Timed out"),
                )
            except Exception as exc:
                return (
                    tool,
                    {},
                    ToolExecutionStatus(tool=tool, status="failed", error=str(exc)),
                )

            if rc not in allowed and not stdout.strip():
                return (
                    tool,
                    {},
                    ToolExecutionStatus(
                        tool=tool, status="failed", duration_ms=ms, error=stderr[:300]
                    ),
                )
            try:
                grouped = _normalize_batch_tool(tool, stdout, base_dir, lines_by_file)
            except Exception as exc:
                return (
                    tool,
                    {},
                    ToolExecutionStatus(
                        tool=tool, status="failed", duration_ms=ms, error=str(exc)
                    ),
                )
            total = sum(len(v) for v in grouped.values())
            return (
                tool,
                grouped,
                ToolExecutionStatus(
                    tool=tool, status="completed", findings_count=total, duration_ms=ms
                ),
            )

        batch_results = await asyncio.gather(
            _run_batch("ruff", ruff_args, {0, 1}),
            _run_batch("pylint", pylint_args, set(range(0, 32))),
            _run_batch("bandit", bandit_args, {0, 1}),
        )

    for _, grouped, status in batch_results:
        statuses.append(status)
        for rel_path, items in grouped.items():
            findings_by_file.setdefault(rel_path, []).extend(items)

    for rel_path in findings_by_file:
        findings_by_file[rel_path] = deduplicate_static_findings(findings_by_file[rel_path])
    return findings_by_file, statuses
