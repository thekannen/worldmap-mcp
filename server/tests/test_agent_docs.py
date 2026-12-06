import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CHECKER = REPO / "tools" / "check_agent_docs.py"


def run_checker(root: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(CHECKER), "--root", str(root)],
        capture_output=True,
        text=True,
    )


def test_agent_docs_identical():
    assert run_checker(REPO).returncode == 0


def test_agent_docs_differ(tmp_path):
    shutil.copyfile(REPO / "AGENTS.md", tmp_path / "AGENTS.md")
    (tmp_path / "CLAUDE.md").write_bytes((REPO / "CLAUDE.md").read_bytes() + b" ")
    result = run_checker(tmp_path)
    assert result.returncode == 1
    assert "CLAUDE.md" in result.stdout + result.stderr
