"""Exercise the slack-standup helper against isolated, fictional status homes.

These tests guard what a user would notice: a draft with a bare URL or a
misnamed link passing the check, a status saved over another, notes lost or
kept after they were used, a reporting window that skips or repeats a day, and
the shipped examples drifting from the rules they illustrate.
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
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
- [PAY-1203]({TICKET}) (Done): refunds retry once ([billing-api#412]({PULL})). Merged, live on 14 hosts.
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
        self.assertEqual(log, [{"date": "2026-01-05", "saved_at": "2026-01-05T23:00:00Z", "theme": None, "roll": None, "occasion": None,
                                "sections": {"Shipped": 1, "WIP'd": 1, "Blocked": 1, "Heads Up": 2}, "shipped": 1, "blocked": 1}])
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

    # ------------------------------------------------------------ times

    def times_lint(self, line, **settings):
        if settings:
            self.configure(times=settings)
        return self.run_cli("lint", self.draft(f"*Shipped*\n- {line}\n")).stdout

    def test_default_config_carries_times(self):
        shipped = json.loads((SKILL / "assets" / "config.example.json").read_text(encoding="utf-8"))
        self.assertEqual({k: v for k, v in shipped["times"].items() if k[0] != "_"}, {"show": "when-needed", "zone": "local"})
        out = dict(line.split("=", 1) for line in self.success("window").stdout.splitlines())      # no config.json: the defaults
        self.assertEqual(out["times_show"], "when-needed")

    def test_window_prints_the_zone_facts_and_keeps_utc_bounds(self):
        out = dict(line.split("=", 1) for line in self.success("window", "--now", "2026-01-05T23:30:45Z").stdout.splitlines())
        self.assertEqual(out["until"], "2026-01-05T23:30:45Z")
        self.assertEqual(out["times_show"], "when-needed")
        self.assertTrue(out["times_zone"])
        self.assertRegex(out["now_local"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d$")
        self.configure(times={"zone": "America/Los_Angeles", "show": "always"})
        out = dict(line.split("=", 1) for line in self.success("window", "--now", "2026-01-05T23:30:45Z").stdout.splitlines())
        self.assertEqual((out["times_show"], out["times_zone"], out["now_local"]), ("always", "America/Los_Angeles", "2026-01-05T15:30"))
        self.configure(times={"zone": "UTC"})
        out = dict(line.split("=", 1) for line in self.success("window", "--now", "2026-01-05T23:30:45Z").stdout.splitlines())
        self.assertEqual((out["times_zone"], out["now_local"]), ("UTC", "2026-01-05T23:30"))

    def test_lint_warns_on_clock_times_by_default(self):
        for line in ("Merged 14:20 UTC.", "Merged at 2:20 PM.", "Merged 2026-01-05T15:00:00Z.", "Out until 09:30."):
            out = self.times_lint(line)
            self.assertRegex(out, r"status\.md:2: warning: clock time '[^']+'; a time belongs in the status only when the reader needs it", line)
            self.assertIn("0 error(s), 1 warning(s)", out, line)

    def test_lint_does_not_warn_when_times_are_always_shown(self):
        self.assertIn("0 error(s), 0 warning(s)", self.times_lint("Merged 14:20 UTC.", show="always"))

    def test_lint_leaves_other_numbers_alone(self):
        for line in (
            "Merged after the freeze lifts at 4pm, or this morning.",
            "Done: 3 of 21 hosts, out Tue 12-08, back 12-11.",
            "[PAY-1203](https://jira.example.com/browse/PAY-1203) (Done): bumped to v1.20.3 ([billing-api#412](https://git.example.com/platform/billing-api/pull/412)).",
            "See [the runbook](https://wiki.example.com/at/14:20/page) for more.",
            "The cron `*/5 14:20` is unchanged.",
        ):
            self.assertIn("0 error(s), 0 warning(s)", self.times_lint(line), line)

    def test_unknown_zone_or_show_is_rejected(self):
        self.configure(times={"zone": "Mars/Olympus"})
        self.rejected("lint", self.draft(GOOD), pattern=r"times 'zone' 'Mars/Olympus' is not a known zone", status=2)
        self.configure(times={"show": "sometimes"})
        self.rejected("lint", self.draft(GOOD), pattern=r"times 'show' must be one of", status=2)
        self.configure()
        fragment = self.draft('{"times": {"zone": "Nowhere/Land"}}', "fragment.json")
        self.rejected("configure", "--merge", fragment, pattern=r"not a known zone", status=2)
        self.assertFalse((self.home / "config.json").exists() and "Nowhere" in (self.home / "config.json").read_text())
        self.success("configure", "--merge", self.draft('{"times": {"zone": "Europe/Berlin"}}', "ok.json"))

    # ------------------------------------------------------------ emoji

    def headings(self, *args):
        out = self.success("headings", *args).stdout.splitlines()
        facts = dict(line.split("=", 1) for line in out if "\t" not in line)
        lines = dict(line.split("\t", 1) for line in out if "\t" in line)
        return facts, lines

    def status_from(self, lines):
        return "".join(f"{line}\n- One thing.\n" for line in lines.values())

    def test_emoji_are_off_unless_asked_for(self):
        facts, lines = self.headings()
        self.assertEqual(facts["emoji"], "no")
        self.assertEqual(list(lines.values()), ["*Shipped*", "*WIP'd*", "*Blocked*", "*Heads Up*"])
        self.lint_fails(":rocket: *Shipped*\n- A.\n", r"emoji are switched off")

    def test_always_puts_a_listed_emoji_on_every_heading_and_the_result_passes(self):
        self.configure(emoji={"mode": "always"})
        facts, lines = self.headings("--seed", "any")
        self.assertEqual(facts["emoji"], "yes")
        shipped = [":rocket:", ":ship:", ":white_check_mark:", ":tada:"]
        self.assertIn(lines["Shipped"], [f"{emoji} *Shipped*" for emoji in shipped])
        for label, line in lines.items():
            self.assertRegex(line, r"^:[a-z_]+: \*" + label.replace("'", "'") + r"\*$")
        self.success("lint", self.draft(self.status_from(lines)))
        self.lint_fails("*Shipped*\n- A.\n", r"emoji are set to always")

    def test_sometimes_follows_the_chance(self):
        self.configure(emoji={"mode": "sometimes", "chance": 0})
        self.assertEqual({self.headings("--seed", str(n))[0]["emoji"] for n in range(8)}, {"no"})
        self.configure(emoji={"mode": "sometimes", "chance": 100})
        self.assertEqual({self.headings("--seed", str(n))[0]["emoji"] for n in range(8)}, {"yes"})
        self.configure(emoji={"mode": "sometimes", "chance": 50})
        self.assertEqual({self.headings("--seed", str(n))[0]["emoji"] for n in range(24)}, {"yes", "no"})
        self.success("lint", self.draft("*Shipped*\n- A.\n"))                  # either outcome is a valid status
        self.success("lint", self.draft(":rocket: *Shipped*\n- A.\n"))

    def test_the_draw_holds_for_the_day_and_a_seed_reproduces_it(self):
        self.configure(emoji={"mode": "sometimes", "chance": 50})
        morning = self.headings("--now", "2026-01-05T09:00:00Z")
        evening = self.headings("--now", "2026-01-05T23:00:00Z")
        self.assertEqual(morning, evening)
        self.assertEqual(morning[0]["seed"], "2026-01-05")
        days = {self.headings("--now", f"2026-01-{day:02d}T09:00:00Z")[0]["emoji"] for day in range(5, 29)}
        self.assertEqual(days, {"yes", "no"})
        rerolled = self.headings("--reroll")
        self.assertRegex(rerolled[0]["seed"], r"^[0-9a-f]{8}$")
        self.assertEqual(self.headings("--seed", rerolled[0]["seed"]), rerolled)

    def test_pick_first_position_after_and_own_lists(self):
        self.configure(emoji={"mode": "always", "pick": "first", "position": "after",
                              "sections": {"Shipped": ["\U0001F6A2", ":tada:"]}, "pool": [":sparkles:"]})
        _, lines = self.headings()
        self.assertEqual(lines["Shipped"], "*Shipped* \U0001F6A2")
        self.assertEqual(lines["Blocked"], "*Blocked* :sparkles:")
        self.success("lint", self.draft(self.status_from(lines)))
        self.lint_fails(self.status_from(lines).replace("*Blocked* :sparkles:", ":sparkles: *Blocked*"), r"the emoji goes after the heading")

    def test_heading_emoji_must_come_from_the_lists_and_be_all_or_none(self):
        self.configure(emoji={"mode": "sometimes"})
        self.lint_fails(":unicorn: *Shipped*\n- A.\n", r"emoji :unicorn: is not in the list for 'Shipped'")
        self.lint_fails(":eyes: *Shipped*\n- A.\n", r"not in the list for 'Shipped'")
        self.lint_fails(":rocket: *Shipped*\n- A.\n*Blocked*\n- B.\n", r"on every heading or on none")
        self.lint_fails(":rocket: *Shipped* :tada:\n- A.\n", r"one emoji per heading")

    def test_an_extra_section_can_carry_an_emoji_and_text(self):
        self.configure(extra_sections=["Migration"],
                       emoji={"mode": "always", "sections": {"Migration": [":bar_chart:"]}, "pool": [":sparkles:"]})
        _, lines = self.headings()
        self.assertEqual(lines["Migration"], ":bar_chart: *Migration*")
        text = f"{lines['Shipped']}\n- A.\n{lines['Migration']}: 75 of 76 up\n- One host is over its limit.\n"
        self.success("lint", self.draft(text))

    def test_renamed_sections_fall_back_to_the_pool(self):
        self.configure(sections=["Done", "Doing"], emoji={"mode": "always", "pool": [":sparkles:"]})
        _, lines = self.headings()
        self.assertEqual(lines, {"Done": ":sparkles: *Done*", "Doing": ":sparkles: *Doing*"})

    def test_bad_emoji_settings_are_reported_without_a_traceback(self):
        cases = (
            ({"mode": "loud"}, r"emoji 'mode' must be one of"),
            ({"chance": 101}, r"from 0 to 100"),
            ({"chance": True}, r"from 0 to 100"),
            ({"position": "middle"}, r"must be before or after"),
            ({"pick": "best"}, r"must be random or first"),
            ({"colour": "blue"}, r"unknown emoji setting 'colour'"),
            ({"pool": ["rocket"]}, r"each a :shortcode: or the emoji character"),
            ({"sections": {"Shipped": []}}, r"each a :shortcode:"),
            ({"sections": {"Done": [":tada:"]}}, r"'Done', which is not a section heading"),
            ({"mode": "always", "sections": {}, "pool": []}, r"none to choose from for 'Shipped'"),
        )
        for settings, pattern in cases:
            with self.subTest(settings=settings):
                self.configure(emoji=settings)
                self.rejected("headings", pattern=pattern, status=2)
        self.configure(emoji="yes")
        self.rejected("headings", pattern=r"'emoji' must be an object", status=2)

    # ------------------------------------------------------------ themes and dice

    def facts(self, *args):
        out = self.success(*args).stdout.splitlines()
        return dict(line.split("=", 1) for line in out if "=" in line and "\t" not in line and not line.startswith(("==", "-")))

    def themed(self, theme, *extra):
        out = self.success("headings", "--theme", theme, "--seed", "fixed", *extra).stdout.splitlines()
        return dict(line.split("\t", 1) for line in out if "\t" in line)

    def test_the_die_has_a_theme_on_every_face(self):
        listing = [line.split("\t") for line in self.success("theme").stdout.splitlines()]
        faces = []
        for _, where, _ in listing:
            low, _, high = where.partition("-")
            faces += list(range(int(low), int(high or low) + 1))
        self.assertEqual(sorted(faces), list(range(1, 21)))
        self.assertEqual(listing[0][0], "bureaucrat")
        self.assertEqual(listing[-1][:2], ["dungeon-master", "20"])

    def test_every_built_in_theme_gives_a_brief_and_headings_that_pass(self):
        for theme, _, _ in (line.split("\t") for line in self.success("theme").stdout.splitlines()):
            with self.subTest(theme=theme):
                brief = self.success("theme", theme, "--seed", "fixed").stdout
                self.assertIn("== voice\n", brief)
                self.assertIn("== rules that hold in every theme", brief)
                lines = self.themed(theme)
                self.assertEqual(list(lines), ["Shipped", "WIP'd", "Blocked", "Heads Up"])
                draft = self.draft(self.status_from(lines), f"{theme}.md")
                self.success("lint", draft, "--theme", theme)

    def test_a_roll_is_reproducible_and_shows_its_working(self):
        path = self.draft(GOOD)                                   # one item in Shipped, one in Blocked
        first = self.facts("roll", path, "--seed", "s6")
        self.assertEqual(first, self.facts("roll", path, "--seed", "s6"))
        self.assertEqual((first["rolls"], first["modifier"], first["total"], first["theme"]), ("5", "1", "6", "nature"))
        self.assertEqual(first["advantage"], "no")
        self.assertEqual(first["say"], "Rolled 1d20: 5, +1 for 1 in Shipped = 6. Nature documentary.")
        self.assertRegex(self.facts("roll", path)["seed"], r"^[0-9a-f]{16}$")

    def test_the_bonus_is_capped_and_never_reaches_a_special_face(self):
        many = "*Shipped*\n" + "- A thing. Merged.\n" * 6 + "*Blocked*\n- Waiting on the vendor.\n"
        rolled = self.facts("roll", self.draft(many), "--seed", "s1")
        self.assertEqual((rolled["natural"], rolled["modifier"], rolled["total"], rolled["theme"]), ("19", "3", "19", "trailer"))
        low = self.facts("roll", self.draft(many), "--seed", "s5")
        self.assertEqual((low["natural"], low["total"], low["theme"]), ("2", "5", "noir"))

    def test_nothing_blocked_rolls_with_advantage(self):
        rolled = self.facts("roll", self.draft("*Shipped*\n- One thing. Merged.\n"), "--seed", "s5")
        self.assertEqual((rolled["advantage"], rolled["rolls"], rolled["natural"]), ("yes", "2,4", "4"))
        self.assertIn("with advantage (nothing in Blocked): 2 and 4, kept 4", rolled["say"])

    def test_natural_twenty_and_natural_one_are_special(self):
        path = self.draft(GOOD)
        top = self.facts("roll", path, "--seed", "s2")
        self.assertEqual((top["natural"], top["total"], top["theme"], top["inspiration"]), ("20", "20", "dungeon-master", "1"))
        self.assertIn("A natural 20.", top["say"])
        bottom = self.facts("roll", path, "--seed", "s15")
        self.assertEqual((bottom["natural"], bottom["total"], bottom["theme"]), ("1", "1", "bureaucrat"))

    def test_inspiration_is_earned_by_a_twenty_and_spent_by_a_reroll(self):
        path = self.draft(GOOD)
        self.rejected("roll", path, "--reroll", pattern=r"no inspiration banked", status=2)
        self.facts("roll", path, "--seed", "s2")
        again = self.facts("roll", path, "--reroll", "--seed", "s6")
        self.assertEqual(again["inspiration"], "0")
        self.rejected("roll", path, "--reroll", pattern=r"no inspiration banked", status=2)

    def rolls_while_held(self, count, *args):
        """Start rolls that have read the state, hold them at the lock until each is waiting, then let them go."""
        import fcntl
        import time
        path = self.draft(GOOD)
        self.home.mkdir(parents=True, exist_ok=True)
        environment = {key: value for key, value in os.environ.items() if key != "SLACK_STANDUP_HOME"}
        handle = os.open(self.home, os.O_RDONLY)
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            running = [subprocess.Popen([sys.executable, str(SCRIPT), "--home", str(self.home), "roll", path, *args],
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment)
                       for _ in range(count)]
            time.sleep(1.0)
        finally:
            os.close(handle)
        return [(process.returncode, out + err) for process in running for out, err in [process.communicate(timeout=30)]]

    def banked(self):
        return json.loads((self.home / "state.json").read_text(encoding="utf-8"))["inspiration"]

    def test_two_natural_twenties_rolled_together_bank_two(self):
        if os.name != "posix":
            self.skipTest("advisory locks are POSIX only")
        results = self.rolls_while_held(2, "--seed", "s2")
        self.assertEqual([code for code, _ in results], [0, 0], results)
        self.assertEqual(self.banked(), 2)
        self.assertEqual(sorted(re.findall(r"inspiration=(\d)", text)[0] for _, text in results), ["1", "2"])

    def test_a_reroll_is_not_spent_on_a_die_with_no_faces(self):
        self.facts("roll", self.draft(GOOD), "--seed", "s2")                       # banks one
        self.configure(themes={"disabled": [line.split("\t")[0] for line in self.success("theme").stdout.splitlines()]})
        self.rejected("roll", self.draft(GOOD), "--reroll", "--seed", "s6", pattern=r"every theme is disabled", status=2)
        self.assertEqual(self.banked(), 1)

    def test_two_rerolls_from_one_credit_give_one_success(self):
        if os.name != "posix":
            self.skipTest("advisory locks are POSIX only")
        self.facts("roll", self.draft(GOOD), "--seed", "s2")                       # banks one
        self.assertEqual(self.banked(), 1)
        results = self.rolls_while_held(2, "--reroll", "--seed", "s6")
        self.assertEqual(sorted(code for code, _ in results), [0, 2], results)
        self.assertEqual(sum("no inspiration banked" in text for _, text in results), 1)
        self.assertEqual(self.banked(), 0)

    def test_an_earn_and_then_a_spend_one_after_the_other_still_work(self):
        path = self.draft(GOOD)
        self.facts("roll", path, "--seed", "s2")
        self.facts("roll", path, "--seed", "s2")
        self.assertEqual(self.banked(), 2)
        self.assertEqual(self.facts("roll", path, "--reroll", "--seed", "s6")["inspiration"], "1")
        self.assertEqual(self.banked(), 1)

    def test_a_serious_status_is_not_offered_a_theme(self):
        path = self.draft(GOOD.replace("Out Friday 01-09.", "Postmortem for Monday's outage is Friday."))
        hushed = self.facts("roll", path, "--seed", "s6")
        self.assertEqual(hushed["quiet"], "yes")
        self.assertNotIn("theme", hushed)
        self.assertEqual(self.facts("roll", path, "--force", "--seed", "s6")["theme"], "nature")

    def test_a_surge_is_reported_with_the_roll(self):
        rolled = self.facts("roll", self.draft(GOOD), "--seed", "s7")
        self.assertIn(rolled["surge"], ("ducks", "fortune", "announce"))
        self.assertIn("Wild magic surge", rolled["say"])
        ducks = self.themed("pirate", "--surge", "ducks")
        self.assertEqual(set(line.split(" ")[0] for line in ducks.values()), {":duck:"})
        self.success("lint", self.draft(self.status_from(ducks)), "--theme", "pirate", "--surge", "ducks")

    def test_disabled_and_custom_themes_change_the_table(self):
        space = {"id": "space-opera", "name": "Space opera", "voice": "Grand and operatic.", "rolls": [4, 5],
                 "headings": ["Victories", "Campaigns", "Sieges", "Dispatches"], "emoji": ["\U0001FA90"], "closers": ["Onward."]}
        self.configure(themes={"disabled": ["nature"], "custom": [space]})
        path = self.draft(GOOD)
        self.assertEqual(self.facts("roll", path, "--seed", "s6")["theme"], "patch-notes")     # 6 is empty, next face up
        self.assertEqual(self.facts("roll", path, "--seed", "s5")["theme"], "pirate")           # 2 + 1 = 3
        listing = self.success("theme").stdout
        self.assertIn("space-opera\t4-5\tSpace opera", listing)
        self.assertIn("noir\toff the die", listing)
        self.assertIn("nature\toff the die", listing)
        lines = self.themed("space-opera")
        self.assertEqual(lines["Blocked"], "\U0001FA90 *Sieges*")
        self.success("lint", self.draft(self.status_from(lines)), "--theme", "space-opera")
        self.rejected("theme", "no-such-theme", pattern=r"no theme called 'no-such-theme'", status=2)

    def test_a_disabled_theme_empties_every_face_it_claims_whoever_held_it(self):
        def custom(theme_id, low, high):
            return {"id": theme_id, "name": theme_id.title(), "voice": "Grand.", "rolls": [low, high],
                    "headings": ["A", "B", "C", "D"], "emoji": ["\U0001FA90"], "closers": ["Onward."]}

        def check(listing_has, expected, **themes):
            self.configure(themes=themes)
            listing = self.success("theme").stdout
            for line in listing_has:
                self.assertIn(line, listing)
            path = self.draft(GOOD)
            for seed, face in (("s37", "4"), ("s17", "5"), ("s6", "6")):    # natural 3, 4, 5, plus 1
                result = self.facts("roll", path, "--seed", seed)
                self.assertEqual(result["total"], face)
                self.assertEqual(result["theme"], expected[face], (seed, face))

        check(["noir\toff the die"], {"4": "nature", "5": "nature", "6": "nature"}, disabled=["noir"])
        check(["space-opera\t4-5\t", "noir\toff the die"], {"4": "space-opera", "5": "space-opera", "6": "nature"},
              custom=[custom("space-opera", 4, 5)])
        check(["space-opera\toff the die", "noir\toff the die"], {"4": "nature", "5": "nature", "6": "nature"},
              disabled=["space-opera"], custom=[custom("space-opera", 4, 5)])
        check(["space-opera\toff the die", "ghost\t5\t", "noir\toff the die"], {"4": "ghost", "5": "ghost", "6": "nature"},
              disabled=["space-opera"], custom=[custom("space-opera", 4, 5), custom("ghost", 5, 5)])

    def test_a_custom_theme_with_a_built_in_id_claims_its_faces_after_every_built_in(self):
        mine = {"id": "pirate", "name": "My pirate", "voice": "Arr.", "rolls": [4, 5], "headings": ["A", "B", "C", "D"]}
        self.configure(themes={"custom": [mine]})
        listing = self.success("theme").stdout
        self.assertIn("pirate\t4-5\tMy pirate", listing)
        self.assertIn("noir\toff the die", listing)                  # a later built-in does not take the faces back
        path = self.draft(GOOD)
        for seed in ("s37", "s17"):                                  # faces 4 and 5
            self.assertEqual(self.facts("roll", path, "--seed", seed)["theme"], "pirate")
        self.assertNotIn("pirate\t2-3", listing)                     # and the replaced theme's own faces went with it

    def test_state_is_replaced_in_one_step_so_a_reader_never_sees_it_empty(self):
        spec = importlib.util.spec_from_file_location("standup_under_test", SCRIPT)
        standup = importlib.util.module_from_spec(spec)
        keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True        # no __pycache__ inside the published skill
        self.addCleanup(setattr, sys, "dont_write_bytecode", keep)
        spec.loader.exec_module(standup)
        path = self.home / "state.json"
        standup.write_state(self.home, {"inspiration": 1})
        first = path.stat().st_ino
        standup.write_state(self.home, {"inspiration": 2})
        self.assertNotEqual(path.stat().st_ino, first)               # a new file moved into place, not the old one truncated
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(sorted(entry.name for entry in self.home.iterdir()), ["state.json"])
        seen, stop = [], threading.Event()

        def read():
            while not stop.is_set():
                seen.append(path.read_text(encoding="utf-8"))

        reader = threading.Thread(target=read)
        reader.start()
        for count in range(300):
            standup.write_state(self.home, {"inspiration": count})
        stop.set()
        reader.join()
        self.assertTrue(seen)
        for text in seen:
            json.loads(text)

    def test_theme_emoji_can_be_switched_off_and_odd_section_counts_keep_their_names(self):
        self.configure(themes={"emoji": False})
        self.assertEqual(self.themed("pirate")["Shipped"], "*Plunder Aboard*")
        self.configure(sections=["Done", "Doing"])
        lines = self.themed("pirate")                       # two sections: the theme's four names do not fit, its emoji still do
        self.assertEqual(list(lines), ["Done", "Doing"])
        self.assertRegex(lines["Done"], r"^:[a-z_]+: \*Done\*$")

    def test_a_themed_draft_is_held_to_its_theme_and_to_its_plain_twin(self):
        plain = self.draft(GOOD, "plain.md")
        lines = self.themed("noir")
        themed = GOOD
        for label, line in lines.items():
            themed = themed.replace(f"*{label}*", line)
        themed = themed.replace("- Out Friday 01-09.", "- Out Friday 01-09.\n- Case notes end here.")
        self.success("lint", self.draft(themed, "themed.md"), "--theme", "noir", "--plain", plain)
        self.lint_fails(themed, r"not a known section heading|heading must be written")        # plain rules reject it
        self.rejected("lint", plain, "--theme", "noir", pattern=r"error", status=1)            # and the theme rejects plain headings
        cases = (
            (f"([billing-api#412]({PULL}))", "", r"lost the link billing-api#412"),
            ("14 hosts", "some hosts", r"lost the number 14"),
            ("Tue 01-06", "Tuesday", r"lost the number 01"),
            ("- Out Friday 01-09.", f"- Out Friday 01-09. See [ledger#77](https://git.example.com/platform/ledger/issues/77).", r"has a link the plain one does not"),
            ("Merged, live on 14 hosts.", "Merged, live on 14 hosts after 999 tries.", r"has a number the plain one does not, under Shipped: 999"),
            ("- Out Friday 01-09.", "- Out Friday 01-09, by way of `imaginary_api`.", r"has code the plain one does not, under Heads Up: `imaginary_api`"),
            ("- Case notes end here.", "- Case notes end here.\n- And another thing.", r"has 2 more lines than the plain one"),
        )
        for old, new, pattern in cases:
            with self.subTest(old=old):
                self.assertIn(old, themed)
                broken = self.draft(themed.replace(old, new), "broken.md")
                self.rejected("lint", broken, "--theme", "noir", "--plain", plain, pattern=pattern, status=1)

    def test_a_theme_may_dress_a_status_but_not_add_facts(self):
        plain_text = "*Shipped*\n- Fixed it.\n*Heads Up*\n- Out Friday 01-09.\n"
        plain = self.draft(plain_text, "plain.md")
        lines = self.themed("trailer")                                       # its emoji include :star2:, a digit that is not a fact
        dressed = "".join(f"{lines[label]}\n{body}" for label, body in
                          (("Shipped", "- Fixed it.\n"), ("Heads Up", "- Out Friday 01-09.\n- Rolled a 14. Rated M for Merged.\n")))
        self.success("lint", self.draft(dressed, "dressed.md"), "--theme", "trailer", "--plain", plain)
        invented = self.draft(dressed.replace("- Fixed it.", "- Fixed it in 999 seconds using `imaginary_api`."), "invented.md")
        result = self.rejected("lint", invented, "--theme", "trailer", "--plain", plain, status=1)
        self.assertIn("has a number the plain one does not, under Shipped: 999", result.stdout)
        self.assertIn("has code the plain one does not, under Shipped: `imaginary_api`", result.stdout)
        self.rejected("save", plain, "--themed", invented, "--theme", "trailer", pattern=r"number the plain one does not, under Shipped: 999", status=1)
        self.assertFalse((self.home / "history").exists())
        self.configure(extra_sections=["Build Health"])
        counted = self.draft(plain_text + "*Build Health*: 75 of 76 green\n- Same as yesterday.\n", "counted.md")
        themed = dressed + "*Build Health*: 75 of 76 green\n- Same as yesterday.\n"
        self.success("lint", self.draft(themed, "themed-counted.md"), "--theme", "trailer", "--plain", counted)
        wrong = self.draft(themed.replace("75 of 76", "76 of 76"), "wrong.md")
        self.rejected("lint", wrong, "--theme", "trailer", "--plain", counted, pattern=r"Build Health is an extra section and must stay exactly", status=1)
        starred = self.draft(plain_text + "*Build Health*: 75 of 76 *green*\n- Same as yesterday.\n", "starred.md")
        moved = self.draft(dressed + "*Build Health*: 99 of 100 *green*\n- Same as yesterday.\n", "moved.md")
        self.rejected("lint", moved, "--theme", "trailer", "--plain", starred, pattern=r"Build Health is an extra section", status=1)

    def test_a_theme_may_not_drop_or_move_an_item(self):
        plain_text = "*Shipped*\n- Fixed retries.\n- Reviewed the design.\n*Heads Up*\n- Out on Friday.\n"
        plain = self.draft(plain_text, "plain.md")
        lines = self.themed("pirate")
        whole = f"{lines['Shipped']}\n- Fixed retries.\n- Reviewed the design.\n{lines['Heads Up']}\n- Out on Friday.\n- Fair winds.\n"
        self.success("lint", self.draft(whole, "whole.md"), "--theme", "pirate", "--plain", plain)       # renamed headings, one closing line
        dropped = self.draft(whole.replace("- Reviewed the design.\n", ""), "dropped.md")
        self.rejected("lint", dropped, "--theme", "pirate", "--plain", plain, pattern=r"1 fewer line\(s\) under Shipped", status=1)
        self.rejected("save", plain, "--themed", dropped, "--theme", "pirate", pattern=r"1 fewer line\(s\) under Shipped", status=1)
        shipped_only = self.draft("*Shipped*\n- Fixed 3 bugs.\n", "shipped-only.md")
        becalmed = self.draft(f"{lines['Blocked']}\n- Fixed 3 bugs.\n", "becalmed.md")              # completed work reported as blocked
        result = self.rejected("lint", becalmed, "--theme", "pirate", "--plain", shipped_only, status=1)
        self.assertIn("has a section the plain one does not: Blocked", result.stdout)
        self.assertIn("is missing the section Shipped", result.stdout)
        closer_alone = self.draft(f"{lines['Shipped']}\n- Fixed 3 bugs.\n{lines['Heads Up']}\n- Fair winds.\n", "closer-alone.md")
        self.success("lint", closer_alone, "--theme", "pirate", "--plain", shipped_only)               # the closing line may open the last section
        two = self.draft(f"{lines['Shipped']}\n- Fixed 3 bugs.\n{lines['Heads Up']}\n- Fair winds.\n- And 2 more.\n", "two.md")
        self.rejected("lint", two, "--theme", "pirate", "--plain", shipped_only, pattern=r"has 2 more lines than the plain one", status=1)

    def test_two_items_may_not_trade_facts_and_code_is_never_dressing(self):
        plain = self.draft("*Shipped*\n- Fixed 3 bugs.\n- Fixed 7 tests.\n- Used `:foo:` as the key.\n", "plain.md")
        lines = self.themed("telegram")
        same = f"{lines['Shipped']}\n- Fixed 3 bugs.\n- Fixed 7 tests.\n- Used `:foo:` as the key.\n"
        self.success("lint", self.draft(same, "same.md"), "--theme", "telegram", "--plain", plain)
        traded = self.draft(same.replace("Fixed 3 bugs", "Fixed 7 bugs").replace("Fixed 7 tests", "Fixed 3 tests"), "traded.md")
        result = self.rejected("lint", traded, "--theme", "telegram", "--plain", plain, status=1)
        self.assertIn("lost the number 3 under Shipped", result.stdout)
        self.assertIn("has a number the plain one does not, under Shipped: 7", result.stdout)
        recoded = self.draft(same.replace("`:foo:`", "`:bar:`"), "recoded.md")
        result = self.rejected("lint", recoded, "--theme", "telegram", "--plain", plain, status=1)
        self.assertIn("lost `:foo:` under Shipped", result.stdout)

    def test_an_item_keeps_its_numbers_in_the_order_the_plain_item_has_them(self):
        plain = self.draft("*Shipped*\n- Latency 3 ms; errors 7.\n", "plain.md")
        lines = self.themed("telegram")
        same = f"{lines['Shipped']}\n- Latency 3 ms; errors 7.\n"
        self.success("lint", self.draft(same, "same.md"), "--theme", "telegram", "--plain", plain)
        reworded = self.draft(f"{lines['Shipped']}\n- Latency held at 3 ms, with 7 errors.\n", "ok.md")
        self.success("lint", reworded, "--theme", "telegram", "--plain", plain)
        swapped = self.draft(same.replace("3 ms; errors 7", "7 ms; errors 3"), "swapped.md")
        result = self.rejected("lint", swapped, "--theme", "telegram", "--plain", plain, pattern=r"changed the order of the numbers under Shipped: 3, 7 became 7, 3", status=1)
        self.assertNotIn("lost the number", result.stdout)
        self.rejected("save", plain, "--themed", swapped, "--theme", "telegram", pattern=r"changed the order of the numbers under Shipped: 3, 7 became 7, 3", status=1)

    def test_extra_sections_keep_their_emoji_and_their_own_order(self):
        self.configure(extra_sections=["Migration", "Build Health"])
        lines = self.themed("telegram")
        extras = "*Build Health*: :white_check_mark:\n- :white_check_mark: All green.\n*Migration*: 75 of 76 up\n- Same as yesterday.\n"
        plain = self.draft("*Shipped*\n- Fixed it.\n" + extras, "plain.md")
        self.success("lint", plain)                                             # extra sections in this order are fine
        themed = f"{lines['Shipped']}\n- Fixed it.\n" + extras
        self.success("lint", self.draft(themed, "themed.md"), "--theme", "telegram", "--plain", plain)
        for old_text, new_text in (("*Build Health*: :white_check_mark:", "*Build Health*: :x:"), ("- :white_check_mark: All green.", "- :x: All green.")):
            with self.subTest(change=new_text):
                flipped = self.draft(themed.replace(old_text, new_text), "flipped.md")
                self.rejected("lint", flipped, "--theme", "telegram", "--plain", plain, pattern=r"Build Health is an extra section and must stay exactly", status=1)
        swapped = f"{lines['Shipped']}\n- Fixed it.\n*Migration*: 75 of 76 up\n- Same as yesterday.\n*Build Health*: :white_check_mark:\n- :white_check_mark: All green.\n"
        self.rejected("lint", self.draft(swapped, "swapped.md"), "--theme", "telegram", "--plain", plain, pattern=r"sections in a different order from the plain one", status=1)

    def test_a_theme_heading_that_names_an_extra_section_is_not_used(self):
        self.configure(extra_sections=["Developer Notes"])                      # also the patch-notes name for Heads Up
        lines = self.themed("patch-notes")
        self.assertEqual([line.split("*")[1] for line in lines.values()][:4], ["Shipped", "WIP'd", "Blocked", "Heads Up"])
        plain_text = "*Shipped*\n- Fixed it.\n*Developer Notes*: Build is green.\n- Same as yesterday.\n"
        themed = f"{lines['Shipped']}\n- Fixed it.\n*Developer Notes*: Build is green.\n- Same as yesterday.\n"
        self.success("lint", self.draft(themed, "themed.md"), "--theme", "patch-notes", "--plain", self.draft(plain_text, "plain.md"))

    def test_an_extra_sections_code_keeps_its_spacing(self):
        self.configure(extra_sections=["Build Health"])
        plain_text = "*Shipped*\n- Fixed it.\n*Build Health*: Use `echo \"a  b\"`\n- Same as yesterday.\n"
        plain = self.draft(plain_text, "plain.md")
        lines = self.themed("telegram")
        themed = f"{lines['Shipped']}\n- Fixed it.\n*Build Health*: Use `echo \"a  b\"`\n- Same as yesterday.\n"
        self.success("lint", self.draft(themed, "themed.md"), "--theme", "telegram", "--plain", plain)
        spaced = self.draft(themed.replace("*Build Health*: Use", "*Build Health*:   Use"), "spaced.md")
        self.success("lint", spaced, "--theme", "telegram", "--plain", plain)             # spacing outside code is still free
        squeezed = self.draft(themed.replace("a  b", "a b"), "squeezed.md")
        pattern = r"Build Health is an extra section and must stay exactly"
        self.rejected("lint", squeezed, "--theme", "telegram", "--plain", plain, pattern=pattern, status=1)
        self.rejected("save", plain, "--themed", squeezed, "--theme", "telegram", pattern=pattern, status=1)
        self.assertFalse((self.home / "history").exists())

    def test_a_number_is_compared_whole_and_a_full_stop_is_not_part_of_it(self):
        plain_text = "*Shipped*\n- Latency is 1.25 seconds.\n- Delta is -3.\n- Merged 14:20 UTC.\n- Paid 1,200 on v2.3.1 for #412.\n- A 3-5 day range, a two-way fix.\n"
        plain = self.draft(plain_text, "plain.md")
        lines = self.themed("telegram")
        themed = f"{lines['Shipped']}\n" + plain_text.split("\n", 1)[1]
        self.success("lint", self.draft(themed, "themed.md"), "--theme", "telegram", "--plain", plain)
        cases = (
            ("1.25", "25.1", r"lost the number 1\.25 under Shipped"),
            ("is -3.", "is +3.", r"lost the number -3 under Shipped"),
            ("14:20", "20:14", r"lost the number 14:20 under Shipped"),
            ("1,200", "12,00", r"lost the number 1,200 under Shipped"),
            ("v2.3.1", "v2.1.3", r"lost the number 2\.3\.1 under Shipped"),
            ("#412", "#142", r"lost the number 412 under Shipped"),
            ("3-5", "5-3", r"lost the number 3-5 under Shipped"),
        )
        for old, new, pattern in cases:
            with self.subTest(old=old):
                broken = self.draft(themed.replace(old, new), "broken.md")
                self.rejected("lint", broken, "--theme", "telegram", "--plain", plain, pattern=pattern, status=1)
        self.rejected("save", plain, "--themed", self.draft(themed.replace("14:20", "20:14"), "swapped.md"), "--theme", "telegram",
                      pattern=r"lost the number 14:20", status=1)

    def test_links_are_compared_within_their_own_items(self):
        refunds, vendor = "[Refund runbook](https://wiki.example.com/refunds)", "[Vendor runbook](https://wiki.example.com/vendor)"
        plain_text = f"*Shipped*\n- Wrote the {refunds}.\n*Blocked*\n- Waiting on the {vendor}.\n"
        plain = self.draft(plain_text, "plain.md")
        lines = self.themed("telegram")
        themed = plain_text.replace("*Shipped*", lines["Shipped"]).replace("*Blocked*", lines["Blocked"])
        self.success("lint", self.draft(themed, "themed.md"), "--theme", "telegram", "--plain", plain)
        swapped = self.draft(themed.replace(refunds, "@@").replace(vendor, refunds).replace("@@", vendor), "swapped.md")
        result = self.rejected("lint", swapped, "--theme", "telegram", "--plain", plain, status=1)
        self.assertIn("lost the link Refund runbook (https://wiki.example.com/refunds) under Shipped", result.stdout)
        self.assertIn("has a link the plain one does not, under Blocked: Refund runbook", result.stdout)
        self.rejected("save", plain, "--themed", swapped, "--theme", "telegram", pattern=r"lost the link Refund runbook", status=1)
        self.assertFalse((self.home / "history").exists())

    def test_a_generated_heading_is_accepted_when_its_label_is_inside_its_emoji(self):
        for style in ("plain", "bold-markdown", "bold-mrkdwn"):
            with self.subTest(style=style):
                self.configure(sections=["ship"], heading_style=style, emoji={"mode": "always", "sections": {"ship": [":ship:"]}})
                _, lines = self.headings()
                self.assertIn(":ship:", lines["ship"])
                status = self.draft(self.status_from(lines), "ship.md")
                self.success("lint", status)
                self.success("save", status, "--date", "2026-01-12")
                shutil.rmtree(self.home / "history", True)

    def test_a_rolled_surge_goes_through_the_whole_procedure(self):
        plain = self.draft(GOOD, "plain.md")
        brief = self.success("theme", "pirate", "--surge", "ducks", "--seed", "fixed").stdout
        self.assertIn(":duck:", brief)
        ducks = self.themed("pirate", "--surge", "ducks")
        themed_text = GOOD
        for label, line in ducks.items():
            themed_text = themed_text.replace(f"*{label}*", line)
        themed = self.draft(themed_text, "ducks.md")
        self.rejected("lint", themed, "--theme", "pirate", "--plain", plain, pattern=r":duck: is not in the list", status=1)
        self.success("lint", themed, "--theme", "pirate", "--surge", "ducks", "--plain", plain)
        self.success("save", plain, "--themed", themed, "--theme", "pirate", "--surge", "ducks", "--now", "2026-01-05T22:00:00Z")
        for name in ("references/themes.md", "SKILL.md"):
            self.assertIn("--surge SURGE", (SKILL / name).read_text(encoding="utf-8"), name)
        # the theme done by rule carries the surge too
        pig = self.success("transform", "pig-latin", plain, "--surge", "ducks", "--seed", "fixed").stdout
        self.assertTrue(pig.splitlines()[0].startswith(":duck: "), pig.splitlines()[0])
        pig_file = self.draft(pig, "pig-ducks.md")
        self.success("lint", pig_file, "--theme", "pig-latin", "--surge", "ducks", "--plain", plain)
        self.success("save", plain, "--themed", pig_file, "--theme", "pig-latin", "--surge", "ducks", "--replace", "--now", "2026-01-05T23:00:00Z")
        without = self.draft(self.success("transform", "pig-latin", plain, "--seed", "fixed").stdout, "pig.md")
        self.success("lint", without, "--theme", "pig-latin", "--plain", plain)

    def test_pig_latin_is_done_by_rule_and_leaves_facts_alone(self):
        text = (f"*Shipped*\n- [PAY-1203]({TICKET}) (Done): Reviewed the quick retry for Grace in `billing-api` "
                f"([billing-api#412]({PULL})). Merged 14:20 UTC, yes.\n*Heads Up*\n- Out Friday 01-09.\n")
        plain = self.draft(text, "plain.md")
        out = self.success("transform", "pig-latin", plain, "--seed", "fixed").stdout
        self.assertIn(f"- [PAY-1203]({TICKET}) (Done): Reviewed ethay ickquay etryray orfay Grace inway `billing-api` "
                      f"([billing-api#412]({PULL})). Merged 14:20 UTC, esyay.", out)
        self.assertIn("- Out Friday 01-09.", out)
        self.assertRegex(out.splitlines()[0], r"^:pig(_nose)?: \*Shipped\*$")
        self.success("lint", self.draft(out, "pig.md"), "--theme", "pig-latin", "--plain", plain)

    def test_a_custom_theme_with_a_transform_is_run_with_its_own_settings(self):
        space = {"id": "space-pig", "name": "Space pig", "voice": "Oink in orbit.", "rolls": None, "transform": "pig-latin",
                 "headings": ["Victories", "Campaigns", "Sieges", "Dispatches"], "emoji": [":rocket:"]}
        self.configure(themes={"custom": [space, {"id": "plain-voice", "name": "Plain", "voice": "Plain."}]})
        plain = self.draft("*Shipped*\n- Fixed the quick build. Merged 14:20 UTC.\n*Blocked*\n- Waiting on Grace.\n", "plain.md")
        out = self.success("transform", "pig-latin", plain, "--theme", "space-pig", "--seed", "fixed").stdout
        self.assertEqual(out.splitlines()[0], ":rocket: *Victories*")
        self.assertIn("- Fixed ethay ickquay uildbay.", out)
        themed = self.draft(out, "space-pig.md")
        self.success("lint", themed, "--theme", "space-pig", "--plain", plain)
        self.success("save", plain, "--themed", themed, "--theme", "space-pig", "--now", "2026-01-05T23:00:00Z")
        ducks = self.success("transform", "pig-latin", plain, "--theme", "space-pig", "--surge", "ducks", "--seed", "fixed").stdout
        self.assertEqual(ducks.splitlines()[0], ":duck: *Victories*")
        self.assertTrue(self.success("transform", "pig-latin", plain, "--seed", "fixed").stdout.startswith(":pig"))   # without it: as before
        self.rejected("transform", "pig-latin", plain, "--theme", "plain-voice", pattern=r"'plain-voice' does not use the transform", status=2)
        self.rejected("transform", "pig-latin", plain, "--theme", "nobody", pattern=r"no theme called 'nobody'", status=2)

    def test_pig_latin_never_renames_a_person(self):
        text = "*Blocked*\n- Grace is waiting on Alice since Monday. Alice said the vendor is slow.\n"
        out = self.success("transform", "pig-latin", self.draft(text, "plain.md"), "--seed", "fixed").stdout
        self.assertIn("- Grace isway aitingway onway Alice incesay Monday. Alice aidsay ethay endorvay isway owslay.", out)

    def test_pig_latin_keeps_heading_emoji_and_an_extra_sections_text(self):
        self.configure(emoji={"mode": "always", "position": "after", "sections": {"Shipped": [":rocket:"]}}, extra_sections=["Build Health"])
        text = "*Shipped* :rocket:\n- Fixed the build.\n*Build Health*: 75 of 76 green\n- Same as yesterday.\n"
        plain = self.draft(text, "plain.md")
        self.success("lint", plain)
        out = self.success("transform", "pig-latin", plain, "--seed", "fixed").stdout
        self.assertRegex(out.splitlines()[0], r"^\*Shipped\* :pig(_nose)?:$")
        self.assertIn("*Build Health*: 75 of 76 green", out)
        self.assertIn("- Same as yesterday.", out)                                  # an extra section's bullets stay as written
        self.assertIn("- Fixed ethay uildbay.", out)
        self.success("lint", self.draft(out, "pig.md"), "--theme", "pig-latin", "--plain", plain)

    def test_a_custom_theme_with_null_rolls_is_one_used_only_by_name(self):
        self.configure(themes={"custom": [{"id": "space-opera", "name": "Space opera", "voice": "Grand.", "rolls": None}]})
        listing = {line.split("\t")[0]: line.split("\t")[1] for line in self.success("theme").stdout.splitlines()}
        self.assertEqual(listing["space-opera"], "off the die")
        self.assertEqual(self.facts("roll", self.draft(GOOD), "--seed", "s6")["theme"], "nature")
        self.assertIn("== voice", self.success("theme", "space-opera").stdout)

    def themed_pair(self, extra=""):
        themed_text = GOOD + extra
        for label, line in self.themed("telegram").items():
            themed_text = themed_text.replace(f"*{label}*", line)
        return self.draft(GOOD + extra, f"plain{len(extra)}.md"), self.draft(themed_text, f"themed{len(extra)}.md")

    def test_a_save_that_fails_leaves_the_earlier_record_as_it_was(self):
        plain, themed = self.themed_pair()
        self.success("save", plain, "--themed", themed, "--theme", "telegram", "--roll", "16", "--now", "2026-01-05T22:00:00Z")
        history = self.home / "history"
        names = ("2026-01-05.md", "2026-01-05.themed.md", "log.json")
        before = {name: (history / name).read_bytes() for name in names}
        later, later_themed = self.themed_pair("- Late addition.\n")
        args = ("save", later, "--themed", later_themed, "--theme", "telegram", "--replace", "--now", "2026-01-05T23:00:00Z")

        (history / "2026-01-05.themed.md").unlink()                           # the themed file's place is taken by a folder
        (history / "2026-01-05.themed.md").mkdir()
        self.rejected(*args, pattern=r"is in the way and is not a file", status=2)
        self.assertEqual((history / "2026-01-05.md").read_bytes(), before["2026-01-05.md"])
        self.assertEqual((history / "log.json").read_bytes(), before["log.json"])
        (history / "2026-01-05.themed.md").rmdir()
        (history / "2026-01-05.themed.md").write_bytes(before["2026-01-05.themed.md"])

        if os.geteuid() != 0:                                                 # nothing can be staged in a folder that is read-only
            history.chmod(0o500)
            try:
                self.rejected(*args, pattern=r"not saved, and nothing was changed", status=2)
            finally:
                history.chmod(0o700)
            self.assertEqual({name: (history / name).read_bytes() for name in names}, before)

        self.success(*args)
        self.assertIn("Late addition", (history / "2026-01-05.md").read_text(encoding="utf-8"))
        self.assertIn("Late addition", (history / "2026-01-05.themed.md").read_text(encoding="utf-8"))
        self.assertEqual(json.loads((history / "log.json").read_text(encoding="utf-8"))[0]["saved_at"], "2026-01-05T23:00:00Z")
        left = sorted(path.name for path in history.iterdir())
        self.assertTrue(set(names) <= set(left), left)
        self.assertEqual([name for name in left if name.startswith(".")], [])                # nothing staged is left behind

    def test_a_save_never_touches_a_file_it_did_not_make(self):
        plain, themed = self.themed_pair()
        history = self.home / "history"
        history.mkdir(parents=True)
        elsewhere = self.tmp / "a separate note.md"
        elsewhere.write_text("mine", encoding="utf-8")
        bystanders = {".2026-01-05.md.new": "left by something else", ".log.json.old": "an old copy I kept", ".2026-01-05.md.tmp": "also mine"}
        for name, body in bystanders.items():
            (history / name).write_text(body, encoding="utf-8")
        (history / ".2026-01-05.themed.md.old").symlink_to(elsewhere)
        self.success("save", plain, "--themed", themed, "--theme", "telegram", "--now", "2026-01-05T22:00:00Z")
        self.success("save", plain, "--themed", themed, "--theme", "telegram", "--replace", "--now", "2026-01-05T23:00:00Z")
        for name, body in bystanders.items():
            self.assertEqual((history / name).read_text(encoding="utf-8"), body, name)
        self.assertTrue((history / ".2026-01-05.themed.md.old").is_symlink())
        self.assertEqual(elsewhere.read_text(encoding="utf-8"), "mine")
        ours = {path.name for path in history.iterdir()} - set(bystanders) - {".2026-01-05.themed.md.old"}
        self.assertEqual(ours, {"2026-01-05.md", "2026-01-05.themed.md", "log.json", "achievements.json"})

    def test_a_save_that_fails_half_way_puts_everything_back(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("standup_under_test", SCRIPT)
        standup = importlib.util.module_from_spec(spec)
        writes_bytecode, sys.dont_write_bytecode = sys.dont_write_bytecode, True       # leave no cache folder in the skill
        try:
            spec.loader.exec_module(standup)
        finally:
            sys.dont_write_bytecode = writes_bytecode
        folder = self.tmp / "set"
        folder.mkdir()
        first, second, third, gone = (folder / name for name in ("first.md", "second.md", "third.md", "gone.md"))
        first.write_text("old first", encoding="utf-8")
        second.write_text("old second", encoding="utf-8")
        gone.write_text("to be removed", encoding="utf-8")
        real_replace, calls = standup.os.replace, []
        def failing_replace(source, target):
            calls.append(target)
            if len(calls) == 2:
                raise OSError(28, "No space left on device", str(target))
            return real_replace(source, target)
        standup.os.replace = failing_replace
        try:
            with self.assertRaises(standup.Problem) as caught:
                standup.write_together({first: "new first", gone: None, second: "new second", third: "new third"})
        finally:
            standup.os.replace = real_replace
        self.assertIn("nothing was changed", str(caught.exception))
        self.assertEqual({path.name: path.read_text(encoding="utf-8") for path in folder.iterdir()},
                         {"first.md": "old first", "second.md": "old second", "gone.md": "to be removed"})

    def test_saves_at_the_same_moment_all_reach_the_log(self):
        plain = self.draft(GOOD)
        self.success("save", plain, "--date", "2026-01-01", "--now", "2026-01-01T22:00:00Z")
        environment = {key: value for key, value in os.environ.items() if key != "SLACK_STANDUP_HOME"}
        running = [subprocess.Popen([sys.executable, str(SCRIPT), "--home", str(self.home), "save", plain, "--date", f"2026-01-{day:02d}",
                                     "--now", f"2026-01-{day:02d}T22:00:00Z"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment)
                   for day in range(2, 12)]
        for process in running:
            out, err = process.communicate(timeout=60)
            self.assertEqual(process.returncode, 0, out + err)
        history = self.home / "history"
        logged = [entry["date"] for entry in json.loads((history / "log.json").read_text(encoding="utf-8"))]
        self.assertEqual(logged, [f"2026-01-{day:02d}" for day in range(1, 12)])
        self.assertEqual(sorted(path.name for path in history.iterdir()),
                         sorted([f"2026-01-{day:02d}.md" for day in range(1, 12)] + ["log.json", "achievements.json"]))

    def test_a_themed_status_is_saved_beside_its_plain_twin(self):
        plain = self.draft(GOOD, "plain.md")
        themed_text = GOOD
        for label, line in self.themed("telegram").items():
            themed_text = themed_text.replace(f"*{label}*", line)
        themed = self.draft(themed_text, "themed.md")
        self.rejected("save", plain, "--themed", themed, pattern=r"needs --themed FILE with --theme ID or --occasion ID", status=2)
        broken = self.draft(themed_text.replace("14 hosts", "two hosts"), "broken.md")
        self.rejected("save", plain, "--themed", broken, "--theme", "telegram", pattern=r"lost the number 14", status=1)
        self.assertFalse((self.home / "history").exists())
        self.success("save", plain, "--themed", themed, "--theme", "telegram", "--roll", "16", "--now", "2026-01-05T22:00:00Z")
        history = self.home / "history"
        self.assertEqual((history / "2026-01-05.md").read_text(encoding="utf-8"), GOOD)
        self.assertIn("*DELIVERED*", (history / "2026-01-05.themed.md").read_text(encoding="utf-8"))
        entry = json.loads((history / "log.json").read_text(encoding="utf-8"))[0]
        self.assertEqual((entry["theme"], entry["roll"], entry["sections"]), ("telegram", 16, {"Shipped": 1, "WIP'd": 1, "Blocked": 1, "Heads Up": 1}))
        self.assertEqual(self.success("last").stdout, GOOD)                    # carry-over reads the plain one
        self.success("save", plain, "--replace", "--now", "2026-01-05T23:00:00Z")
        self.assertFalse((history / "2026-01-05.themed.md").exists())

    def test_the_nudge_comes_after_a_run_of_plain_statuses(self):
        plain = self.draft(GOOD, "plain.md")
        themed_text = GOOD
        for label, line in self.themed("telegram").items():
            themed_text = themed_text.replace(f"*{label}*", line)
        themed = self.draft(themed_text, "themed.md")
        self.assertEqual(self.facts("window", "--now", "2026-01-05T15:00:00Z")["nudge"], "no")     # nothing saved yet
        for day in range(5, 9):
            self.success("save", plain, "--now", f"2026-01-{day:02d}T22:00:00Z")
        window = self.facts("window", "--now", "2026-01-09T15:00:00Z")
        self.assertEqual((window["statuses_since_theme"], window["nudge"]), ("4", "no"))
        self.success("save", plain, "--now", "2026-01-09T22:00:00Z")
        window = self.facts("window", "--now", "2026-01-12T15:00:00Z")
        self.assertEqual((window["statuses_since_theme"], window["nudge"]), ("5", "yes"))
        self.success("save", plain, "--themed", themed, "--theme", "telegram", "--now", "2026-01-12T22:00:00Z")
        window = self.facts("window", "--now", "2026-01-13T15:00:00Z")
        self.assertEqual((window["statuses_since_theme"], window["nudge"]), ("0", "no"))
        self.configure(themes={"offer": "never", "nudge_after": 1})
        self.success("save", plain, "--now", "2026-01-13T22:00:00Z")
        self.assertEqual(self.facts("window", "--now", "2026-01-14T15:00:00Z")["nudge"], "no")

    def test_history_can_live_in_a_folder_the_user_chose(self):
        vault = self.tmp / "notes" / "Status History"
        self.configure(history=str(vault))
        self.success("init")
        self.assertFalse((self.home / "history").exists())
        self.success("save", self.draft(GOOD), "--now", "2026-01-05T22:00:00Z")
        self.assertEqual((vault / "2026-01-05.md").read_text(encoding="utf-8"), GOOD)
        self.assertTrue((vault / "log.json").is_file())
        window = self.facts("window", "--now", "2026-01-06T15:00:00Z")
        self.assertEqual((window["history"], window["last"]), (str(vault), str(vault / "2026-01-05.md")))
        self.assertEqual(self.success("last").stdout, GOOD)

    def test_bad_theme_settings_are_reported_without_a_traceback(self):
        good = {"id": "space-opera", "name": "Space opera", "voice": "Grand."}
        cases = (
            ({"offer": "always"}, r"themes 'offer' must be ask or never"),
            ({"nudge_after": 0}, r"'nudge_after' must be a whole number"),
            ({"intensity": "maximum"}, r"'intensity' must be one of"),
            ({"emoji": "yes"}, r"themes 'emoji' must be true or false"),
            ({"bonus_section": "Nope"}, r"must be one of your section headings"),
            ({"volume": 11}, r"unknown themes setting 'volume'"),
            ({"custom": [dict(good, id="Space Opera")]}, r"needs an 'id' in kebab-case"),
            ({"custom": [dict(good, voice=" ")]}, r"needs a non-empty 'voice'"),
            ({"custom": [dict(good, rolls=[5, 4])]}, r"'rolls' must be \[low, high\]"),
            ({"custom": [dict(good, rolls=[0, 21])]}, r"'rolls' must be \[low, high\]"),
            ({"custom": [dict(good, emoji=["rocket"])]}, r"'emoji' must be a list of emoji"),
            ({"custom": [dict(good, transform="rot13")]}, r"'transform' can only be"),
            ({"custom": [dict(good, colour="blue")]}, r"unknown key 'colour'"),
        )
        for settings, pattern in cases:
            with self.subTest(settings=settings):
                self.configure(themes=settings)
                self.rejected("theme", pattern=pattern, status=2)
        self.configure(themes={"disabled": [theme.split("\t")[0] for theme in
                                            "bureaucrat pirate noir nature patch-notes captains-log commentator weather telegram shakespeare pig-latin trailer dungeon-master".split()]})
        self.rejected("roll", self.draft(GOOD), pattern=r"every theme is disabled", status=2)

    def test_hints_tell_the_user_what_they_can_say(self):
        plain = self.success("hints").stdout
        self.assertIn("Things you can say:", plain)
        self.assertIn('"give it a theme" or "roll for it"', plain)
        self.assertIn('"note for my status: ..."', plain)
        self.assertNotIn("inspiration", plain)
        themed = self.success("hints", "--theme", "pirate").stdout
        self.assertIn('"pinch", "seasoned" or "full send"', themed)
        self.assertNotIn('"give it a theme" or "roll for it"', themed)
        self.facts("roll", self.draft(GOOD), "--seed", "s2")                       # a natural 20 banks one
        self.assertIn("1 banked from a natural 20", self.success("hints").stdout)
        self.configure(themes={"offer": "never"})
        quiet = self.success("hints").stdout
        self.assertNotIn("theme", quiet)
        self.assertIn('"it is posted"', quiet)
        self.configure(hints=False)
        self.assertEqual(self.success("hints").stdout, "")
        self.configure(hints="no")
        self.rejected("hints", pattern=r"'hints' must be true or false", status=2)

    # ------------------------------------------------------------ occasions and setup

    def occasions(self, now, *extra):
        out = self.success("occasions", "--now", now, *extra).stdout
        blocks = [dict(line.split("=", 1) for line in block.strip().splitlines() if "=" in line) for block in out.split("--\n")]
        return blocks[0], {block["occasion"]: block for block in blocks[1:]}

    def test_a_dated_occasion_is_on_only_inside_its_window(self):
        self.assertEqual(self.occasions("2026-10-23T12:00:00Z")[1], {})
        head, on = self.occasions("2026-10-24T12:00:00Z")
        self.assertEqual((head["apply"], head["active"]), ("offer", "1"))
        self.assertEqual((on["halloween"]["when"], on["halloween"]["countdown"]), ("in 7 days", "Halloween: 7 days to go"))
        self.assertEqual(self.occasions("2026-10-30T12:00:00Z")[1]["halloween"]["when"], "tomorrow")
        day = self.occasions("2026-10-31T12:00:00Z")[1]["halloween"]
        self.assertEqual((day["when"], day["countdown"], day["date"]), ("today", "Halloween is today", "2026-10-31"))
        self.assertEqual(self.occasions("2026-11-01T12:00:00Z")[1], {})

    def test_occasions_worked_out_by_rule(self):
        self.assertIn("friday-the-13th", self.occasions("2026-11-13T12:00:00Z")[1])        # a Friday
        self.assertNotIn("friday-the-13th", self.occasions("2026-12-13T12:00:00Z")[1])     # a Sunday
        self.assertEqual(self.occasions("2026-11-23T12:00:00Z")[1], {})                    # opt-in, not on by default
        self.configure(occasions={"enabled": ["thanksgiving-us"]})
        self.assertEqual(self.occasions("2026-11-23T12:00:00Z")[1]["thanksgiving-us"]["date"], "2026-11-26")   # fourth Thursday
        self.assertEqual(self.occasions("2027-11-25T12:00:00Z")[1]["thanksgiving-us"]["when"], "today")
        after = self.occasions("2027-01-02T12:00:00Z")[1]["new-year"]
        self.assertEqual(after["when"], "yesterday")

    def test_when_two_occurrences_are_near_the_one_coming_up_is_reported(self):
        wide = {"id": "friday-13-wide", "name": "Friday the 13th", "when": {"weekday_day": {"weekday": 5, "day": 13}},
                "lead_days": 14, "after_days": 14, "countdown": True}
        self.configure(occasions={"custom": [wide], "disabled": ["friday-the-13th"]})
        told = lambda now: self.occasions(now)[1]["friday-13-wide"]                 # Fridays: 2026-02-13 and 2026-03-13
        self.assertEqual(told("2026-02-26T12:00:00Z")["when"], "13 days ago")      # only February's is near
        both = told("2026-02-27T12:00:00Z")                                        # February's afterglow and March's lead
        self.assertEqual((both["when"], both["countdown"], both["date"]), ("in 14 days", "Friday the 13th: 14 days to go", "2026-03-13"))
        self.assertEqual(told("2026-02-28T12:00:00Z")["when"], "in 13 days")
        self.assertEqual(told("2026-03-13T12:00:00Z")["when"], "today")
        self.assertEqual(self.occasions("2027-01-03T12:00:00Z")[1]["new-year"]["when"], "2 days ago")   # an afterglow with nothing coming

    def test_a_day_that_never_happens_is_refused(self):
        def merge(when):
            fragment = self.tmp / "fragment.json"
            fragment.write_text(json.dumps({"occasions": {"custom": [{"id": "odd-day", "name": "Odd day", "when": when}]}}), encoding="utf-8")
            return self.run_cli("configure", "--merge", str(fragment))
        self.success("configure", "--merge", self.draft('{"max_bullets": 9}', "start.json"))
        settings = self.home / "config.json"
        before = settings.read_text(encoding="utf-8")
        for when, pattern in (({"month": 4, "day": 31}, r"April has no day 31"), ({"month": 2, "day": 30}, r"February has no day 30")):
            with self.subTest(when=when):
                result = merge(when)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertRegex(result.stderr, pattern)
                self.assertEqual(settings.read_text(encoding="utf-8"), before)
        self.assertEqual(merge({"month": 2, "day": 29}).returncode, 0)
        self.assertEqual(self.occasions("2028-02-29T12:00:00Z")[1]["odd-day"]["when"], "today")

    def test_an_occasion_can_suggest_a_theme(self):
        pirate = self.occasions("2026-09-19T12:00:00Z")[1]["talk-like-a-pirate-day"]
        self.assertEqual(pirate["theme"], "pirate")

    def test_the_users_own_occasions(self):
        cup = {"id": "world-cup", "name": "World Cup", "when": {"from": "2027-06-24", "to": "2027-07-25"}, "lead_days": 3,
               "countdown": True, "emoji": [":soccer:", ":trophy:"], "flavor": "One football reference."}
        launch = {"id": "game-launch", "name": "Game launch", "when": {"date": "2027-03-02"}, "lead_days": 14, "countdown": True}
        self.configure(occasions={"custom": [cup, launch], "disabled": ["pi-day"]})
        before = self.occasions("2027-06-22T12:00:00Z")[1]["world-cup"]
        self.assertEqual((before["when"], before["countdown"]), ("in 2 days", "World Cup: 2 days to go"))
        during = self.occasions("2027-06-25T12:00:00Z")[1]["world-cup"]
        self.assertEqual((during["when"], during["countdown"], during["date"]), ("day 2 of 32", "World Cup: day 2 of 32", "2027-06-24 to 2027-07-25"))
        self.assertEqual(self.occasions("2027-07-26T12:00:00Z")[1], {})
        soon = self.occasions("2027-02-18T12:00:00Z")[1]["game-launch"]
        self.assertEqual(soon["countdown"], "Game launch: 12 days to go")
        self.assertNotIn("emoji", soon)
        self.assertEqual(self.occasions("2027-03-14T12:00:00Z")[1], {})                    # pi-day switched off
        listing = self.success("occasions", "--all", "--now", "2027-06-25T12:00:00Z").stdout
        self.assertIn("world-cup\ton\tWorld Cup\tday 2 of 32", listing)
        self.assertIn("pi-day\toff\tPi Day", listing)
        self.assertIn("winter-holidays\toff", listing)

    def test_occasions_can_be_switched_off_altogether(self):
        self.configure(occasions={"apply": "off"})
        head, on = self.occasions("2026-10-31T12:00:00Z")
        self.assertEqual((head["active"], on), ("0", {}))
        self.assertNotIn("make it festive", self.success("hints", "--now", "2026-10-31T12:00:00Z").stdout)

    def test_a_festive_status_carries_the_occasions_emoji_and_passes(self):
        out = self.success("headings", "--occasion", "halloween", "--seed", "fixed").stdout.splitlines()
        lines = dict(line.split("\t", 1) for line in out if "\t" in line)
        allowed = {":jack_o_lantern:", ":ghost:", ":bat:", ":spider_web:"}
        self.assertEqual(list(lines), ["Shipped", "WIP'd", "Blocked", "Heads Up"])
        self.assertTrue(all(line.split(" ")[0] in allowed and line.endswith(f"*{label}*") for label, line in lines.items()))
        festive = GOOD
        for label, line in lines.items():
            festive = festive.replace(f"*{label}*", line)
        festive = festive.replace("- Out Friday 01-09.", "- Out Friday 01-09.\n- Halloween: 4 days to go")
        plain = self.draft(GOOD, "plain.md")
        path = self.draft(festive, "festive.md")
        self.success("lint", path, "--occasion", "halloween", "--plain", plain)
        self.lint_fails(festive, r"emoji are switched off")
        two = self.draft(festive.replace("- Halloween: 4 days to go", "- Halloween: 4 days to go\n- And 13 ghosts."), "two.md")
        self.rejected("lint", two, "--occasion", "halloween", "--plain", plain, pattern=r"has 2 more lines than the plain one", status=1)
        # a day with nothing under Heads Up: the countdown may open that section, and nothing else may
        quiet_day = self.draft("*Shipped*\n- Fixed the build. Merged 14:20 UTC.\n", "quiet-day.md")
        opened = f"{lines['Shipped']}\n- Fixed the build. Merged 14:20 UTC.\n{lines['Heads Up']}\n- Halloween: 4 days to go\n"
        self.success("lint", self.draft(opened, "opened.md"), "--occasion", "halloween", "--plain", quiet_day)
        self.success("save", quiet_day, "--themed", self.draft(opened, "opened.md"), "--occasion", "halloween", "--now", "2026-10-27T22:00:00Z")
        second = self.draft(opened + "- And 13 ghosts.\n", "second.md")
        self.rejected("lint", second, "--occasion", "halloween", "--plain", quiet_day, pattern=r"has 2 more lines than the plain one", status=1)
        other = self.draft(f"{lines['Shipped']}\n- Fixed the build. Merged 14:20 UTC.\n{lines['Blocked']}\n- Halloween: 4 days to go\n", "other.md")
        self.rejected("lint", other, "--occasion", "halloween", "--plain", quiet_day, pattern=r"has a section the plain one does not: Blocked", status=1)
        both = self.success("headings", "--theme", "pirate", "--occasion", "halloween", "--seed", "fixed").stdout
        self.assertIn("theme=pirate", both)
        self.assertIn("occasion=halloween", both)
        self.assertIn("*Plunder Aboard*", both)
        self.configure(occasions={"emoji": False})
        plain_heads = self.success("headings", "--occasion", "halloween", "--seed", "fixed").stdout
        self.assertIn("Shipped\t*Shipped*", plain_heads)

    def test_a_festive_status_is_saved_with_its_occasion(self):
        plain = self.draft(GOOD, "plain.md")
        out = self.success("headings", "--occasion", "halloween", "--seed", "fixed").stdout.splitlines()
        festive = GOOD
        for label, line in (line.split("\t", 1) for line in out if "\t" in line):
            festive = festive.replace(f"*{label}*", line)
        path = self.draft(festive, "festive.md")
        self.rejected("save", plain, "--themed", path, pattern=r"needs --themed FILE with --theme ID or --occasion ID", status=2)
        self.configure(themes={"nudge_after": 1})
        self.success("save", plain, "--now", "2026-10-26T22:00:00Z")
        self.assertEqual(self.facts("window", "--now", "2026-10-27T15:00:00Z")["nudge"], "yes")
        self.success("save", plain, "--themed", path, "--occasion", "halloween", "--now", "2026-10-27T22:00:00Z")
        entry = json.loads((self.home / "history" / "log.json").read_text(encoding="utf-8"))[-1]
        self.assertEqual((entry["occasion"], entry["theme"]), ("halloween", None))
        self.assertEqual(self.facts("window", "--now", "2026-10-28T15:00:00Z")["nudge"], "no")

    def test_hints_offer_what_is_on_and_the_setup_until_it_is_done(self):
        quiet = self.success("hints", "--now", "2026-08-11T12:00:00Z").stdout
        self.assertNotIn("make it festive", quiet)
        self.assertIn('"set me up"', quiet)
        festive = self.success("hints", "--now", "2026-10-28T12:00:00Z").stdout
        self.assertIn('"make it festive" for Halloween (in 3 days)', festive)
        self.assertNotIn("make it festive", self.success("hints", "--theme", "pirate", "--now", "2026-10-28T12:00:00Z").stdout)
        self.configure(setup_done=True)
        self.assertNotIn('"set me up"', self.success("hints", "--now", "2026-08-11T12:00:00Z").stdout)

    def test_configure_merges_checked_settings_and_leaves_the_rest_alone(self):
        self.configure(banned_phrases=["ready to merge"], emoji={"mode": "sometimes", "chance": 30}, themes={"disabled": ["pig-latin"]})
        fragment = self.tmp / "fragment.json"
        fragment.write_text(json.dumps({
            "setup_done": True,
            "emoji": {"chance": 60},
            "themes": {"intensity": "seasoned"},
            "occasions": {"enabled": ["winter-holidays"], "custom": [{"id": "league-final", "name": "League final", "when": {"date": "2027-05-30"}, "lead_days": 7, "countdown": True}]},
        }), encoding="utf-8")
        result = self.success("configure", "--merge", str(fragment))
        self.assertIn("emoji, occasions, setup_done, themes", result.stdout)
        saved = json.loads((self.home / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["banned_phrases"], ["ready to merge"])
        self.assertEqual(saved["emoji"], {"mode": "sometimes", "chance": 60})
        self.assertEqual(saved["themes"], {"disabled": ["pig-latin"], "intensity": "seasoned"})
        setup = self.facts("setup", "--now", "2027-05-25T12:00:00Z")
        self.assertEqual((setup["setup_done"], setup["emoji"], setup["active_today"]), ("yes", "sometimes (60% of statuses)", "league-final"))
        self.assertIn("winter-holidays", setup["occasions_on"])
        before = (self.home / "config.json").read_text(encoding="utf-8")
        fragment.write_text(json.dumps({"emoji": {"chance": 500}, "setup_done": False}), encoding="utf-8")
        self.rejected("configure", "--merge", str(fragment), pattern=r"from 0 to 100", status=2)
        self.assertEqual((self.home / "config.json").read_text(encoding="utf-8"), before)      # a bad fragment changes nothing
        fragment.write_text(json.dumps({"banned_phrases": None}), encoding="utf-8")
        self.success("configure", "--merge", str(fragment))
        self.assertNotIn("banned_phrases", json.loads((self.home / "config.json").read_text(encoding="utf-8")))
        fragment.write_text("[1, 2]", encoding="utf-8")
        self.rejected("configure", "--merge", str(fragment), pattern=r"must hold one JSON object", status=2)

    def test_configure_removes_a_nested_null_even_when_its_parent_is_new(self):
        fragment = self.draft('{"emoji": {"mode": "always", "chance": null}, "themes": {"nudge_after": null}}', "nulls.json")
        self.success("configure", "--merge", fragment)                              # a fresh home: neither object existed
        saved = json.loads((self.home / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, {"emoji": {"mode": "always"}, "themes": {}})

    def test_a_duck_surge_respects_the_emoji_opt_out(self):
        self.configure(themes={"emoji": False})
        plain_headings = self.themed("pirate", "--surge", "ducks")
        self.assertEqual(list(plain_headings.values()), ["*Plunder Aboard*", "*On the Horizon*", "*Becalmed*", "*Scuttlebutt*"])
        self.success("lint", self.draft(self.status_from(plain_headings), "no-ducks.md"), "--theme", "pirate", "--surge", "ducks")

    def test_configure_creates_the_settings_file_when_there_is_none(self):
        fragment = self.tmp / "fragment.json"
        fragment.write_text(json.dumps({"emoji": {"mode": "always"}}), encoding="utf-8")
        self.success("configure", "--merge", str(fragment))
        self.assertEqual(self.headings("--seed", "x")[0]["emoji"], "yes")

    def test_bad_occasion_settings_are_reported_without_a_traceback(self):
        good = {"id": "league-final", "name": "League final", "when": {"date": "2027-05-30"}}
        cases = (
            ({"apply": "always"}, r"occasions 'apply' must be offer, auto or off"),
            ({"emoji": 1}, r"occasions 'emoji' must be true or false"),
            ({"enabled": ["no-such-day"]}, r"'no-such-day', which is not an occasion"),
            ({"volume": 11}, r"unknown occasions setting 'volume'"),
            ({"custom": [dict(good, id="League Final")]}, r"needs an 'id' in kebab-case"),
            ({"custom": [dict(good, name="")]}, r"needs a non-empty 'name'"),
            ({"custom": [dict(good, when={"date": "May 30"})]}, r"must be a date like"),
            ({"custom": [dict(good, when={"from": "2027-06-02", "to": "2027-06-01"})]}, r"'from' is after 'to'"),
            ({"custom": [dict(good, when={"month": 13, "day": 1})]}, r"not one of the five forms"),
            ({"custom": [dict(good, when={"nth_weekday": {"month": 11, "weekday": 8, "n": 4}})]}, r"not one of the five forms"),
            ({"custom": [dict(good, when={})]}, r"'when' must say when it is"),
            ({"custom": [dict(good, lead_days=-1)]}, r"'lead_days' must be a whole number of days"),
            ({"custom": [dict(good, emoji=["ball"])]}, r"'emoji' must be a list of emoji"),
            ({"custom": [dict(good, theme="disco")]}, r"'disco', which is not a theme"),
            ({"custom": [dict(good, colour="blue")]}, r"unknown key 'colour'"),
        )
        for settings, pattern in cases:
            with self.subTest(settings=settings):
                self.configure(occasions=settings)
                self.rejected("occasions", pattern=pattern, status=2)
        self.configure(setup_done="yes")
        self.rejected("setup", pattern=r"'setup_done' must be true or false", status=2)

    def test_every_built_in_occasion_is_well_formed(self):
        pack = json.loads((SKILL / "assets" / "occasions.json").read_text(encoding="utf-8"))["occasions"]
        self.assertEqual(len({occasion["id"] for occasion in pack}), len(pack))
        self.configure(occasions={"custom": [{key: value for key, value in occasion.items()} for occasion in pack]})
        listing = self.success("occasions", "--all", "--now", "2026-08-11T12:00:00Z").stdout.splitlines()
        self.assertEqual(len(listing), len(pack))
        for occasion in pack:
            self.assertTrue(occasion.get("flavor"), occasion["id"])

    def test_documented_settings_examples_are_accepted(self):
        """Every JSON example in the references must merge into a fresh settings file."""
        checked = 0
        for name in ("references/themes.md", "references/occasions.md", "references/setup-interview.md", "references/games.md"):
            blocks = (SKILL / name).read_text(encoding="utf-8").split("```json\n")[1:]
            for index, block in enumerate(blocks):
                body = block.split("```", 1)[0].strip()
                fragment = self.tmp / f"doc-{checked}.json"
                fragment.write_text(body if body.startswith("{") else "{" + body + "}", encoding="utf-8")
                shutil.rmtree(self.home, True)
                result = self.run_cli("configure", "--merge", str(fragment))
                self.assertEqual(result.returncode, 0, f"{name} example {index + 1}: {result.stderr}")
                checked += 1
        self.assertGreaterEqual(checked, 5)

    # ------------------------------------------------------------ campaigns, polls, streaks, achievements

    def test_a_campaign_holds_one_theme_for_a_run_of_working_days(self):
        path = self.draft(GOOD)
        self.assertEqual(self.facts("campaign")["campaign"], "none")
        self.rejected("campaign", "start", pattern=r"needs a theme id", status=2)
        self.rejected("campaign", "start", "nope", pattern=r"no theme called 'nope'", status=2)
        self.rejected("campaign", "start", "pirate", "--days", "1", pattern=r"between 2 and 20", status=2)
        started = self.facts("campaign", "start", "pirate", "--now", "2026-01-07T12:00:00Z")          # a Wednesday
        self.assertEqual((started["campaign"], started["theme"]), ("day 1 of 5", "pirate"))
        self.assertEqual(self.facts("window", "--now", "2026-01-08T12:00:00Z")["campaign"], "day 2 of 5 (pirate)")
        monday = self.facts("roll", path, "--seed", "s6", "--now", "2026-01-12T12:00:00Z")          # the weekend is not counted
        self.assertEqual((monday["campaign"], monday["theme"]), ("day 4 of 5", "pirate"))
        self.assertEqual(monday["say"], "Campaign week, day 4 of 5: Pirate.")
        self.assertNotIn("rolls", monday)
        self.assertIn('"end the campaign" to stop the pirate campaign (day 4 of 5)',
                      self.success("hints", "--now", "2026-01-12T12:00:00Z").stdout)
        anyway = self.facts("roll", path, "--seed", "s6", "--ignore-campaign", "--now", "2026-01-12T12:00:00Z")
        self.assertEqual((anyway["rolls"], anyway["theme"]), ("5", "nature"))
        self.assertEqual(self.facts("campaign", "--now", "2026-01-13T12:00:00Z")["campaign"], "day 5 of 5")
        self.assertEqual(self.facts("campaign", "--now", "2026-01-14T12:00:00Z")["campaign"], "none")
        self.assertEqual(self.facts("roll", path, "--seed", "s6", "--now", "2026-01-14T12:00:00Z")["theme"], "nature")
        self.assertNotIn("campaign", self.facts("window", "--now", "2026-01-14T12:00:00Z"))

    def test_a_campaign_gives_way_to_a_serious_day_and_can_be_ended(self):
        started = self.facts("campaign", "start", "noir", "--days", "3", "--now", "2026-01-10T12:00:00Z")    # a Saturday
        self.assertEqual((started["campaign"], started["starts"], started["theme"]), ("none", "2026-01-12", "noir"))
        weekend = self.facts("roll", self.draft(GOOD, "weekend.md"), "--seed", "s6", "--now", "2026-01-10T12:00:00Z")
        self.assertNotIn("campaign", weekend)                                      # a status on the day off is not day 1
        self.assertEqual(weekend["theme"], "nature")
        self.assertNotIn("campaign", self.facts("window", "--now", "2026-01-11T12:00:00Z"))
        self.assertEqual(self.facts("campaign", "--now", "2026-01-12T12:00:00Z")["campaign"], "day 1 of 3")
        self.assertEqual(self.facts("campaign", "--now", "2026-01-14T12:00:00Z")["campaign"], "day 3 of 3")
        self.assertEqual(self.facts("campaign", "--now", "2026-01-15T12:00:00Z")["campaign"], "none")
        serious = self.draft(GOOD.replace("Out Friday 01-09.", "Postmortem for Monday's outage is Friday."))
        hushed = self.facts("roll", serious, "--now", "2026-01-12T12:00:00Z")
        self.assertEqual(hushed["quiet"], "yes")
        self.assertNotIn("theme", hushed)
        self.assertEqual(self.facts("campaign", "end", "--now", "2026-01-12T12:00:00Z")["campaign"], "none")
        self.assertIn('"start a campaign"', self.success("hints", "--now", "2026-01-12T12:00:00Z").stdout)

    def test_the_team_can_pick_the_theme_from_a_poll(self):
        path = self.draft(GOOD)
        self.rejected("roll", path, "--pick", "1", pattern=r"there is no poll to pick from", status=2)
        self.rejected("poll", "--options", "1", pattern=r"between 2 and 5", status=2)
        self.rejected("poll", "--options", "6", pattern=r"between 2 and 5", status=2)
        poll = self.facts("poll", "--seed", "a", "--now", "2026-01-07T12:00:00Z")
        self.assertEqual(poll, self.facts("poll", "--seed", "a", "--now", "2026-01-07T12:00:00Z"))
        options = poll["options"].split(",")
        self.assertEqual(len(set(options)), 3)
        self.assertRegex(poll["line"], r"^Pick the theme of my next status with a reaction: :one: .+  :two: .+  :three: .+$")
        self.success("lint", self.draft(GOOD + f"- {poll['line']}\n", "with-poll.md"))                # the line fits a status
        self.assertIn('"the team picked 2" (or 1 to 3)', self.success("hints").stdout)
        self.rejected("roll", path, "--pick", "4", pattern=r"--pick must be between 1 and 3", status=2)
        picked = self.facts("roll", path, "--pick", "2")
        self.assertEqual((picked["theme"], picked["picked"]), (options[1], "2"))
        self.assertTrue(picked["say"].startswith("The team picked 2: "))
        self.rejected("roll", path, "--pick", "2", pattern=r"there is no poll to pick from", status=2)
        self.assertEqual(len(self.facts("poll", "--options", "5")["options"].split(",")), 5)
        self.rejected("roll", "--pick", "1", pattern=r"--pick needs the plain draft", status=2)

    def test_the_teams_pick_waits_when_the_status_is_serious(self):
        options = self.facts("poll", "--seed", "a", "--now", "2026-01-07T12:00:00Z")["options"].split(",")
        serious = self.draft(GOOD.replace("Out Friday 01-09.", "Postmortem for Monday's outage is Friday."), "serious.md")
        hushed = self.facts("roll", serious, "--pick", "2")
        self.assertEqual(hushed["quiet"], "yes")
        self.assertNotIn("theme", hushed)
        self.assertIn('"the team picked 2"', self.success("hints").stdout)        # the poll is still open
        picked = self.facts("roll", self.draft(GOOD), "--pick", "2")               # the next, ordinary status uses it
        self.assertEqual(picked["theme"], options[1])
        self.facts("poll", "--seed", "a")
        self.assertEqual(self.facts("roll", serious, "--pick", "1", "--force")["theme"], options[0])
        self.configure(themes={"disabled": "bureaucrat pirate noir nature patch-notes captains-log commentator weather telegram shakespeare pig-latin trailer".split()})
        self.rejected("poll", pattern=r"not enough themes switched on", status=2)

    def test_broken_state_is_reported_and_odd_values_are_ignored(self):
        self.home.mkdir(parents=True)
        (self.home / "state.json").write_text('{"inspiration": -3, "campaign": {"theme": "pirate", "start": "soon", "days": 5}, "poll": "yes"}', encoding="utf-8")
        self.assertEqual(self.facts("campaign")["campaign"], "none")
        self.rejected("roll", self.draft(GOOD), "--reroll", pattern=r"no inspiration banked", status=2)
        (self.home / "state.json").write_text("{not json", encoding="utf-8")
        self.rejected("campaign", pattern=r"state\.json is not valid JSON", status=2)

    def streaks(self, now):
        out = self.success("streaks", "--now", now).stdout
        counts, _, rest = out.partition("-- earned\n")
        earned, _, to_come = rest.partition("-- to come\n")
        rows = lambda block: {line.split("\t")[0]: line.split("\t") for line in block.splitlines() if "\t" in line}
        return dict(line.split("=", 1) for line in counts.splitlines() if "=" in line), rows(earned), rows(to_come)

    def test_streaks_are_worked_out_from_the_history(self):
        counts, earned, to_come = self.streaks("2026-01-05T12:00:00Z")
        self.assertEqual((counts["statuses"], counts["posting_streak"], earned), ("0", "0", {}))
        self.assertEqual(to_come["first-status"][1], "0 of 1")
        good = self.draft(GOOD, "good.md")                                                         # one shipped, one blocked
        reading = self.draft("*WIP'd*\n- Reading the gateway documentation for the retry design.\n", "reading.md")
        clear = self.draft("*Shipped*\n- Refunds retry once. Merged 14:20 UTC.\n", "clear.md")
        for day, path in (("05", good), ("06", good), ("07", reading), ("09", good), ("12", clear)):  # no status on Thursday 01-08
            self.success("save", path, "--now", f"2026-01-{day}T22:00:00Z")
        counts, earned, to_come = self.streaks("2026-01-12T23:00:00Z")
        self.assertEqual((counts["statuses"], counts["posting_streak"], counts["posting_best"]), ("5", "2", "3"))   # Friday and Monday join
        self.assertEqual((counts["shipping_streak"], counts["shipping_best"]), ("2", "2"))
        self.assertEqual((counts["unblocked_streak"], counts["unblocked_best"]), ("1", "1"))
        self.assertEqual(list(earned), ["first-status"])
        self.assertEqual(earned["first-status"][1], "2026-01-05")
        self.assertEqual((to_come["posting-5"][1], to_come["ten-statuses"][1], to_come["natural-20"][1]), ("3 of 5", "5 of 10", "0 of 1"))
        self.assertEqual(self.streaks("2026-01-13T12:00:00Z")[0]["posting_streak"], "2")           # still alive the next working day
        late = self.streaks("2026-01-14T12:00:00Z")[0]
        self.assertEqual((late["posting_streak"], late["posting_best"]), ("0", "3"))                # a missed day ends it

    def test_renaming_a_section_does_not_rewrite_the_streaks(self):
        for day in range(5, 10):                                                   # five statuses, each shipped one and blocked one
            self.success("save", self.draft(GOOD), "--now", f"2026-01-{day:02d}T22:00:00Z")
        before = self.streaks("2026-01-09T23:00:00Z")[0]
        self.assertEqual((before["shipping_best"], before["unblocked_best"]), ("5", "0"))
        self.configure(sections=["Delivered", "Doing", "Impediments", "Heads Up"])
        after = self.streaks("2026-01-09T23:00:00Z")[0]
        self.assertEqual((after["shipping_best"], after["unblocked_best"]), ("5", "0"))
        stuck = self.draft("*Impediments*\n- Sandbox credentials. Waiting on the vendor since Tue 01-06.\n", "stuck.md")
        out = self.success("save", stuck, "--now", "2026-01-12T22:00:00Z").stdout
        self.assertNotIn("Clear road", out)
        counts, earned, _ = self.streaks("2026-01-12T23:00:00Z")
        self.assertEqual((counts["unblocked_best"], counts["shipping_streak"], counts["shipping_best"]), ("0", "0", "5"))
        self.assertNotIn("unblocked-5", earned)

    def test_an_older_entry_under_other_headings_is_left_out_not_read_as_zero(self):
        history = self.home / "history"
        history.mkdir(parents=True)
        old = [{"date": f"2026-01-{day:02d}", "saved_at": f"2026-01-{day:02d}T22:00:00Z", "sections": {"Shipped": 1, "Blocked": 1}} for day in range(5, 10)]
        (history / "log.json").write_text(json.dumps(old), encoding="utf-8")
        same = self.streaks("2026-01-09T23:00:00Z")[0]                              # read by today's headings while they still match
        self.assertEqual((same["shipping_best"], same["unblocked_best"], same["statuses"]), ("5", "0", "5"))
        self.configure(sections=["Delivered", "Doing", "Impediments", "Heads Up"])
        renamed = self.streaks("2026-01-09T23:00:00Z")[0]
        self.assertEqual((renamed["shipping_best"], renamed["unblocked_best"], renamed["statuses"]), ("0", "0", "5"))

    def test_achievements_are_earned_once_and_told_as_the_settings_say(self):
        good = self.draft(GOOD.replace("*Blocked*\n- Sandbox credentials. Waiting on the vendor since Tue 01-06.\n", ""), "good.md")
        first = self.success("save", good, "--now", "2026-01-08T22:00:00Z").stdout
        self.assertIn("achievement=First of many: Filed a first status.", first)
        again = self.success("save", good, "--replace", "--now", "2026-01-08T23:00:00Z").stdout
        self.assertNotIn("achievement=", again)
        for day in ("09", "12", "13"):
            self.assertNotIn("achievement=", self.success("save", good, "--now", f"2026-01-{day}T22:00:00Z").stdout)
        self.configure(achievements={"announce": "heads-up"})
        fifth = self.success("save", good, "--now", "2026-01-14T22:00:00Z").stdout                  # five working days across a weekend
        for name in ("Full week", "On a roll", "Clear road"):
            self.assertIn(f"achievement={name}: ", fifth)
        inbox = self.success("inbox").stdout
        self.assertEqual(inbox.count("Achievement unlocked: "), 3)
        self.assertIn("- 2026-01-14 Achievement unlocked: Full week. A status on five working days in a row.", inbox)
        record = json.loads((self.home / "history" / "achievements.json").read_text(encoding="utf-8"))
        self.assertEqual(record, {"first-status": "2026-01-08", "posting-5": "2026-01-14", "shipping-5": "2026-01-14", "unblocked-5": "2026-01-14"})
        self.configure(achievements={"announce": "off"})
        big = self.draft("*Shipped*\n" + "- A thing. Merged.\n" * 5, "big.md")
        quiet = self.success("save", big, "--notes", "all", "--now", "2026-01-15T22:00:00Z").stdout    # the three announcements were used
        self.assertNotIn("achievement=", quiet)
        self.assertIn("big-day", self.streaks("2026-01-15T23:00:00Z")[1])                          # recorded all the same
        missed = self.draft("*Blocked*\n- Sandbox credentials. Waiting on the vendor since Tue 01-06.\n", "missed.md")
        self.success("save", missed, "--now", "2026-01-20T22:00:00Z")
        counts, earned, _ = self.streaks("2026-01-20T23:00:00Z")
        self.assertEqual((counts["shipping_streak"], counts["posting_streak"]), ("0", "1"))
        self.assertIn("shipping-5", earned)                                                        # once earned, kept

    def test_a_broken_achievement_record_stops_the_save_before_anything_is_written(self):
        good = self.draft(GOOD)
        self.success("note", "baked cookies", "--now", "2026-01-05T10:00:00Z")
        self.success("save", good, "--notes", "none", "--now", "2026-01-05T22:00:00Z")
        history = self.home / "history"
        record = history / "achievements.json"
        record.write_text("{not json", encoding="utf-8")
        names = ("2026-01-05.md", "log.json", "achievements.json")
        before = {name: (history / name).read_bytes() for name in names}
        later = self.draft(GOOD + "- Late addition.\n", "later.md")
        self.rejected("save", later, "--replace", "--notes", "all", "--now", "2026-01-05T23:00:00Z", pattern=r"achievements\.json is not valid JSON", status=2)
        self.assertEqual({name: (history / name).read_bytes() for name in names}, before)
        self.assertEqual(len(self.notes()), 1)                                     # the note was not used up
        self.assertFalse((history / "2026-01-06.md").exists())
        self.rejected("save", later, "--notes", "all", "--now", "2026-01-06T22:00:00Z", pattern=r"is not valid JSON", status=2)
        self.assertFalse((history / "2026-01-06.md").exists())
        record.write_text("{}", encoding="utf-8")
        self.configure(achievements={"announce": "heads-up"})
        out = self.success("save", later, "--notes", "all", "--now", "2026-01-06T22:00:00Z").stdout
        self.assertIn("achievement=First of many", out)
        self.assertEqual([line for _, line in self.notes()], ["- 2026-01-06 Achievement unlocked: First of many. Filed a first status."])

    def held(self, folder, *args, wait=0.8):
        """Run a command while this test holds the folder's lock; say whether it had to wait for it."""
        import fcntl
        import time
        folder.mkdir(parents=True, exist_ok=True)
        handle = os.open(folder, os.O_RDONLY)
        fcntl.flock(handle, fcntl.LOCK_EX)
        environment = {key: value for key, value in os.environ.items() if key != "SLACK_STANDUP_HOME"}
        process = subprocess.Popen([sys.executable, str(SCRIPT), "--home", str(self.home), *args], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment)
        try:
            time.sleep(wait)
            waited = process.poll() is None
        finally:
            os.close(handle)                                                  # releases the lock
        out, err = process.communicate(timeout=30)
        self.assertEqual(process.returncode, 0, out + err)
        return waited

    def test_every_writer_of_the_notes_and_the_state_waits_its_turn(self):
        if os.name != "posix":
            self.skipTest("advisory locks are POSIX only")
        good = self.draft(GOOD)
        self.assertTrue(self.held(self.home, "note", "baked cookies"))
        self.assertTrue(self.held(self.home, "campaign", "start", "pirate"))
        self.assertTrue(self.held(self.home, "poll"))
        self.assertTrue(self.held(self.home, "roll", good, "--pick", "1"))
        self.assertTrue(self.held(self.home, "save", good, "--notes", "none", "--now", "2026-01-05T22:00:00Z"))
        state = json.loads((self.home / "state.json").read_text(encoding="utf-8"))
        self.assertEqual((state["campaign"]["theme"], state["poll"]), ("pirate", None))

    def picks_while_held(self, count, between):
        """Start picks that have read the poll, hold them at the lock while `between` runs, then let them go."""
        import fcntl
        import time
        good = self.draft(GOOD)
        self.success("poll", "--seed", "a", "--now", "2026-01-07T12:00:00Z")
        environment = {key: value for key, value in os.environ.items() if key != "SLACK_STANDUP_HOME"}
        handle = os.open(self.home, os.O_RDONLY)
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            running = [subprocess.Popen([sys.executable, str(SCRIPT), "--home", str(self.home), "roll", good, "--pick", "2"],
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment)
                       for _ in range(count)]
            time.sleep(1.0)
            between()
        finally:
            os.close(handle)
        return [(process.returncode, out + err) for process in running for out, err in [process.communicate(timeout=30)]]

    def test_a_pick_never_clears_a_poll_it_did_not_read(self):
        def replace():
            state = json.loads((self.home / "state.json").read_text(encoding="utf-8"))
            state["poll"] = {"date": "2026-01-08", "options": ["noir", "pirate", "weather"]}
            (self.home / "state.json").write_text(json.dumps(state), encoding="utf-8")
        (result,) = self.picks_while_held(1, replace)
        self.assertEqual(result[0], 2, result)
        self.assertRegex(result[1], r"replaced or already picked")
        self.assertNotIn("theme=", result[1])
        state = json.loads((self.home / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["poll"], {"date": "2026-01-08", "options": ["noir", "pirate", "weather"]})
        self.success("roll", self.draft(GOOD), "--pick", "2")                       # the new poll can still be picked

    def test_one_poll_gives_one_pick_even_when_two_start_together(self):
        results = self.picks_while_held(2, lambda: None)
        self.assertEqual(sorted(code for code, _ in results), [0, 2], results)
        self.assertEqual(sum("theme=" in text for _, text in results), 1)
        self.assertIsNone(json.loads((self.home / "state.json").read_text(encoding="utf-8"))["poll"])

    def state_file(self):
        return json.loads((self.home / "state.json").read_text(encoding="utf-8"))

    def test_every_poll_opened_has_its_own_id_even_with_the_same_options(self):
        args = ("poll", "--seed", "a", "--now", "2026-01-07T12:00:00Z")
        first = self.facts(*args)["options"], self.state_file()["poll"]
        second = self.facts(*args)["options"], self.state_file()["poll"]
        self.assertEqual((first[0], first[1]["date"], first[1]["options"]), (second[0], second[1]["date"], second[1]["options"]))
        self.assertTrue(first[1]["id"] and second[1]["id"])
        self.assertNotEqual(first[1]["id"], second[1]["id"])

    def test_a_pick_never_clears_a_same_day_replacement_with_the_same_options(self):
        def replace():                                  # what a second default poll today writes: same date and options, new id
            state = self.state_file()
            state["poll"]["id"] = "replacement"
            (self.home / "state.json").write_text(json.dumps(state), encoding="utf-8")
        (result,) = self.picks_while_held(1, replace)
        self.assertEqual(result[0], 2, result)
        self.assertRegex(result[1], r"replaced or already picked")
        self.assertEqual(self.state_file()["poll"]["id"], "replacement")
        self.success("roll", self.draft(GOOD), "--pick", "2")                       # the new poll can still be picked

    def test_an_unchanged_poll_is_picked_and_closed(self):
        self.success("poll", "--seed", "a", "--now", "2026-01-07T12:00:00Z")
        self.assertEqual(self.facts("roll", self.draft(GOOD), "--pick", "1")["picked"], "1")
        self.assertIsNone(self.state_file()["poll"])

    def test_the_poll_id_survives_other_state_changes(self):
        self.success("poll", "--seed", "a", "--now", "2026-01-07T12:00:00Z")
        before = self.state_file()["poll"]
        self.success("roll", self.draft(GOOD), "--seed", "s2")                      # a natural 20 banks inspiration
        self.success("campaign", "start", "pirate", "--now", "2026-01-07T12:00:00Z")
        state = self.state_file()
        self.assertEqual((state["poll"], state["inspiration"]), (before, 1))
        self.assertEqual(self.facts("roll", self.draft(GOOD), "--pick", "1")["picked"], "1")
        self.assertIsNone(self.state_file()["poll"])

    def test_a_poll_from_before_ids_can_be_picked_and_is_closed(self):
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / "state.json").write_text(json.dumps({"inspiration": 0, "campaign": None, "poll": {"date": "2026-01-07", "options": ["noir", "pirate", "weather"]}}), encoding="utf-8")
        self.assertEqual(self.facts("roll", self.draft(GOOD), "--pick", "2")["theme"], "pirate")
        self.assertIsNone(self.state_file()["poll"])

    def test_a_pick_of_a_poll_from_before_ids_never_clears_its_replacement(self):
        import fcntl
        import time
        old = {"date": "2026-01-07", "options": ["noir", "pirate", "weather"]}
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / "state.json").write_text(json.dumps({"inspiration": 0, "campaign": None, "poll": old}), encoding="utf-8")
        environment = {key: value for key, value in os.environ.items() if key != "SLACK_STANDUP_HOME"}
        handle = os.open(self.home, os.O_RDONLY)
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            process = subprocess.Popen([sys.executable, str(SCRIPT), "--home", str(self.home), "roll", self.draft(GOOD), "--pick", "2"],
                                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment)
            time.sleep(1.0)
            state = self.state_file()
            state["poll"] = {**old, "id": "replacement"}                            # a new poll, even with the same options
            (self.home / "state.json").write_text(json.dumps(state), encoding="utf-8")
        finally:
            os.close(handle)
        out, err = process.communicate(timeout=30)
        self.assertEqual(process.returncode, 2, out + err)
        self.assertRegex(out + err, r"replaced or already picked")
        self.assertEqual(self.state_file()["poll"], {**old, "id": "replacement"})

    def test_a_finished_pick_does_not_take_a_later_poll_with_it(self):
        self.success("poll", "--seed", "a", "--now", "2026-01-07T12:00:00Z")
        self.success("roll", self.draft(GOOD), "--pick", "1")
        later = self.facts("poll", "--seed", "b", "--now", "2026-01-08T12:00:00Z")
        state = json.loads((self.home / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(",".join(state["poll"]["options"]), later["options"])

    def test_a_save_with_history_in_the_status_home_does_not_wait_on_itself(self):
        if os.name != "posix":
            self.skipTest("advisory locks are POSIX only")
        good = self.draft(GOOD)
        link = self.tmp / "home-link"
        (self.tmp / "elsewhere").mkdir()
        for index, (where, name) in enumerate(((self.home, "same path"), (link, "symlink"), (self.tmp / "elsewhere", "separate folder"))):
            with self.subTest(name):
                self.configure(history=str(where))
                if not link.exists():
                    link.symlink_to(self.home)
                self.success("save", good, "--notes", "all", "--date", f"2026-01-{index + 5:02d}", "--now", f"2026-01-{index + 5:02d}T22:00:00Z")
                self.assertTrue((Path(where) / f"2026-01-{index + 5:02d}.md").is_file())
                self.success("note", f"after the {name} save")                    # the home lock was let go
        lines = [line for _, line in self.notes()]                              # each save used the note before it
        self.assertEqual(len(lines), 1)
        self.assertIn("after the separate folder save", lines[0])

    def test_notes_and_achievements_written_at_the_same_moment_all_survive(self):
        self.configure(achievements={"announce": "heads-up"})
        good = self.draft(GOOD)
        environment = {key: value for key, value in os.environ.items() if key != "SLACK_STANDUP_HOME"}
        command = [sys.executable, str(SCRIPT), "--home", str(self.home)]
        self.success("note", "already waiting")
        running = [subprocess.Popen([*command, "note", f"note number {number}"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, env=environment) for number in range(6)]
        running.append(subprocess.Popen([*command, "save", good, "--notes", "none", "--now", "2026-01-05T22:00:00Z"], stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment))
        running += [subprocess.Popen([*command, "note", f"note number {number}"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True, env=environment) for number in range(6, 12)]
        for process in running:
            out, err = process.communicate(timeout=60)
            self.assertEqual(process.returncode, 0, out + err)
        lines = [line for _, line in self.notes()]
        self.assertEqual(sum("note number" in line for line in lines), 12, lines)
        self.assertEqual(sum("already waiting" in line for line in lines), 1)
        self.assertEqual(sum("Achievement unlocked: First of many" in line for line in lines), 1)

    def test_a_campaign_and_a_poll_started_at_the_same_moment_both_stick(self):
        environment = {key: value for key, value in os.environ.items() if key != "SLACK_STANDUP_HOME"}
        command = [sys.executable, str(SCRIPT), "--home", str(self.home)]
        for attempt in range(5):
            shutil.rmtree(self.home, True)
            pair = [subprocess.Popen([*command, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=environment)
                    for args in (("campaign", "start", "noir", "--now", "2026-01-07T12:00:00Z"), ("poll", "--now", "2026-01-07T12:00:00Z"))]
            for process in pair:
                out, err = process.communicate(timeout=60)
                self.assertEqual(process.returncode, 0, out + err)
            state = json.loads((self.home / "state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["campaign"]["theme"], "noir", attempt)
            self.assertEqual(len(state["poll"]["options"]), 3, attempt)

    def test_dice_achievements_need_the_roll_on_record(self):
        plain = self.draft(GOOD, "plain.md")
        themed_text = GOOD
        for label, line in self.themed("dungeon-master").items():
            themed_text = themed_text.replace(f"*{label}*", line)
        themed = self.draft(themed_text, "themed.md")
        out = self.success("save", plain, "--themed", themed, "--theme", "dungeon-master", "--now", "2026-01-05T22:00:00Z").stdout
        self.assertNotIn("Natural 20", out)
        out = self.success("save", plain, "--themed", themed, "--theme", "dungeon-master", "--roll", "20", "--now", "2026-01-06T22:00:00Z").stdout
        self.assertIn("achievement=Natural 20: Rolled a natural 20 for a theme.", out)
        counts, earned, to_come = self.streaks("2026-01-06T23:00:00Z")
        self.assertEqual(counts["themed"], "2")
        self.assertEqual(to_come["every-theme"][1], "1 of 13")
        self.assertEqual(to_come["themed-5"][1], "2 of 5")

    def test_achievements_can_be_switched_off(self):
        self.configure(achievements={"enabled": False})
        out = self.success("save", self.draft(GOOD), "--now", "2026-01-05T22:00:00Z").stdout
        self.assertNotIn("achievement=", out)
        self.assertFalse((self.home / "history" / "achievements.json").exists())
        listing = self.success("streaks", "--now", "2026-01-05T23:00:00Z").stdout
        self.assertIn("statuses=1", listing)
        self.assertNotIn("-- earned", listing)
        self.assertNotIn('"streaks"', self.success("hints").stdout)
        for settings, pattern in (({"enabled": "yes"}, r"achievements 'enabled' must be true or false"),
                                  ({"announce": "loud"}, r"achievements 'announce' must be notes, heads-up or off"),
                                  ({"volume": 11}, r"unknown achievements setting 'volume'")):
            with self.subTest(settings=settings):
                self.configure(achievements=settings)
                self.rejected("streaks", pattern=pattern, status=2)

    def test_every_built_in_achievement_is_well_formed_and_documented(self):
        pack = json.loads((SKILL / "assets" / "achievements.json").read_text(encoding="utf-8"))["achievements"]
        known = {"statuses", "posting_streak", "shipping_streak", "unblocked_streak", "shipped_in_one", "rolled", "themed", "every_theme", "festive"}
        self.assertEqual(len({item["id"] for item in pack}), len(pack))
        guide = (SKILL / "references" / "games.md").read_text(encoding="utf-8")
        for item in pack:
            with self.subTest(achievement=item["id"]):
                self.assertEqual(set(item), {"id", "name", "line", "rule"})
                (measure, target), = item["rule"].items()
                self.assertIn(measure, known)
                self.assertGreaterEqual(target, 1)
                self.assertIn(item["name"], guide)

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
