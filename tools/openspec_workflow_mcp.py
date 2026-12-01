"""Project-scoped MCP tools for reading planning inputs and querying OpenSpec."""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

ROOT = Path(__file__).resolve().parents[1]
MAX_FILE_BYTES = 128 * 1024
MAX_SNAPSHOT_BYTES = 16 * 1024 * 1024
CHANGE_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*", re.ASCII)
ARTIFACT_IDS = {"proposal", "design", "specs", "tasks"}
PATH_SEGMENT = re.compile(r"[A-Za-z0-9_.-]+", re.ASCII)
WINDOWS_DEVICE = re.compile(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", re.IGNORECASE)
ROOT_FILES = {"AGENTS.md", "README.md", "pyproject.toml"}
WORKFLOW_FILES = {"proposal.md", "design.md", "tasks.md", "RUN.md", ".openspec.yaml"}

server = MCPServer("openspec_workflow")
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)


def _readable_parts(path: str) -> tuple[str, ...]:
    parts = tuple(path.split("/"))
    if not all(
        PATH_SEGMENT.fullmatch(part)
        and part not in {".", ".."}
        and not part.endswith(".")
        and not WINDOWS_DEVICE.fullmatch(part.split(".")[0])
        for part in parts
    ):
        raise ToolError("Expected a checkout-relative path with forward slashes.")
    if len(parts) == 1 and path in ROOT_FILES:
        return parts
    if (
        len(parts) >= 2
        and parts[0] in {"src", "tests"}
        and not any(part.startswith(".") for part in parts)
        and parts[-1].endswith(".py")
    ):
        return parts
    if parts in {("openspec", "config.yaml"), ("openspec", "config.yml")}:
        return parts
    if (
        len(parts) >= 4
        and parts[:2] == ("openspec", "specs")
        and parts[-1] == "spec.md"
        and all(CHANGE_ID.fullmatch(p) for p in parts[2:-1])
    ):
        return parts
    if (
        len(parts) >= 4
        and parts[:2] == ("openspec", "changes")
        and parts[2] != "archive"
        and CHANGE_ID.fullmatch(parts[2])
    ):
        if len(parts) == 4 and parts[3] in WORKFLOW_FILES:
            return parts
        if (
            len(parts) >= 6
            and parts[3] == "specs"
            and parts[-1] == "spec.md"
            and all(CHANGE_ID.fullmatch(p) for p in parts[4:-1])
        ):
            return parts
    raise ToolError("File is outside the OpenSpec workflow read allowlist.")


def _open_posix(root: Path, parts: tuple[str, ...]) -> int:
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        return os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    finally:
        os.close(directory)


def _open_windows(target: Path) -> int:
    import msvcrt
    from ctypes import wintypes

    fd = os.open(target, os.O_RDONLY | os.O_BINARY)
    try:
        # Check the object the handle actually opened before reading any bytes.
        final_path = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
        final_path.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
        final_path.restype = wintypes.DWORD
        buffer = ctypes.create_unicode_buffer(32768)
        length = final_path(msvcrt.get_osfhandle(fd), buffer, len(buffer), 0)
        expected = str(target)
        expected = (
            "\\\\?\\UNC\\" + expected[2:] if expected.startswith("\\\\") else "\\\\?\\" + expected
        )
        if not 0 < length < len(buffer) or Path(buffer.value) != Path(expected):
            raise ToolError("Opened file does not match the authorized checkout path.")
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read_file(root: Path, path: str) -> str:
    parts = _readable_parts(path)
    target = root.joinpath(*parts)
    try:
        if target.resolve(strict=True) != target:
            raise ToolError("Symbolic links and junctions are outside the read contract.")
        fd = _open_windows(target) if os.name == "nt" else _open_posix(root, parts)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise ToolError("Expected an ordinary file without additional hard links.")
            if info.st_size > MAX_FILE_BYTES:
                raise ToolError("File exceeds the OpenSpec read limit.")
            data = stream.read(MAX_FILE_BYTES + 1)
        if len(data) > MAX_FILE_BYTES:
            raise ToolError("File exceeds the OpenSpec read limit.")
        return data.decode("utf-8-sig")
    except (OSError, RuntimeError, UnicodeError) as exc:
        raise ToolError("Checkout file is missing, inaccessible, or not UTF-8.") from exc


@server.tool(annotations=READ_ONLY)
def read_project_file(path: str) -> str:
    """Read an allowlisted UTF-8 planning, source, test, or project documentation file."""
    return _read_file(ROOT, path)


Query = Literal["context", "list", "schemas", "status", "instructions"]


def _query_args(operation: Query, change_id: str | None, artifact_id: str | None) -> list[str]:
    if operation in {"context", "list", "schemas"}:
        if change_id is None and artifact_id is None:
            return [operation, "--json"]
    elif (
        operation in {"status", "instructions"}
        and change_id
        and len(change_id) <= 120
        and CHANGE_ID.fullmatch(change_id)
    ):
        change_flag = ["--change", change_id, "--json"]
        if operation == "status" and artifact_id is None:
            return ["status", *change_flag]
        if operation == "instructions" and artifact_id in ARTIFACT_IDS:
            return ["instructions", artifact_id, *change_flag]
    raise ToolError("Unsupported OpenSpec query or invalid identifiers for that query.")


def _cli_argv() -> list[str]:
    if os.name == "nt":
        if executable := shutil.which("openspec.exe"):
            return [str(Path(executable).resolve(strict=True))]
        shim = shutil.which("openspec.cmd")
        node = shutil.which("node.exe")
        if shim and node:
            # Run npm's package entry point directly. A .cmd shim can invoke a shell.
            package = Path(shim).parent / "node_modules" / "@fission-ai" / "openspec"
            entry = package / "bin" / "openspec.js"
            if not entry.is_file():  # npm exec places the shim in node_modules/.bin
                entry = (
                    Path(shim).parent.parent / "@fission-ai" / "openspec" / "bin" / "openspec.js"
                )
            if entry.is_file():
                return [str(Path(node).resolve(strict=True)), str(entry.resolve(strict=True))]
    elif executable := shutil.which("openspec"):
        entry = Path(executable).resolve(strict=True)
        if entry.suffix == ".js":
            if node := shutil.which("node"):
                return [str(Path(node).resolve(strict=True)), str(entry)]
        else:
            return [str(entry)]
    raise ToolError("OpenSpec 2.2.0 is not installed on the MCP server's PATH.")


def _invoke_openspec(argv: list[str], args: list[str], root: Path, env: dict[str, str]) -> str:
    try:
        result = subprocess.run(
            [*argv, *args],
            cwd=root,
            env=env,
            shell=False,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            timeout=15,
            check=False,
        )
    except (OSError, UnicodeError, subprocess.TimeoutExpired) as exc:
        raise ToolError("OpenSpec could not run successfully.") from exc
    if result.returncode:
        raise ToolError("OpenSpec rejected this project-scoped query.")
    return result.stdout.strip()


def _snapshot_project(checkout: Path, snapshot: Path) -> None:
    source = checkout / "openspec"
    if not source.is_dir() or source.resolve() != source:
        raise ToolError("Expected a local OpenSpec directory in this checkout.")
    for folder in ("changes", "specs"):
        (snapshot / "openspec" / folder).mkdir(parents=True)
    remaining = MAX_SNAPSHOT_BYTES
    for directory, subdirs, files in os.walk(source, followlinks=False):
        current = Path(directory)
        if current.resolve() != current:
            subdirs.clear()
            continue
        subdirs[:] = [
            name
            for name in subdirs
            if name != "archive"
            and CHANGE_ID.fullmatch(name)
            and (current / name).resolve() == current / name
            and current / name != source / "schemas"
        ]
        for name in files:
            original = current / name
            relative = original.relative_to(checkout).as_posix()
            try:
                _readable_parts(relative)
            except ToolError:
                continue
            data = _read_file(checkout, relative).encode("utf-8")
            remaining -= len(data)
            if remaining < 0:
                raise ToolError("OpenSpec planning files exceed the snapshot limit.")
            destination = snapshot / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
            mtime = original.lstat().st_mtime
            os.utime(destination, (mtime, mtime))


def _checkout_paths(value: object, snapshot: Path, checkout: Path) -> object:
    if isinstance(value, dict):
        return {key: _checkout_paths(item, snapshot, checkout) for key, item in value.items()}
    if isinstance(value, list):
        return [_checkout_paths(item, snapshot, checkout) for item in value]
    if isinstance(value, str) and value.startswith(str(snapshot)):
        candidate = Path(value)
        if candidate.is_relative_to(snapshot):
            return str(checkout / candidate.relative_to(snapshot))
    return value


@server.tool(annotations=READ_ONLY)
def openspec_query(
    operation: Query, change_id: str | None = None, artifact_id: str | None = None
) -> dict:
    """Run a local spec-driven JSON query with typed IDs and return checkout paths."""
    args = _query_args(operation, change_id, artifact_id)
    argv = _cli_argv()
    with TemporaryDirectory(prefix="openspec-workflow-") as temporary:
        sandbox = Path(temporary).resolve()
        snapshot = sandbox / "project"
        config_dir = sandbox / "config"
        config_dir.mkdir()
        _snapshot_project(ROOT, snapshot)
        env = {
            key: value
            for key, value in os.environ.items()
            if key.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TMP", "TEMP", "TMPDIR"}
        }
        env.update(
            XDG_CONFIG_HOME=str(config_dir),
            XDG_DATA_HOME=str(config_dir),
            OPENSPEC_TELEMETRY="0",
            OPENSPEC_NO_UPDATE_CHECK="1",
        )
        if _invoke_openspec(argv, ["--version"], snapshot, env) != "2.2.0":
            raise ToolError("This MCP server requires OpenSpec CLI 2.2.0.")
        try:
            root = json.loads(_invoke_openspec(argv, ["context", "--json"], snapshot, env))
            if Path(root["root"]["path"]).resolve(strict=True) != snapshot:
                raise ToolError("OpenSpec resolved a root outside the local planning snapshot.")
            reply = (
                root
                if operation == "context"
                else json.loads(_invoke_openspec(argv, args, snapshot, env))
            )
        except (json.JSONDecodeError, KeyError, TypeError, OSError) as exc:
            raise ToolError("OpenSpec did not return valid checkout-scoped JSON.") from exc
    if not isinstance(reply, dict):
        raise ToolError("OpenSpec did not return a JSON object.")
    return _checkout_paths(reply, snapshot, ROOT)


if __name__ == "__main__":
    server.run(transport="stdio")
