from __future__ import annotations

from pathlib import Path
import pytest

from hermes.debugging import parse_stack_trace
from hermes.intelligence import CodebaseIndex
from hermes.patching import (
    apply_patch_set_transactionally,
    build_patch_proposal,
    rollback_patch_set,
    validate_syntax,
)
from hermes.testing_engine import build_requirement_test_plan, prioritize_tests


def test_patch_syntax_validation_transaction_and_rollback(tmp_path: Path) -> None:
    ok_py, err_py = validate_syntax("app.py", "def ok():\n    return 42\n")
    assert ok_py and err_py is None

    bad_py, err_bad_py = validate_syntax("app.py", "def broken(:\n    pass\n")
    assert not bad_py and "SyntaxError" in (err_bad_py or "")

    bad_ts, err_ts = validate_syntax("ui.tsx", "export function App() { return (<div>hi</div>);")
    assert not bad_ts and err_ts is not None

    (tmp_path / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    p1 = build_patch_proposal(
        root_path=tmp_path,
        path="calc.py",
        proposed_content="def add(a, b):\n    return a + b\n",
        description="Fix add()",
    )
    p2 = build_patch_proposal(
        root_path=tmp_path,
        path="new_util.py",
        proposed_content="def mul(a, b):\n    return a * b\n",
        description="Add mul()",
    )
    assert p1["additions"] == 1 and p1["deletions"] == 1
    assert p1["syntax_valid"] is True

    res = apply_patch_set_transactionally(tmp_path, [p1, p2])
    assert set(res["applied"]) == {"calc.py", "new_util.py"}
    assert "a + b" in (tmp_path / "calc.py").read_text(encoding="utf-8")
    assert (tmp_path / "new_util.py").exists()

    # Conflict check blocks stale writes
    with pytest.raises(RuntimeError):
        apply_patch_set_transactionally(tmp_path, [p1])

    restored = rollback_patch_set(tmp_path, res["rollback_snapshot"])
    assert set(restored) == {"calc.py", "new_util.py"}
    assert "a - b" in (tmp_path / "calc.py").read_text(encoding="utf-8")
    assert not (tmp_path / "new_util.py").exists()


def test_root_cause_debugging_and_test_prioritization(tmp_path: Path) -> None:
    (tmp_path / "auth.py").write_text("def check():\n    return True\n", encoding="utf-8")
    (tmp_path / "test_auth.py").write_text("import auth\ndef test_check(): assert auth.check()\n", encoding="utf-8")
    (tmp_path / "test_other.py").write_text("def test_other(): assert True\n", encoding="utf-8")

    idx = CodebaseIndex(tmp_path)
    idx.update_incremental()

    ordered = prioritize_tests(idx, ["auth.py"])
    assert ordered[0] == "test_auth.py"

    plan = build_requirement_test_plan(
        requirements=["Reject expired tokens cleanly"],
        index=idx,
        changed_files=["auth.py"],
    )
    assert plan["scenarios"] and plan["prioritized_test_files"][0] == "test_auth.py"

    tb = (
        'Traceback (most recent call last):\n'
        '  File "auth.py", line 2, in check\n'
        "    raise ZeroDivisionError('division by zero')\n"
        "ZeroDivisionError: division by zero\n"
    )
    rca = parse_stack_trace(tb, index=idx, recent_changed_files=["auth.py"])
    assert rca.probable_causes and rca.probable_causes[0]["file_path"] == "auth.py"
    assert rca.probable_causes[0]["recently_modified"] is True
