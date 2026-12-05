"""Safe fast-forward updater for a clean Git checkout."""

from __future__ import annotations

import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .config import is_termux


@dataclass(frozen=True)
class UpdateResult:
    updated: bool
    message: str
    ok: bool = True
    dependencies_changed: bool = False


def update_from_github(start: Path | None = None) -> UpdateResult:
    """Fetch the configured upstream and fast-forward only a clean checkout."""
    root = find_repository_root(start or Path(__file__))
    if root is None:
        return UpdateResult(
            False,
            "No Git checkout found. Run this command from a GitHub clone.",
            ok=False,
        )

    if _git(root, "status", "--porcelain").stdout.strip():
        return UpdateResult(
            False,
            "Update cancelled: the working tree has local changes. Commit or move them, then retry.",
            ok=False,
        )

    upstream = _git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}")
    if upstream.returncode != 0:
        return UpdateResult(
            False,
            "Update unavailable: this branch has no configured upstream.",
            ok=False,
        )

    fetched = _git(root, "fetch", "--quiet", upstream.stdout.strip().split("/", 1)[0])
    if fetched.returncode != 0:
        return UpdateResult(
            False,
            "Could not reach GitHub. Check your connection and Git configuration, then retry.",
            ok=False,
        )

    counts = _git(root, "rev-list", "--left-right", "--count", "HEAD...@{upstream}")
    if counts.returncode != 0:
        return UpdateResult(False, "Could not compare the local checkout with GitHub.", ok=False)
    try:
        ahead, behind = (int(value) for value in counts.stdout.split())
    except (TypeError, ValueError):
        return UpdateResult(False, "Could not read the branch comparison result.", ok=False)

    if behind == 0:
        if ahead:
            return UpdateResult(False, "No updates to download; the local branch is ahead.")
        removed_share_target = cleanup_legacy_share_shortcuts()
        message = "RichMP3 is already up to date."
        if removed_share_target:
            message += " The old YouTube share shortcut was removed or restored."
        return UpdateResult(False, message)
    if ahead:
        return UpdateResult(
            False,
            "Update cancelled: the local branch and GitHub have diverged.",
            ok=False,
        )

    previous = _git(root, "rev-parse", "HEAD")
    pulled = _git(root, "pull", "--ff-only", "--quiet")
    if pulled.returncode != 0:
        return UpdateResult(
            False,
            "Fast-forward update failed. No conflicting changes were merged.",
            ok=False,
        )
    removed_share_target = cleanup_legacy_share_shortcuts()
    current = _git(root, "rev-parse", "HEAD")
    changed = _git(root, "diff", "--name-only", previous.stdout.strip(), current.stdout.strip())
    paths = set(changed.stdout.splitlines())
    needs_dependencies = bool(paths & {"pyproject.toml", "requirements.txt"})
    message = "Update installed."
    if needs_dependencies:
        if _install_dependencies(root):
            message += " Python dependencies were refreshed automatically."
        else:
            command = shlex.join(
                [sys.executable, "-m", "pip", "install", "-e", str(root)]
            )
            message += (
                " Code updated, but dependency setup failed. "
                f"Run manually: {command}"
            )
            return UpdateResult(
                True,
                message,
                ok=False,
                dependencies_changed=True,
            )
    if removed_share_target:
        message += " The old YouTube share shortcut was removed or restored."
    message += " Restart RichMP3 to use the new version."
    return UpdateResult(True, message, dependencies_changed=needs_dependencies)


def cleanup_legacy_share_shortcuts(home: Path | None = None) -> bool:
    """Remove only the old RichMP3-generated Termux URL handler."""
    if not is_termux():
        return False
    home = home or Path.home()
    marker = "# RichMP3 Android share target (installed by 'richmp3 share')"
    removed = False
    for target in (
        home / "bin" / "termux-url-opener",
        home / ".termux" / "termux-url-opener",
    ):
        try:
            if not target.is_file() or marker not in target.read_text(encoding="utf-8"):
                continue
            backup = target.with_name(f"{target.name}.bak")
            if backup.is_file():
                backup.replace(target)
            else:
                target.unlink()
            removed = True
        except OSError:
            continue
    return removed


def _install_dependencies(root: Path) -> bool:
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pip", "install", "-e", str(root)],
            capture_output=True,
            text=True,
            check=False,
            timeout=300,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def find_repository_root(start: Path) -> Path | None:
    """Find the nearest checkout containing the module or current directory."""
    start = Path(start).resolve()
    candidates = (start, *start.parents)
    for candidate in candidates:
        if (candidate / ".git").exists():
            return candidate
    return None


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return subprocess.CompletedProcess(["git", *args], 1, "", "")
