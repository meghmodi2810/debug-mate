"""Evaluation test suite verifying accuracy and low false-positive rate across 36 cases."""

from app.analysis.evaluator import load_evaluation_dataset, run_evaluation_suite


async def test_evaluation_dataset_covers_all_required_scenarios() -> None:
    cases = load_evaluation_dataset()
    assert len(cases) >= 30
    scenarios = {c.scenario_type for c in cases}
    assert {
        "clean",
        "syntax_error",
        "bug",
        "security",
        "inefficient",
        "multi_issue",
        "false_positive_trap",
    }.issubset(scenarios)


async def test_multi_agent_workflow_evaluation_suite_metrics() -> None:
    summary = await run_evaluation_suite(use_llm=False, use_rag=False)

    assert summary.total_cases >= 30
    assert summary.execution_success_rate == 1.0
    assert summary.false_positive_rate == 0.0
    assert summary.category_recall_rate >= 0.9
    assert summary.passed_cases >= int(summary.total_cases * 0.9)
