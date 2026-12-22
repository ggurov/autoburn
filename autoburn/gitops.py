"""Git operations: read-only clones, pinned checkouts, token via askpass."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .config import Settings
from .util import ensure_dir


class GitError(RuntimeError):
    pass


def _base_env(home: Path, token: str | None = None, askpass: Path | None = None) -> dict[str, str]:
    ensure_dir(home, 0o700)
    env = {
        "HOME": str(home),
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_ASKPASS": str(askpass) if askpass else "",
        "GIT_SSH_COMMAND": "ssh -o BatchMode=yes",
        "TMPDIR": str(home / "tmp"),
    }
    (home / "tmp").mkdir(parents=True, exist_ok=True)
    if token:
        env["AUTOBURN_GITHUB_TOKEN"] = token
    return env


def _askpass_script(directory: Path) -> Path:
    script = directory / "askpass.sh"
    script.write_text(
        "#!/bin/sh\n"
        'case "$1" in\n'
        '  *sername*) echo x-access-token ;;\n'
        '  *) echo "$AUTOBURN_GITHUB_TOKEN" ;;\n'
        "esac\n",
        encoding="utf-8",
    )
    os.chmod(script, 0o700)
    return script


def run_git(
    args: list[str],
    cwd: Path | None = None,
    *,
    home: Path,
    token: str | None = None,
    timeout: float = 180.0,
    allow_fail: bool = False,
) -> subprocess.CompletedProcess:
    directory = Path(tempfile.mkdtemp(prefix="autoburn-git-"))
    askpass = _askpass_script(directory) if token else None
    try:
        proc = subprocess.run(
            ["git", "-c", "core.hooksPath=/dev/null", "-c", "advice.detachedHead=false", *args],
            cwd=str(cwd) if cwd else None,
            env=_base_env(home, token, askpass),
            text=True,
            capture_output=True,
            timeout=timeout,
        )
    except FileNotFoundError as exc:
        raise GitError("git binary not found") from exc
    except subprocess.TimeoutExpired as exc:
        raise GitError(f"git timed out: {' '.join(args[:3])}") from exc
    finally:
        shutil.rmtree(directory, ignore_errors=True)
    if proc.returncode != 0 and not allow_fail:
        message = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise GitError(message[-1] if message else f"git failed: {' '.join(args[:3])}")
    return proc


def resolve_sha(repo, settings: Settings, token: str | None = None) -> str:
    """Resolve the repo ref to a commit. Local fixture paths need no token."""
    home = settings.account_home("_git")
    local_path = repo["local_path"]
    ref = repo["default_ref"] or "main"
    if local_path:
        proc = run_git(["rev-parse", f"{ref}^{{commit}}"], cwd=Path(local_path), home=home)
        return proc.stdout.strip()
    if not token:
        raise GitError("GitHub token missing; run `autoburn github login`")
    url = f"https://github.com/{repo['slug']}.git"
    proc = run_git(["ls-remote", url, f"refs/heads/{ref}", f"refs/tags/{ref}"], home=home, token=token)
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] in (f"refs/heads/{ref}", f"refs/tags/{ref}"):
            return parts[0]
    raise GitError(f"ref {ref!r} not found in {repo['slug']}")


REMOVED_AGENT_CONFIG = [
    ".claude",
    ".cursor",
    ".codex",
    ".opencode",
    ".mcp.json",
    "AGENTS.md",
    "CLAUDE.md",
    ".github/copilot-instructions.md",
]


def clone_pinned(repo, sha: str, dest: Path, settings: Settings, token: str | None = None) -> list[str]:
    """Clone to ``dest``, check out exactly ``sha``, strip repo-provided agent config.

    Returns the list of removed config paths (kept as an artifact note).
    """
    if dest.exists():
        shutil.rmtree(dest)
    ensure_dir(dest.parent, 0o700)
    home = settings.account_home("_git")
    local_path = repo["local_path"]
    if local_path:
        source = str(local_path)
        run_git(["clone", "--no-hardlinks", "--quiet", source, str(dest)], home=home, timeout=300)
    else:
        if not token:
            raise GitError("GitHub token missing; run `autoburn github login`")
        source = f"https://github.com/{repo['slug']}.git"
        run_git(["clone", "--quiet", source, str(dest)], home=home, token=token, timeout=600)
    run_git(["checkout", "--force", "--detach", sha], cwd=dest, home=home, token=token)
    head = run_git(["rev-parse", "HEAD"], cwd=dest, home=home, token=token).stdout.strip()
    if head != sha:
        raise GitError(f"checkout mismatch: expected {sha}, got {head}")
    removed = []
    for rel in REMOVED_AGENT_CONFIG:
        path = dest / rel
        if path.exists():
            removed.append(rel)
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
    return removed


def diff_text(workspace: Path, base_sha: str, settings: Settings) -> str:
    home = settings.account_home("_git")
    run_git(["add", "-N", "-A", "--", ".", ":!.autoburn"], cwd=workspace, home=home, allow_fail=True)
    proc = run_git(
        ["diff", "--no-color", "--binary", base_sha, "--", ".", ":!.autoburn"],
        cwd=workspace,
        home=home,
        allow_fail=True,
    )
    return proc.stdout


def head_info(workspace: Path, settings: Settings) -> str:
    home = settings.account_home("_git")
    proc = run_git(["log", "-1", "--format=%H %s"], cwd=workspace, home=home, allow_fail=True)
    return proc.stdout.strip()
