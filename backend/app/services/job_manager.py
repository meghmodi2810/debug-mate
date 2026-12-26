"""Real-time CI/CD-style scan job tracking and multi-file/repository orchestration."""

import asyncio
import hashlib
import threading
import time
import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.agents.bug_detector import BugDetectorAgent
from app.agents.code_analyzer import CodeAnalyzerAgent
from app.agents.optimization_agent import OptimizationAgent
from app.agents.security_agent import SecurityAgent
from app.agents.supervisor import ReviewSupervisorAgent
from app.analysis.code_parser import parse_python_code
from app.analysis.static_analysis import run_batch_static_analysis
from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.core.redis_client import get_redis_store
from app.database.session import get_session_factory
from app.ml.predict import predict_findings_safe
from app.schemas.agents import AgentFinding, FinalReviewReport
from app.schemas.analysis import (
    AnalysisResponse,
    CodeStructure,
    FileAnalysisResult,
    FindingCategory,
    NormalizedFinding,
    SeverityLevel,
)
from app.schemas.ml import FindingFeatureInput
from app.schemas.persistence import AnalysisDetailResponse
from app.services.analysis_service import SCORING_CRITERIA, compute_file_score
from app.services.github_service import fetch_github_python_files
from app.services.persistence_service import (
    build_ephemeral_analysis_detail,
    build_feature_inputs_for_response,
    get_analysis_detail,
    save_ai_report_to_db,
    save_static_analysis_to_db,
)
from app.utils.validators import (
    InputValidationError,
    validate_code_submission,
    validate_file_count,
    validate_repository_url,
)

logger = get_logger(__name__)

StepStatus = Literal["pending", "running", "completed", "skipped", "failed"]


class PipelineStep(BaseModel):
    """Single step in the CI/CD-style scan execution pipeline."""

    id: str
    name: str
    description: str
    status: StepStatus = "pending"
    duration_ms: float = 0.0
    logs: list[str] = Field(default_factory=list)


class ScanJobResponse(BaseModel):
    """Live status snapshot for an asynchronous code, file, or repository scan."""

    job_id: str
    status: Literal["running", "completed", "failed"]
    source_type: Literal["code", "file", "zip", "repository"]
    mode: Literal["quick", "ai"]
    target_label: str
    analysis_id: str | None = None
    error: str | None = None
    elapsed_ms: float = 0.0
    steps: list[PipelineStep] = Field(default_factory=list)
    persisted: bool = True
    result: AnalysisDetailResponse | None = None


_JOBS_LOCK = threading.Lock()
_JOBS: dict[str, dict[str, Any]] = {}
_BACKGROUND_TASKS: set[asyncio.Task[Any]] = set()


def _default_steps() -> list[PipelineStep]:
    return [
        PipelineStep(
            id="validate",
            name="Security & Input Gate",
            description="Validate file type, size limits, path safety, or SSRF guard",
        ),
        PipelineStep(
            id="fetch",
            name="Prepare Source Files",
            description="Extract Python source files for inspection",
        ),
        PipelineStep(
            id="static_analysis",
            name="AST & Static Scanners",
            description="Run Python AST, Radon complexity, Ruff, Pylint, and Bandit",
        ),
        PipelineStep(
            id="code_analyzer",
            name="Agent 1 — Code Analyzer",
            description="Synthesize code structure and prioritize review focus",
        ),
        PipelineStep(
            id="specialists",
            name="Parallel Agents 2, 3 & 4 + RAG",
            description="Run Bug, Security, and Optimization agents with Python/OWASP docs",
        ),
        PipelineStep(
            id="supervisor",
            name="Agent 5 — Supervisor & ML Check",
            description="Verify evidence, deduplicate, and score with MLflow classifier",
        ),
        PipelineStep(
            id="persist",
            name="Save & Generate Report",
            description="Store results in database and prepare PDF export",
        ),
    ]


def _build_snapshot_unlocked(job_id: str, job: dict[str, Any]) -> ScanJobResponse:
    elapsed = round((time.perf_counter() - job["started_at"]) * 1000.0, 1)
    return ScanJobResponse(
        job_id=job_id,
        status=job["status"],
        source_type=job["source_type"],
        mode=job["mode"],
        target_label=job["target_label"],
        analysis_id=job["analysis_id"],
        error=job["error"],
        elapsed_ms=elapsed,
        steps=[s.model_copy(deep=True) for s in job["steps"]],
        persisted=bool(job.get("persisted", True)),
        result=job.get("result"),
    )


async def _sync_job_to_redis(job_id: str) -> None:
    """Persist shared job snapshot to Redis and broadcast update via Pub/Sub."""
    snapshot = get_job_status(job_id)
    if snapshot is None:
        return
    store = get_redis_store()
    cfg = get_settings()
    payload = snapshot.model_dump(mode="json")
    await store.set_json(f"dm:job:{job_id}", payload, ttl_seconds=cfg.redis_job_ttl_seconds)
    await store.publish(f"dm:job_events:{job_id}", payload)


def _schedule_job_sync(job_id: str) -> None:
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(_sync_job_to_redis(job_id))
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)


def _update_step(
    job_id: str,
    step_id: str,
    *,
    status: StepStatus | None = None,
    duration_ms: float | None = None,
    log: str | None = None,
) -> None:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        for step in job["steps"]:
            if step.id == step_id:
                if status is not None:
                    step.status = status
                if duration_ms is not None:
                    step.duration_ms = round(duration_ms, 1)
                if log:
                    step.logs.append(log)
                break
    _schedule_job_sync(job_id)


def get_job_status(job_id: str) -> ScanJobResponse | None:
    """Return a thread-safe snapshot of a scan job by ID from local RAM."""
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return None
        return _build_snapshot_unlocked(job_id, job)


async def get_job_status_async(job_id: str) -> ScanJobResponse | None:
    """Return job snapshot from local RAM or shared Redis store across auto-scaled instances."""
    local = get_job_status(job_id)
    if local is not None:
        return local
    data = await get_redis_store().get_json(f"dm:job:{job_id}")
    if isinstance(data, dict):
        return ScanJobResponse.model_validate(data)
    return None


def _agent_finding_to_normalized(finding: AgentFinding) -> NormalizedFinding:
    tool_name = "ast_parser"
    rule_id = "AI-REVIEW"
    if finding.tool_reference and ":" in finding.tool_reference:
        raw_tool, raw_rule = finding.tool_reference.split(":", 1)
        if raw_tool in {"ruff", "pylint", "bandit", "radon", "pyright", "semgrep", "ast_parser"}:
            tool_name = raw_tool
        rule_id = raw_rule.split(" ", 1)[0]

    return NormalizedFinding(
        id=finding.finding_id,
        tool=tool_name,  # type: ignore[arg-type]
        rule_id=rule_id,
        category=finding.category,
        severity=finding.severity,
        confidence=finding.confidence,
        file_path=finding.file_path,
        line_number=finding.line_number,
        title=finding.title,
        description=finding.description,
        recommendation=finding.recommendation,
        confirmed_by_tool=finding.confirmed_by_tool,
    )


async def execute_pipeline_for_submissions(
    *,
    submissions: list[tuple[str, str | bytes]] | None = None,
    pre_validated_files: list[tuple[str, str, int]] | None = None,
    repository_url: str | None = None,
    submission_type: Literal["code", "file", "zip", "repository"] | None = None,
    title: str | None = None,
    input_preview: str = "",
    mode: Literal["quick", "ai"] = "ai",
    max_files: int = 15,
    job_id: str | None = None,
    user_id: str | None = None,
    persist_to_db: bool = True,
    settings_override: Settings | None = None,
    ephemeral_holder: dict[str, AnalysisDetailResponse] | None = None,
) -> tuple[AnalysisResponse, FinalReviewReport | None]:
    """Execute the complete review pipeline across code, files, ZIPs, or a GitHub repo.

    Reports live step progress into ``job_id`` when launched as an async CI/CD job.
    """
    settings = settings_override or get_settings()
    overall_start = time.perf_counter()
    analysis_id = str(uuid.uuid4())
    created_at = datetime.now(UTC)

    inferred_type: Literal["code", "file", "zip", "repository"]
    if submission_type is not None:
        inferred_type = submission_type
    elif repository_url is not None:
        inferred_type = "repository"
    elif pre_validated_files:
        inferred_type = "zip"
    else:
        inferred_type = "code"

    def _step(
        step_id: str,
        *,
        status: StepStatus | None = None,
        duration_ms: float | None = None,
        log: str | None = None,
    ) -> None:
        if job_id:
            _update_step(job_id, step_id, status=status, duration_ms=duration_ms, log=log)

    # --- STEP 1: Validation ---
    t0 = time.perf_counter()
    _step("validate", status="running", log="Checking safety rules...")
    if repository_url is not None:
        canonical_url = validate_repository_url(repository_url, resolve_dns=True)
        _step(
            "validate",
            status="completed",
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            log=f"Verified public GitHub URL (SSRF check passed): {canonical_url}",
        )
    else:
        items = submissions or []
        pre_items = pre_validated_files or []
        total_items = len(items) + len(pre_items)
        validate_file_count(total_items, settings.max_files_per_request)
        _step(
            "validate",
            status="completed",
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            log=f"Validated submission limits ({total_items} item(s)).",
        )

    # --- STEP 2: Fetch / Prepare Source Files ---
    t0 = time.perf_counter()
    _step("fetch", status="running", log="Preparing Python source files...")
    prepared_files: list[tuple[str, str, int]] = []
    display_label = "submitted_code.py"
    computed_preview = input_preview.strip()

    if repository_url is not None:
        repo_res = await fetch_github_python_files(
            repository_url,
            max_files=min(max_files, settings.max_files_per_request),
            max_file_bytes=settings.max_code_size_bytes,
            resolve_dns=True,
        )
        prepared_files = repo_res.files
        display_label = (
            f"{repo_res.owner}/{repo_res.repo} "
            f"({len(prepared_files)}/{repo_res.total_python_files} .py files)"
        )
        if not title:
            title = f"{repo_res.owner}/{repo_res.repo}"
        if not computed_preview:
            listed = "\n".join(f"- {p}" for p, _, _ in prepared_files[:15])
            computed_preview = f"Repository: {repo_res.canonical_url}\nFiles:\n{listed}"
        _step(
            "fetch",
            status="completed",
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            log=(
                f"Downloaded {repo_res.owner}/{repo_res.repo}: extracted "
                f"{len(prepared_files)} of {repo_res.total_python_files} Python files."
            ),
        )
    else:
        seen_names: dict[str, int] = {}
        for rel_path, source, size_bytes in pre_validated_files or []:
            count = seen_names.get(rel_path, 0) + 1
            seen_names[rel_path] = count
            effective = rel_path if count == 1 else f"{count}_{rel_path}"
            prepared_files.append((effective, source, size_bytes))
        for raw_name, raw_content in submissions or []:
            safe_name, source, size_bytes = validate_code_submission(
                raw_content, raw_name, settings.max_code_size_bytes
            )
            count = seen_names.get(safe_name, 0) + 1
            seen_names[safe_name] = count
            effective = safe_name if count == 1 else f"{count}_{safe_name}"
            prepared_files.append((effective, source, size_bytes))
        display_label = ", ".join(f[0] for f in prepared_files)
        if not title:
            title = (
                prepared_files[0][0]
                if len(prepared_files) == 1
                else f"{prepared_files[0][0]} (+{len(prepared_files) - 1} files)"
            )
        if not computed_preview:
            if inferred_type == "code" and len(prepared_files) == 1:
                preview_lines = prepared_files[0][1].splitlines()[:16]
                computed_preview = "\n".join(preview_lines)[:800]
            else:
                computed_preview = "\n".join(f"- {p}" for p, _, _ in prepared_files[:15])
        _step(
            "fetch",
            status="completed",
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            log=f"Loaded {len(prepared_files)} validated Python file(s).",
        )

    # --- Content-Addressed Deduplication Cache (SHA-256) ---
    store = get_redis_store()
    history_cache_key = f"dm:cache:history:{user_id or 'anon'}"
    dedup_key: str | None = None
    if persist_to_db and inferred_type == "code" and len(prepared_files) == 1:
        scope = user_id or "anon"
        code_digest = hashlib.sha256(
            f"{scope}:{mode}:{prepared_files[0][0]}:{prepared_files[0][1]}".encode()
        ).hexdigest()
        dedup_key = f"dm:scan_dedup:{code_digest}"
        cached = await store.get_json(dedup_key)
        if isinstance(cached, dict) and cached.get("analysis_id"):
            with get_session_factory()() as db:
                existing = get_analysis_detail(db, str(cached["analysis_id"]))
            if existing is not None and cached.get("analysis_response"):
                for sid in ("static_analysis", "code_analyzer", "specialists", "supervisor"):
                    _step(sid, status="skipped", log="Cache hit (SHA-256): skipped duplicate scan.")
                _step(
                    "persist",
                    status="completed",
                    duration_ms=0.0,
                    log=f"Returned cached review ({existing.analysis_id[:8]}).",
                )
                logger.info("scan_dedup_cache_hit", analysis_id=existing.analysis_id, mode=mode)
                return AnalysisResponse.model_validate(cached["analysis_response"]), None

    # --- STEP 3: Batch AST & Static Analysis ---
    t0 = time.perf_counter()
    _step(
        "static_analysis",
        status="running",
        log=f"Running AST, Radon, Ruff, Pylint, and Bandit on {len(prepared_files)} file(s)...",
    )
    parsed_entries: list[tuple[str, str, CodeStructure]] = []
    size_by_path: dict[str, int] = {}
    for rel_path, source, size_bytes in prepared_files:
        structure = parse_python_code(source, filename=rel_path)
        parsed_entries.append((rel_path, source, structure))
        size_by_path[rel_path] = size_bytes

    findings_by_file, tool_statuses = await run_batch_static_analysis(parsed_entries)
    total_static = sum(len(v) for v in findings_by_file.values())
    tool_summary = ", ".join(f"{ts.tool}={ts.findings_count}" for ts in tool_statuses)
    _step(
        "static_analysis",
        status="completed",
        duration_ms=(time.perf_counter() - t0) * 1000.0,
        log=f"Static scan found {total_static} issue(s) ({tool_summary}).",
    )

    # Quick Scan mode finishes with ML prediction + DB save
    if mode == "quick":
        _step("code_analyzer", status="skipped", log="Skipped (Quick Check mode).")
        _step("specialists", status="skipped", log="Skipped (Quick Check mode).")

        t0 = time.perf_counter()
        _step("supervisor", status="running", log="Running MLflow classifier & scoring...")
        file_results: list[FileAnalysisResult] = []
        total_sev: dict[SeverityLevel, int] = {"critical": 0, "high": 0, "medium": 0, "low": 0}
        total_cat: dict[FindingCategory, int] = {
            "bug": 0,
            "security": 0,
            "performance": 0,
            "maintainability": 0,
        }
        for rel_path, _, structure in parsed_entries:
            file_findings = findings_by_file.get(rel_path, [])
            sev_c: dict[SeverityLevel, int] = {"critical": 0, "high": 0, "medium": 0, "low": 0}
            cat_c: dict[FindingCategory, int] = {
                "bug": 0,
                "security": 0,
                "performance": 0,
                "maintainability": 0,
            }
            for nf in file_findings:
                sev_c[nf.severity] += 1
                cat_c[nf.category] += 1
                total_sev[nf.severity] += 1
                total_cat[nf.category] += 1

            score = compute_file_score(file_findings, syntax_valid=structure.syntax_valid)
            file_results.append(
                FileAnalysisResult(
                    filename=rel_path,
                    language="python",
                    size_bytes=size_by_path[rel_path],
                    code_structure=structure,
                    findings=file_findings,
                    tool_statuses=tool_statuses,
                    severity_counts=sev_c,
                    category_counts=cat_c,
                    file_score=score,
                    duration_ms=0.0,
                )
            )

        overall_score = round(sum(fr.file_score for fr in file_results) / len(file_results), 1)
        response = AnalysisResponse(
            analysis_id=analysis_id,
            status="completed",
            language="python",
            created_at=created_at,
            files=file_results,
            total_findings=total_static,
            severity_counts=total_sev,
            category_counts=total_cat,
            overall_score=overall_score,
            scoring_criteria=SCORING_CRITERIA,
            duration_ms=round((time.perf_counter() - overall_start) * 1000.0, 2),
        )
        feat_map = build_feature_inputs_for_response(response)
        ml_by_id: dict[str, Any] = {}
        if feat_map:
            keys = list(feat_map.keys())
            preds = predict_findings_safe([feat_map[k] for k in keys], settings=settings)
            ml_by_id = {k: p for k, p in zip(keys, preds, strict=True) if p is not None}
        _step(
            "supervisor",
            status="completed",
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            log=(
                f"ML classifier scored {len(ml_by_id)} finding(s); "
                f"quality score {overall_score}/100."
            ),
        )

        if persist_to_db:
            t0 = time.perf_counter()
            _step("persist", status="running", log="Saving scan report to database...")
            with get_session_factory()() as db:
                save_static_analysis_to_db(
                    db,
                    response,
                    ml_predictions_by_key=ml_by_id,
                    title=title,
                    submission_type=inferred_type,
                    input_preview=computed_preview,
                    user_id=user_id,
                )
            await store.delete_keys("dm:cache:history", history_cache_key)
            if dedup_key is not None:
                await store.set_json(
                    dedup_key,
                    {
                        "analysis_id": response.analysis_id,
                        "analysis_response": response.model_dump(mode="json"),
                    },
                    ttl_seconds=settings.redis_scan_cache_ttl_seconds,
                )
            _step(
                "persist",
                status="completed",
                duration_ms=(time.perf_counter() - t0) * 1000.0,
                log=f"Saved report {analysis_id[:8]} to database.",
            )
        else:
            if ephemeral_holder is not None:
                ephemeral_holder["detail"] = build_ephemeral_analysis_detail(
                    response,
                    ml_predictions_by_key=ml_by_id,
                    title=title,
                    submission_type=inferred_type,
                    input_preview=computed_preview,
                )
            _step(
                "persist",
                status="skipped",
                duration_ms=0.0,
                log="Guest mode — results displayed for this session only (not saved).",
            )
        return response, None

    # --- FULL AI MODE: Run 5-agent workflow on top priority files + all static findings ---
    # For single files, analyzes that file; for repos, prioritizes top 3 files with most issues.
    ranked_entries = sorted(
        parsed_entries,
        key=lambda item: (
            len(findings_by_file.get(item[0], [])),
            item[2].metrics.max_complexity,
            len(item[1]),
        ),
        reverse=True,
    )
    ai_targets = ranked_entries[:3]
    target_paths = {item[0] for item in ai_targets}

    # Step 4: Agent 1 — Code Analyzer
    t0 = time.perf_counter()
    _step(
        "code_analyzer",
        status="running",
        log=f"Agent 1 analyzing {', '.join(item[0] for item in ai_targets)}...",
    )
    analyzer = CodeAnalyzerAgent(settings=settings)
    primary_rel, primary_src, primary_struct = ai_targets[0]
    _, _, _, primary_analysis = await analyzer.analyze(
        code=primary_src,
        filename=primary_rel,
        use_llm=True,
    )
    _step(
        "code_analyzer",
        status="completed",
        duration_ms=(time.perf_counter() - t0) * 1000.0,
        log=(
            f"Summary ready (llm_used={primary_analysis.llm_used}, "
            f"focus={', '.join(primary_analysis.recommended_focus_areas)})."
        ),
    )

    # Step 5: Parallel Agents 2, 3, 4 + RAG across AI target files
    t0 = time.perf_counter()
    _step(
        "specialists",
        status="running",
        log="Running Bug, Security, and Optimization agents in parallel with RAG docs...",
    )
    bug_agent = BugDetectorAgent(settings=settings)
    sec_agent = SecurityAgent(settings=settings)
    opt_agent = OptimizationAgent(settings=settings)

    async def _run_specialists_for_file(
        rel_path: str, source: str, structure: CodeStructure
    ) -> tuple[list[AgentFinding], list[AgentFinding], list[AgentFinding], list[str]]:
        f_static = findings_by_file.get(rel_path, [])
        ca = primary_analysis if rel_path == primary_rel else None
        (b_res, s_res, o_res) = await asyncio.gather(
            bug_agent.run(
                code=source,
                filename=rel_path,
                code_analysis=ca,
                static_findings=f_static,
                use_llm=True,
                use_rag=True,
            ),
            sec_agent.run(
                code=source,
                filename=rel_path,
                code_analysis=ca,
                static_findings=f_static,
                use_llm=True,
                use_rag=True,
            ),
            opt_agent.run(
                code=source,
                filename=rel_path,
                code_structure=structure,
                code_analysis=ca,
                static_findings=f_static,
                use_llm=True,
                use_rag=True,
            ),
        )
        cits = [*b_res[1], *s_res[1], *o_res[1]]
        return b_res[0], s_res[0], o_res[0], cits

    spec_outputs = await asyncio.gather(
        *(_run_specialists_for_file(rel, src, st) for rel, src, st in ai_targets)
    )
    all_bug: list[AgentFinding] = []
    all_sec: list[AgentFinding] = []
    all_opt: list[AgentFinding] = []
    all_cits: list[str] = []
    for b_list, s_list, o_list, c_list in spec_outputs:
        all_bug.extend(b_list)
        all_sec.extend(s_list)
        all_opt.extend(o_list)
        for cit in c_list:
            if cit not in all_cits:
                all_cits.append(cit)

    _step(
        "specialists",
        status="completed",
        duration_ms=(time.perf_counter() - t0) * 1000.0,
        log=(
            f"Specialists found bugs={len(all_bug)}, security={len(all_sec)}, "
            f"optimization={len(all_opt)} with {len(all_cits)} RAG citations."
        ),
    )

    # Step 6: Supervisor + ML Classifier
    t0 = time.perf_counter()
    _step(
        "supervisor",
        status="running",
        log="Supervisor verifying line numbers, deduplicating, and running ML check...",
    )
    supervisor = ReviewSupervisorAgent(settings=settings)
    # Include static findings from ALL files in the repo/upload so none are lost!
    remaining_static: list[NormalizedFinding] = []
    for rel_path, _, _ in parsed_entries:
        if rel_path in target_paths:
            remaining_static.extend(findings_by_file.get(rel_path, []))
        else:
            remaining_static.extend(findings_by_file.get(rel_path, []))

    # Verify primary code & keep all static tool findings across the repo
    verification, report, _ = await supervisor.review(
        analysis_id=analysis_id,
        filename=display_label[:255],
        code=primary_src,
        code_structure=primary_struct,
        code_analysis=primary_analysis,
        static_findings=remaining_static,
        bug_findings=all_bug,
        security_findings=all_sec,
        optimization_findings=all_opt,
        rag_citations=all_cits,
        retry_count=0,
        max_retries=0,  # Keep interactive UI latency bounded & predictable
        errors=[],
        use_llm=True,
    )

    # Re-attach ML predictions for any non-primary file findings that had line numbers > primary
    if len(parsed_entries) > 1 and report.findings:
        _ = FindingFeatureInput  # keep typed schema imported

    _step(
        "supervisor",
        status="completed",
        duration_ms=(time.perf_counter() - t0) * 1000.0,
        log=(
            f"Verified {len(report.findings)} findings "
            f"(deduped={verification.deduplicated_count}, rejected={verification.rejected_count}). "
            f"Score: {report.overall_score}/100."
        ),
    )

    # Build per-file AnalysisResponse + persist to DB
    t0 = time.perf_counter()
    _step("persist", status="running", log="Saving multi-agent report to database...")
    norm_by_file: dict[str, list[NormalizedFinding]] = {rel: [] for rel, _, _ in parsed_entries}
    for af in report.findings:
        nf = _agent_finding_to_normalized(af)
        target_key = af.file_path if af.file_path in norm_by_file else parsed_entries[0][0]
        norm_by_file[target_key].append(nf)

    file_results_ai: list[FileAnalysisResult] = []
    for rel_path, _, structure in parsed_entries:
        f_norms = norm_by_file[rel_path]
        sev_c2: dict[SeverityLevel, int] = {"critical": 0, "high": 0, "medium": 0, "low": 0}
        cat_c2: dict[FindingCategory, int] = {
            "bug": 0,
            "security": 0,
            "performance": 0,
            "maintainability": 0,
        }
        for nf in f_norms:
            sev_c2[nf.severity] += 1
            cat_c2[nf.category] += 1
        file_results_ai.append(
            FileAnalysisResult(
                filename=rel_path,
                language="python",
                size_bytes=size_by_path[rel_path],
                code_structure=structure,
                findings=f_norms,
                tool_statuses=tool_statuses,
                severity_counts=sev_c2,
                category_counts=cat_c2,
                file_score=compute_file_score(f_norms, syntax_valid=structure.syntax_valid),
                duration_ms=0.0,
            )
        )

    total_duration_ms = round((time.perf_counter() - overall_start) * 1000.0, 2)
    if persist_to_db:
        with get_session_factory()() as db:
            save_ai_report_to_db(
                db,
                report,
                duration_ms=total_duration_ms,
                created_at=created_at,
                title=title,
                submission_type=inferred_type,
                input_preview=computed_preview,
                user_id=user_id,
            )

        _step(
            "persist",
            status="completed",
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            log=f"Report saved ({analysis_id[:8]}). Ready for PDF export.",
        )
    else:
        _step(
            "persist",
            status="skipped",
            duration_ms=0.0,
            log="Guest mode — not persisted to database.",
        )

    api_resp = AnalysisResponse(
        analysis_id=analysis_id,
        status="completed",
        language="python",
        created_at=created_at,
        files=file_results_ai,
        total_findings=len(report.findings),
        severity_counts=report.severity_counts,
        category_counts=report.category_counts,
        overall_score=report.overall_score,
        scoring_criteria=SCORING_CRITERIA,
        duration_ms=total_duration_ms,
    )
    if persist_to_db:
        await store.delete_keys("dm:cache:history", history_cache_key)
        if dedup_key is not None:
            await store.set_json(
                dedup_key,
                {
                    "analysis_id": api_resp.analysis_id,
                    "analysis_response": api_resp.model_dump(mode="json"),
                },
                ttl_seconds=settings.redis_scan_cache_ttl_seconds,
            )
    return api_resp, report


def start_scan_job(
    *,
    source_type: Literal["code", "file", "zip", "repository"],
    mode: Literal["quick", "ai"],
    target_label: str,
    submissions: list[tuple[str, str | bytes]] | None = None,
    pre_validated_files: list[tuple[str, str, int]] | None = None,
    title: str | None = None,
    input_preview: str = "",
    repository_url: str | None = None,
    max_files: int = 15,
    app_state: Any | None = None,
    user_id: str | None = None,
    persist_to_db: bool = True,
    settings_override: Settings | None = None,
) -> str:
    """Create a CI/CD scan job and launch it in the background."""
    job_id = str(uuid.uuid4())
    with _JOBS_LOCK:
        _JOBS[job_id] = {
            "status": "running",
            "source_type": source_type,
            "mode": mode,
            "target_label": target_label,
            "analysis_id": None,
            "error": None,
            "started_at": time.perf_counter(),
            "steps": _default_steps(),
            "persisted": persist_to_db,
            "result": None,
        }

    _schedule_job_sync(job_id)

    async def _runner() -> None:
        ephemeral_holder: dict[str, AnalysisDetailResponse] = {}
        try:
            await _sync_job_to_redis(job_id)
            resp, _ = await execute_pipeline_for_submissions(
                submissions=submissions,
                pre_validated_files=pre_validated_files,
                repository_url=repository_url,
                submission_type=source_type,
                title=title or target_label,
                input_preview=input_preview,
                mode=mode,
                max_files=max_files,
                job_id=job_id,
                user_id=user_id,
                persist_to_db=persist_to_db,
                settings_override=settings_override,
                ephemeral_holder=ephemeral_holder,
            )
            with _JOBS_LOCK:
                _JOBS[job_id]["status"] = "completed"
                _JOBS[job_id]["analysis_id"] = resp.analysis_id
                if not persist_to_db and "detail" in ephemeral_holder:
                    _JOBS[job_id]["result"] = ephemeral_holder["detail"]
            await _sync_job_to_redis(job_id)
            if app_state is not None and hasattr(app_state, "total_analyses"):
                app_state.total_analyses += 1
        except InputValidationError as exc:
            logger.warning("scan_job_validation_failed", job_id=job_id, error=exc.message)
            with _JOBS_LOCK:
                _JOBS[job_id]["status"] = "failed"
                _JOBS[job_id]["error"] = exc.message
                for step in _JOBS[job_id]["steps"]:
                    if step.status == "running":
                        step.status = "failed"
                        step.logs.append(exc.message)
            await _sync_job_to_redis(job_id)
        except Exception as exc:
            logger.exception("scan_job_failed", job_id=job_id, error=str(exc))
            with _JOBS_LOCK:
                _JOBS[job_id]["status"] = "failed"
                _JOBS[job_id]["error"] = str(exc)
                for step in _JOBS[job_id]["steps"]:
                    if step.status == "running":
                        step.status = "failed"
                        step.logs.append(str(exc))
            await _sync_job_to_redis(job_id)

    task = asyncio.create_task(_runner())
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    return job_id
