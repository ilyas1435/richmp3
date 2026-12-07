# AGENTS.md

## Project

RichMP3 is a Python 3.11+ **CLI** package (`richmp3/`) that downloads audio with
yt-dlp and converts it with FFmpeg. Entrypoint: `richmp3.cli:main`
(`python -m richmp3 ...` works without installing). There is no web service.

## Commands

```bash
python -m pip install -e ".[dev]"         # dev extra installs pyflakes
python -m unittest discover -s tests -v   # full suite (also `make test`)
python -m unittest tests.test_cli -v      # single test module
python -m pyflakes richmp3 tests          # lint (also `make lint`)
python -m compileall -q richmp3 tests     # CI compile check
```

- Tests use stdlib `unittest`, not pytest. pytest is not a dependency;
  `[tool.pytest.ini_options]` only sets `testpaths`.
- CI order is lint -> compileall -> unittest, across Python 3.11-3.13 and
  Linux/macOS/Windows.
- FFmpeg must be on `PATH` for converter tests; they self-skip when `ffmpeg`
  is missing (verification also uses `ffprobe`).
- `python -m richmp3 --dry-run URL` previews planned filenames without FFmpeg.

## Architecture and conventions

- `pipeline.py` is a producer/consumer orchestrator. Offline tests swap its
  seams by assigning `pipeline.downloader` and `pipeline._converter` (see
  `tests/test_pipeline.py`); keep those injectable and do not add network calls
  to tests.
- `Settings` is a frozen dataclass. Validation, clamping, and sample-rate
  snapping happen in `finalize()` in `config.py`; do not re-validate in
  constructors. MP3/Opus only accept specific sample rates, so use
  `snap_sample_rate()` instead of arbitrary frequencies.
- Adding a config option requires updates in several places: `CONFIG_KEYS` and
  `Settings` in `config.py`, `_build_settings()` and argparse in `cli.py`,
  `richmp3.example.toml`, and `README.md`.
- Friendly subcommands (`settings`, `update`, `download`, `profile`, ...) are
  translated to flags in `_normalize_command()` before argparse. Add new ones
  there and in `EXAMPLES`.
- The version is duplicated in `pyproject.toml` and `richmp3/__init__.py`; bump
  both. Tags matching `v*` trigger the release workflow and `python -m build`.

## Output and platform notes

- Downloads default to `richdownload/` inside the checkout (gitignored).
  Playlists get one folder each; standalone videos go directly in the root.
- Raw downloads use `$TMPDIR/richmp3` when viable, else `.richmp3-tmp/`.
- Termux setup lives in `install_termux.sh`; `config.is_termux()` also validates
  Android shared-storage access. Do not assume `/storage/emulated/0` is writable.
- `run_replit.py` is only a console wrapper around the CLI; keep the Replit
  setup a console workflow rather than adding a server.
