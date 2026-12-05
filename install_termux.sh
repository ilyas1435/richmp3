#!/usr/bin/env bash
set -euo pipefail

if [[ -z "${PREFIX:-}" ]] || ! command -v pkg >/dev/null 2>&1; then
  echo "This installer is for Termux."
  exit 1
fi

INSTALL_DIR="${RICHMP3_HOME:-$HOME/.local/share/richmp3}"
VENV_DIR="${RICHMP3_VENV_DIR:-$HOME/.venvs/richmp3}"
COMMAND_LINK="$PREFIX/bin/richmp3"
REPO_URL="https://github.com/ilyas1435/richmp3.git"

pkg update -y
pkg install -y git python ffmpeg nodejs
mkdir -p "$(dirname "$INSTALL_DIR")" "$PREFIX/bin"

if [[ -d "$INSTALL_DIR/.git" ]]; then
  if [[ -n "$(git -C "$INSTALL_DIR" status --porcelain)" ]]; then
    echo "Update stopped: the RichMP3 checkout has local changes."
    exit 1
  fi
  git -C "$INSTALL_DIR" fetch --quiet origin main
  git -C "$INSTALL_DIR" merge --ff-only --quiet FETCH_HEAD
elif [[ -e "$INSTALL_DIR" ]]; then
  echo "Cannot install: $INSTALL_DIR exists but is not a Git checkout."
  exit 1
else
  git clone --depth 1 --branch main "$REPO_URL" "$INSTALL_DIR"
fi

if [[ ! -f "$INSTALL_DIR/pyproject.toml" ]]; then
  echo "Install failed: the GitHub checkout is missing pyproject.toml."
  exit 1
fi

remove_old_share_target() {
  local target="$1"
  if [[ -f "$target" ]] && grep -Fq "# RichMP3 Android share target" "$target"; then
    if [[ -f "${target}.bak" ]]; then
      mv -f "${target}.bak" "$target"
    else
      rm -f "$target"
    fi
  fi
}

remove_old_share_target "$HOME/bin/termux-url-opener"
remove_old_share_target "$HOME/.termux/termux-url-opener"

python -m venv "$VENV_DIR"
"$VENV_DIR/bin/python" -m pip install --upgrade pip
"$VENV_DIR/bin/python" -m pip install --editable "$INSTALL_DIR"
if [[ -e "$COMMAND_LINK" && ! -L "$COMMAND_LINK" ]]; then
  if [[ ! -f "$COMMAND_LINK" ]]; then
    echo "Cannot replace $COMMAND_LINK because it is not a regular file."
    exit 1
  fi
  BACKUP_LINK="${COMMAND_LINK}.pre-richmp3"
  if [[ -e "$BACKUP_LINK" || -L "$BACKUP_LINK" ]]; then
    echo "Cannot replace $COMMAND_LINK: backup already exists at $BACKUP_LINK."
    exit 1
  fi
  mv "$COMMAND_LINK" "$BACKUP_LINK"
  echo "Existing launcher saved as $BACKUP_LINK"
fi
ln -sfn "$VENV_DIR/bin/richmp3" "$COMMAND_LINK"

echo "RichMP3 is ready. Run: richmp3"
"$COMMAND_LINK" version
