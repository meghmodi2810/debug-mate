---
title: Python Official Documentation - Common Pitfalls and Correctness
source: Python 3 Documentation
url: https://docs.python.org/3/tutorial/
topic: python_docs
---

## Mutable Default Arguments
URL: https://docs.python.org/3/tutorial/controlflow.html#default-argument-values

In Python, default parameter values are evaluated only once when the function definition is executed, not each time the function is called. If a mutable object such as a `list`, `dict`, or `set` is used as a default argument (for example `def append_item(item, bucket=[])`), subsequent calls share and mutate the same object across invocations.

Recommended fix: Use `None` as the default value and initialize a fresh container inside the function body:
`def append_item(item: str, bucket: list[str] | None = None) -> list[str]:`
`    target = [] if bucket is None else bucket`
`    target.append(item)`
`    return target`

## Bare Except Clauses and Exception Handling
URL: https://docs.python.org/3/tutorial/errors.html#handling-exceptions

Using a bare `except:` clause catches every exception inheriting from `BaseException`, including `SystemExit`, `KeyboardInterrupt`, and `MemoryError`. This hides real bugs, blocks clean process termination, and makes debugging nearly impossible.

Recommended fix: Always catch specific exception classes inheriting from `Exception` (such as `ValueError`, `json.JSONDecodeError`, or `OSError`) and log or handle the failure explicitly.

## Identity Comparisons with None and Singletons
URL: https://docs.python.org/3/reference/expressions.html#is-not

Comparisons to singleton objects like `None` should always use `is` or `is not`, never the equality operators `==` or `!=`. Custom classes can override `__eq__` and produce unexpected truthy results when compared with `== None`, whereas `is None` performs an exact object identity check.

## Resource Management with Context Managers
URL: https://docs.python.org/3/reference/compound_stmts.html#the-with-statement

Opening files, network sockets, or database connections without a `with` context manager risks leaking file descriptors or leaving transactions uncommitted if an exception occurs before `.close()` runs. Wrap deterministic cleanup resources in `with open(...) as handle:` or `contextlib.closing(...)`.

## Late-Binding Closures in Loops
URL: https://docs.python.org/3/faq/programming.html#why-do-lambdas-defined-in-a-loop-with-different-values-all-return-the-same-result

Functions or lambdas defined inside a `for` loop look up loop variables when called, not when defined. Every closure created in the loop ends up seeing the final value of the loop variable. Bind the current iteration value explicitly as a default argument (e.g. `lambda x, i=i: x + i`) or use `functools.partial`.
