"""The documents must not name files that are gone."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = [
    ROOT / "README.md",
    ROOT / "home_finance" / "DOCS.md",
    *sorted((ROOT / ".claude").rglob("*.md")),
    *sorted((ROOT / ".github").glob("*.md")),
]
REPOSITORY_PATH = re.compile(
    r"(?<![\w./-])(?:\.claude|\.github|ci|e2e|home_finance|tests)/[\w./-]*"
)
LINK = re.compile(r"\]\((?!https?:|#)([^)#\s]+)")


def test_the_documents_name_files_that_exist():
    found, missing = 0, []
    for file in FILES:
        text = file.read_text()
        targets = [ROOT / path.rstrip(".") for path in REPOSITORY_PATH.findall(text)]
        targets += [file.parent / path for path in LINK.findall(text)]
        found += len(targets)
        missing += [f"{file.name}: {target}" for target in targets if not target.exists()]
    assert found > 10
    assert missing == []
