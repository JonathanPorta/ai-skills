"""Exercise the pr-review helper with a stand-in for the gh command.

These tests guard what a user would notice: a review rejected by GitHub because
one comment named a line outside the diff, a review sent under their name when
it should have waited for them, their own unsent review discarded, and a
comment landing on the wrong line. Nothing here reaches a network.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import unittest

try:
    from tests._fixtures import mkdtemp
except ImportError:
    from _fixtures import mkdtemp


ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "pr-review"
SCRIPT = SKILL / "scripts" / "review.py"
HEAD = "b7ce967c50e5ca13275b24d8825c60d74ebc3774"
TARGET = ("--repo", "platform/infra", "--pr", "9")

DIFF = """diff --git a/roles/indexer/tasks/main.yml b/roles/indexer/tasks/main.yml
index 1111111..2222222 100644
--- a/roles/indexer/tasks/main.yml
+++ b/roles/indexer/tasks/main.yml
@@ -10,6 +10,7 @@ tasks
   name: indexer
   state: present

-  enabled: false
+  enabled: true
+  daemon_reload: true
   become: true

@@ -40,3 +41,4 @@ handlers
 - name: restart
   service: indexer
+  listen: restart indexer

diff --git a/roles/indexer/README.md b/roles/indexer/README.md
new file mode 100644
index 0000000..3333333
--- /dev/null
+++ b/roles/indexer/README.md
@@ -0,0 +1,3 @@
+# indexer
+
+Runs the indexer.
diff --git a/old/notes.txt b/old/notes.txt
deleted file mode 100644
index 4444444..0000000
--- a/old/notes.txt
+++ /dev/null
@@ -1,2 +0,0 @@
--- a line that starts with dashes
-second
"""

# A stand-in for gh: it appends each call to a log and answers from files beside it.
FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
stdin = "" if sys.stdin.isatty() else sys.stdin.read()
with open(os.path.join(here, "calls.jsonl"), "a") as log:
    log.write(json.dumps({"args": sys.argv[1:], "host": os.environ.get("GH_HOST"), "stdin": stdin}) + "\n")
args = sys.argv[1:]
def answer(name, default):
    path = os.path.join(here, name)
    return open(path).read() if os.path.exists(path) else default
if os.path.exists(os.path.join(here, "fail")):
    sys.stderr.write("gh: Not Found (HTTP 404)\n"); sys.exit(1)
posted = os.path.exists(os.path.join(here, "calls.jsonl")) and '"POST"' in open(os.path.join(here, "calls.jsonl")).read().rsplit("\n", 2)[0]
if args[:2] == ["api", "user"]:
    print("ada")
elif ".head.sha" in args:
    print(answer("head-after.txt", answer("head.txt", "")).strip() if posted else answer("head.txt", "").strip())
elif "-X" in args and "DELETE" in args:
    print("{}")
elif "-X" in args and "POST" in args:
    sent = json.loads(stdin)
    print(json.dumps({"id": 77, "state": "PENDING" if "event" not in sent else {"COMMENT": "COMMENTED", "APPROVE": "APPROVED", "REQUEST_CHANGES": "CHANGES_REQUESTED"}[sent["event"]],
                      "html_url": "https://git.example.com/platform/infra/pull/9#pullrequestreview-77"}))
elif any(a.endswith("/reviews") for a in args):
    print(answer("reviews.json", "[]"))
elif any("diff" in a for a in args):
    path = os.path.join(here, "diff.txt")
    sys.stdout.buffer.write(open(path, "rb").read() if os.path.exists(path) else b"")
else:
    print(answer("facts.json", "{}"))
'''


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(mkdtemp(prefix="pr-review-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        gh = self.bin / "gh"
        gh.write_text(FAKE_GH.replace("#!/usr/bin/env python3", f"#!{sys.executable}"), encoding="utf-8")
        gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
        (self.bin / "head.txt").write_text(HEAD, encoding="utf-8")
        self.diff = self.write("change.diff", DIFF)

    def write(self, name, text):
        path = self.tmp / name
        path.write_text(text, encoding="utf-8")
        return str(path)

    def findings(self, *findings, summary="Two things before this merges.", notes=(), name="findings.json"):
        return self.write(name, json.dumps({"summary": summary, "findings": list(findings), "notes": list(notes)}))

    def run_cli(self, *args, path=None):
        environment = {key: value for key, value in os.environ.items() if key not in ("GH_HOST", "PR_REVIEW_HOME")}
        environment["PATH"] = (str(self.bin) + os.pathsep + environment.get("PATH", "")) if path is None else path
        environment["HOME"] = str(self.tmp / "home")
        return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, timeout=30, env=environment,
                              stdin=subprocess.DEVNULL)

    def success(self, *args, **kwargs):
        result = self.run_cli(*args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def rejected(self, *args, pattern=None, status=2, **kwargs):
        result = self.run_cli(*args, **kwargs)
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        if pattern:
            self.assertRegex(result.stdout + result.stderr, pattern)
        return result

    def facts(self, *args):
        out = self.success(*args).stdout.splitlines()
        return dict(line.split("=", 1) for line in out if "=" in line and "\t" not in line)

    def calls(self):
        log = self.bin / "calls.jsonl"
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []

    def payload(self, findings, *extra, mode="colleague"):
        out = self.tmp / "payload.json"
        self.success("payload", findings, "--diff", self.diff, "--mode", mode, *TARGET, "--head", HEAD, "--out", str(out), *extra)
        wrapped = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(wrapped["target"], {"repo": "platform/infra", "pr": 9, "host": "github.com"})
        return wrapped["review"]

    # ------------------------------------------------------------ which lines can carry a comment

    def test_lines_inside_hunks_can_carry_a_comment_and_no_others(self):
        table = {(row[0], row[1]): row[2] for row in (line.split("\t") for line in self.success("lines", self.diff).stdout.splitlines())}
        self.assertEqual(table[("roles/indexer/tasks/main.yml", "RIGHT")], "10-16,41-44")     # added and unchanged lines of the new file
        self.assertEqual(table[("roles/indexer/tasks/main.yml", "LEFT")], "10-15,40-42")      # removed and unchanged lines of the old one
        self.assertEqual(table[("roles/indexer/README.md", "RIGHT")], "1-3")                  # a new file
        self.assertEqual(table[("roles/indexer/README.md", "LEFT")], "")
        self.assertEqual(table[("old/notes.txt", "LEFT")], "1-2")                             # a deleted file, and a removed line that looks like a header
        only = self.success("lines", self.diff, "--path", "roles/indexer/README.md").stdout.splitlines()
        self.assertEqual(len(only), 2)

    def test_check_says_where_each_finding_lands(self):
        path = self.findings(
            {"path": "roles/indexer/tasks/main.yml", "line": 14, "comment": "Enabled whatever the state is."},
            {"path": "roles/indexer/tasks/main.yml", "line": 30, "comment": "Outside the hunks."},
            {"path": "roles/indexer/defaults/main.yml", "line": 3, "comment": "Not in the diff."},
            {"comment": "About the change as a whole."},
            {"path": "old/notes.txt", "line": 2, "side": "LEFT", "comment": "On a removed line."},
            {"path": "roles/indexer/tasks/main.yml", "start_line": 13, "line": 15, "comment": "A range."},
            {"path": "roles/indexer/tasks/main.yml", "start_line": 16, "line": 41, "comment": "A range across two hunks."},
        )
        rows = [line.split("\t") for line in self.success("check", path, "--diff", self.diff).stdout.splitlines()[:-1]]
        self.assertEqual([row[1] for row in rows], ["inline", "summary", "summary", "summary", "inline", "inline", "summary"])
        self.assertIn("roles/indexer/tasks/main.yml:30 is outside the diff's hunks on the RIGHT side", rows[1][2])
        self.assertIn("roles/indexer/defaults/main.yml is not in the diff", rows[2][2])
        self.assertEqual(rows[3][2], "no line given")
        self.assertIn(":17 is outside", rows[6][2])
        self.assertIn("3 inline, 4 in the summary", self.success("check", path, "--diff", self.diff).stdout)
        self.rejected("check", path, "--diff", self.diff, "--strict", status=1)

    # ------------------------------------------------------------ the two modes

    def test_a_colleague_review_is_pending_and_reads_like_a_person(self):
        path = self.findings(
            {"path": "roles/indexer/tasks/main.yml", "line": 14, "severity": "blocking", "title": "Enabled", "id": "F9",
             "comment": "This enables the unit whatever the state is.", "required": "Follow the state."},
            {"path": "roles/indexer/defaults/main.yml", "line": 3, "comment": "Should this default to stopped?"},
            notes=["Did not run it."])
        facts = self.facts("payload", path, "--diff", self.diff, "--mode", "colleague", *TARGET, "--head", HEAD, "--out", str(self.tmp / "payload.json"))
        self.assertEqual((facts["mode"], facts["state"], facts["inline"]), ("colleague", "pending (the user submits it)", "1"))
        self.assertEqual(facts["for"], "platform/infra#9 at b7ce967c50e5")
        self.assertIn("F2: roles/indexer/defaults/main.yml is not in the diff", facts["moved"])
        payload = json.loads((self.tmp / "payload.json").read_text(encoding="utf-8"))["review"]
        self.assertNotIn("event", payload)                                         # no event: GitHub keeps it pending
        self.assertEqual(payload["commit_id"], HEAD)
        self.assertEqual(payload["comments"], [{"path": "roles/indexer/tasks/main.yml", "line": 14, "side": "RIGHT",
                                                "body": "This enables the unit whatever the state is."}])
        self.assertEqual(payload["body"], "Two things before this merges.\n\nAlso:\n\n- `roles/indexer/defaults/main.yml:3`: Should this default to stopped?")
        self.assertNotIn("Did not run it", payload["body"])                        # that is for the user, in the conversation
        self.rejected("payload", path, "--diff", self.diff, "--mode", "colleague", *TARGET, "--head", HEAD, "--event", "APPROVE",
                      "--out", str(self.tmp / "no.json"), pattern=r"left pending for the user to submit")
        self.assertFalse((self.tmp / "no.json").exists())

    def test_a_gate_review_is_submitted_and_each_finding_can_be_closed(self):
        path = self.findings(
            {"path": "roles/indexer/tasks/main.yml", "start_line": 13, "line": 15, "severity": "blocking", "title": "Enabled while stopped",
             "comment": "The unit is enabled whatever the state is.", "evidence": "Reproduced with the defaults.",
             "required": "enabled follows the state.", "proof": "A run with state stopped leaves it disabled."},
            {"comment": "No test covers the handler.", "severity": "nit"},
            summary="One blocking finding.", notes=["The playbook was not run on a host."])
        payload = self.payload(path, "--footer", "<!-- verdict: changes requested -->", mode="gate")
        self.assertEqual(payload["event"], "COMMENT")                              # the default, and the one an author may use
        comment = payload["comments"][0]
        self.assertEqual((comment["start_line"], comment["line"], comment["start_side"], comment["side"]), (13, 15, "RIGHT", "RIGHT"))
        self.assertEqual(comment["body"], "**F1 — Blocking: Enabled while stopped**\n\nThe unit is enabled whatever the state is.\n\n"
                                          "- **Evidence:** Reproduced with the defaults.\n- **Required outcome:** enabled follows the state.\n"
                                          "- **Proof:** A run with state stopped leaves it disabled.")
        self.assertIn("### Findings outside the diff\n\n**F2 — Nit**\n\nNo test covers the handler.", payload["body"])
        self.assertIn("### Not checked\n\n- The playbook was not run on a host.", payload["body"])
        self.assertTrue(payload["body"].endswith("<!-- verdict: changes requested -->"))
        self.assertEqual(self.payload(path, "--event", "REQUEST_CHANGES", mode="gate")["event"], "REQUEST_CHANGES")

    def test_bad_findings_are_reported_without_a_traceback(self):
        good = {"path": "roles/indexer/tasks/main.yml", "line": 14, "comment": "x"}
        cases = (
            ("[]", r"must hold one JSON object"),
            ("{not json", r"is not valid JSON"),
            (json.dumps({"findings": "none"}), r"'findings' must be a list"),
            (json.dumps({"verdict": "ok"}), r"unknown key 'verdict'"),
            (json.dumps({"findings": [dict(good, comment=" ")]}), r"needs a non-empty 'comment'"),
            (json.dumps({"findings": [dict(good, severity="huge")]}), r"'severity' must be one of"),
            (json.dumps({"findings": [dict(good, side="MIDDLE")]}), r"'side' must be RIGHT"),
            (json.dumps({"findings": [dict(good, line=0)]}), r"'line' must be a line number"),
            (json.dumps({"findings": [{"line": 3, "comment": "x"}]}), r"has a line and no path"),
            (json.dumps({"findings": [dict(good, start_line=20)]}), r"'start_line' needs a 'line' at or after it"),
            (json.dumps({"findings": [dict(good, colour="red")]}), r"unknown key 'colour'"),
            (json.dumps({"notes": [""]}), r"'notes' must be a list of non-empty strings"),
            (json.dumps({"summary": "", "findings": []}), r"nothing to say"),
        )
        for text, pattern in cases:
            with self.subTest(text=text[:40]):
                self.rejected("payload", self.write("bad.json", text), "--diff", self.diff, "--mode", "colleague", *TARGET, "--head", HEAD,
                              "--out", str(self.tmp / "bad-payload.json"), pattern=pattern)
        self.rejected("payload", self.findings(good), "--diff", self.diff, "--mode", "colleague", *TARGET, "--head", "b7ce967",
                      "--out", str(self.tmp / "x.json"), pattern=r"--head must be the pull request's full head commit")
        self.rejected("check", self.findings(good), "--diff", str(self.tmp / "missing.diff"), pattern=r"cannot read diff")

    # ------------------------------------------------------------ talking to GitHub

    def test_diff_fetches_the_change_and_says_what_it_is(self):
        (self.bin / "diff.txt").write_text(DIFF, encoding="utf-8")
        (self.bin / "facts.json").write_text(json.dumps({"head": HEAD, "base": "a" * 40, "author": "grace", "state": "open", "draft": False}), encoding="utf-8")
        out = self.tmp / "fetched.diff"
        facts = self.facts("diff", "--repo", "platform/infra", "--pr", "9", "--host", "git.example.com", "--out", str(out))
        self.assertEqual((facts["head"], facts["author"], facts["draft"], facts["files"]), (HEAD, "grace", "false", "3"))
        self.assertEqual(out.read_text(encoding="utf-8"), DIFF)
        self.assertEqual({call["host"] for call in self.calls()}, {"git.example.com"})
        self.rejected("diff", "--repo", "not a repo", "--pr", "9", "--out", str(out), pattern=r"--repo must look like owner/name")
        (self.bin / "head.txt").write_text("e" * 40, encoding="utf-8")            # a push between reading the head and the diff
        self.rejected("diff", "--repo", "platform/infra", "--pr", "9", "--out", str(out), pattern=r"changed while it was being fetched \(eeeeeeeeeeee became b7ce967c50e5\)")
        (self.bin / "head.txt").write_text(HEAD, encoding="utf-8")
        (self.bin / "fail").write_text("", encoding="utf-8")
        self.rejected("diff", "--repo", "platform/infra", "--pr", "9", "--out", str(out), pattern=r"gh api .* failed: gh: Not Found")

    def test_post_leaves_a_colleague_review_pending(self):
        self.payload(self.findings({"path": "roles/indexer/tasks/main.yml", "line": 14, "comment": "Enabled whatever the state is."}))
        facts = self.facts("post", str(self.tmp / "payload.json"))                # the payload names its own pull request
        self.assertEqual((facts["state"], facts["review"], facts["inline"], facts["stale"]), ("PENDING", "77", "1", "no"))
        self.assertIn("the user opens the pull request", facts["next"])
        sent = [call for call in self.calls() if "POST" in call["args"]]
        self.assertEqual(len(sent), 1)
        self.assertIn("repos/platform/infra/pulls/9/reviews", sent[0]["args"])
        self.assertNotIn("event", json.loads(sent[0]["stdin"]))
        self.assertEqual(sent[0]["host"], "github.com")                         # the host is always explicit, never inherited

    def test_post_will_not_submit_unless_told_to(self):
        self.payload(self.findings({"path": "roles/indexer/tasks/main.yml", "line": 14, "comment": "x"}), mode="gate")
        payload = str(self.tmp / "payload.json")
        self.rejected("post", payload, pattern=r"would be submitted as COMMENT\. Pass --submit")
        self.assertEqual(self.calls(), [])                                         # it stopped before talking to GitHub
        facts = self.facts("post", payload, "--repo", "platform/infra", "--pr", "9", "--submit")
        self.assertEqual(facts["state"], "COMMENTED")
        self.assertNotIn("next", facts)
        odd = {"target": {"repo": "platform/infra", "pr": 9, "host": "github.com"}, "review": {"commit_id": HEAD, "event": "MERGE"}}
        self.rejected("post", self.write("odd.json", json.dumps(odd)), "--submit", pattern=r"unknown event 'MERGE'")
        self.rejected("post", self.write("bare.json", json.dumps({"commit_id": HEAD})), pattern=r"is not a review payload")
        self.rejected("post", self.write("other.json", '{"hello": 1}'), "--repo", "platform/infra", "--pr", "9", pattern=r"is not a review payload")

    def test_post_does_not_discard_a_pending_review_the_user_already_has(self):
        self.payload(self.findings({"path": "roles/indexer/tasks/main.yml", "line": 14, "comment": "x"}))
        payload = str(self.tmp / "payload.json")
        (self.bin / "reviews.json").write_text(json.dumps([{"id": 5, "user": "grace"}, {"id": 6, "user": "ada"}]), encoding="utf-8")
        self.rejected("post", payload, "--repo", "platform/infra", "--pr", "9", pattern=r"ada already has a pending review on this pull request \(id 6\)")
        self.assertFalse(any("POST" in call["args"] or "DELETE" in call["args"] for call in self.calls()))
        self.success("post", payload, "--repo", "platform/infra", "--pr", "9", "--replace")
        deleted = [call["args"] for call in self.calls() if "DELETE" in call["args"]]
        self.assertEqual(len(deleted), 1)
        self.assertIn("repos/platform/infra/pulls/9/reviews/6", deleted[0])        # theirs only, never another person's
        self.assertEqual(len([call for call in self.calls() if "POST" in call["args"]]), 1)

    def test_post_reads_every_page_of_reviews(self):
        self.payload(self.findings({"path": "roles/indexer/tasks/main.yml", "line": 14, "comment": "x"}))
        payload = str(self.tmp / "payload.json")
        (self.bin / "reviews.json").write_text("[]\n[]\n", encoding="utf-8")       # gh prints one array per page
        self.assertEqual(self.facts("post", payload)["state"], "PENDING")
        (self.bin / "calls.jsonl").unlink()
        (self.bin / "reviews.json").write_text('[{"id": 5, "user": "grace"}]\n[]\n[{"id": 6, "user": "ada"}]\n', encoding="utf-8")
        self.rejected("post", payload, pattern=r"ada already has a pending review on this pull request \(id 6\)")
        (self.bin / "reviews.json").write_text("not json", encoding="utf-8")
        self.rejected("post", payload, pattern=r"gh returned something that is not JSON")

    def test_post_refuses_a_review_of_a_commit_that_is_no_longer_the_head(self):
        self.payload(self.findings({"path": "roles/indexer/tasks/main.yml", "line": 14, "comment": "x"}), mode="gate")
        payload = str(self.tmp / "payload.json")
        (self.bin / "head.txt").write_text("c" * 40, encoding="utf-8")            # someone pushed after the review was written
        self.rejected("post", payload, "--submit", pattern=r"platform/infra#9 has moved: the review is about b7ce967c50e5 and the head is now cccccccccccc")
        self.assertFalse(any("POST" in call["args"] for call in self.calls()))
        (self.bin / "head.txt").write_text(HEAD, encoding="utf-8")
        (self.bin / "head-after.txt").write_text("d" * 40, encoding="utf-8")       # a push lands while it is being posted
        result = self.run_cli("post", payload, "--submit")
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertIn("stale=yes: the head moved to dddddddddddd", result.stdout)

    def test_a_payload_remembers_the_host_it_was_built_for(self):
        out = self.tmp / "enterprise.json"
        found = self.findings({"path": "roles/indexer/tasks/main.yml", "line": 14, "comment": "x"})
        environment = {key: value for key, value in os.environ.items() if key not in ("GH_HOST", "PR_REVIEW_HOME")}
        environment["PATH"] = str(self.bin) + os.pathsep + environment.get("PATH", "")
        built = subprocess.run([sys.executable, str(SCRIPT), "payload", found, "--diff", self.diff, "--mode", "colleague", *TARGET, "--head", HEAD, "--out", str(out)],
                               capture_output=True, text=True, timeout=30, env=dict(environment, GH_HOST="git.example.com"), stdin=subprocess.DEVNULL)
        self.assertEqual(built.returncode, 0, built.stderr)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["target"]["host"], "git.example.com")
        self.success("post", str(out))                                           # posted from a shell with no GH_HOST at all
        self.assertEqual({call["host"] for call in self.calls()}, {"git.example.com"})

    def test_post_will_not_send_a_payload_to_another_pull_request(self):
        self.payload(self.findings({"path": "roles/indexer/tasks/main.yml", "line": 14, "comment": "x"}))
        payload = str(self.tmp / "payload.json")
        for extra in (("--pr", "10"), ("--repo", "platform/other"), ("--host", "git.example.com")):
            self.rejected("post", payload, *extra, pattern=r"was built for platform/infra#9 on github.com, not for the pull request named here")
        self.assertEqual(self.calls(), [])
        self.success("post", payload, "--repo", "platform/infra", "--pr", "9")

    def test_quoted_paths_and_odd_line_separators_do_not_move_a_comment(self):
        odd = ('diff --git "a/caf\\303\\251 notes.txt" "b/caf\\303\\251 notes.txt"\n'
               'index 1111111..2222222 100644\n--- "a/caf\\303\\251 notes.txt"\n+++ "b/caf\\303\\251 notes.txt"\n'
               '@@ -1,1 +1,3 @@\n one\n+two\u2028+still line two\n+three\n'
               'diff --git a/with space.md b/with space.md\nindex 1111111..2222222 100644\n--- a/with space.md\t\n+++ b/with space.md\t\n'
               '@@ -1,1 +1,2 @@\n one\n+two\n'
               'diff --git a/trailing  b/trailing \nindex 1111111..2222222 100644\n--- a/trailing \t\n+++ b/trailing \t\n'
               '@@ -1,1 +1,2 @@\n one\n+two\n')
        path = self.write("odd.diff", odd)
        table = {(row[0], row[1]): row[2] for row in (line.split("\t") for line in self.success("lines", path).stdout.splitlines())}
        self.assertEqual(table[("café notes.txt", "RIGHT")], "1-3")              # the real name, and U+2028 is part of line 2
        self.assertEqual(table[("with space.md", "RIGHT")], "1-2")
        self.assertEqual(table[("trailing ", "RIGHT")], "1-2")                    # the space at the end is part of the name
        found = self.findings({"path": "café notes.txt", "line": 3, "comment": "x"}, {"path": "café notes.txt", "line": 4, "comment": "y"})
        rows = [line.split("\t")[1] for line in self.success("check", found, "--diff", path).stdout.splitlines()[:-1]]
        self.assertEqual(rows, ["inline", "summary"])

    def carriage_return_diff(self, embedded=True, ending="\n"):
        first = "+first\r+still first" if embedded else "+first"
        header = ["diff --git a/a.txt b/a.txt", "index 1111111..2222222 100644", "--- a/a.txt", "+++ b/a.txt", "@@ -0,0 +1,2 @@"]
        return "".join(record + "\n" for record in header) + "".join(record + ending for record in (first, "+second"))

    def assert_only_two_lines(self, diff):
        self.assertEqual(self.success("lines", diff).stdout.splitlines()[0], "a.txt\tRIGHT\t1-2")
        found = self.findings({"path": "a.txt", "line": 2, "comment": "x"}, {"path": "a.txt", "line": 3, "comment": "y"})
        rows = [line.split("\t")[1] for line in self.success("check", found, "--diff", diff).stdout.splitlines()[:-1]]
        self.assertEqual(rows, ["inline", "summary"])
        out = self.tmp / "cr-payload.json"
        self.success("payload", found, "--diff", diff, "--mode", "colleague", *TARGET, "--head", HEAD, "--out", str(out))
        review = json.loads(out.read_text(encoding="utf-8"))["review"]
        self.assertEqual([(c["path"], c["line"]) for c in review["comments"]], [("a.txt", 2)])

    def test_a_carriage_return_inside_a_diff_line_does_not_add_a_line(self):
        raw = self.carriage_return_diff().encode("utf-8")
        for name, data in (("lf", raw.replace(b"\r", b"")), ("cr", raw)):                # the LF-only control indexes 1-2 too
            path = self.tmp / f"{name}.diff"
            path.write_bytes(data)
            self.assert_only_two_lines(str(path))
        self.assertIn(b"\r", (self.tmp / "cr.diff").read_bytes())

    def test_diff_saves_exactly_what_gh_sent_and_the_saved_file_indexes_the_same_lines(self):
        (self.bin / "facts.json").write_text(json.dumps({"head": HEAD, "base": "a" * 40, "author": "grace", "state": "open", "draft": False}), encoding="utf-8")
        for name, embedded, ending in (("cr", True, "\n"), ("crlf", False, "\r\n")):         # a CRLF file: Git's own lines end \n, the file's lines \r\n
            raw = self.carriage_return_diff(embedded, ending).encode("utf-8")
            (self.bin / "diff.txt").write_bytes(raw)
            out = self.tmp / f"{name}-fetched.diff"
            self.assertEqual(self.facts("diff", *TARGET, "--out", str(out))["files"], "1")
            self.assertEqual(out.read_bytes(), raw)
            self.assert_only_two_lines(str(out))

    def test_without_gh_the_network_commands_say_so_and_the_rest_still_work(self):
        payload = self.findings({"path": "roles/indexer/tasks/main.yml", "line": 14, "comment": "x"})
        empty = self.tmp / "empty-bin"
        empty.mkdir()
        self.rejected("diff", "--repo", "platform/infra", "--pr", "9", "--out", str(self.tmp / "d"), path=str(empty), pattern=r"gh command line tool is not installed")
        self.success("check", payload, "--diff", self.diff, path=str(empty))

    # ------------------------------------------------------------ the profile and the published skill

    def test_the_profile_is_found_and_created_only_on_request(self):
        home = self.tmp / "reviews"
        facts = self.facts("profile", "--home", str(home))
        self.assertEqual((facts["profile"], facts["exists"]), (str(home / "profile.md"), "no"))
        self.assertFalse(home.exists())
        created = self.success("profile", "--home", str(home), "--init").stdout
        self.assertIn("created", created)
        self.assertEqual(home.stat().st_mode & 0o777, 0o700)
        (home / "profile.md").write_text("mine", encoding="utf-8")
        self.assertIn("kept", self.success("profile", "--home", str(home), "--init").stdout)
        self.assertEqual((home / "profile.md").read_text(encoding="utf-8"), "mine")

    def test_the_documented_findings_example_is_accepted(self):
        text = (SKILL / "references" / "findings-format.md").read_text(encoding="utf-8")
        example = text.split("```json\n", 1)[1].split("```", 1)[0]
        self.success("payload", self.write("example.json", example), "--diff", self.diff, "--mode", "colleague", *TARGET, "--head", HEAD,
                     "--out", str(self.tmp / "example-payload.json"))

    def test_no_private_or_personal_detail_in_the_published_skill(self):
        allowed_hosts = ("example.com", "github.com/JonathanPorta", "open-design.ai", "cli.github.com")
        for path in sorted(SKILL.rglob("*")):
            if not path.is_file() or path.suffix == ".svg" or "__pycache__" in path.parts:
                continue
            text = path.read_text(encoding="utf-8")
            for host in set(__import__("re").findall(r"https?://([^\s/)\"'|>]+(?:/[A-Za-z]+)?)", text)):
                self.assertTrue(any(ok in host for ok in allowed_hosts), f"{path.name} names {host}")


if __name__ == "__main__":
    unittest.main()
