"""Python AST parser and Radon complexity/maintainability metric extractor."""

import ast
import sys
from typing import cast

from radon.complexity import cc_rank, cc_visit
from radon.metrics import mi_rank, mi_visit
from radon.raw import analyze as raw_analyze

from app.schemas.analysis import (
    ClassInfo,
    CodeStructure,
    ComplexityMetrics,
    FunctionInfo,
    ImportInfo,
    SyntaxIssue,
)

STDLIB_MODULES: frozenset[str] = sys.stdlib_module_names


def _safe_unparse(node: ast.AST | None) -> str | None:
    """Safely unparse an AST node to source text."""
    if node is None:
        return None
    try:
        return ast.unparse(node)
    except Exception:
        return None


def _is_stdlib_module(module_name: str | None) -> bool | None:
    """Return whether the top-level package belongs to the Python standard library."""
    if not module_name:
        return None
    top_level = module_name.split(".", 1)[0]
    return top_level in STDLIB_MODULES


def _extract_raw_and_mi_metrics(source: str) -> tuple[dict[str, int], float, str]:
    """Compute Radon raw line counts and maintainability index safely."""
    lines = source.splitlines()
    fallback_raw = {
        "loc": len(lines),
        "lloc": 0,
        "sloc": sum(1 for line in lines if line.strip() and not line.strip().startswith("#")),
        "comments": sum(1 for line in lines if line.strip().startswith("#")),
        "multi": 0,
        "blank": sum(1 for line in lines if not line.strip()),
    }

    try:
        raw = raw_analyze(source)
        raw_dict = {
            "loc": max(0, int(raw.loc)),
            "lloc": max(0, int(raw.lloc)),
            "sloc": max(0, int(raw.sloc)),
            "comments": max(0, int(raw.comments)),
            "multi": max(0, int(raw.multi)),
            "blank": max(0, int(raw.blank)),
        }
    except Exception:
        raw_dict = fallback_raw

    try:
        mi_score = round(max(0.0, min(100.0, float(mi_visit(source, multi=True)))), 2)
        rank = mi_rank(mi_score)
        if rank not in ("A", "B", "C"):
            rank = "C"
    except Exception:
        mi_score = 0.0
        rank = "C"

    return raw_dict, mi_score, rank


def _extract_function_info(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    class_name: str | None = None,
    complexity_map: dict[tuple[int, str], tuple[int, str]],
) -> FunctionInfo:
    """Build a FunctionInfo model from an AST function or async function node."""
    pos_only = [arg.arg for arg in node.args.posonlyargs]
    regular = [arg.arg for arg in node.args.args]
    kw_only = [arg.arg for arg in node.args.kwonlyargs]
    all_args = pos_only + regular + kw_only
    if node.args.vararg:
        all_args.append(f"*{node.args.vararg.arg}")
    if node.args.kwarg:
        all_args.append(f"**{node.args.kwarg.arg}")

    defaults_count = len(node.args.defaults) + sum(
        1 for default in node.args.kw_defaults if default is not None
    )
    decorators = [d for dec in node.decorator_list if (d := _safe_unparse(dec)) is not None]
    qualified_name = f"{class_name}.{node.name}" if class_name else node.name
    cc_entry = complexity_map.get((node.lineno, node.name))

    return FunctionInfo(
        name=qualified_name,
        args=all_args,
        defaults_count=defaults_count,
        decorators=decorators,
        return_annotation=_safe_unparse(node.returns),
        is_async=isinstance(node, ast.AsyncFunctionDef),
        lineno=node.lineno,
        end_lineno=node.end_lineno,
        has_docstring=ast.get_docstring(node) is not None,
        cyclomatic_complexity=cc_entry[0] if cc_entry else None,
        complexity_rank=cc_entry[1] if cc_entry else None,
    )


def _extract_target_names(target: ast.AST) -> list[str]:
    """Extract variable names assigned at module scope."""
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, (ast.Tuple, ast.List)):
        names: list[str] = []
        for elt in target.elts:
            names.extend(_extract_target_names(elt))
        return names
    return []


def parse_python_code(source: str, filename: str = "submitted_code.py") -> CodeStructure:
    """Parse Python source code with ``ast`` and compute Radon complexity metrics.

    Never executes or imports the submitted source code. Syntax errors are captured
    into ``CodeStructure.syntax_errors`` rather than raising an exception.
    """
    raw_dict, mi_score, mi_letter = _extract_raw_and_mi_metrics(source)

    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as exc:
        syntax_issue = SyntaxIssue(
            message=exc.msg or "Invalid Python syntax",
            line_number=max(1, exc.lineno or 1),
            offset=exc.offset if exc.offset and exc.offset >= 1 else None,
            text=exc.text.rstrip("\r\n") if exc.text else None,
        )
        metrics = ComplexityMetrics(
            loc=raw_dict["loc"],
            lloc=raw_dict["lloc"],
            sloc=raw_dict["sloc"],
            comments=raw_dict["comments"],
            multi=raw_dict["multi"],
            blank=raw_dict["blank"],
            average_complexity=0.0,
            max_complexity=0,
            maintainability_index=mi_score,
            maintainability_rank=cast("str", mi_letter),  # type: ignore[arg-type]
        )
        return CodeStructure(
            syntax_valid=False,
            syntax_errors=[syntax_issue],
            metrics=metrics,
        )

    complexity_blocks = cc_visit(source)
    complexity_map: dict[tuple[int, str], tuple[int, str]] = {}
    complexities: list[int] = []
    for block in complexity_blocks:
        cc_value = max(1, int(block.complexity))
        rank = cc_rank(cc_value)
        complexity_map[(int(block.lineno), str(block.name))] = (cc_value, rank)
        complexities.append(cc_value)

    imports: list[ImportInfo] = []
    external_deps: set[str] = set()
    functions: list[FunctionInfo] = []
    classes: list[ClassInfo] = []
    global_vars: list[str] = []
    seen_globals: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names: list[str] = []
            aliases: dict[str, str] = {}
            for alias in node.names:
                names.append(alias.name)
                if alias.asname:
                    aliases[alias.name] = alias.asname
                top_pkg = alias.name.split(".", 1)[0]
                if top_pkg not in STDLIB_MODULES:
                    external_deps.add(top_pkg)
            imports.append(
                ImportInfo(
                    module=None,
                    names=names,
                    aliases=aliases,
                    is_from_import=False,
                    lineno=node.lineno,
                    is_stdlib=all(_is_stdlib_module(n) for n in names) if names else None,
                )
            )
        elif isinstance(node, ast.ImportFrom):
            names = [alias.name for alias in node.names]
            aliases = {
                alias.name: alias.asname for alias in node.names if alias.asname is not None
            }
            is_relative = node.level > 0
            is_stdlib = False if is_relative else _is_stdlib_module(node.module)
            if not is_relative and node.module:
                top_pkg = node.module.split(".", 1)[0]
                if top_pkg not in STDLIB_MODULES:
                    external_deps.add(top_pkg)
            imports.append(
                ImportInfo(
                    module=("." * node.level) + (node.module or ""),
                    names=names,
                    aliases=aliases,
                    is_from_import=True,
                    lineno=node.lineno,
                    is_stdlib=is_stdlib,
                )
            )

    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append(_extract_function_info(stmt, complexity_map=complexity_map))
        elif isinstance(stmt, ast.ClassDef):
            methods: list[str] = []
            for child in stmt.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    methods.append(child.name)
                    functions.append(
                        _extract_function_info(
                            child,
                            class_name=stmt.name,
                            complexity_map=complexity_map,
                        )
                    )
            classes.append(
                ClassInfo(
                    name=stmt.name,
                    bases=[b for base in stmt.bases if (b := _safe_unparse(base)) is not None],
                    decorators=[
                        d for dec in stmt.decorator_list if (d := _safe_unparse(dec)) is not None
                    ],
                    methods=methods,
                    lineno=stmt.lineno,
                    end_lineno=stmt.end_lineno,
                    has_docstring=ast.get_docstring(stmt) is not None,
                )
            )
        elif isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                for var_name in _extract_target_names(target):
                    if var_name not in seen_globals:
                        seen_globals.add(var_name)
                        global_vars.append(var_name)
        elif isinstance(stmt, ast.AnnAssign):
            for var_name in _extract_target_names(stmt.target):
                if var_name not in seen_globals:
                    seen_globals.add(var_name)
                    global_vars.append(var_name)

    avg_cc = round(sum(complexities) / len(complexities), 2) if complexities else 0.0
    max_cc = max(complexities) if complexities else 0

    metrics = ComplexityMetrics(
        loc=raw_dict["loc"],
        lloc=raw_dict["lloc"],
        sloc=raw_dict["sloc"],
        comments=raw_dict["comments"],
        multi=raw_dict["multi"],
        blank=raw_dict["blank"],
        average_complexity=avg_cc,
        max_complexity=max_cc,
        maintainability_index=mi_score,
        maintainability_rank=mi_letter,  # type: ignore[arg-type]
    )

    return CodeStructure(
        syntax_valid=True,
        syntax_errors=[],
        imports=imports,
        functions=functions,
        classes=classes,
        global_variables=global_vars,
        external_dependencies=sorted(external_deps),
        metrics=metrics,
    )
