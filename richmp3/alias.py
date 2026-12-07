"""Create a short Termux command name for RichMP3."""

from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path
from typing import Callable

from .config import is_termux

Input = Callable[[str], str]
Output = Callable[[str], object]

_ALIAS_RE = re.compile(r"^[A-Za-z][A-Za-z0-9._-]{0,63}$")
_RESERVED = {
    "richmp3",
    "python",
    "python3",
    "pip",
    "pip3",
    "ffmpeg",
    "ffprobe",
    "pkg",
    "apt",
    "bash",
    "sh",
    "dash",
    "zsh",
    "env",
    "sudo",
    "su",
    "rm",
    "mv",
    "cp",
    "ls",
    "install",
    "termux-open",
    "termux-setup-storage",
    "yt-dlp",
}


class AliasError(ValueError):
    """Raised when a Termux command alias cannot be created."""


def change_alias(
    name: str | None = None,
    *,
    input_fn: Input = input,
    output_fn: Output = print,
    bin_dir: Path | None = None,
    target: Path | None = None,
    termux: bool | None = None,
) -> Path:
    """Create or replace a command symlink in Termux's ``$PREFIX/bin``.

    ``name`` may be passed on the command line.  When omitted the user is
    prompted.  ``bin_dir`` and ``target`` are injectable for tests.
    """
    if termux is None:
        termux = is_termux()
    if not termux:
        raise AliasError(
            "Changing the command name is only available on Termux. "
            "Use an alias in your shell on other systems."
        )

    if name is None:
        name = input_fn(
            "New Termux command name (example: yt): "
        ).strip()
    name = str(name).strip()
    validate_alias(name)

    command_target = Path(target) if target is not None else _current_command()
    command_target = command_target.expanduser()
    if not command_target.is_file():
        raise AliasError(
            f"Could not find the RichMP3 launcher at {command_target}. "
            "Re-run install_termux.sh, then try again."
        )
    command_target = command_target.resolve()

    bin_path = Path(bin_dir) if bin_dir is not None else _termux_bin_dir()
    bin_path.mkdir(parents=True, exist_ok=True)
    destination = bin_path / name

    if destination.exists() or destination.is_symlink():
        if destination.is_symlink():
            try:
                existing = destination.resolve(strict=False)
            except OSError:
                existing = None
            if existing != command_target and "richmp3" not in (
                existing.name.casefold() if existing else ""
            ):
                raise AliasError(
                    f"{destination} already exists and points to {existing or 'another file'}. "
                    "Choose a different name."
                )
        else:
            raise AliasError(
                f"{destination} already exists as a regular file or folder. "
                "Choose a different name or remove it yourself."
            )

    temporary = bin_path / f".{name}.richmp3-{os.getpid()}"
    try:
        temporary.unlink(missing_ok=True)
        temporary.symlink_to(command_target)
        os.replace(temporary, destination)
    except OSError as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise AliasError(f"Could not create {destination}: {exc}") from exc

    output_fn(
        f"Alias '{name}' created: {destination} -> {command_target}\n"
        f"Run it with: {name} URL"
    )
    return destination


def validate_alias(name: str) -> None:
    """Reject names that are unsafe or would shadow an existing tool."""
    if not name:
        raise AliasError("A command name is required.")
    if not _ALIAS_RE.fullmatch(name):
        raise AliasError(
            "Use 1-64 letters, numbers, dots, hyphens or underscores, "
            "starting with a letter (for example: yt)."
        )
    if name.casefold() in _RESERVED:
        raise AliasError(
            f"'{name}' is reserved. Choose a different name (for example: yt)."
        )


def _termux_bin_dir() -> Path:
    prefix = os.environ.get("PREFIX", "")
    if not prefix:
        raise AliasError(
            "Termux PREFIX is not set. Run this from a normal Termux shell."
        )
    return Path(prefix) / "bin"


def _current_command() -> Path:
    found = shutil.which("richmp3")
    if found:
        return Path(found)
    argv0 = Path(sys.argv[0])
    if argv0.is_file() and argv0.name.casefold() in {"richmp3", "richmp3.exe"}:
        return argv0
    raise AliasError(
        "Could not find the installed 'richmp3' command. "
        "Re-run install_termux.sh, then try again."
    )
