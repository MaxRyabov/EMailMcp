"""Verify the shared OpenSpec MCP input boundary."""

import errno
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "openspec_workflow_mcp.py"
spec = importlib.util.spec_from_file_location("openspec_workflow_mcp", SCRIPT)
assert spec is not None and spec.loader is not None
workflow = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = workflow
spec.loader.exec_module(workflow)


@pytest.mark.parametrize(
    "path",
    [
        "../README.md",
        "/README.md",
        "C:/README.md",
        "src/../README.md",
        "src/.env",
        "src/key.pem",
        "src/module.py:private",
        "src/CON.py",
        ".git/config",
        "openspec/changes/archive/finished/tasks.md",
    ],
)
def test_reader_rejects_unapproved_paths(tmp_path, path):
    with pytest.raises(ToolError, match="path|allowlist"):
        workflow._read_file(tmp_path, path)


def test_reader_reads_allowed_utf8_file(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "module.py").write_text("# Проверка\n", encoding="utf-8", newline="\n")
    assert workflow._read_file(tmp_path.resolve(), "src/module.py") == "# Проверка\n"


def test_reader_rejects_hard_link(tmp_path):
    original = tmp_path / "private.txt"
    original.write_text("private", encoding="utf-8")
    try:
        os.link(original, tmp_path / "README.md")
    except OSError as exc:
        if exc.errno not in {errno.ENOSYS, errno.ENOTSUP, errno.EPERM, errno.EACCES}:
            raise
        pytest.skip("This filesystem cannot create hard links")
    with pytest.raises(ToolError, match="hard links"):
        workflow._read_file(tmp_path.resolve(), "README.md")


@pytest.mark.parametrize("directory", [False, True])
def test_reader_rejects_links_outside_checkout(tmp_path, directory):
    root = tmp_path / "checkout"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "module.py").write_text("private", encoding="utf-8")
    if directory:
        link, target, request = root / "src", outside, "src/module.py"
    else:
        link, target, request = root / "README.md", outside / "module.py", "README.md"
    try:
        if os.name == "nt" and directory:
            # Junction creation does not require the Windows symlink privilege.
            subprocess.run(
                ["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)],
                check=True,
                capture_output=True,
            )
        else:
            link.symlink_to(target, target_is_directory=directory)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314 and exc.errno not in {
            errno.ENOSYS,
            errno.ENOTSUP,
            errno.EPERM,
            errno.EACCES,
        }:
            raise
        pytest.skip("This environment cannot create symbolic links")
    with pytest.raises(ToolError, match="links"):
        workflow._read_file(root.resolve(), request)


@pytest.mark.parametrize("value", ["two words", "a\n", "--help", "../a", 'a"', "a$"])
def test_query_rejects_nonliteral_ids(value):
    with pytest.raises(ToolError, match="invalid identifiers"):
        workflow._query_args("status", value, None)
    with pytest.raises(ToolError, match="invalid identifiers"):
        workflow._query_args("instructions", "example", value)


@pytest.mark.parametrize(
    "arguments",
    [
        ("archive", "example", None),
        ("instructions", "example", "archive"),
        ("context", "example", None),
        ("status", "example", "tasks"),
    ],
)
def test_query_rejects_unlisted_operations_and_flags(arguments):
    with pytest.raises(ToolError, match="Unsupported"):
        workflow._query_args(*arguments)


def test_query_launches_openspec_as_argv(monkeypatch, tmp_path):
    def run(argv, **kwargs):
        assert argv == [
            "node",
            "openspec.js",
            "instructions",
            "tasks",
            "--change",
            "example",
            "--json",
        ]
        assert kwargs["shell"] is False
        assert kwargs["cwd"] == tmp_path
        return subprocess.CompletedProcess(argv, 0, stdout="{}\n", stderr="")

    monkeypatch.setattr(workflow.subprocess, "run", run)
    args = workflow._query_args("instructions", "example", "tasks")
    assert workflow._invoke_openspec(["node", "openspec.js"], args, tmp_path, {}) == "{}"


def test_snapshot_copies_only_allowlisted_inputs_and_rebases_paths(tmp_path):
    root = (tmp_path / "checkout").resolve()
    change = root / "openspec" / "changes" / "example"
    change.mkdir(parents=True)
    (change / "tasks.md").write_text("- [ ] example", encoding="utf-8")
    (change / "private.pem").write_text("private", encoding="utf-8")
    (root / "openspec" / "schemas").mkdir()
    snapshot = tmp_path / "snapshot"
    workflow._snapshot_project(root, snapshot)
    copied = snapshot / change.relative_to(root)
    assert sorted(path.name for path in copied.iterdir()) == ["tasks.md"]
    assert not (snapshot / "openspec" / "schemas").exists()
    assert workflow._checkout_paths([str(copied)], snapshot, root) == [str(change)]
