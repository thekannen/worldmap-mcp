import importlib.util
from pathlib import Path

import pytest

SERVER = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "check_gdscript", SERVER / "tools" / "check_gdscript.py"
)
check_gdscript = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_gdscript)


def problems(source: str) -> list[tuple[int, str]]:
    return check_gdscript.check_source(source)


@pytest.mark.parametrize(
    ("line", "rule"),
    [
        ("var x := 1", ":="),
        ("func f() -> int:", "->"),
        ("var name : String = ''", "typed var"),
        ("var name: int", "typed var"),
        ("func f(x : int, y):", "typed parameter"),
        ("    var v = d.get('k', 0)", ".get("),
        ("var seed = 1", "seed"),
        ("func f(seed):", "seed"),
        ("    var tool = 1", "tool is a keyword"),
        ("func set_tool(tool):", "tool is a keyword"),
        ("var c = Crypto.new()", "Crypto"),
        ("var h = HashingContext.new()", "HashingContext"),
        ("if flags & METHOD_FLAG_VARARG:", "METHOD_FLAG_VARARG"),
        ('    if node.has_signal("pressed"):', "has_signal"),
        ("    if text.is_valid_hex_number():", "is_valid_hex_number"),
    ],
)
def test_rule_flagged_on_its_line(line, rule):
    found = problems("extends Node\n\n" + line + "\n")
    assert len(found) == 1, found
    assert found[0][0] == 3
    assert rule in found[0][1]


@pytest.mark.parametrize(
    "line",
    [
        "# var x := 1 -> int",
        'var s = "x := y -> z .get( Crypto"',
        "var d = {'a': 1}",
        "var t = 'seed'",
        "return obj.get(name)  # gd30-ok: Object.get exists in 3.0",
        "var nonce_seed = 1",
        "var current_tool = null",
        "func set_tool(tool_node):",
    ],
)
def test_not_flagged(line):
    assert problems(line + "\n") == []


def test_current_bridge_is_clean():
    bridge = SERVER.parent / "bridge" / "worldmap_mcp_bridge.gd"
    assert check_gdscript.check_source(bridge.read_text(encoding="utf-8")) == []


def test_main_reports_path_and_line(tmp_path, capsys):
    bad = tmp_path / "bad.gd"
    bad.write_text("extends Node\nvar x := 1\n", encoding="utf-8")
    assert check_gdscript.main([str(bad)]) == 1
    assert f"{bad}:2:" in capsys.readouterr().out


def test_a_redeclared_var_is_caught():
    source = "func handle(c, line):\n\tvar cmd = 1\n\tif c:\n\t\tpass\n\telse:\n\t\tvar cmd = 2\n"
    assert [n for n, m in problems(source) if "already declared" in m] == [6]


def test_sibling_blocks_may_reuse_a_name():
    source = "func f(a):\n\tif a:\n\t\tvar x = 1\n\telse:\n\t\tvar x = 2\n"
    assert problems(source) == []


def test_a_var_may_not_shadow_a_parameter():
    source = "func f(a, b = 2):\n\tif a:\n\t\tvar b = 3\n"
    assert [n for n, m in problems(source) if "already declared" in m] == [3]


def test_each_function_starts_fresh():
    source = "func f():\n\tvar x = 1\n\nfunc g():\n\tvar x = 2\n"
    assert problems(source) == []
