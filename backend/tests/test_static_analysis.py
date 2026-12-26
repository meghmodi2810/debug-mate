"""Integration tests for static analysis tools on sample Python files."""

from pathlib import Path

from app.analysis.code_parser import parse_python_code
from app.analysis.static_analysis import run_static_analysis

SAMPLES_DIR = Path(__file__).resolve().parents[2] / "data" / "sample_code"


async def test_static_analysis_clean_sample_has_no_findings() -> None:
    source = (SAMPLES_DIR / "clean_sample.py").read_text(encoding="utf-8")
    structure = parse_python_code(source, filename="clean_sample.py")
    findings, statuses = await run_static_analysis(source, "clean_sample.py", structure)

    completed_tools = {s.tool for s in statuses if s.status == "completed"}
    assert {"radon", "ruff", "pylint", "bandit"}.issubset(completed_tools)
    assert findings == []


async def test_static_analysis_buggy_sample_detects_bugs() -> None:
    source = (SAMPLES_DIR / "buggy_sample.py").read_text(encoding="utf-8")
    structure = parse_python_code(source, filename="buggy_sample.py")
    findings, _ = await run_static_analysis(source, "buggy_sample.py", structure)

    assert len(findings) >= 3
    categories = {f.category for f in findings}
    tools = {f.tool for f in findings}
    assert "bug" in categories
    assert "ruff" in tools or "pylint" in tools


async def test_static_analysis_vulnerable_sample_detects_security_issues() -> None:
    source = (SAMPLES_DIR / "vulnerable_sample.py").read_text(encoding="utf-8")
    structure = parse_python_code(source, filename="vulnerable_sample.py")
    findings, _ = await run_static_analysis(source, "vulnerable_sample.py", structure)

    security_findings = [f for f in findings if f.category == "security"]
    assert len(security_findings) >= 4
    bandit_rules = {f.rule_id for f in security_findings if f.tool == "bandit"}
    # Expect hardcoded password/secret, shell=True, eval, md5, or pickle findings
    assert any(rule in bandit_rules for rule in {"B105", "B301", "B307", "B324", "B602", "B608"})


async def test_static_analysis_inefficient_sample_detects_high_complexity() -> None:
    source = (SAMPLES_DIR / "inefficient_sample.py").read_text(encoding="utf-8")
    structure = parse_python_code(source, filename="inefficient_sample.py")
    findings, _ = await run_static_analysis(source, "inefficient_sample.py", structure)

    radon_findings = [f for f in findings if f.tool == "radon"]
    assert len(radon_findings) >= 1
    assert any("classify_transaction" in f.title for f in radon_findings)


async def test_static_analysis_syntax_error_emits_critical_ast_finding() -> None:
    broken = "def bad(x\n    return x\n"
    structure = parse_python_code(broken, filename="broken.py")
    findings, _ = await run_static_analysis(broken, "broken.py", structure)

    assert any(
        f.tool == "ast_parser" and f.rule_id == "SYNTAX-ERROR" and f.severity == "critical"
        for f in findings
    )


async def test_static_analysis_handles_nested_repo_paths() -> None:
    source = (
        "import hashlib\n\n"
        "def digest(x: str) -> str:\n"
        "    return hashlib.md5(x.encode()).hexdigest()\n"
    )
    rel_path = "python-strings-searching-cleanup/solution.py"
    structure = parse_python_code(source, filename=rel_path)
    findings, statuses = await run_static_analysis(source, rel_path, structure)

    assert any(s.status == "completed" for s in statuses)
    assert any(f.file_path == rel_path for f in findings)


async def test_static_analysis_deduplicates_unused_import_and_ignores_formatting_noise() -> None:
    # Exact snippet reported by user: unused import os, no trailing newline
    source = 'import os\n\nprint("os")'
    structure = parse_python_code(source, filename="snippet.py")
    findings, _ = await run_static_analysis(source, "snippet.py", structure)

    assert len(findings) == 1
    assert findings[0].category == "maintainability"
    assert findings[0].severity == "low"
    assert "os" in findings[0].description

    # Long line > 100 chars should NOT be flagged as bug or optimization noise
    long_line = (
        'def show_message() -> None:\n'
        '    message = "This clean single-line string intentionally exceeds one hundred '
        'and twenty characters in length for verification."\n'
        '    print(message)\n'
    )
    long_struct = parse_python_code(long_line, filename="long_line.py")
    long_findings, _ = await run_static_analysis(long_line, "long_line.py", long_struct)
    assert long_findings == []

    # snake_case convention warning stays cleanly in maintainability (never bug/performance)
    naming_src = "def myHelper(aVariable: int) -> int:\n    return aVariable + 1\n"
    naming_struct = parse_python_code(naming_src, filename="naming.py")
    naming_findings, _ = await run_static_analysis(naming_src, "naming.py", naming_struct)
    assert naming_findings
    assert all(f.category == "maintainability" and f.severity == "low" for f in naming_findings)
