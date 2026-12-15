---
title: Python Performance and Maintainability Best Practices
source: Python 3 Documentation & PEP 8
url: https://docs.python.org/3/library/stdtypes.html
topic: best_practices
---

## Membership Testing with Sets vs Lists
URL: https://docs.python.org/3/library/stdtypes.html#set-types-set-frozenset

Checking `x in items` on a `list` or `tuple` performs a linear $O(n)$ scan. Inside a loop over $m$ elements, repeated list membership tests degrade to $O(n \times m)$ quadratic time. Converting the lookup collection once to a `set` or `dict` provides $O(1)$ average-case membership lookup.

## String Concatenation in Loops
URL: https://docs.python.org/3/library/stdtypes.html#str.join

Repeatedly appending strings in a loop with `result += chunk` can allocate intermediate string copies and degrade performance on large inputs. Collect fragments in a list or generator and join them once with `"".join(parts)`.

## Avoiding Quadratic Nested Loops and Duplicate Work
URL: https://docs.python.org/3/library/collections.html

Nested `for i in range(len(items)): for j in range(i + 1, len(items)):` patterns scale quadratically ($O(n^2)$). When checking duplicates or frequencies, use a `set` or `collections.Counter` to achieve $O(n)$ linear time. Hoist invariant calculations, compiled regexes (`re.compile`), and constant lookups outside inner loops.

## Generators and Memory Efficiency
URL: https://docs.python.org/3/tutorial/classes.html#generators

Building large intermediate lists with `[transform(x) for x in huge_iterable]` holds the entire collection in memory at once. When iterating sequentially or passing into `sum()`, `any()`, or `all()`, use generator expressions `(transform(x) for x in huge_iterable)` to stream items with $O(1)$ extra memory.

## Reducing Cyclomatic Complexity and Deep Nesting
URL: https://peps.python.org/pep-0008/

Functions with deeply nested `if/elif/else` branches and high cyclomatic complexity (CC >= 11) are error-prone and difficult to unit test. Use guard clauses (early returns for invalid or edge cases), extract cohesive helper functions, or replace long `if/elif` chains with dictionary dispatch tables.
