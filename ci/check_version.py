"""Fail when the app changes without a new version, or when a published CHANGELOG section changes.

Home Assistant offers an update only when `version` in config.yaml changes.
Usage: python3 ci/check_version.py [base]   Default base: origin/main.
"""

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = "home_finance/config.yaml"
CHANGELOG = "home_finance/CHANGELOG.md"
# Home Assistant reads this file from the repository, so it needs no new version.
NOT_SHIPPED = {"home_finance/DOCS.md"}


def read_version(config: str) -> tuple[int, ...]:
    match = re.search(r'^version: "(\d+)\.(\d+)\.(\d+)"$', config, re.MULTILINE)
    if match is None:
        raise ValueError("config.yaml has no version like 1.2.3")
    return tuple(int(part) for part in match.groups())


def read_sections(changelog: str) -> dict[str, str]:
    """Map each version to the text of its section, newest first."""
    parts = re.split(r"^## (.+)$", changelog, flags=re.MULTILINE)
    return {name.strip(): text.strip() for name, text in zip(parts[1::2], parts[2::2], strict=True)}


def find_problems(
    changed: set[str], old_config: str, config: str, old_changelog: str, changelog: str
) -> list[str]:
    problems = []
    old, new = read_version(old_config), read_version(config)
    name = ".".join(map(str, new))
    shipped = sorted(changed - NOT_SHIPPED)
    if new < old:
        problems.append(f"Version {name} is lower than the one on the base branch.")
    if new == old and shipped:
        problems.append(f"The app changed, but the version is still {name}: {', '.join(shipped)}")
    sections = read_sections(changelog)
    if next(iter(sections), None) != name:
        problems.append(f"The first CHANGELOG section must be {name}.")
    for version, text in read_sections(old_changelog).items():
        if sections.get(version) != text:
            problems.append(f"CHANGELOG section {version} is already on the base branch.")
    return problems


def git(*arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout


def main() -> int:
    base = git("merge-base", sys.argv[1] if len(sys.argv) > 1 else "origin/main", "HEAD").strip()
    # Compare with the files on disk, so the check also works before a commit.
    changed = git("diff", "--name-only", base, "--", "home_finance").splitlines()
    changed += git("ls-files", "--others", "--exclude-standard", "home_finance").splitlines()
    problems = find_problems(
        set(changed),
        git("show", f"{base}:{CONFIG}"),
        (ROOT / CONFIG).read_text(),
        git("show", f"{base}:{CHANGELOG}"),
        (ROOT / CHANGELOG).read_text(),
    )
    for problem in problems:
        print(f"FAILED: {problem}", file=sys.stderr)
    if not problems:
        print("ok: version and CHANGELOG")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
