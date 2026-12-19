# Debug Mate — Implementation Checklist & Progress Tracker

> Maintained across all 10 phases of the 30-day roadmap defined in `CodeSentry_AI_Project_Documentation.docx`.

## Phase 1: Project Initialization, Environment & Backend Foundation (Days 1–2)
- [x] Create `.venv` virtual environment (Python 3.13)
- [x] Scaffold directory structure (`backend/`, `frontend/`, `data/`, `experiments/`, `deployment/`, `docs/`)
- [x] Define `backend/requirements.txt`, `requirements.txt`, `requirements-dev.txt`, `.gitignore`
- [x] Install core local dependencies in `.venv` (Phase 1–7 packages installed: FastAPI, Uvicorn, Pydantic, Ruff, Pylint, Bandit, Radon, Pyright, Mypy, LangChain, LangGraph, LangSmith, Gemini/OpenAI/Groq providers, CPU PyTorch, Sentence-Transformers, ChromaDB, BeautifulSoup4, PyPDF, Scikit-learn, Pandas, MLflow, SQLAlchemy, Psycopg, Alembic, ReportLab)
- [x] Create `.env.example`, `README.md`, and `docs/PROGRESS.md`
- [x] Implement core configuration (`backend/app/core/config.py`) and structured logging (`backend/app/core/logging.py`)
- [x] Implement Pydantic health/metrics base schemas (`backend/app/schemas/health.py`)
- [x] Implement FastAPI entry point (`backend/app/main.py`) and `/api/v1/health` + `/api/v1/metrics` routes
- [x] Add unit/API test for health endpoint (`backend/tests/test_health.py`) and verify via `.venv` pytest

## Phase 2: Code Submission, Parsing & Static Analysis (Days 3–5)
- [x] Input validation & security checks (file type, size, path traversal, SSRF guard)
- [x] Python AST code parser (`backend/app/analysis/code_parser.py`)
- [x] Integrate Ruff, Pylint, Bandit, Radon (+ optional Pyright/Semgrep) (`backend/app/analysis/static_analysis.py`)
- [x] Normalize tool outputs into unified finding schema (`backend/app/schemas/analysis.py`)
- [x] Implement `POST /api/v1/analyze/code` & `POST /api/v1/analyze/file` endpoints (`backend/app/api/routes/analyze.py`, `backend/app/services/analysis_service.py`)
- [x] Unit & API tests on clean, buggy, vulnerable, and inefficient sample Python files (`data/sample_code/`, `backend/tests/`)

## Phase 3: LLM Integrations & RAG Foundation (Days 6–7)
- [x] Build replaceable multi-provider LLM abstraction (`backend/app/llm/providers.py`)
- [x] Implement model router with timeouts, retries, and fallbacks (`backend/app/llm/model_router.py`)
- [x] Create prompt templates (`backend/app/llm/prompts.py`)
- [x] Implement embeddings & document ingestion (`backend/app/rag/embeddings.py`, `ingestion.py`, `data/knowledge_base/`)
- [x] Implement retrieval pipeline with grounded citations (`backend/app/rag/retrieval.py`)
- [x] Integration tests for providers and RAG retrieval (`backend/tests/test_llm_router.py`, `backend/tests/test_rag_pipeline.py`)

## Phase 4: LangGraph Foundation & Code Analyzer Agent (Days 8–10)
- [x] Define shared typed `StateGraph` state (`backend/app/graph/state.py`)
- [x] Define Pydantic agent input/output contracts (`backend/app/schemas/agents.py`)
- [x] Implement Agent 1 — Code Analyzer (`backend/app/agents/code_analyzer.py`)
- [x] Build graph skeleton (`backend/app/graph/nodes.py`, `workflow.py`)
- [x] Verify end-to-end Code Analyzer graph invocation (`backend/tests/test_phase4_graph.py`)

## Phase 5: Specialist Agents, Supervisor & LangSmith Tracing (Days 11–14)
- [x] Implement Agent 2 — Bug Detection (`backend/app/agents/bug_detector.py`)
- [x] Implement Agent 3 — Security Analysis (`backend/app/agents/security_agent.py`)
- [x] Implement Agent 4 — Code Optimization (`backend/app/agents/optimization_agent.py`)
- [x] Implement Agent 5 — Review Supervisor & verification/deduplication (`backend/app/agents/supervisor.py`)
- [x] Wire parallel execution branches + bounded conditional re-analysis routing (`backend/app/graph/nodes.py`, `workflow.py`)
- [x] Enable LangSmith tracing & redaction controls (`backend/app/core/observability.py`) + run 36-case evaluation dataset (`data/evaluation/eval_dataset.json`, `backend/app/analysis/evaluator.py`)

## Phase 6: Traditional ML Classifier & MLflow (Days 15–17)
- [x] Prepare 300–500 labeled examples in `data/ml_dataset/` (`findings_dataset.csv`, `README.md`, 400 examples)
- [x] Implement training & evaluation (`backend/app/ml/train.py`, `evaluate.py`, `features.py`)
- [x] Track experiments & register model versions in MLflow (`backend/app/ml/model_registry.py`)
- [x] Integrate versioned prediction helper (`backend/app/ml/predict.py`) into Supervisor (`backend/app/agents/supervisor.py`, `backend/tests/test_ml_pipeline.py`)

## Phase 7: Frontend, Database Persistence & Report Export (Days 18–20)
- [x] Set up SQLAlchemy models & Alembic migrations for PostgreSQL (`backend/app/database/`, `backend/alembic/`)
- [x] Implement PDF report generation (`backend/app/analysis/report_generator.py`)
- [x] Implement `GET /api/v1/analysis/{id}`, `GET /api/v1/history`, `GET /api/v1/reports/{id}`, `POST /api/v1/analyze/repository`, `/api/v1/analyze/jobs/*`, & `/api/v1/settings` (`backend/app/api/routes/`, `backend/app/services/github_service.py`, `job_manager.py`)
- [x] Build ChatGPT-inspired dark/light conversational UI (`frontend/index.html`, `css/styles.css`, `js/app.js`, `api.js`, `report.js`, `highlight.js`) with GitHub repository primary input, `.py`/`.zip` drag-and-drop, syntax-highlighted code editor, live SSE pipeline streaming, Chart.js inline reports, follow-up Q&A (`POST /api/v1/analysis/{id}/chat`), rename/delete sidebar history, and local vendored assets (`frontend/vendor/`) (`backend/tests/test_chatgpt_redesign.py`)

## Phase 8: Testing, Docker & CI/CD (Days 21–23)
- [x] Complete unit, integration, and AI evaluation test suites (`backend/tests/conftest.py`, `test_phase8_readiness.py` + DB isolation)
- [x] Create `backend/Dockerfile` (non-root Python slim) & `deployment/docker-compose.yml` (+ `.dockerignore`)
- [x] Configure GitHub Actions CI workflow (`.github/workflows/ci.yml`)
- [x] Implement distributed Redis layer (`backend/app/core/redis_client.py`, `job_manager.py`, `analyze.py`, `history.py`) for shared job state, SSE Pub/Sub streaming, SHA-256 scan deduplication, cache-aside history/detail, and sliding-window rate limiting + wire live AWS RDS PostgreSQL & Upstash Redis (`redis (tls)`)

## Phase 9: AWS Deployment & Monitoring (Days 24–27)
- [ ] Configure IAM, VPC/networking, ALB, Secrets Manager, S3, RDS PostgreSQL
- [ ] Push image to Amazon ECR and deploy to ECS Fargate
- [ ] Configure CloudWatch logs, metrics, and alarms + production LangSmith

## Phase 10: Hardening & Handover (Days 28–30)
- [ ] Production smoke tests, bug fixes, security & AWS cost review
- [ ] Finalize architecture, setup, deployment guides, and demo
