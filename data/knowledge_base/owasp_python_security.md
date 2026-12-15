---
title: OWASP Secure Coding and Top 10 Python Guidance
source: OWASP Cheat Sheet Series
url: https://cheatsheetseries.owasp.org/
topic: owasp
---

## SQL Injection Prevention
URL: https://cheatsheetseries.owasp.org/cheatsheets/SQL_Injection_Prevention_Cheat_Sheet.html

Constructing SQL statements by concatenating, %-formatting, or f-string interpolating user-controlled variables (such as `f"SELECT * FROM users WHERE username = '{username}'"`) allows attackers to alter query structure, bypass authentication, or exfiltrate database tables.

Recommended mitigation: Use parameterized queries (prepared statements) with placeholders supported by the database driver (`?` in `sqlite3`, `%s` parameters in `psycopg`), or use an ORM query builder such as SQLAlchemy with bound parameters. Never format untrusted input directly into SQL strings.

## OS Command Injection Prevention
URL: https://cheatsheetseries.owasp.org/cheatsheets/OS_Command_Injection_Defense_Cheat_Sheet.html

Passing user-controlled input into `os.system()`, `os.popen()`, or `subprocess.run(..., shell=True)` invokes a system shell that interprets metacharacters (`;`, `|`, `&&`, `$(...)`), enabling arbitrary OS command execution (CWE-78).

Recommended mitigation: Avoid `shell=True`. Pass commands and arguments as an explicit list (e.g., `subprocess.run(["ping", "-c", "1", host], shell=False, check=True)`) and validate inputs against a strict allowlist.

## Unsafe Deserialization Prevention
URL: https://cheatsheetseries.owasp.org/cheatsheets/Deserialization_Cheat_Sheet.html

Python's `pickle.loads()`, `marshal.loads()`, and `yaml.load()` (without `SafeLoader`) can instantiate arbitrary objects and execute arbitrary code during deserialization of untrusted bytes (CWE-502).

Recommended mitigation: Never deserialize untrusted payloads with `pickle`. Use data-only formats such as `json.loads()`, `yaml.safe_load()`, and strict schema validation via Pydantic.

## Secrets Management and Hardcoded Credentials
URL: https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html

Embedding API keys, database passwords, JWT secrets, or private tokens directly in source code exposes credentials to anyone with repository or artifact access (CWE-798).

Recommended mitigation: Load secrets from environment variables (`.env` excluded from Git via `.gitignore` during local development) or managed secret vaults such as AWS Secrets Manager in production. Never log or expose raw secret values in API responses or traces.

## Weak Cryptographic Hashing and Randomness
URL: https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html

Algorithms such as MD5 (`hashlib.md5`) and SHA-1 (`hashlib.sha1`) are cryptographically broken and fast to brute-force, making them unsafe for passwords, tokens, or integrity verification (CWE-327). Similarly, Python's `random` module is not cryptographically secure.

Recommended mitigation: Use `bcrypt` or Argon2 for password hashing, `hashlib.sha256` or HMAC for integrity checks, and the `secrets` module for security tokens.

## Unsafe Dynamic Code Execution (eval and exec)
URL: https://owasp.org/www-community/vulnerabilities/Code_Injection

Calling `eval()` or `exec()` on untrusted or user-derived strings executes arbitrary Python expressions and grants full process privileges to attackers (CWE-94 / CWE-95).

Recommended mitigation: Replace `eval()` for literal parsing with `ast.literal_eval()` or `json.loads()`, or use an explicit operator dispatch table for arithmetic expressions.

## Server-Side Request Forgery (SSRF) Prevention
URL: https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html

Fetching user-supplied URLs without validation allows attackers to probe internal services, `localhost`, private RFC 1918 networks, or cloud metadata endpoints such as `169.254.169.254` (CWE-918).

Recommended mitigation: Enforce HTTPS, allowlist trusted domains, strip embedded credentials, and block loopback, private, link-local, multicast, and reserved IP ranges before making outbound requests.
