"""Exercise the oneoff helper in isolated homes.

These tests guard what a user would notice: a draft landing somewhere other than
the scratch directory they configured, a draft overwriting another, a path that
breaks the copy command, and the clipboard being used without their say.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

try:
    from tests._fixtures import mkdtemp
except ImportError:
    from _fixtures import mkdtemp


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "oneoff" / "scripts" / "oneoff.py"


class OneoffTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(mkdtemp(prefix="oneoff-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.settings = self.home / ".ai-scratch"

    def run_cli(self, *args, env=None):
        environment = {key: value for key, value in os.environ.items()
                       if key not in ("AI_SCRATCH_ROOT", "AI_SCRATCH_CONFIG_DIR")}
        environment["HOME"] = str(self.home)
        environment.update(env or {})
        return subprocess.run([sys.executable, str(SCRIPT), *args],
                              capture_output=True, text=True, timeout=30, env=environment)

    def success(self, *args, **kwargs):
        result = self.run_cli(*args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def rejected(self, *args, pattern=None, env=None):
        result = self.run_cli(*args, env=env)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        if pattern:
            self.assertRegex(result.stderr, pattern)
        return result

    def configure(self, text):
        self.settings.mkdir(exist_ok=True)
        (self.settings / "config").write_text(text, encoding="utf-8")

    # ------------------------------------------------------------ where a draft goes

    def test_without_any_setting_the_shared_default_is_used_and_nothing_is_created(self):
        result = self.success("root")
        self.assertIn("root=/tmp/ai-scratch\n", result.stdout)
        self.assertIn("source=built-in default", result.stdout)

    def test_the_ai_scratch_settings_file_decides(self):
        scratch = self.tmp / "my scratch"
        self.configure(f"# where agent work goes\nAI_SCRATCH_IDLE_DAYS = 7\nAI_SCRATCH_ROOT = {scratch}\n")
        result = self.success("root")
        self.assertIn(f"root={scratch}\n", result.stdout)
        self.assertIn("source=ai-scratch config", result.stdout)
        self.assertIn("exists=no", result.stdout)
        self.assertFalse(scratch.exists())

    def test_the_last_assignment_in_the_settings_file_wins_and_tilde_expands(self):
        self.configure("AI_SCRATCH_ROOT = /somewhere/old\nAI_SCRATCH_ROOT=~/scratch\n")
        self.assertIn(f"root={self.home / 'scratch'}\n", self.success("root").stdout)

    def test_settings_directory_can_be_moved(self):
        elsewhere = self.tmp / "settings"
        elsewhere.mkdir()
        (elsewhere / "config").write_text(f"AI_SCRATCH_ROOT = {self.tmp / 'moved'}\n", encoding="utf-8")
        result = self.success("root", env={"AI_SCRATCH_CONFIG_DIR": str(elsewhere)})
        self.assertIn(f"root={self.tmp / 'moved'}\n", result.stdout)

    def test_environment_beats_the_file_and_an_explicit_root_beats_both(self):
        self.configure(f"AI_SCRATCH_ROOT = {self.tmp / 'from-file'}\n")
        env = {"AI_SCRATCH_ROOT": str(self.tmp / "from-env")}
        from_env = self.success("root", env=env).stdout
        self.assertIn(f"root={self.tmp / 'from-env'}\n", from_env)
        self.assertIn("source=environment", from_env)
        explicit = self.success("root", "--root", str(self.tmp / "explicit"), env=env).stdout
        self.assertIn(f"root={self.tmp / 'explicit'}\n", explicit)
        self.assertIn("source=--root", explicit)

    def test_directories_too_broad_for_drafts_are_refused(self):
        for broad in ("/", "/tmp", str(self.home)):
            with self.subTest(root=broad):
                self.rejected("path", "--slug", "note", "--root", broad, pattern=r"too broad")
        self.rejected("root", "--root", "relative/dir", pattern=r"absolute path")
        not_a_directory = self.tmp / "file"
        not_a_directory.write_text("x", encoding="utf-8")
        self.rejected("root", "--root", str(not_a_directory), pattern=r"not a directory")

    # ------------------------------------------------------------ the file

    def test_path_names_the_draft_and_creates_the_directory(self):
        scratch = self.tmp / "scratch" / "nested"
        self.configure(f"AI_SCRATCH_ROOT = {scratch}\n")
        result = self.success("path", "--slug", "slack-deploy-window", "--epoch", "1767625200")
        self.assertEqual(result.stdout.strip(), str(scratch / "oneoff-slack-deploy-window-1767625200.txt"))
        self.assertTrue(scratch.is_dir())
        self.assertEqual([entry.name for entry in scratch.iterdir()], [".oneoff-claims"])   # the name is reserved, the draft is not written

    def test_extension_is_used_and_a_taken_name_is_never_reused(self):
        scratch = self.tmp / "scratch"
        args = ("path", "--slug", "pr-desc", "--ext", "md", "--root", str(scratch), "--epoch", "1767625200")
        first = Path(self.success(*args).stdout.strip())
        self.assertEqual(first.name, "oneoff-pr-desc-1767625200.md")
        first.write_text("draft one", encoding="utf-8")
        second = Path(self.success(*args).stdout.strip())
        self.assertEqual(second.name, "oneoff-pr-desc-1767625200-2.md")
        second.write_text("draft two", encoding="utf-8")
        self.assertEqual(Path(self.success(*args).stdout.strip()).name, "oneoff-pr-desc-1767625200-3.md")
        self.assertEqual(first.read_text(encoding="utf-8"), "draft one")

    def test_a_name_handed_out_is_not_handed_out_again_before_it_is_written(self):
        scratch = self.tmp / "scratch"
        args = ("path", "--slug", "same-topic", "--root", str(scratch), "--epoch", "123")
        first = Path(self.success(*args).stdout.strip())
        second = Path(self.success(*args).stdout.strip())                 # nothing written yet
        self.assertEqual((first.name, second.name), ("oneoff-same-topic-123.txt", "oneoff-same-topic-123-2.txt"))
        first.write_text("first draft", encoding="utf-8")
        second.write_text("second draft", encoding="utf-8")
        self.assertEqual((first.read_text(encoding="utf-8"), second.read_text(encoding="utf-8")), ("first draft", "second draft"))
        third = Path(self.success(*args).stdout.strip())
        self.assertEqual(third.name, "oneoff-same-topic-123-3.txt")
        self.assertEqual([entry.name for entry in (scratch / ".oneoff-claims").iterdir()], [third.name])   # written drafts guard themselves

    def test_sessions_asking_at_the_same_moment_get_different_names(self):
        scratch = self.tmp / "scratch"
        environment = {key: value for key, value in os.environ.items() if key not in ("AI_SCRATCH_ROOT", "AI_SCRATCH_CONFIG_DIR")}
        environment["HOME"] = str(self.home)
        command = [sys.executable, str(SCRIPT), "path", "--slug", "race", "--root", str(scratch), "--epoch", "123"]
        running = [subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment) for _ in range(12)]
        names = []
        for process in running:
            out, err = process.communicate(timeout=60)
            self.assertEqual(process.returncode, 0, err)
            names.append(out.strip())
        self.assertEqual(len(set(names)), 12, names)

    def test_a_claim_nobody_used_is_forgotten_after_a_day(self):
        scratch = self.tmp / "scratch"
        args = ("path", "--slug", "abandoned", "--root", str(scratch), "--epoch", "123")
        first = Path(self.success(*args).stdout.strip())
        marker_file = scratch / ".oneoff-claims" / first.name
        old = marker_file.stat().st_mtime - 2 * 24 * 60 * 60
        os.utime(marker_file, (old, old))
        self.assertEqual(Path(self.success(*args).stdout.strip()), first)

    def test_slug_and_extension_cannot_escape_the_directory(self):
        scratch = str(self.tmp / "scratch")
        for slug in ("../up", "Has Spaces", "a/b", "", "trailing-", "x" * 61):
            with self.subTest(slug=slug):
                self.rejected("path", "--slug", slug, "--root", scratch, pattern=r"--slug must be")
        for ext in ("../x", "t x", "", "toolongext", ".md"):
            with self.subTest(ext=ext):
                self.rejected("path", "--slug", "note", "--ext", ext, "--root", scratch, pattern=r"--ext must be")

    # ------------------------------------------------------------ the copy command

    def test_copy_command_is_printed_quoted_and_never_run(self):
        tools = self.tmp / "bin"
        tools.mkdir()
        ran = self.tmp / "clipboard-was-used"
        fake = tools / "pbcopy"
        fake.write_text(f"#!/bin/sh\ntouch '{ran}'\n", encoding="utf-8")
        fake.chmod(0o755)
        draft = self.tmp / "my scratch" / "oneoff-note-1.txt"
        draft.parent.mkdir()
        draft.write_text("hello", encoding="utf-8")
        result = self.success("copy-command", str(draft), env={"PATH": f"{tools}{os.pathsep}/usr/bin{os.pathsep}/bin"})
        self.assertEqual(result.stdout.strip(), f"cat '{draft.resolve()}' | pbcopy")
        self.assertFalse(ran.exists())

    def test_copy_command_prefers_the_first_tool_present(self):
        tools = self.tmp / "bin"
        tools.mkdir()
        for name in ("xclip", "wl-copy"):
            (tools / name).write_text("#!/bin/sh\n", encoding="utf-8")
            (tools / name).chmod(0o755)
        draft = self.tmp / "d.txt"
        draft.write_text("x", encoding="utf-8")
        result = self.success("copy-command", str(draft), env={"PATH": str(tools)})
        self.assertTrue(result.stdout.strip().endswith("| wl-copy"))
        (tools / "wl-copy").unlink()
        result = self.success("copy-command", str(draft), env={"PATH": str(tools)})
        self.assertTrue(result.stdout.strip().endswith("| xclip -selection clipboard"))

    def test_without_a_clipboard_tool_the_path_is_given_instead(self):
        empty = self.tmp / "empty-bin"
        empty.mkdir()
        draft = self.tmp / "d.txt"
        draft.write_text("x", encoding="utf-8")
        result = self.run_cli("copy-command", str(draft), env={"PATH": str(empty)})
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn(str(draft.resolve()), result.stderr)
        self.rejected("copy-command", str(self.tmp / "missing.txt"), pattern=r"is not a file")


if __name__ == "__main__":
    unittest.main()
