"""Optional Termux notifications with live progress for background runs."""

from __future__ import annotations

import shutil
import subprocess
import threading
import time

from .models import Stage
from .ui import UIContext
from .utils import format_duration, shorten

_PROGRESS_ID = "richmp3-progress"
_RESULT_ID = "richmp3-result"


class TermuxNotifier:
    """Update one ongoing notification with overall progress.

    The notifier is deliberately independent from the Rich dashboard: a share
    shortcut runs without a terminal, so this is the only progress channel.
    """

    def __init__(self, context: UIContext, interval: float = 2.0) -> None:
        self.context = context
        self.interval = interval
        self.enabled = bool(shutil.which("termux-notification"))
        self._remove_command = shutil.which("termux-notification-remove")
        self._halt = threading.Event()
        self._thread: threading.Thread | None = None
        self._last = ""

    def start(self) -> None:
        if not self.enabled:
            return
        self._remove(_RESULT_ID)
        self._remove(_PROGRESS_ID)
        self._send(_PROGRESS_ID, "Starting…", ongoing=True)
        self._thread = threading.Thread(
            target=self._tick, name="richmp3-notify", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._halt.set()
        if self._thread:
            self._thread.join(timeout=1.5)
        if not self.enabled:
            return
        self._remove(_PROGRESS_ID)
        self._send(_RESULT_ID, self._result_text(), ongoing=False)

    # -- internals ------------------------------------------------------------

    def _tick(self) -> None:
        while not self._halt.wait(self.interval):
            text = self._progress_text()
            if text and text != self._last:
                self._last = text
                self._send(_PROGRESS_ID, text, ongoing=True)

    def _progress_text(self) -> str:
        tracks = [track for playlist in self.context.playlists for track in playlist.tracks]
        if not tracks:
            return ""
        overall = sum(track.progress for track in tracks) / len(tracks)
        done = sum(1 for track in tracks if track.stage.terminal)
        active = next((track for track in tracks if not track.stage.terminal), None)
        text = f"{overall * 100:.0f}% · {done}/{len(tracks)} files"
        if active:
            text += f" · {shorten(active.title, 40)}"
        return text

    def _result_text(self) -> str:
        tracks = [track for playlist in self.context.playlists for track in playlist.tracks]
        done = sum(1 for track in tracks if track.stage is Stage.COMPLETED)
        skipped = sum(1 for track in tracks if track.stage is Stage.SKIPPED)
        failed = sum(1 for track in tracks if track.stage is Stage.FAILED)
        elapsed = format_duration(time.monotonic() - self.context.started_at)
        if self.context.cancelled:
            return f"Cancelled · {done + skipped} files kept · {elapsed}"
        if failed:
            return f"Finished with {failed} failure(s) · {done + skipped} files · {elapsed}"
        return f"Completed · {done + skipped} files · {elapsed}"

    def _send(self, notification_id: str, content: str, ongoing: bool) -> None:
        command = [
            "termux-notification",
            "--id",
            notification_id,
            "--title",
            "RichMP3",
            "--content",
            content,
            "--alert-once",
            "--priority",
            "low" if ongoing else "default",
        ]
        if ongoing:
            command.append("--ongoing")
        self._run(command)

    def _remove(self, notification_id: str) -> None:
        if self._remove_command:
            self._run([self._remove_command, notification_id])

    @staticmethod
    def _run(command: list[str]) -> None:
        try:
            subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass
