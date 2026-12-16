"""Evaluation runner for Debug Mate's multi-agent LangGraph workflow."""

import asyncio
import json
import time
from pathlib import Path

from pydantic import BaseModel, Field

from app.core.config import Settings, get_settings
from app.core.observability import create_langsmith_client
from app.graph.workflow import run_code_review_workflow

DEFAULT_EVAL_DATASET_PATH = (
    Path(__file__).resolve().parents[3] / "data" / "evaluation" / "eval_dataset.json"
)


class EvaluationCase(BaseModel):
    """Single labeled evaluation test case from eval_dataset.json."""

    id: str
    scenario_type: str
    filename: str
    code: str
    expected_clean: bool
    expected_categories: list[str] = Field(default_factory=list)
    max_allowed_high_critical: int = Field(default=0, ge=0)


class CaseEvaluationOutcome(BaseModel):
    """Evaluation result for one dataset case."""

    case_id: str
    scenario_type: str
    passed: bool
    execution_status: str
    detected_categories: list[str] = Field(default_factory=list)
    findings_count: int = 0
    high_critical_count: int = 0
    false_positive: bool = False
    latency_ms: float = 0.0
    notes: str = ""


class EvaluationSummary(BaseModel):
    """Aggregate evaluation metrics across the dataset."""

    total_cases: int
    passed_cases: int
    execution_success_rate: float = Field(ge=0.0, le=1.0)
    category_recall_rate: float = Field(ge=0.0, le=1.0)
    false_positive_rate: float = Field(ge=0.0, le=1.0)
    average_latency_ms: float = Field(ge=0.0)
    outcomes: list[CaseEvaluationOutcome] = Field(default_factory=list)


def load_evaluation_dataset(path: Path | None = None) -> list[EvaluationCase]:
    """Load and validate evaluation test cases from JSON."""
    dataset_path = path or DEFAULT_EVAL_DATASET_PATH
    raw_items = json.loads(dataset_path.read_text(encoding="utf-8"))
    return [EvaluationCase.model_validate(item) for item in raw_items]


def sync_dataset_to_langsmith(
    cases: list[EvaluationCase],
    *,
    dataset_name: str = "debug-mate-eval-v1",
    settings: Settings | None = None,
) -> bool:
    """Upload evaluation cases to LangSmith when tracing is enabled and configured."""
    cfg = settings or get_settings()
    client = create_langsmith_client(cfg)
    if client is None:
        return False

    if not client.has_dataset(dataset_name=dataset_name):
        dataset = client.create_dataset(
            dataset_name=dataset_name,
            description="Debug Mate 36-case code review evaluation suite.",
        )
        examples = [
            {
                "inputs": {"filename": c.filename, "scenario_type": c.scenario_type},
                "outputs": {
                    "expected_clean": c.expected_clean,
                    "expected_categories": c.expected_categories,
                },
            }
            for c in cases
        ]
        client.create_examples(dataset_id=dataset.id, examples=examples)
    return True


async def run_evaluation_suite(
    *,
    dataset_path: Path | None = None,
    use_llm: bool = False,
    use_rag: bool = False,
    limit: int | None = None,
) -> EvaluationSummary:
    """Execute the LangGraph workflow across the evaluation dataset and score metrics."""
    cases = load_evaluation_dataset(dataset_path)
    if limit is not None and limit > 0:
        cases = cases[:limit]

    outcomes: list[CaseEvaluationOutcome] = []
    semaphore = asyncio.Semaphore(4)

    async def _eval_one(case: EvaluationCase) -> tuple[CaseEvaluationOutcome, bool, bool | None]:
        async with semaphore:
            started = time.perf_counter()
            state = await run_code_review_workflow(
                submitted_code=case.code,
                filename=case.filename,
                use_llm=use_llm,
                use_rag=use_rag,
            )
            latency_ms = round((time.perf_counter() - started) * 1000.0, 2)

        report = state.get("final_report")
        exec_status = state.get("execution_status") or "failed"
        completed_ok = (
            exec_status in {"completed", "completed_with_warnings"} and report is not None
        )

        findings = report.findings if report is not None else []
        detected_cats: list[str] = sorted({str(f.category) for f in findings})
        high_crit = sum(1 for f in findings if f.severity in {"high", "critical"})

        if case.expected_clean:
            is_fp = high_crit > case.max_allowed_high_critical or len(findings) > 0
            passed = not is_fp
            note = "Clean code verified" if passed else f"Unexpected findings: {detected_cats}"
            issue_matched: bool | None = None
        else:
            expected_set = set(case.expected_categories)
            matched = expected_set.issubset(set(detected_cats))
            passed = matched
            note = (
                "Matched expected categories"
                if passed
                else f"Expected {sorted(expected_set)}, got {detected_cats}"
            )
            issue_matched = matched

        outcome = CaseEvaluationOutcome(
            case_id=case.id,
            scenario_type=case.scenario_type,
            passed=passed,
            execution_status=exec_status,
            detected_categories=detected_cats,
            findings_count=len(findings),
            high_critical_count=high_crit,
            false_positive=case.expected_clean and not passed,
            latency_ms=latency_ms,
            notes=note,
        )
        return outcome, completed_ok, issue_matched

    results = await asyncio.gather(*(_eval_one(case) for case in cases))
    clean_cases_total = 0
    false_positive_cases = 0
    issue_cases_total = 0
    issue_cases_matched = 0
    completed_runs = 0

    for outcome, completed_ok, issue_matched in results:
        outcomes.append(outcome)
        if completed_ok:
            completed_runs += 1
        if issue_matched is None:
            clean_cases_total += 1
            if outcome.false_positive:
                false_positive_cases += 1
        else:
            issue_cases_total += 1
            if issue_matched:
                issue_cases_matched += 1

    total = len(outcomes)
    passed_count = sum(1 for o in outcomes if o.passed)
    avg_latency = round(sum(o.latency_ms for o in outcomes) / total, 2) if total else 0.0

    return EvaluationSummary(
        total_cases=total,
        passed_cases=passed_count,
        execution_success_rate=round(completed_runs / total, 4) if total else 0.0,
        category_recall_rate=(
            round(issue_cases_matched / issue_cases_total, 4) if issue_cases_total else 1.0
        ),
        false_positive_rate=(
            round(false_positive_cases / clean_cases_total, 4) if clean_cases_total else 0.0
        ),
        average_latency_ms=avg_latency,
        outcomes=outcomes,
    )
