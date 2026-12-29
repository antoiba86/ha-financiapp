"""Summarise `mutmut results --all=1` as Markdown. Fail below the minimum score.

Usage: python3 ci/mutation/report.py results.txt minimum
"""

import re
import sys
from collections import Counter
from pathlib import Path

CAUGHT = {"killed", "timeout"}
# mutmut says "suspicious" when it has an error of its own, on about 1 mutant in 1000. There is
# no result for that mutant, so count it as missed: the score can only go down.
NO_RESULT = "suspicious"
MISSED = {"survived", "no tests", NO_RESULT}


def summarise(results: str, minimum: int) -> tuple[str, bool]:
    """Return the report and whether the score is high enough."""
    status: Counter[str] = Counter()
    missed: Counter[str] = Counter()
    for line in results.splitlines():
        if not line.strip():
            continue
        name, _, state = line.strip().rpartition(": ")
        if state not in CAUGHT | MISSED:
            raise ValueError(f"Unexpected result: {line.strip()}")
        status[state] += 1
        if state in MISSED:
            missed[re.sub(r"__mutmut_\d+$", "", name)] += 1
    total = status.total()
    if not total:
        raise ValueError("There are no mutants")
    if status[NO_RESULT] * 100 > total:
        raise ValueError(f"mutmut gave no result for {status[NO_RESULT]} of {total} mutants")
    caught = sum(status[state] for state in CAUGHT)
    lines = [
        "### Mutation tests",
        "",
        f"The tests catch **{caught} of {total}** small breaks in the app: "
        f"**{100 * caught // total}%** (minimum {minimum}%).",
        "",
        "| Function | Not caught |",
        "|---|---|",
        *(f"| `{name}` | {count} |" for name, count in missed.most_common(10)),
    ]
    return "\n".join(lines), 100 * caught >= minimum * total


if __name__ == "__main__":
    report, passed = summarise(Path(sys.argv[1]).read_text(), int(sys.argv[2]))
    print(report)
    sys.exit(0 if passed else 1)
