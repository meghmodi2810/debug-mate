# Debug Mate — Traditional ML Finding Dataset

- **Dataset version:** `v1.0.0`
- **Total labeled examples:** 400
- **Categories (100 each):** `bug`, `security`, `performance`, `maintainability`
- **Severities (100 each):** `low`, `medium`, `high`, `critical`

## Purpose

Provides structured finding examples to train and benchmark the supporting TF-IDF + scikit-learn finding classifier tracked in MLflow.

## Dataset Limitations

- Examples are curated and synthetically generated from 16 representative Python finding archetypes across 25 module/domain contexts.
- This dataset is designed for reproducible MLOps experimentation, baseline model comparison, and supporting Supervisor cross-checks—not standalone production generalization across unseen languages or enterprise repositories.
- Static-analysis tools (`Bandit`, `Ruff`, `Pylint`, `Radon`, `AST`) remain the primary source of truth for confirmed findings.
