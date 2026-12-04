"""Helpers for running untrusted agent code as the unprivileged `agent` user during grading.

Copied into every task's tests/ by scripts/sync_checks.sh (Harbor uploads tests/ alone), so edit
the copy under shared/checks/ and re-sync.

Inside Harbor containers, the grader runs as root while the agent ran as `agent` (uid != 0).
Before spawning agent code (entrypoints, model unpickling), this module:
1. Returns ownership of the ZenML store ($ZENML_CONFIG_PATH) and writable project dirs to `agent`
   so any SQLite WAL/SHM files or artifacts the root grader created (cache expiry, stage
   promotion, save_artifact, copied fixtures) stay writable by `agent`.
2. Runs the subprocess with `user="agent", group="agent"` and `HOME=/home/agent` so agent code
   cannot read root-only /tests or /var/lib/zenml-bench, and cannot write to /logs/verifier or
   system site-packages.

Under local non-root grading (scripts/grade_local.sh on macOS), os.geteuid() != 0, so commands
run as the current user without privilege changes.
"""
import contextlib
import os
import pwd
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Iterator

AGENT_USER = "agent"


def _agent_ids() -> tuple[int, int] | None:
    if os.geteuid() != 0:
        return None
    try:
        pw = pwd.getpwnam(AGENT_USER)
    except KeyError:
        return None
    return pw.pw_uid, pw.pw_gid


def _chown_tree(path: Path, uid: int, gid: int) -> None:
    if not path.exists():
        return
    try:
        os.chown(path, uid, gid)
    except OSError:
        return
    if path.is_dir():
        for root, dirs, files in os.walk(path):
            for name in dirs + files:
                try:
                    os.chown(os.path.join(root, name), uid, gid)
                except OSError:
                    pass


def run_as_agent(
    cmd: list[str],
    *,
    cwd: Path | str,
    env: dict[str, str] | None = None,
    timeout: int = 600,
    writable_dirs: list[Path] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run an agent command as the unprivileged `agent` user when the grader runs as root."""
    run_env = dict(os.environ if env is None else env)
    ids = _agent_ids()
    kwargs: dict[str, Any] = {
        "cwd": str(cwd),
        "env": run_env,
        "capture_output": True,
        "text": True,
        "timeout": timeout,
    }
    if ids is not None:
        uid, gid = ids
        zenml_dir = run_env.get("ZENML_CONFIG_PATH")
        if zenml_dir:
            _chown_tree(Path(zenml_dir), uid, gid)
        for d in writable_dirs or []:
            _chown_tree(Path(d), uid, gid)
        run_env["HOME"] = pwd.getpwuid(uid).pw_dir
        run_env["USER"] = AGENT_USER
        kwargs["user"] = uid
        kwargs["group"] = gid
    return subprocess.run(cmd, **kwargs)


@contextlib.contextmanager
def staged_for_agent(*paths: Path) -> Iterator[list[Path]]:
    """Copy root-only fixture/script files into a temp dir readable by `agent` (keeps /tests mode 700)."""
    tmp = Path(tempfile.mkdtemp(prefix="zb_stage_"))
    try:
        os.chmod(tmp, 0o755)
        staged: list[Path] = []
        for p in paths:
            dst = tmp / p.name
            shutil.copy2(p, dst)
            os.chmod(dst, 0o644)
            staged.append(dst)
        yield staged
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
