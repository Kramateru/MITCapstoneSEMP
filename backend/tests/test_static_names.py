"""No backend module may use a name it never defines or imports.

Each such name is a NameError waiting for its code path (four were found: Whisper for call
simulation, Gemini microlearning grading, two trainee microlearning helpers).
"""

import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("pyflakes")

BACKEND = Path(__file__).resolve().parents[1]


def test_no_undefined_names_in_backend_modules():
    files = [str(path) for path in BACKEND.rglob("*.py") if "venv" not in path.parts and "__pycache__" not in path.parts]
    result = subprocess.run([sys.executable, "-m", "pyflakes", *files], capture_output=True, text=True)
    undefined = [line for line in result.stdout.splitlines() if "undefined name" in line]
    assert not undefined, "\n".join(undefined)
