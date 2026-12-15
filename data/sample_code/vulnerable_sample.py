"""Intentional vulnerable Python sample for security static analysis verification."""

import hashlib
import pickle
import sqlite3
import subprocess

HARDCODED_SECRET_KEY = "sk_live_example_hardcoded_secret_value_12345"


def find_user_by_name(db_path: str, username: str) -> list[tuple[str, ...]]:
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    query = f"SELECT id, username FROM users WHERE username = '{username}'"
    cursor.execute(query)
    return cursor.fetchall()


def run_diagnostics(target_host: str) -> str:
    result = subprocess.run(f"ping -c 1 {target_host}", shell=True, capture_output=True, text=True)
    return result.stdout


def evaluate_expression(expr: str) -> object:
    return eval(expr)


def weak_hash(password: str) -> str:
    return hashlib.md5(password.encode("utf-8")).hexdigest()


def load_session(raw_blob: bytes) -> object:
    return pickle.loads(raw_blob)
