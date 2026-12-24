import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from worldmap_mcp import errors, installer, server, skills

SERVER = Path(__file__).resolve().parents[1]


def make_library(root: Path) -> skills.Library:
    (root / "_shared").mkdir(parents=True)
    (root / "_shared" / "rubric.md").write_text("# Rubric\n", encoding="utf-8")
    (root / "alpha").mkdir()
    (root / "alpha" / "SKILL.md").write_text(
        "---\nname: alpha\ndescription: Use when testing alpha.\n---\n\n"
        "# Alpha\n\nSee [the rubric](../_shared/rubric.md) and [beta](../beta/SKILL.md).\n",
        encoding="utf-8",
    )
    (root / "beta").mkdir()
    (root / "beta" / "SKILL.md").write_text(
        "---\nname: beta\ndescription: Use when testing beta.\n---\n\n# Beta\n", encoding="utf-8"
    )
    index = {
        "schema": 1,
        "skills": [
            {
                "name": "alpha",
                "path": "skills/alpha/SKILL.md",
                "triggers": [],
                "requires": ["beta"],
            },
            {"name": "beta", "path": "skills/beta/SKILL.md", "triggers": [], "requires": []},
        ],
    }
    (root / "skill-index.json").write_text(json.dumps(index), encoding="utf-8")
    return skills.Library(root=root)


def test_listing_names_every_skill_with_when_to_use_it(tmp_path):
    out = skills.listing(make_library(tmp_path))
    assert [s["name"] for s in out["skills"]] == ["alpha", "beta"]
    assert out["skills"][0]["use_when"] == "Use when testing alpha."
    assert out["skills"][0]["also_read"] == ["beta"]


def test_read_returns_the_skill_and_names_its_links(tmp_path):
    text = skills.read(name="alpha", library=make_library(tmp_path))
    assert text.startswith("---\nname: alpha")
    assert "_shared/rubric.md" in text.splitlines()[-1] and "beta/SKILL.md" in text.splitlines()[-1]


def test_read_a_shared_file_as_a_skill_links_it(tmp_path):
    text = skills.read(file="../_shared/rubric.md", library=make_library(tmp_path))
    assert text.startswith("# Rubric")


@pytest.mark.parametrize(
    "file",
    [
        "../../server/pyproject.toml",
        "C:/Windows/win.ini",
        "/etc/passwd",
        "alpha/../../x.md",
        "nope.md",
    ],
)
def test_nothing_outside_the_skills_is_read(tmp_path, file):
    with pytest.raises(errors.ValidationError, match="no skill file"):
        skills.read(file=file, library=make_library(tmp_path))


def test_an_unknown_skill_is_refused_with_the_list(tmp_path):
    with pytest.raises(errors.ValidationError, match="alpha, beta"):
        skills.read(name="gamma", library=make_library(tmp_path))


def test_the_repository_skills_are_what_the_server_serves(monkeypatch, tmp_path):
    # Not the copy of a Worldmap MCP installed on this computer, which would win.
    monkeypatch.setattr(installer, "_mod_folder", lambda: tmp_path)
    listed = server.get_skill()
    index = json.loads((SERVER.parent / "skills" / "skill-index.json").read_text(encoding="utf-8"))
    assert [s["name"] for s in listed["skills"]] == [s["name"] for s in index["skills"]]


def test_the_server_points_at_get_skill():
    names = {t.name for t in asyncio.run(server.mcp.list_tools())}
    assert "get_skill" in names and "get_skill" in server.INSTRUCTIONS


def test_the_eval_baseline_switch_hides_the_skills():
    # Evals only: a baseline run must not see get_skill or the line about it.
    code = (
        "import asyncio; from worldmap_mcp import server; "
        "names = {t.name for t in asyncio.run(server.mcp.list_tools())}; "
        "print('get_skill' in names, 'get_skill' in server.INSTRUCTIONS)"
    )
    env = {**os.environ, "WORLDMAP_MCP_NO_SKILLS": "1"}
    out = subprocess.run(
        [sys.executable, "-c", code],
        cwd=SERVER,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert out.stdout.strip() == "False False"
