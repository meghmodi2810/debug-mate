"""Unit tests for the Python AST code parser and Radon metrics extractor."""

from app.analysis.code_parser import parse_python_code

SAMPLE_MODULE = '''"""Sample module docstring."""

import os
from pathlib import Path
import httpx

DEFAULT_TIMEOUT = 10


class ClientWrapper:
    """Wraps HTTP calls."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url

    async def fetch(self, path: str, retries: int = 2) -> str:
        """Fetch path."""
        if retries > 0 and path:
            return f"{self.base_url}/{path}"
        return ""
'''


def test_parse_python_code_extracts_structure_and_metrics() -> None:
    structure = parse_python_code(SAMPLE_MODULE, filename="sample.py")

    assert structure.syntax_valid is True
    assert structure.syntax_errors == []
    assert structure.global_variables == ["DEFAULT_TIMEOUT"]
    assert structure.external_dependencies == ["httpx"]

    assert len(structure.classes) == 1
    assert structure.classes[0].name == "ClientWrapper"
    assert structure.classes[0].methods == ["__init__", "fetch"]
    assert structure.classes[0].has_docstring is True

    func_names = [fn.name for fn in structure.functions]
    assert func_names == ["ClientWrapper.__init__", "ClientWrapper.fetch"]
    fetch_fn = structure.functions[1]
    assert fetch_fn.is_async is True
    assert fetch_fn.args == ["self", "path", "retries"]
    assert fetch_fn.defaults_count == 1
    assert fetch_fn.return_annotation == "str"
    assert (fetch_fn.cyclomatic_complexity or 0) >= 2

    assert structure.metrics.loc > 10
    assert 0.0 <= structure.metrics.maintainability_index <= 100.0


def test_parse_python_code_handles_syntax_errors_gracefully() -> None:
    broken = "def broken(:\n    return 1\n"
    structure = parse_python_code(broken, filename="broken.py")

    assert structure.syntax_valid is False
    assert len(structure.syntax_errors) == 1
    assert structure.syntax_errors[0].line_number == 1
