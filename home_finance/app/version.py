"""App version and a build id derived from the installed files.

The build id shows whether Home Assistant is really running the latest code.
Run `python -m app.version` from `home_finance/` to print the expected one.
"""

import hashlib
import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent


def app_version() -> str:
    return os.environ.get("APP_VERSION", "dev")


def build_id(app_dir: Path = APP_DIR) -> str:
    digest = hashlib.sha256()
    for path in sorted(app_dir.rglob("*")):
        relative = path.relative_to(app_dir)
        if not path.is_file() or "__pycache__" in relative.parts or path.name.startswith("."):
            continue
        digest.update(relative.as_posix().encode() + b"\0")
        digest.update(path.read_bytes() + b"\0")
    return digest.hexdigest()[:8]


if __name__ == "__main__":
    print(build_id())
