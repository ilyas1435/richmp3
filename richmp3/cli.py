"""Command-line interface for RichMP3."""

from __future__ import annotations

import argparse
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.text import Text

from . import __version__
from .config import (
    AUDIO_FORMATS,
    MODES,
    ZIP_METHODS,
    Settings,
    config_path_default,
    default_convert_workers,
    default_download_workers,
    default_output_directory,
    finalize,
    is_termux,
    load_config,
)
from .downloader import DownloadError, Downloader
from .models import Stage
from .notify import TermuxNotifier
from .pipeline import Pipeline
from .ui import UIContext, build_ui, print_dry_run, print_summary
from .utils import Log, parse_rate

EXAMPLES = """\
commands:
  richmp3                         open the interactive menu
  richmp3 download URL            download a track or playlist
  richmp3 settings                change and save defaults
  richmp3 profile save NAME       save named settings
  richmp3 profiles                list saved profiles
  richmp3 -p NAME URL             use named settings
  richmp3 update                  check GitHub and pull safe updates
  richmp3 languages URL           list available audio languages
  richmp3 open                    open the downloads folder
  richmp3 doctor                  check ffmpeg, yt-dlp and storage
  richmp3 share                   install the Android share shortcut
  richmp3 help                    show all download options

download examples:
  richmp3 "https://www.youtube.com/playlist?list=..."
  richmp3 download URL
  richmp3 settings
  richmp3 profile save lecture
  richmp3 -p lecture URL
  richmp3 update
  richmp3 -b 32 -r 22050 --no-zip URL1 URL2
  richmp3 --format opus -b 24 -o ~/Music URL
  richmp3 download --audio-language ar URL
  richmp3 download --choose-audio URL
  richmp3 --dry-run URL          show what would be created
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="richmp3",
        description=(
            "Download the lowest-bandwidth audio from YouTube, SoundCloud, "
            "Archive.org and 1000+ other sites, convert it to compact mono "
            "audio with FFmpeg, save playlists in their own folders, and "
            "optionally archive them as ZIP files."
        ),
        epilog=EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "urls", nargs="*", help="playlist, channel or track URL(s)"
    )
    parser.add_argument(
        "-o", "--output", default=None,
        help="output folder (default: ./richdownload in the project)",
    )
    parser.add_argument(
        "-b", "--bitrate", type=int, default=None,
        help="target bitrate for ABR/CBR and Opus, 8-128 kbps; ignored for MP3 VBR",
    )
    parser.add_argument(
        "-r", "--sample-rate", type=int, default=None,
        help=(
            "sample rate in Hz, 8000-44100 "
            "(default: 11025 for MP3, 12000 for Opus; snapped to a legal value)"
        ),
    )
    parser.add_argument(
        "-f", "--format", dest="audio_format", choices=AUDIO_FORMATS, default=None,
        help="output container/codec (default: mp3)",
    )
    parser.add_argument(
        "--mode", choices=MODES, default=None,
        help="MP3 mode: vbr (default), abr, or cbr",
    )
    parser.add_argument(
        "--vbr-quality",
        type=int,
        default=None,
        help="MP3 VBR quality, 0-9 (default: 7; lower is clearer and larger)",
    )
    voice_group = parser.add_mutually_exclusive_group()
    voice_group.add_argument(
        "--voice-filter", dest="voice_filter", action="store_true", default=None,
        help="high-pass/low-pass filter at <=16 kHz for clearer voice (default)",
    )
    voice_group.add_argument(
        "--no-voice-filter", dest="voice_filter", action="store_false",
        help="disable the voice-clarity filter",
    )
    parser.add_argument(
        "-w", "--workers", dest="download_workers", type=int, default=None,
        help="parallel download workers (default: 8)",
    )
    parser.add_argument(
        "--convert-workers", type=int, default=None,
        help="parallel FFmpeg encoders (default: CPU core count, max 8)",
    )

    playlist_group = parser.add_mutually_exclusive_group()
    playlist_group.add_argument(
        "--playlist", dest="playlist", action="store_true", default=None,
        help="treat URLs as playlists (default)",
    )
    playlist_group.add_argument(
        "--no-playlist", dest="playlist", action="store_false",
        help="download only the single video behind a playlist URL",
    )

    zip_group = parser.add_mutually_exclusive_group()
    zip_group.add_argument(
        "--zip", dest="zip_output", action="store_true", default=None,
        help="archive each finished playlist into a .zip (off by default)",
    )
    zip_group.add_argument(
        "--no-zip", dest="zip_output", action="store_false",
        help="do not create ZIP archives (default)",
    )
    parser.add_argument(
        "--zip-method", choices=ZIP_METHODS, default=None,
        help="ZIP compression: stored (fast, default) or deflate",
    )

    parser.add_argument("--cookies", default=None, help="cookies.txt for restricted media")
    parser.add_argument(
        "--audio-language",
        default=None,
        help="audio language code, or 'original' (default); list with 'richmp3 languages URL'",
    )
    parser.add_argument(
        "--choose-audio",
        action="store_true",
        help="show available audio languages and choose one before downloading",
    )
    parser.add_argument(
        "--list-audio-languages",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument("--limit-rate", default=None, help="download speed limit, e.g. 500k or 1M")
    parser.add_argument(
        "--js-runtime", choices=("auto", "deno", "node", "bun", "quickjs"), default=None,
        help="JavaScript runtime for YouTube extraction (default: auto-detect)",
    )
    parser.add_argument(
        "--remote-components", action="store_true", default=None,
        help="allow yt-dlp's EJS challenge solver from GitHub (better YouTube formats)",
    )
    parser.add_argument(
        "--retries", type=int, default=None,
        help="retries per track (default: 3)",
    )
    parser.add_argument(
        "--number-width", type=int, default=None,
        help="zero-padded playlist prefix width (default: auto, min 4)",
    )
    parser.add_argument(
        "--overwrite", action="store_true", default=None,
        help="re-download tracks even when the output file exists",
    )
    folder_group = parser.add_mutually_exclusive_group()
    folder_group.add_argument(
        "--remove-folder", dest="keep_folder", action="store_false", default=None,
        help="after a successful ZIP, delete the source folder (default)",
    )
    folder_group.add_argument(
        "--keep-folder", dest="keep_folder", action="store_true",
        help="keep the source folder after a successful ZIP",
    )
    parser.add_argument(
        "--fragments", dest="concurrent_fragments", type=int, default=None,
        help="parallel fragments per track (default: 16)",
    )
    parser.add_argument(
        "--temp-dir", default=None,
        help="fast folder for raw downloads (default: auto)",
    )
    parser.add_argument(
        "--timeout", type=float, default=None,
        help="network timeout in seconds (default: 30)",
    )
    ui_group = parser.add_mutually_exclusive_group()
    ui_group.add_argument(
        "--ui", dest="no_ui", action="store_false", default=None,
        help="force the live dashboard even when the output is not a terminal",
    )
    ui_group.add_argument(
        "--no-ui", dest="no_ui", action="store_true",
        help="plain line output (no live dashboard)",
    )
    parser.add_argument(
        "--notify", action="store_true", default=None,
        help="show progress and completion in a Termux notification",
    )
    parser.add_argument("--log", dest="log_file", default=None, help="write a detailed log here")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="resolve URLs and show planned files without downloading",
    )
    parser.add_argument(
        "--config", default=None,
        help="TOML config file (default: ./richmp3.toml or ~/.config/richmp3/config.toml)",
    )
    parser.add_argument(
        "--open", dest="open_folder", action="store_true",
        help="open the downloads folder and exit",
    )
    parser.add_argument(
        "--doctor", action="store_true",
        help="check ffmpeg, yt-dlp, JavaScript runtime and storage",
    )
    parser.add_argument(
        "--install-share", action="store_true",
        help="install the Android share shortcut for YouTube links",
    )
    interaction_group = parser.add_mutually_exclusive_group()
    interaction_group.add_argument(
        "--wizard",
        action="store_true",
        help="choose speech compression and phone download settings interactively",
    )
    interaction_group.add_argument(
        "--settings",
        action="store_true",
        help="change and save default settings without starting a download",
    )
    interaction_group.add_argument(
        "--update",
        action="store_true",
        help="check GitHub and fast-forward this clean checkout",
    )
    profile_group = parser.add_mutually_exclusive_group()
    profile_group.add_argument(
        "-p", "--profile", dest="profile_name",
        help="apply a saved settings profile",
    )
    profile_group.add_argument(
        "--save-profile", metavar="NAME",
        help="interactively save settings under a short profile name",
    )
    profile_group.add_argument(
        "--list-profiles", action="store_true",
        help="list saved settings profiles",
    )
    parser.add_argument("--version", action="version", version=f"richmp3 {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    command_line = list(sys.argv[1:] if argv is None else argv)
    if not command_line:
        return _interactive_home()
    parser = build_parser()
    try:
        command_line = _normalize_command(command_line)
    except ValueError as exc:
        parser.error(str(exc))
    args = parser.parse_args(command_line)
    console = Console(highlight=False)

    if args.profile_name and args.wizard:
        parser.error("--profile cannot be combined with --wizard")
    if args.profile_name and args.settings:
        parser.error("--profile cannot be combined with --settings")
    if args.list_profiles and args.urls:
        parser.error("profile listing does not accept URLs")

    if args.doctor:
        return _doctor()
    if args.open_folder:
        return _open_output(args.config)
    if args.install_share:
        return _install_share_opener()

    if args.update:
        from .updater import update_from_github

        result = update_from_github()
        console.print(result.message)
        return 0 if result.ok else 1

    if args.list_profiles:
        from .profiles import list_profiles

        names = list_profiles()
        if not names:
            console.print("No saved profiles. Create one with 'richmp3 profile save NAME'.")
        else:
            console.print("Saved profiles:")
            for name in names:
                console.print(f"  {name}  (use: richmp3 -p {name} URL)")
        return 0

    if args.save_profile:
        if args.urls:
            parser.error("saving a profile does not accept URLs")
        from .interactive import save_profile_interactively

        try:
            save_profile_interactively(args.save_profile)
        except (OSError, ValueError, TypeError) as exc:
            console.print(f"Could not save profile: {exc}")
            return 1
        return 0

    if args.settings:
        from .interactive import save_settings_interactively

        try:
            save_settings_interactively(
                config_path=Path(args.config) if args.config else None,
            )
        except (OSError, ValueError) as exc:
            console.print(f"Could not save settings: {exc}")
            return 1
        return 0

    wizard_settings: dict[str, object] = {}
    if args.wizard:
        from .interactive import configure_interactively

        try:
            result = configure_interactively()
        except KeyboardInterrupt:
            console.print("\nSetup cancelled.")
            return 130
        except EOFError:
            console.print("\nInput ended before a URL was entered.")
            return 130
        if result is None:
            return 0
        wizard_urls, wizard_settings = result
        args.urls = wizard_urls
    elif not args.urls:
        parser.error("provide a URL or run 'richmp3' to open the interactive menu")

    try:
        config_file = Path(args.config) if args.config else config_path_default()
        config: dict[str, Any] = {}
        if config_file:
            if not config_file.is_file():
                parser.error(f"config file not found: {config_file}")
            config = load_config(config_file)
        if args.profile_name:
            from .profiles import load_profile

            config.update(load_profile(args.profile_name))
        config.update(wizard_settings)
        settings = _build_settings(args, config)
        settings, notices = finalize(settings)
    except (ValueError, TypeError) as exc:
        parser.error(str(exc))

    try:
        log = Log(settings.log_file)
    except OSError as exc:
        console.print(Text(f"✗ Cannot write log file: {exc}", style="bold red"))
        return 2

    if args.list_audio_languages:
        if len(args.urls) != 1:
            parser.error("'richmp3 languages' requires exactly one media URL")
        try:
            languages = Downloader(settings, log).list_audio_languages(args.urls[0])
        except DownloadError as exc:
            console.print(Text(f"✗ {exc}", style="bold red"))
            return 1
        if not languages:
            console.print("No audio language metadata was found for this media.")
            return 0
        console.print("Available audio languages:")
        for item in languages:
            tags = []
            if item["original"]:
                tags.append("original")
            if item["default"]:
                tags.append("default")
            detail = f" ({', '.join(tags)})" if tags else ""
            console.print(
                f"  {item['language']}: {item['label']}{detail} "
                f"[format {item['format_id']}]"
            )
        console.print("Choose one with: richmp3 download --audio-language CODE URL")
        return 0

    if args.choose_audio:
        if len(args.urls) != 1:
            parser.error("'--choose-audio' requires exactly one media URL")
        try:
            languages = Downloader(settings, log).list_audio_languages(args.urls[0])
        except DownloadError as exc:
            console.print(Text(f"✗ {exc}", style="bold red"))
            return 1
        if not languages:
            console.print(
                "No audio language metadata was found. "
                f"Keeping the configured preference: {settings.audio_language}."
            )
        else:
            console.print("Available audio languages:")
            for item in languages:
                tags = []
                if item["original"]:
                    tags.append("original")
                if item["default"]:
                    tags.append("default")
                detail = f" ({', '.join(tags)})" if tags else ""
                console.print(f"  {item['language']}: {item['label']}{detail}")
            valid = {str(item["language"]) for item in languages}
            if any(item["original"] for item in languages) or len(languages) == 1:
                valid.add("original")
            default = "original" if "original" in valid else ""
            valid_by_fold = {value.casefold(): value for value in valid}
            prompt = (
                f"Choose a language code{f' [{default}]' if default else ''}: "
            )
            try:
                while True:
                    answer = input(prompt).strip() or default
                    selected = valid_by_fold.get(answer.casefold())
                    if selected:
                        break
                    console.print("Enter one of the language codes shown above.")
            except (EOFError, KeyboardInterrupt):
                console.print("\nAudio selection cancelled.")
                return 130
            settings = settings.with_overrides(audio_language=selected)

    log.info(f"richmp3 {__version__} starting: {args.urls}")

    for notice in notices:
        console.print(Text(f"! {notice}", style="yellow"))

    if not settings.dry_run:
        _print_banner(console, settings)

    context = UIContext()
    ui = build_ui(console, settings, context)
    notifier = (
        TermuxNotifier(context)
        if settings.notify and not settings.dry_run
        else None
    )
    pipeline: Pipeline | None = None
    try:
        if not settings.dry_run:
            _require_ffmpeg(console)
        pipeline = Pipeline(settings, log, context, ui)
    except DownloadError as exc:
        console.print(Text(f"✗ {exc}", style="bold red"))
        return 2
    except RuntimeError as exc:
        console.print(Text(f"✗ {exc}", style="bold red"))
        return 2

    try:
        ui.start()
        if notifier:
            notifier.start()
        pipeline.run(args.urls)
    except KeyboardInterrupt:  # second interrupt during cleanup
        pipeline.cancel()
        context.cancelled = True
        console.print()
        console.print(Text("Interrupted.", style="yellow"))
    finally:
        if notifier:
            notifier.stop()
        ui.stop()
        if settings.dry_run:
            print_dry_run(console, settings, context)
        else:
            print_summary(console, context, settings)

    if context.cancelled:
        return 130

    failures = any(
        playlist.error
        or playlist.zip_error
        or any(track.stage is Stage.FAILED for track in playlist.tracks)
        for playlist in context.playlists
    )
    if failures or not context.playlists:
        return 1
    return 0


def _normalize_command(argv: list[str]) -> list[str]:
    """Translate friendly commands into the existing argparse actions."""
    command, *rest = argv
    aliases = {
        "settings": "--settings",
        "update": "--update",
        "wizard": "--wizard",
        "languages": "--list-audio-languages",
        "profiles": "--list-profiles",
        "open": "--open",
        "doctor": "--doctor",
        "share": "--install-share",
        "help": "--help",
        "version": "--version",
    }
    if command == "profile":
        if rest == ["list"]:
            return ["--list-profiles"]
        if len(rest) == 2 and rest[0] == "save":
            return ["--save-profile", rest[1]]
        raise ValueError(
            "use 'richmp3 profile save NAME' or 'richmp3 profile list'"
        )
    if command == "download":
        return rest
    if command in aliases:
        return [aliases[command], *rest]
    return argv


def _interactive_home() -> int:
    console = Console(highlight=False)
    while True:
        console.print(f"\nRichMP3 {__version__}")
        console.print("  1) Download using saved settings")
        console.print("  2) Change and save settings")
        console.print("  3) Open downloads folder")
        console.print("  4) Check for updates")
        console.print("  5) Save named settings")
        console.print("  6) List saved profiles")
        console.print("  7) Check system (doctor)")
        console.print("  8) Install YouTube share shortcut")
        console.print("  9) Exit")
        try:
            choice = input("Choose an option [1-9]: ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("Menu closed.")
            return 0
        actions = {
            "2": ["--settings"],
            "3": ["--open"],
            "4": ["--update"],
            "6": ["--list-profiles"],
            "7": ["--doctor"],
            "8": ["--install-share"],
            "9": None,
        }
        if choice == "1":
            try:
                raw_urls = input("Enter one or more media URLs: ").strip()
            except (EOFError, KeyboardInterrupt):
                console.print("Menu closed.")
                return 0
            try:
                urls = shlex.split(raw_urls)
            except ValueError:
                console.print("Could not parse URLs. Check the quotation marks.")
                continue
            if not urls:
                console.print("No URL was entered.")
                continue
            return main(urls)
        if choice == "5":
            try:
                name = input("Short profile name (example: lecture): ").strip()
            except (EOFError, KeyboardInterrupt):
                console.print("Menu closed.")
                return 0
            if not name:
                console.print("Profile name is required.")
                continue
            return main(["--save-profile", name])
        if choice in actions:
            action = actions[choice]
            return 0 if action is None else main(action)
        console.print("Choose a number from 1 to 9.")


def _open_output(config_path: str | None = None) -> int:
    console = Console(highlight=False)
    config_file = Path(config_path) if config_path else config_path_default()
    config: dict[str, Any] = {}
    if config_file and config_file.is_file():
        config = load_config(config_file)
    output = Path(
        str(config.get("output") or default_output_directory())
    ).expanduser()
    output.mkdir(parents=True, exist_ok=True)
    opener = shutil.which("termux-open") or shutil.which("xdg-open")
    if opener:
        try:
            subprocess.run([opener, str(output)], check=False)
        except OSError:
            pass
    console.print(f"Downloads folder: {output}")
    return 0


def _install_share_opener() -> int:
    console = Console(highlight=False)
    if not is_termux():
        console.print("The Android share shortcut is only available in Termux.")
        return 1
    command = f"{shlex.quote(sys.executable)} -m richmp3 --notify --no-ui"
    script = f"""#!/data/data/com.termux/files/usr/bin/bash
# RichMP3 Android share target (installed by 'richmp3 share')
termux-wake-lock 2>/dev/null || true
{command} "$@" >> "$HOME/.richmp3-share.log" 2>&1
status=$?
termux-wake-unlock 2>/dev/null || true
exit "$status"
"""
    # Termux looks in $HOME/bin; older releases used $HOME/.termux.
    targets = [
        Path.home() / "bin" / "termux-url-opener",
        Path.home() / ".termux" / "termux-url-opener",
    ]
    for opener in targets:
        opener.parent.mkdir(parents=True, exist_ok=True)
        if opener.exists():
            backup = opener.with_name("termux-url-opener.bak")
            try:
                backup.write_text(opener.read_text(encoding="utf-8"), encoding="utf-8")
            except OSError:
                pass
        opener.write_text(script, encoding="utf-8")
        opener.chmod(0o755)
    console.print(f"Share shortcut installed: {targets[0]}")
    console.print(
        "Share a YouTube link to Termux, then choose Termux when Android asks."
    )
    return 0


def _doctor() -> int:
    console = Console(highlight=False)
    essential = True
    console.print("RichMP3 system check")

    def check(label: str, ok: bool, detail: str = "", required: bool = False) -> None:
        nonlocal essential
        mark = "✓" if ok else "✗"
        style = "bright_green" if ok else "bright_red"
        line = Text(f"{mark} {label}", style=style)
        if detail:
            line.append(f"  {detail}", style="grey62")
        console.print(line)
        if required and not ok:
            essential = False

    version = sys.version_info
    check("Python", version >= (3, 11), f"{version.major}.{version.minor}", required=True)
    ffmpeg = shutil.which("ffmpeg")
    check("ffmpeg", bool(ffmpeg), ffmpeg or "install: pkg install ffmpeg", required=True)
    check("ffprobe", bool(shutil.which("ffprobe")), "optional")
    try:
        import yt_dlp

        check("yt-dlp", True, getattr(yt_dlp.version, "__version__", "installed"))
    except Exception:
        check("yt-dlp", False, "install: python -m pip install yt-dlp", required=True)
    runtimes = [name for name in ("deno", "node", "bun", "quickjs") if shutil.which(name)]
    check("JavaScript runtime", bool(runtimes), ", ".join(runtimes) or "optional")
    output = default_output_directory()
    try:
        output.mkdir(parents=True, exist_ok=True)
        writable = os.access(output, os.W_OK)
    except OSError:
        writable = False
    check("Downloads folder", writable, str(output), required=True)
    if writable:
        free = shutil.disk_usage(output).free
        check("Free space", free > 512 * 1024 * 1024, f"{free / (1024**3):.1f} GB")
    opener = Path.home() / "bin" / "termux-url-opener"
    if not opener.is_file():
        opener = Path.home() / ".termux" / "termux-url-opener"
    check("YouTube share shortcut", opener.is_file(), str(opener))
    check("Termux notifications", bool(shutil.which("termux-notification")), "optional")
    return 0 if essential else 1


def _require_ffmpeg(console: Console) -> None:
    import shutil

    if not shutil.which("ffmpeg"):
        raise RuntimeError(
            "ffmpeg was not found on PATH. Install it (Termux: pkg install ffmpeg)"
        )


def _print_banner(console: Console, settings: Settings) -> None:
    line = Text()
    line.append("RichMP3", style="bold cyan")
    line.append(f" {__version__}", style="dim")
    line.append("  ·  ", style="grey50")
    line.append(
        f"{settings.audio_format.upper()} {settings.encoding_label} · "
        f"{settings.sample_rate} Hz · mono",
        style="white",
    )
    line.append(f"  ·  {settings.download_workers}↓ {settings.convert_workers}⚙", style="dim")
    console.print(line)


# ---------------------------------------------------------------------------
# Argument/config merging
# ---------------------------------------------------------------------------


def _build_settings(args: argparse.Namespace, config: dict[str, Any]) -> Settings:
    def pick(*values: Any, default: Any) -> Any:
        for value in values:
            if value is not None:
                return value
        return default

    cfg = config
    audio_format = str(pick(args.audio_format, cfg.get("format"), default="mp3")).lower()
    if audio_format not in AUDIO_FORMATS:
        raise ValueError(f"format must be one of {', '.join(AUDIO_FORMATS)}")

    mode = str(pick(args.mode, cfg.get("mode"), default="vbr")).lower()
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")

    zip_method = str(pick(args.zip_method, cfg.get("zip_method"), default="stored")).lower()
    if zip_method not in ZIP_METHODS:
        raise ValueError(f"zip_method must be one of {', '.join(ZIP_METHODS)}")

    settings = Settings(
        output=Path(
            str(pick(args.output, cfg.get("output"), default=default_output_directory()))
        ).expanduser(),
        bitrate=_as_int(pick(args.bitrate, cfg.get("bitrate"), default=24), "bitrate"),
        vbr_quality=_as_int(
            pick(args.vbr_quality, cfg.get("vbr_quality"), default=7), "vbr_quality"
        ),
        sample_rate=_as_int(
            pick(
                args.sample_rate,
                cfg.get("sample_rate"),
                default=12000 if audio_format == "opus" else 11025,
            ),
            "sample_rate",
        ),
        audio_format=audio_format,
        audio_language=str(
            pick(args.audio_language, cfg.get("audio_language"), default="original")
        ).strip(),
        mode=mode,
        voice_filter=_as_bool(
            pick(args.voice_filter, cfg.get("voice_filter"), default=True),
            "voice_filter",
        ),
        download_workers=_as_int(
            pick(
                args.download_workers,
                cfg.get("download_workers"),
                default=default_download_workers(),
            ),
            "workers",
        ),
        convert_workers=_as_int(
            pick(args.convert_workers, cfg.get("convert_workers"), default=default_convert_workers()),
            "convert_workers",
        ),
        playlist=_as_bool(pick(args.playlist, cfg.get("playlist"), default=True), "playlist"),
        zip_output=_as_bool(
            pick(args.zip_output, cfg.get("zip"), default=False), "zip"
        ),
        zip_method=zip_method,
        cookies=_as_path(pick(args.cookies, cfg.get("cookies"), default=None)),
        limit_rate=pick(args.limit_rate, cfg.get("limit_rate"), default=None),
        js_runtime=str(pick(args.js_runtime, cfg.get("js_runtime"), default="auto")).lower(),
        remote_components=_as_bool(
            pick(args.remote_components, cfg.get("remote_components"), default=False),
            "remote_components",
        ),
        retries=_as_int(pick(args.retries, cfg.get("retries"), default=3), "retries"),
        number_width=_as_int(
            pick(args.number_width, cfg.get("number_width"), default=0), "number_width"
        ),
        overwrite=_as_bool(
            pick(args.overwrite, cfg.get("overwrite"), default=False), "overwrite"
        ),
        keep_folder=_as_bool(
            pick(args.keep_folder, cfg.get("keep_folder"), default=False), "keep_folder"
        ),
        no_ui=_as_bool(pick(args.no_ui, cfg.get("no_ui"), default=False), "no_ui"),
        force_ui=args.no_ui is False,
        notify=_as_bool(pick(args.notify, cfg.get("notify"), default=False), "notify"),
        log_file=_as_path(pick(args.log_file, cfg.get("log_file"), default=None)),
        dry_run=bool(args.dry_run),
        timeout=_as_float(pick(args.timeout, cfg.get("timeout"), default=30.0), "timeout"),
        concurrent_fragments=_as_int(
            pick(
                args.concurrent_fragments,
                cfg.get("concurrent_fragments"),
                default=16,
            ),
            "fragments",
        ),
        temp_dir=_as_path(pick(args.temp_dir, cfg.get("temp_dir"), default=None)),
    )
    if settings.limit_rate:
        parse_rate(settings.limit_rate)  # fail fast on malformed values
    if settings.cookies and not settings.cookies.is_file():
        raise ValueError(f"cookies file not found: {settings.cookies}")
    if settings.js_runtime not in (None, "auto", "deno", "node", "bun", "quickjs"):
        raise ValueError(
            "js_runtime must be auto, deno, node, bun or quickjs"
        )
    return settings


def _as_int(value: Any, name: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer, got {value!r}") from exc


def _as_float(value: Any, name: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a number, got {value!r}") from exc


def _as_bool(value: Any, name: str) -> bool:
    if isinstance(value, bool):
        return value
    raise ValueError(f"{name} must be true or false in the config file")


def _as_path(value: Any) -> Path | None:
    if value in (None, ""):
        return None
    return Path(str(value)).expanduser()
