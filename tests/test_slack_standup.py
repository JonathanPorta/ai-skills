"""Exercise the slack-standup helper against isolated, fictional status homes.

These tests guard what a user would notice: a draft with a bare URL or a
misnamed link passing the check, a status saved over another, notes lost or
kept after they were used, a reporting window that skips or repeats a day, and
the shipped examples drifting from the rules they illustrate.
"""

from __future__ import annotations

import json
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
SKILL = ROOT / "skills" / "slack-standup"
SCRIPT = SKILL / "scripts" / "standup.py"

PULL = "https://git.example.com/platform/billing-api/pull/412"
TICKET = "https://jira.example.com/browse/PAY-1203"
PAGE = "https://wiki.example.com/display/PAY/Refund+runbook"
GOOD = f"""*Shipped*
- [PAY-1203]({TICKET}) (Done): refunds retry once ([billing-api#412]({PULL})). Merged 14:20 UTC.
*WIP'd*
- Notes for the retry design are in [Refund runbook]({PAGE}).
*Blocked*
- Sandbox credentials. Waiting on the vendor since Tue 01-06.
*Heads Up*
- Out Friday 01-09.
"""


class StandupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(mkdtemp(prefix="standup-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"

    def run_cli(self, *args, env=None):
        environment = {key: value for key, value in os.environ.items() if key != "SLACK_STANDUP_HOME"}
        environment.update(env or {})
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--home", str(self.home), *args],
            capture_output=True, text=True, timeout=30, env=environment,
        )

    def success(self, *args, **kwargs):
        result = self.run_cli(*args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def rejected(self, *args, pattern=None, status=None):
        result = self.run_cli(*args)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        if status is not None:
            self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        if pattern:
            self.assertRegex(result.stdout + result.stderr, pattern)
        return result

    def draft(self, text, name="status.md"):
        path = self.tmp / name
        path.write_text(text, encoding="utf-8")
        return str(path)

    def configure(self, **settings):
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / "config.json").write_text(json.dumps(settings), encoding="utf-8")

    def lint_fails(self, text, pattern):
        return self.rejected("lint", self.draft(text), pattern=pattern, status=1)

    # ------------------------------------------------------------ the check passes what it should

    def test_a_well_formed_status_passes(self):
        result = self.success("lint", self.draft(GOOD))
        self.assertIn("0 error(s), 0 warning(s)", result.stdout)

    def test_the_shipped_example_status_passes_with_default_settings(self):
        self.success("lint", str(SKILL / "assets" / "example-status.md"))

    def test_the_example_settings_are_the_defaults(self):
        shipped = json.loads((SKILL / "assets" / "config.example.json").read_text(encoding="utf-8"))
        self.configure(**{key: value for key, value in shipped.items() if not key.startswith("_")})
        self.success("lint", str(SKILL / "assets" / "example-status.md"))
        self.assertEqual(shipped["sections"], ["Shipped", "WIP'd", "Blocked", "Heads Up"])

    def test_documented_example_lines_pass_the_check(self):
        """Fenced examples in the skill's own documents must obey the rules they teach."""
        checked = 0
        for name in ("SKILL.md", "README.md", "references/writing-lines.md"):
            blocks = (SKILL / name).read_text(encoding="utf-8").split("```")[1::2]
            for index, block in enumerate(blocks):
                body = block.split("\n", 1)[1] if "\n" in block else ""
                if "- " not in body or "standup.py" in body or "$STANDUP" in body or body.lstrip().startswith("~"):
                    continue
                if not body.lstrip().startswith("*"):
                    body = "*Shipped*\n" + body
                result = self.run_cli("lint", self.draft(body, f"doc-{checked}.md"))
                self.assertEqual(result.returncode, 0, f"{name} block {index}:\n{result.stdout}")
                checked += 1
        self.assertGreaterEqual(checked, 6)

    def test_a_section_with_nothing_to_say_may_be_left_out(self):
        self.success("lint", self.draft("*Shipped*\n- One thing. Merged 09:00 UTC.\n*Heads Up*\n- Out Friday.\n"))

    def test_a_nested_group_is_allowed(self):
        text = f"*Shipped*\n- Dependency updates, all merged:\n    - [billing-api#412]({PULL})\n"
        self.success("lint", self.draft(text))

    def test_a_url_with_parentheses_is_one_link(self):
        url = "https://wiki.example.com/spaces/PAY/pages/42/Hosts+(Generated)"
        self.success("lint", self.draft(f"*Shipped*\n- Published [Hosts (Generated)]({url}).\n"))

    # ------------------------------------------------------------ links

    def test_bare_url_is_rejected(self):
        self.lint_fails(f"*Shipped*\n- Merged {PULL}\n", r"status\.md:2: error: bare URL")

    def test_pull_request_link_must_be_repo_and_number(self):
        self.lint_fails(f"*Shipped*\n- Merged [the retry PR]({PULL}).\n", r"should be 'billing-api#412'")
        self.lint_fails(f"*Shipped*\n- Merged [billing-api#413]({PULL}).\n", r"should be 'billing-api#412'")
        self.lint_fails(f"*Shipped*\n- Merged [platform/billing-api#412]({PULL}).\n", r"should be 'billing-api#412'")

    def test_merge_request_and_issue_links(self):
        merge = "https://gitlab.example.com/platform/ledger/-/merge_requests/91"
        issue = "https://git.example.com/platform/ledger/issues/77"
        self.success("lint", self.draft(f"*Shipped*\n- Merged [ledger!91]({merge}), closes [ledger#77]({issue}).\n"))
        self.lint_fails(f"*Shipped*\n- Merged [ledger#91]({merge}).\n", r"should be 'ledger!91'")

    def test_ticket_link_text_must_be_the_key_it_opens(self):
        self.lint_fails(f"*WIP'd*\n- [the refund ticket]({TICKET}): retry.\n", r"should be 'PAY-1203'")
        self.lint_fails(f"*WIP'd*\n- [PAY-1204]({TICKET}): retry.\n", r"should be 'PAY-1203'")
        self.lint_fails(f"*WIP'd*\n- [PAY-1204]({PAGE}): retry.\n", r"looks like a ticket")

    def test_link_text_that_names_nothing_is_rejected(self):
        for text in ("here", "link", "This PR", PAGE):
            with self.subTest(text=text):
                self.lint_fails(f"*WIP'd*\n- Notes are [{text}]({PAGE}).\n", r"error: link text")

    def test_numbered_text_on_a_page_link_is_rejected(self):
        self.lint_fails(f"*WIP'd*\n- See [billing-api#412]({PAGE}).\n", r"is not one")

    def test_mrkdwn_link_style(self):
        self.configure(link_style="mrkdwn")
        self.success("lint", self.draft(f"*Shipped*\n- Merged <{PULL}|billing-api#412>.\n"))
        self.lint_fails(f"*Shipped*\n- Merged [billing-api#412]({PULL}).\n", r"write every link as <url\|text>")

    # ------------------------------------------------------------ structure

    def test_sections_out_of_order_are_rejected(self):
        self.lint_fails("*Blocked*\n- Waiting on the vendor.\n*Shipped*\n- One thing.\n", r"'Shipped' must come before 'Blocked'")

    def test_repeated_and_empty_sections_are_rejected(self):
        self.lint_fails("*Shipped*\n- A.\n*Shipped*\n- B.\n", r"appears twice")
        self.lint_fails("*Shipped*\n*Heads Up*\n- Out Friday.\n", r"status\.md:1: error: section 'Shipped' is empty")

    def test_unknown_heading_and_wrong_heading_form_are_rejected(self):
        self.lint_fails("*Done*\n- A.\n", r"not a known section heading")
        self.lint_fails("**Shipped**\n- A.\n", r"heading must be written as \*Shipped\*")
        self.lint_fails("Shipped\n- A.\n", r"heading must be written as \*Shipped\*")

    def test_bullets_need_a_section_and_sound_nesting(self):
        self.lint_fails("- A.\n", r"bullet before the first section heading")
        self.lint_fails("*Shipped*\n    - A.\n", r"nested bullet with no bullet above it")
        self.lint_fails("*Shipped*\n- A.\n  - B.\n", r"four spaces")
        self.lint_fails("*Shipped*\n- A.\n  continued text\n", r"keep each item on one line")
        self.lint_fails("*Shipped*\n- \n", r"empty bullet")

    def test_a_draft_with_no_section_is_rejected(self):
        self.lint_fails("\n\n", r"no section found")

    def test_banned_phrase_is_rejected_whatever_its_case(self):
        self.configure(banned_phrases=["ready to merge"])
        self.lint_fails("*WIP'd*\n- Approved and Ready To Merge.\n", r"banned phrase 'ready to merge'")

    def test_limits_warn_and_strict_turns_warnings_into_failure(self):
        self.configure(max_bullets=2, max_line_length=40)
        text = "*Shipped*\n- A.\n- B.\n- C is a line that reads a good deal longer than forty characters.\n"
        path = self.draft(text)
        result = self.success("lint", path)
        self.assertRegex(result.stdout, r"warning: 3 items \(limit 2\)")
        self.assertRegex(result.stdout, r"status\.md:4: warning: line reads as")
        self.rejected("lint", "--strict", path, status=1)

    def test_line_length_counts_a_link_by_its_text(self):
        self.configure(max_line_length=60)
        result = self.success("lint", self.draft(f"*Shipped*\n- Merged [billing-api#412]({PULL}).\n"))
        self.assertIn("0 warning(s)", result.stdout)

    # ------------------------------------------------------------ settings

    def test_renamed_and_extra_sections(self):
        self.configure(sections=["Done", "Doing"], extra_sections=["Migration"], heading_style="plain")
        self.success("lint", self.draft("Done\n- A.\nDoing\n- B.\nMigration: 75 of 76 up\n- One host is over its limit.\n"))
        self.lint_fails("Migration: 75 of 76 up\n- One host.\n", r"no section found")
        self.lint_fails("Done\n- A.\nMigration\n- X.\nDoing\n- B.\n", r"'Doing' must come before 'Migration'")

    def test_bold_markdown_headings(self):
        self.configure(heading_style="bold-markdown")
        self.success("lint", self.draft("**Shipped**\n- A.\n"))
        self.lint_fails("*Shipped*\n- A.\n", r"heading must be written as \*\*Shipped\*\*")

    def test_bad_settings_are_reported_without_a_traceback(self):
        cases = (
            ({"sectoins": ["A"]}, r"unknown setting 'sectoins'"),
            ({"sections": []}, r"'sections' must not be empty"),
            ({"heading_style": "loud"}, r"'heading_style' must be one of"),
            ({"workdays": [0]}, r"ISO weekday numbers"),
            ({"max_bullets": 0}, r"'max_bullets' must be a whole number"),
            ({"ticket_pattern": "["}, r"not a valid pattern"),
            ({"sections": ["A"], "extra_sections": ["A"]}, r"in both"),
        )
        for settings, pattern in cases:
            with self.subTest(settings=settings):
                self.configure(**settings)
                self.rejected("lint", self.draft(GOOD), pattern=pattern, status=2)

    def test_home_comes_from_the_environment_when_not_given(self):
        other = self.tmp / "elsewhere"
        environment = {key: value for key, value in os.environ.items()}
        environment["SLACK_STANDUP_HOME"] = str(other)
        result = subprocess.run([sys.executable, str(SCRIPT), "profile"], capture_output=True, text=True, timeout=30, env=environment)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"profile={other / 'profile.md'}", result.stdout)

    # ------------------------------------------------------------ home, profile, notes, history

    def test_init_creates_examples_once_and_keeps_edits(self):
        first = self.success("init")
        self.assertIn("created", first.stdout)
        profile = self.home / "profile.md"
        profile.write_text("mine\n", encoding="utf-8")
        second = self.success("init")
        self.assertNotIn("created", second.stdout)
        self.assertEqual(profile.read_text(encoding="utf-8"), "mine\n")
        self.success("lint", self.draft(GOOD))

    def test_profile_can_live_outside_the_home(self):
        notes = self.tmp / "notes"
        notes.mkdir()
        self.configure(profile=str(notes / "Slack Status.md"))
        self.assertIn("exists=no", self.success("profile").stdout)
        self.success("init")
        result = self.success("profile")
        self.assertIn(f"profile={notes / 'Slack Status.md'}", result.stdout)
        self.assertIn("exists=yes", result.stdout)
        self.assertFalse((self.home / "profile.md").exists())

    def test_init_refuses_a_profile_folder_that_does_not_exist(self):
        self.configure(profile=str(self.tmp / "missing" / "profile.md"))
        self.rejected("init", pattern=r"its folder does not exist", status=2)

    def test_window_without_history_starts_at_the_previous_working_day(self):
        monday = self.success("window", "--now", "2026-01-05T15:00:00Z").stdout
        self.assertIn("since=2026-01-02T00:00:00Z", monday)          # Friday, across the weekend
        self.assertIn("basis=previous-workday", monday)
        self.assertIn("workdays_covered=1", monday)
        self.assertIn("last=\n", monday)

    def test_window_follows_custom_workdays(self):
        self.configure(workdays=[7, 1, 2, 3, 4])
        self.assertIn("since=2026-01-04T00:00:00Z", self.success("window", "--now", "2026-01-05T15:00:00Z").stdout)

    def test_window_starts_where_the_last_status_was_saved(self):
        path = self.draft(GOOD)
        self.success("save", path, "--now", "2026-01-02T22:10:00Z")
        window = self.success("window", "--now", "2026-01-07T15:00:00Z").stdout
        self.assertIn("since=2026-01-02T22:10:00Z", window)
        self.assertIn("basis=last-status", window)
        self.assertIn("workdays_covered=3", window)
        self.assertIn(f"last={self.home / 'history' / '2026-01-02.md'}", window)
        self.assertEqual(self.success("last").stdout, GOOD)

    def test_save_refuses_a_bad_draft_and_a_second_status_for_the_day(self):
        self.rejected("save", self.draft(f"*Shipped*\n- {PULL}\n"), pattern=r"not saved", status=1)
        self.assertFalse((self.home / "history").exists())
        path = self.draft(GOOD)
        self.success("save", path, "--now", "2026-01-05T22:00:00Z")
        self.rejected("save", path, "--now", "2026-01-05T23:00:00Z", pattern=r"already exists", status=2)
        changed = self.draft(GOOD + "- Late addition.\n", "late.md")
        self.success("save", changed, "--replace", "--now", "2026-01-05T23:00:00Z")
        log = json.loads((self.home / "history" / "log.json").read_text(encoding="utf-8"))
        self.assertEqual(log, [{"date": "2026-01-05", "saved_at": "2026-01-05T23:00:00Z"}])
        self.assertIn("Late addition", self.success("last").stdout)

    def test_notes_wait_in_the_inbox_until_a_status_uses_them(self):
        self.assertEqual(self.success("inbox").stdout, "")
        self.success("note", "baked", "cookies", "--now", "2026-01-05T10:00:00Z")
        result = self.success("note", "found a bug in  retries", "--now", "2026-01-05T11:00:00Z")
        self.assertIn("2 waiting", result.stdout)
        self.assertEqual([line for _, line in self.notes()], ["- 2026-01-05 baked cookies", "- 2026-01-05 found a bug in retries"])
        self.rejected("save", self.draft("*Done*\n- A.\n"), "--notes", "all", status=1)
        self.assertEqual(len(self.notes()), 2)                              # a failed save keeps the notes
        self.success("save", self.draft(GOOD), "--notes", "all", "--now", "2026-01-05T22:00:00Z")
        self.assertEqual(self.success("inbox").stdout, "")
        used = (self.home / "history" / "2026-01-05.inbox.md").read_text(encoding="utf-8")
        self.assertIn("baked cookies", used)
        self.rejected("note", "  ", pattern=r"needs some text", status=2)

    def notes(self):
        return [tuple(line.split("\t", 1)) for line in self.success("inbox").stdout.splitlines()]

    def test_save_files_only_the_notes_the_status_used(self):
        self.success("note", "baked cookies", "--now", "2026-01-05T10:00:00Z")
        self.success("note", "found a bug in retries", "--now", "2026-01-05T11:00:00Z")
        (cookies, _), (bug, _) = self.notes()
        self.assertRegex(cookies, r"^[0-9a-f]{6}$")
        self.assertNotEqual(cookies, bug)
        good = self.draft(GOOD)
        self.rejected("save", good, "--now", "2026-01-05T22:00:00Z", pattern=r"2 note\(s\) are waiting", status=2)
        self.rejected("save", good, "--notes", "nope00", pattern=r"no waiting note with id nope00", status=2)
        self.assertFalse((self.home / "history").exists())                   # nothing is written until the notes are settled
        self.success("note", "added after the draft was written", "--now", "2026-01-05T12:00:00Z")
        result = self.success("save", good, "--notes", cookies, "--now", "2026-01-05T22:00:00Z")
        self.assertIn("notes=1 used, 2 still waiting", result.stdout)
        self.assertEqual([line for _, line in self.notes()],
                         ["- 2026-01-05 found a bug in retries", "- 2026-01-05 added after the draft was written"])
        self.assertEqual(self.notes()[0][0], bug)                            # an id holds as other notes go
        archive = self.home / "history" / "2026-01-05.inbox.md"
        self.assertEqual(archive.read_text(encoding="utf-8"), "- 2026-01-05 baked cookies\n")
        self.success("save", good, "--replace", "--notes", "none", "--now", "2026-01-05T23:00:00Z")
        self.assertEqual(len(self.notes()), 2)
        self.success("save", good, "--replace", "--notes", "all", "--now", "2026-01-05T23:30:00Z")
        self.assertEqual(self.notes(), [])
        self.assertEqual(len(archive.read_text(encoding="utf-8").splitlines()), 3)
        self.success("save", good, "--replace", "--now", "2026-01-05T23:45:00Z")   # nothing waiting, nothing to say

    def test_the_status_home_is_private_whichever_command_creates_it(self):
        def run_with_open_umask(home, *args):
            environment = {key: value for key, value in os.environ.items() if key != "SLACK_STANDUP_HOME"}
            result = subprocess.run([sys.executable, str(SCRIPT), "--home", str(home), *args],
                                    capture_output=True, text=True, timeout=30, env=environment, umask=0o022)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        mode = lambda path: path.stat().st_mode & 0o777
        noted = self.tmp / "noted"
        run_with_open_umask(noted, "note", "baked cookies")
        self.assertEqual((mode(noted), mode(noted / "inbox.md")), (0o700, 0o600))
        saved = self.tmp / "saved"
        run_with_open_umask(saved, "save", self.draft(GOOD), "--now", "2026-01-05T22:00:00Z")
        self.assertEqual((mode(saved), mode(saved / "history"), mode(saved / "history" / "2026-01-05.md"), mode(saved / "history" / "log.json")),
                         (0o700, 0o700, 0o600, 0o600))
        started = self.tmp / "started"
        run_with_open_umask(started, "init")
        self.assertEqual((mode(started), mode(started / "history")), (0o700, 0o700))
        outside = self.tmp / "notes"                                        # a profile kept outside the home, in a folder others can enter
        outside.mkdir(mode=0o755)
        outside.chmod(0o755)
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "config.json").write_text(json.dumps({"profile": str(outside / "Status.md")}), encoding="utf-8")
        run_with_open_umask(elsewhere, "init")
        self.assertEqual((mode(outside / "Status.md"), mode(outside)), (0o600, 0o755))
        theirs = self.tmp / "theirs"
        theirs.mkdir(mode=0o755)
        theirs.chmod(0o755)
        run_with_open_umask(theirs, "note", "baked cookies")
        self.assertEqual(mode(theirs), 0o755)                                # an existing folder is left as its owner set it

    def test_last_without_history_fails_plainly(self):
        self.rejected("last", pattern=r"no saved status yet", status=1)

    # ------------------------------------------------------------ handing the draft over

    def test_copy_command_is_printed_and_never_run(self):
        tools = self.tmp / "bin"
        tools.mkdir()
        ran = self.tmp / "clipboard-was-used"
        fake = tools / "pbcopy"
        fake.write_text(f"#!/bin/sh\ntouch '{ran}'\n", encoding="utf-8")
        fake.chmod(0o755)
        path = self.draft(GOOD, "my status.md")
        result = self.success("copy-command", path, env={"PATH": f"{tools}{os.pathsep}/usr/bin{os.pathsep}/bin"})
        self.assertEqual(result.stdout.strip(), f"cat '{Path(path).resolve()}' | pbcopy")
        self.assertFalse(ran.exists())

    def test_copy_command_without_a_clipboard_tool_gives_the_path(self):
        empty = self.tmp / "empty-bin"
        empty.mkdir()
        path = self.draft(GOOD)
        result = self.run_cli("copy-command", path, env={"PATH": str(empty)})
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn(str(Path(path).resolve()), result.stderr)
        self.rejected("copy-command", str(self.tmp / "missing.md"), pattern=r"is not a file", status=2)

    # ------------------------------------------------------------ the skill stays generic

    def test_no_private_or_personal_detail_in_the_published_skill(self):
        allowed_hosts = ("example.com", "github.com/JonathanPorta", "open-design.ai")
        for path in sorted(SKILL.rglob("*")):
            if not path.is_file() or path.suffix == ".svg":
                continue
            text = path.read_text(encoding="utf-8")
            for host in set(__import__("re").findall(r"https?://([^\s/)\"'|>]+(?:/[A-Za-z]+)?)", text)):
                self.assertTrue(any(ok in host for ok in allowed_hosts), f"{path.name} names {host}")


if __name__ == "__main__":
    unittest.main()
