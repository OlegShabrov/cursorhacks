"""Install Python dependencies from requirements.txt when imports are missing."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REQUIREMENTS = SCRIPT_DIR / "requirements.txt"


def ensure_dependencies() -> None:
    if not REQUIREMENTS.is_file():
        raise FileNotFoundError(f"requirements.txt not found: {REQUIREMENTS}")
    command = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "-r",
        str(REQUIREMENTS),
        "--quiet",
        "--disable-pip-version-check",
    ]
    completed = subprocess.run(command, capture_output=True, text=True)
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise RuntimeError(f"pip install failed: {detail}")


def import_or_install(module_name: str):
    try:
        return __import__(module_name)
    except ImportError:
        ensure_dependencies()
        return __import__(module_name)
