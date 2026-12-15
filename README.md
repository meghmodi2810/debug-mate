# Debug Mate

**Multi-Agent AI Developer Assistant** for automated Python code review, bug detection, security auditing, and code optimization.

## Architecture Overview

Debug Mate coordinates five specialized agents via **LangGraph**, backed by deterministic static analysis (**Ruff**, **Pylint**, **Bandit**, **Radon**, **Pyright**), **RAG** documentation grounding (Python docs & OWASP), a **Traditional ML** finding classifier tracked in **MLflow**, **LangSmith** LLM observability, **FastAPI**, **PostgreSQL**, and a **Bootstrap 5 + Vanilla JS** UI.

## Local Setup (Always use `.venv`)

1. **Activate the virtual environment (Windows PowerShell):**
   ```powershell
   .\.venv\Scripts\Activate.ps1
   ```

2. **Install dependencies into `.venv`:**
   ```powershell
   python -m pip install --upgrade pip setuptools wheel
   pip install -r requirements-dev.txt
   ```

3. **Configure environment variables:**
   ```powershell
   Copy-Item .env.example .env
   ```
   Edit `.env` with your API keys and local settings.

4. **Run the FastAPI server (Phase 1+):**
   ```powershell
   .\.venv\Scripts\uvicorn.exe app.main:app --app-dir backend --reload
   ```

5. **Run tests:**
   ```powershell
   .\.venv\Scripts\pytest.exe backend/tests
   ```

## Project Documentation & Progress

- Full Specification: `CodeSentry_AI_Project_Documentation.docx`
- Milestone Checklist & Progress: [docs/PROGRESS.md](docs/PROGRESS.md)
