from __future__ import annotations

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from richmp3.alias import AliasError, change_alias, validate_alias


@unittest.skipIf(sys.platform == "win32", "Termux aliases use POSIX symlinks")
class AliasTests(unittest.TestCase):
    def test_creates_symlink_to_current_launcher(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "richmp3"
            target.write_text("#!/bin/sh\n", encoding="utf-8")
            bin_dir = root / "bin"
            output: list[str] = []

            created = change_alias(
                "yt",
                bin_dir=bin_dir,
                target=target,
                termux=True,
                output_fn=output.append,
            )

            self.assertEqual(created, bin_dir / "yt")
            self.assertTrue(created.is_symlink())
            self.assertEqual(created.resolve(), target.resolve())
            self.assertTrue(any("Run it with: yt URL" in line for line in output))

    def test_prompts_when_name_is_omitted(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "richmp3"
            target.write_text("", encoding="utf-8")
            prompts: list[str] = []

            change_alias(
                None,
                bin_dir=root / "bin",
                target=target,
                termux=True,
                input_fn=lambda prompt: prompts.append(prompt) or "  mp3  ",
                output_fn=lambda _line: None,
            )

            self.assertEqual(len(prompts), 1)
            self.assertTrue((root / "bin" / "mp3").is_symlink())

    def test_replaces_richmp3_symlink_but_not_regular_file(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "richmp3"
            target.write_text("", encoding="utf-8")
            bin_dir = root / "bin"
            bin_dir.mkdir()
            old = bin_dir / "yt"
            old.symlink_to(root / "old-richmp3")

            change_alias(
                "yt", bin_dir=bin_dir, target=target, termux=True,
                output_fn=lambda _line: None,
            )
            self.assertEqual(old.resolve(), target.resolve())

            regular = bin_dir / "taken"
            regular.write_text("not ours", encoding="utf-8")
            with self.assertRaisesRegex(AliasError, "regular file"):
                change_alias(
                    "taken", bin_dir=bin_dir, target=target, termux=True,
                    output_fn=lambda _line: None,
                )
            self.assertEqual(regular.read_text(encoding="utf-8"), "not ours")

    def test_rejects_unsafe_or_reserved_names(self) -> None:
        for name in ("", "1yt", "yt mp3", "../yt", "python", "ffmpeg", "pkg"):
            with self.subTest(name=name), self.assertRaises(AliasError):
                validate_alias(name)

    def test_rejects_non_termux_platform(self) -> None:
        with self.assertRaisesRegex(AliasError, "only available on Termux"):
            change_alias("yt", termux=False)

    def test_target_must_exist(self) -> None:
        with TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(AliasError, "Could not find"):
                change_alias(
                    "yt",
                    bin_dir=Path(tmp) / "bin",
                    target=Path(tmp) / "missing",
                    termux=True,
                    output_fn=lambda _line: None,
                )


if __name__ == "__main__":
    unittest.main()
