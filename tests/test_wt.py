"""wt.sh: task worktrees that the scratch sweep can trust.

Every case runs against disposable fixtures: a bare remote, a primary checkout
that sits on a human branch, a worktree root, and an ownership directory that
the sweep reads through AI_SCRATCH_OWNERS. The helper must never switch the
primary's branch, never adopt another session's directory, never escape the
worktree root, never delete anything, and must write records in exactly the
shape scratch-sweep.sh consumes.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
try:
    from tests._fixtures import mkdtemp
except ImportError:  # discovered with -s tests: the tests dir itself is on sys.path
    from _fixtures import mkdtemp

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "ai-scratch" / "scripts"
WT = SCRIPTS / "wt.sh"
SWEEP = SCRIPTS / "scratch-sweep.sh"
OLD = "202601010000"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


class WtFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(mkdtemp(prefix="wt-test-"))
        self.cfg = self.tmp / "cfg"
        self.cfg.mkdir()
        self.owners = self.tmp / "owners"
        (self.cfg / "config").write_text(f"AI_SCRATCH_OWNERS = {self.owners}\n")
        self.primaries = self.tmp / "portaj"
        self.primaries.mkdir()
        self.wt_root = self.tmp / "worktrees" / "portaj"
        self.remote = self.tmp / "demo.git"
        subprocess.run(["git", "init", "-q", "--bare", str(self.remote)], check=True)
        git(self.remote, "symbolic-ref", "HEAD", "refs/heads/main")
        self.primary = self.primaries / "demo"
        self.primary.mkdir()
        git(self.primary, "init", "-q")
        git(self.primary, "config", "user.email", "t@example.invalid")
        git(self.primary, "config", "user.name", "Test")
        (self.primary / "f").write_text("a\n")
        git(self.primary, "add", "f")
        git(self.primary, "commit", "-qm", "init")
        git(self.primary, "remote", "add", "origin", str(self.remote))
        git(self.primary, "push", "-q", "origin", "HEAD:refs/heads/main")
        git(self.primary, "fetch", "-q", "origin")
        git(self.primary, "checkout", "-q", "-b", "human-branch")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def wt(self, *args: str, owner: str = "session-A", **extra_env: str):
        env = dict(os.environ, AI_SCRATCH_CONFIG_DIR=str(self.cfg), WT_ROOT=str(self.wt_root),
                   WT_PRIMARIES=str(self.primaries), WT_OWNER=owner)
        env.pop("AI_SCRATCH_ROOT", None)
        env.pop("WT_WORKSPACES", None)
        env.update(extra_env)
        return subprocess.run(["bash", str(WT), *args], capture_output=True, text=True, env=env, timeout=60)

    def start(self, task: str = "task1", *extra: str, owner: str = "session-A"):
        r = self.wt("start", "demo", task, "--no-fetch", *extra, owner=owner)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        path = re.search(r"^WT_PATH=(.*)$", r.stdout, re.M).group(1)
        return Path(path), r

    def record(self, task: str = "task1") -> str:
        return (self.owners / "demo" / f"{task}.json").read_text()

    def land(self, wt: Path) -> None:
        """Push the task branch and land its HEAD on origin/main (the only remote basis)."""
        git(wt, "push", "-q", "-u", "origin", "HEAD")
        git(wt, "push", "-q", "origin", "HEAD:refs/heads/main")

    def commit_in(self, wt: Path, name: str = "g") -> None:
        (wt / name).write_text("work\n")
        git(wt, "add", name)
        git(wt, "-c", "user.email=t@example.invalid", "-c", "user.name=Test", "commit", "-qm", "work")


class TestStart(WtFixture):
    def test_start_creates_a_registered_worktree_and_leaves_the_primary_branch_alone(self):
        path, r = self.start()
        self.assertEqual(path, (self.wt_root / "demo" / "task1").resolve())
        self.assertTrue((path / ".git").is_file())
        self.assertIn(f"worktree {path}", git(self.primary, "worktree", "list", "--porcelain"))
        self.assertEqual(git(self.primary, "branch", "--show-current"), "human-branch")
        self.assertEqual(git(path, "branch", "--show-current"), "jp/f/task1")
        self.assertIn("WT_RECORD=", r.stdout)
        rec = self.record()
        self.assertIn(f'"worktree": "{path}"', rec)
        self.assertIn('"owner_session": "session-A"', rec)
        self.assertIn('"complete": false', rec)
        self.assertIn('"released": false', rec)

    def test_same_owner_resumes_instead_of_duplicating(self):
        path, _ = self.start()
        r = self.wt("start", "demo", "task1", "--no-fetch")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("resumed demo/task1", r.stdout)
        self.assertEqual(len(re.findall(r"^worktree ", git(self.primary, "worktree", "list", "--porcelain"), re.M)), 2)

    def test_another_session_cannot_resume_or_take_over(self):
        self.start()
        r = self.wt("start", "demo", "task1", "--no-fetch", owner="session-B")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("owned by 'session-A'", r.stderr)
        self.assertIn('"owner_session": "session-A"', self.record())

    def test_a_released_task_name_is_not_reused(self):
        path, _ = self.start()
        self.commit_in(path)
        self.land(path)
        self.assertEqual(self.wt("finish", "demo", "task1", "--release").returncode, 0)
        r = self.wt("start", "demo", "task1", "--no-fetch")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("released", r.stderr)

    def test_path_escapes_and_odd_names_are_refused(self):
        for bad in ["../x", "a/b", "..", ".", ".git", ".hidden", "-flag", "with space", "nl\nname", "x\\y"]:
            with self.subTest(task=bad):
                r = self.wt("start", "demo", bad, "--no-fetch")
                self.assertNotEqual(r.returncode, 0)
                self.assertFalse((self.wt_root / "demo").exists() and any((self.wt_root / "demo").iterdir()))
        r = self.wt("start", "../demo", "task1", "--no-fetch")
        self.assertNotEqual(r.returncode, 0)

    def test_an_existing_directory_without_a_record_is_not_adopted(self):
        stray = self.wt_root / "demo" / "task1"
        stray.mkdir(parents=True)
        (stray / "someone-elses").write_text("x\n")
        r = self.wt("start", "demo", "task1", "--no-fetch")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("without an ownership record", r.stderr)
        self.assertTrue((stray / "someone-elses").exists())
        self.assertFalse((self.owners / "demo" / "task1.json").exists())

    def test_a_record_that_names_another_path_blocks_the_task_name(self):
        (self.owners / "demo").mkdir(parents=True)
        (self.owners / "demo" / "task1.json").write_text(
            '{\n  "worktree": "/elsewhere/task1",\n  "owner_session": "session-A",\n  "complete": false,\n  "released": false\n}\n')
        r = self.wt("start", "demo", "task1", "--no-fetch")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("different worktree", r.stderr)

    def test_a_malformed_record_is_refused_not_overwritten(self):
        (self.owners / "demo").mkdir(parents=True)
        (self.owners / "demo" / "task1.json").write_text("not json\n")
        r = self.wt("start", "demo", "task1", "--no-fetch")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("malformed", r.stderr)
        self.assertEqual((self.owners / "demo" / "task1.json").read_text(), "not json\n")

    def test_a_borrowing_primary_is_refused(self):
        alt = self.primary / ".git" / "objects" / "info" / "alternates"
        alt.write_text(f"{self.tmp}/somewhere/objects\n")
        r = self.wt("start", "demo", "task1", "--no-fetch")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("borrows objects", r.stderr)

    def test_missing_primary_is_an_error_not_a_clone(self):
        r = self.wt("start", "nope", "task1", "--no-fetch")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.wt_root / "nope").exists() and any((self.wt_root / "nope").iterdir()))

    def test_explicit_branch_and_base(self):
        path, r = self.start("task2", "--branch", "jp/b/custom", "--base", "origin/main")
        self.assertEqual(git(path, "branch", "--show-current"), "jp/b/custom")
        self.assertIn('"base": "origin/main"', self.record("task2"))


class TestListAndFinish(WtFixture):
    def test_list_shows_owner_branch_state_and_blockers(self):
        path, _ = self.start()
        (path / "dirty").write_text("x\n")
        out = self.wt("list").stdout
        self.assertRegex(out, r"demo/task1\s+session-A\s+jp/f/task1\s+.*ACTIVE\s+.*dirty \(1\)")
        out = self.wt("list", "other").stdout
        self.assertNotIn("demo/task1", out)

    def test_finish_records_completion_but_refuses_release_while_work_is_unpreserved(self):
        path, _ = self.start()
        self.commit_in(path)          # on no remote
        r = self.wt("finish", "demo", "task1", "--release")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("NOT released", r.stderr)
        rec = self.record()
        self.assertIn('"complete": true', rec)
        self.assertIn('"released": false', rec)
        self.assertIn('"unpreserved_at_finish": 1', rec)
        self.assertTrue(path.exists(), "finish deleted a worktree")

    def test_finish_releases_once_everything_is_on_a_remote_and_prints_a_plan_without_executing_it(self):
        path, _ = self.start()
        self.commit_in(path)
        self.land(path)
        r = self.wt("finish", "demo", "task1", "--release", "--note", "shipped")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("NOTHING below was executed", r.stdout)
        self.assertIn(f"worktree remove '{path}'", r.stdout)
        for line in r.stdout.splitlines():
            if "worktree remove" in line and not line.startswith("#"):
                self.assertNotIn("--force", line)
        rec = self.record()
        self.assertIn('"released": true', rec)
        self.assertIn('"complete": true', rec)
        self.assertIn('"note": "shipped"', rec)
        self.assertIn('"head_at_finish": "', rec)
        self.assertTrue(path.exists(), "finish deleted a worktree")
        self.assertIn(f"worktree {path}", git(self.primary, "worktree", "list", "--porcelain"))

    def test_finish_by_another_session_is_refused(self):
        self.start()
        r = self.wt("finish", "demo", "task1", "--release", owner="session-B")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("owned by 'session-A'", r.stderr)
        self.assertIn('"complete": false', self.record())

    def test_a_private_reflog_commit_blocks_release(self):
        path, _ = self.start()
        self.commit_in(path)
        git(path, "reset", "-q", "--hard", "origin/main")   # the commit now lives only in the worktree's reflog
        r = self.wt("finish", "demo", "task1", "--release")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no preservation basis", r.stderr)
        self.assertIn('"released": false', self.record())

    def _gh_shim(self, head: str) -> dict:
        shim = self.tmp / "shim"
        shim.mkdir(exist_ok=True)
        (shim / "gh").write_text('#!/bin/sh\necho "$@" >> "%s"\nprintf \'closed merged=true head=%s\\n\'\n' % (self.tmp / "gh-args", head))
        (shim / "gh").chmod(0o755)
        return dict(os.environ, AI_SCRATCH_CONFIG_DIR=str(self.cfg), WT_ROOT=str(self.wt_root),
                    WT_PRIMARIES=str(self.primaries), WT_OWNER="session-A", PATH=f"{shim}{os.pathsep}{os.environ['PATH']}")

    def test_the_null_object_id_in_the_private_reflog_is_not_required_history(self):
        wt, _ = self.start()
        self.land(wt)
        # A reflog entry whose new side is the all-zero id (HEAD moved to an unborn branch and
        # back) must not make the worktree unreleasable: there is nothing to preserve.
        log = Path(git(wt, "rev-parse", "--absolute-git-dir")) / "logs" / "HEAD"
        head = git(wt, "rev-parse", "HEAD")
        with log.open("a") as fh:
            fh.write(f"{head} {'0' * 40} Test <t@example.invalid> 1700000000 +0000\tcheckout: moving to unborn\n")
            fh.write(f"{'0' * 40} {head} Test <t@example.invalid> 1700000001 +0000\tcheckout: moving back\n")
        r = self.wt("finish", "demo", "task1", "--release")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("0000000000000000000000000000000000000000", r.stdout + r.stderr)
        self.assertIn('"released": true', self.record())

    def test_an_old_side_only_reflog_commit_still_blocks_release_until_preserved(self):
        wt, _ = self.start()
        self.commit_in(wt, "lost")                       # A: committed, never pushed
        lost = git(wt, "rev-parse", "HEAD")
        git(wt, "reset", "-q", "--hard", "HEAD~1")        # HEAD moves back to the landed base
        self.land(wt)
        # Rewrite the private reflog so A appears only on the OLD side of an entry that
        # went through the all-zero marker (the entry that reached A has expired).
        log = Path(git(wt, "rev-parse", "--absolute-git-dir")) / "logs" / "HEAD"
        head = git(wt, "rev-parse", "HEAD")
        log.write_text(
            f"{lost} {'0' * 40} Test <t@example.invalid> 1700000000 +0000\tcheckout: moving to unborn\n"
            f"{'0' * 40} {head} Test <t@example.invalid> 1700000001 +0000\tcheckout: moving back\n")
        r = self.wt("finish", "demo", "task1", "--release")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(lost, r.stdout + r.stderr)
        self.assertIn("NOT released", r.stdout + r.stderr)
        r = self.wt("check", "demo", "task1", "--for-removal")
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        # preserve it the way finish prescribes, then both gates pass
        git(self.primary, "update-ref", "refs/keep/task1-lost", lost)
        bundle = self.tmp / "lost.bundle"
        git(self.primary, "bundle", "create", str(bundle), "refs/keep/task1-lost")
        r = self.wt("finish", "demo", "task1", "--release", "--bundle", str(bundle))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('"released": true', self.record())
        r = self.wt("check", "demo", "task1", "--for-removal")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_merged_pr_head_alone_is_not_preservation(self):
        # Squash-merge shape: the branch was pushed, the PR merged, the remote
        # branch deleted; the commits survive only through refs/pull/N/head.
        # (wt never reads refs/pull, so what this proves is that a merged PR
        # reported by gh does not substitute for a basis once the branch is gone.)
        path, _ = self.start()
        self.commit_in(path)
        git(path, "push", "-q", "-u", "origin", "HEAD")
        git(path, "push", "-q", "origin", "--delete", "jp/f/task1")
        head = git(path, "rev-parse", "HEAD")
        env = self._gh_shim(head)
        r = subprocess.run(["bash", str(WT), "finish", "demo", "task1", "--pr", "https://github.com/x/y/pull/7", "--release"],
                           capture_output=True, text=True, env=env, timeout=60)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no preservation basis", r.stderr)
        self.assertIn("update-ref refs/keep/task1-", r.stderr)
        rec = self.record()
        self.assertIn('"released": false', rec)
        self.assertIn('"pr_state": "closed merged=true head=%s"' % head, rec)
        self.assertIn("api repos/x/y/pulls/7 --jq", (self.tmp / "gh-args").read_text())

    def test_reachability_from_the_remote_default_branch_is_a_basis(self):
        # The work landed on origin/main while the task branch itself was never pushed.
        path, _ = self.start()
        self.commit_in(path)
        head = git(path, "rev-parse", "HEAD")
        git(self.primary, "push", "-q", "origin", f"{head}:refs/heads/main")
        r = self.wt("finish", "demo", "task1", "--release")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        rec = self.record()
        self.assertIn('"released": true', rec)
        self.assertIn("on origin/main", rec)
        self.assertIn('"upstream": ""', rec)

    def test_a_live_task_branch_tip_alone_is_not_preservation(self):
        # Pushed to its own branch on origin but not on the default branch:
        # the branch can be deleted by a later merge, so it is not a basis.
        path, _ = self.start()
        self.commit_in(path)
        git(path, "push", "-q", "-u", "origin", "HEAD")
        self.assertEqual(git(self.remote, "rev-parse", "refs/heads/jp/f/task1"), git(path, "rev-parse", "HEAD"))
        r = self.wt("finish", "demo", "task1", "--release")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no preservation basis", r.stderr)
        self.assertIn('"released": false', self.record())
        self.assertNotIn("live tip", self.record())
        # Landing it on the default branch is a basis.
        git(path, "push", "-q", "origin", "HEAD:refs/heads/main")
        self.assertEqual(self.wt("finish", "demo", "task1", "--release").returncode, 0)
        self.assertIn("on origin/main", self.record())

    def test_a_hand_set_origin_head_does_not_make_a_task_branch_the_default(self):
        path, _ = self.start()
        self.commit_in(path)
        git(path, "push", "-q", "-u", "origin", "HEAD")
        git(self.primary, "remote", "set-head", "origin", "jp/f/task1")   # cached symref now names the task branch
        r = self.wt("finish", "demo", "task1", "--release")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn('"released": false', self.record())
        self.assertNotIn("on origin/jp/f/task1", self.record())

    def test_landed_work_stays_preserved_after_the_task_branch_is_deleted(self):
        path, _ = self.start()
        self.commit_in(path)
        self.land(path)
        git(self.remote, "update-ref", "-d", "refs/heads/jp/f/task1")
        r = self.wt("finish", "demo", "task1", "--release")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("on origin/main", self.record())

    def _keep_and_bundle(self, shas: list, name: str = "keeps.bundle") -> Path:
        for sha in shas:
            git(self.primary, "update-ref", f"refs/keep/task1-{sha[:7]}", sha)
        bundle = self.tmp / name
        git(self.primary, "bundle", "create", str(bundle), *[f"refs/keep/task1-{sha[:7]}" for sha in shas])
        return bundle

    def test_local_keep_refs_plus_a_restore_tested_bundle_release_unpublished_history(self):
        path, _ = self.start()
        self.commit_in(path)
        self.commit_in(path, "h")
        sha2 = git(path, "rev-parse", "HEAD")
        git(path, "reset", "-q", "--hard", "origin/main")   # both commits now live only in the reflog
        bundle = self._keep_and_bundle([sha2])               # the first commit is an ancestor of sha2
        r = self.wt("finish", "demo", "task1", "--bundle", str(bundle), "--release")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        rec = self.record()
        self.assertIn('"released": true', rec)
        self.assertIn('"preserved_bundle": "%s"' % bundle, rec)
        self.assertIn('"preserved_bundle_sha256": "', rec)
        self.assertIn(sha2, rec.split('"preserved_bundle_commits"')[1].split("\n")[0])
        self.assertIn("refs/keep/task1-%s + bundle" % sha2[:7], rec)
        self.assertEqual(self.wt("check", "demo", "task1", "--for-removal").returncode, 0)

    def test_a_bundle_missing_a_required_commit_is_incomplete_evidence(self):
        path, _ = self.start()
        self.commit_in(path)
        sha1 = git(path, "rev-parse", "HEAD")
        git(path, "reset", "-q", "--hard", "origin/main")
        self.commit_in(path, "h")
        sha2 = git(path, "rev-parse", "HEAD")                 # sha1 is NOT an ancestor of sha2
        git(path, "reset", "-q", "--hard", "origin/main")
        bundle = self._keep_and_bundle([sha2])
        r = self.wt("finish", "demo", "task1", "--bundle", str(bundle), "--release")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(sha1, r.stderr)
        self.assertIn('"released": false', self.record())
        git(self.primary, "update-ref", f"refs/keep/task1-{sha1[:7]}", sha1)   # a keep ref without the bundle is not enough
        r = self.wt("finish", "demo", "task1", "--bundle", str(bundle), "--release")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(sha1, r.stderr)

    def test_changed_evidence_fails_the_validator(self):
        path, _ = self.start()
        self.commit_in(path)
        sha = git(path, "rev-parse", "HEAD")
        git(path, "reset", "-q", "--hard", "origin/main")
        bundle = self._keep_and_bundle([sha])
        self.assertEqual(self.wt("finish", "demo", "task1", "--bundle", str(bundle), "--release").returncode, 0)
        self.assertEqual(self.wt("check", "demo", "task1", "--for-removal").returncode, 0)
        self.commit_in(path, "later")                         # new unpublished work after the release
        later = git(path, "rev-parse", "HEAD")
        git(path, "reset", "-q", "--hard", "origin/main")
        r = self.wt("check", "demo", "task1", "--for-removal")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("UNPRESERVED", r.stdout)
        bundle2 = self._keep_and_bundle([sha, later], "keeps2.bundle")
        shutil.copy(bundle2, bundle)                          # the recorded file replaced: sha256 no longer matches
        r = self.wt("check", "demo", "task1", "--for-removal")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("changed since it was recorded", r.stdout)
        self.assertEqual(self.wt("finish", "demo", "task1", "--bundle", str(bundle), "--release").returncode, 0)
        self.assertEqual(self.wt("check", "demo", "task1", "--for-removal").returncode, 0)

    def test_no_fetch_does_not_trust_a_stale_default_branch_ref(self):
        path, _ = self.start()
        self.commit_in(path)
        head = git(path, "rev-parse", "HEAD")
        git(self.primary, "push", "-q", "origin", f"{head}:refs/heads/main")
        self.assertEqual(self.wt("finish", "demo", "task1", "--release").returncode, 0)
        git(self.remote, "update-ref", "refs/heads/main", git(self.remote, "rev-parse", "main~1"))   # origin/main rewound; the local tracking ref is stale
        r = self.wt("check", "demo", "task1", "--for-removal", "--no-fetch")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("offline", r.stdout)
        r = self.wt("finish", "demo", "task1", "--release", "--no-fetch")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('"released": false', self.record())
        r = self.wt("check", "demo", "task1", "--for-removal")
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("UNPRESERVED", r.stdout)

    def test_finish_and_check_share_the_gate_list(self):
        path, _ = self.start()
        self.commit_in(path)
        self.land(path)
        git(self.primary, "worktree", "lock", "--reason", "in use", str(path))
        r = self.wt("finish", "demo", "task1", "--release")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not locked", r.stderr)
        self.assertIn('"released": false', self.record())
        git(self.primary, "worktree", "unlock", str(path))
        self.assertEqual(self.wt("finish", "demo", "task1", "--release").returncode, 0)
        self.assertEqual(self.wt("check", "demo", "task1", "--for-removal").returncode, 0)

    def test_the_repository_comes_from_git_not_from_the_record(self):
        path, _ = self.start()
        self.commit_in(path)
        sha = git(path, "rev-parse", "HEAD")
        git(path, "reset", "-q", "--hard", "origin/main")
        clone = self.tmp / "clone"
        subprocess.run(["git", "clone", "-q", str(self.primary), str(clone)], check=True, capture_output=True)
        git(clone, "fetch", "-q", str(self.primary), f"{sha}:refs/keep/task1-{sha[:7]}")
        bundle = self.tmp / "clone.bundle"
        git(clone, "bundle", "create", str(bundle), f"refs/keep/task1-{sha[:7]}")
        rec_path = self.owners / "demo" / "task1.json"
        rec_path.write_text(rec_path.read_text().replace('"primary": "%s"' % os.path.realpath(self.primary), '"primary": "%s"' % clone))
        r = self.wt("finish", "demo", "task1", "--bundle", str(bundle), "--release")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("worktree belongs to", r.stderr)
        self.assertIn('"released": false', self.record())
        r = self.wt("check", "demo", "task1")
        self.assertIn("FAIL  repository", r.stdout)

    def test_a_bundle_inside_the_worktree_is_refused(self):
        path, _ = self.start()
        self.commit_in(path)
        sha = git(path, "rev-parse", "HEAD")
        git(path, "reset", "-q", "--hard", "origin/main")
        git(self.primary, "update-ref", f"refs/keep/task1-{sha[:7]}", sha)
        (self.primary / ".git" / "info").mkdir(exist_ok=True)
        (self.primary / ".git" / "info" / "exclude").write_text(".tmp/\n")   # so the tree stays clean; only the location check can refuse
        inside = path / ".tmp"
        inside.mkdir()
        bundle = inside / "k.bundle"
        git(self.primary, "bundle", "create", str(bundle), f"refs/keep/task1-{sha[:7]}")
        self.assertEqual(git(path, "status", "--porcelain"), "")
        r = self.wt("finish", "demo", "task1", "--bundle", str(bundle), "--release")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("inside the worktree", r.stderr + r.stdout)
        self.assertIn('"released": false', self.record())
        link = self.tmp / "link.bundle"
        link.symlink_to(bundle)
        r = self.wt("finish", "demo", "task1", "--bundle", str(link), "--release")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("symlink", r.stderr + r.stdout)
        self.assertIn('"released": false', self.record())

    def test_a_full_bundle_with_the_default_branch_restores(self):
        path, _ = self.start()
        self.commit_in(path)
        sha = git(path, "rev-parse", "HEAD")
        git(path, "reset", "-q", "--hard", "origin/main")
        git(self.primary, "update-ref", f"refs/keep/task1-{sha[:7]}", sha)
        bundle = self.tmp / "all.bundle"
        git(self.primary, "bundle", "create", str(bundle), "--all")
        r = self.wt("finish", "demo", "task1", "--bundle", str(bundle), "--release")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn('"released": true', self.record())

    def test_the_printed_remedy_runs_and_then_releases(self):
        path, _ = self.start()
        self.commit_in(path)
        sha = git(path, "rev-parse", "HEAD")
        git(path, "reset", "-q", "--hard", "origin/main")
        env = dict(os.environ, AI_SCRATCH_CONFIG_DIR=str(self.cfg), WT_ROOT=str(self.wt_root),
                   WT_PRIMARIES=str(self.primaries), WT_OWNER="session-A", WT_BUNDLES=str(self.tmp / "bundles"))
        r = subprocess.run(["bash", str(WT), "finish", "demo", "task1", "--release"], capture_output=True, text=True, env=env, timeout=60)
        self.assertNotEqual(r.returncode, 0)
        remedy = "set -e\n" + "\n".join(l.strip() for l in r.stderr.splitlines() if l.startswith("  "))
        self.assertIn("mkdir -p", remedy)
        done = subprocess.run(["bash", "-c", remedy], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, remedy + done.stderr)
        bundle = self.tmp / "bundles" / "demo-task1-keeps.bundle"
        self.assertTrue(bundle.exists())
        r = subprocess.run(["bash", str(WT), "finish", "demo", "task1", "--bundle", str(bundle), "--release"], capture_output=True, text=True, env=env, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn('"released": true', self.record())
        self.assertIn(sha, self.record())

    def test_the_plan_runs_the_same_validator(self):
        path, _ = self.start()
        self.commit_in(path)
        self.land(path)
        r = self.wt("finish", "demo", "task1", "--release")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("check 'demo' 'task1' --for-removal", r.stdout)
        plan = self._plan_checks(r.stdout)
        self.assertEqual(subprocess.run(["bash", "-c", plan], capture_output=True, text=True).returncode, 0, plan)
        self.commit_in(path, "h")
        git(path, "reset", "-q", "--hard", "origin/jp/f/task1")
        self.assertNotEqual(subprocess.run(["bash", "-c", plan], capture_output=True, text=True).returncode, 0,
                            "the plan passed with an unpreserved reflog commit")
        self.assertTrue(path.exists())

    def test_a_later_finish_that_finds_unpreserved_work_withdraws_the_release(self):
        path, _ = self.start()
        self.commit_in(path)
        self.land(path)
        self.assertEqual(self.wt("finish", "demo", "task1", "--release").returncode, 0)
        self.assertIn('"released": true', self.record())
        self.commit_in(path, "h")
        git(path, "reset", "-q", "--hard", "origin/jp/f/task1")   # the commit survives only in the private reflog
        r = self.wt("finish", "demo", "task1", "--release")
        self.assertNotEqual(r.returncode, 0)
        rec = self.record()
        self.assertIn('"released": false', rec)
        self.assertIn('"released_at": ""', rec)
        self.assertIn('"unpreserved_at_finish": 1', rec)

    def test_an_unreachable_origin_records_nothing_and_keeps_the_record(self):
        path, _ = self.start()
        before = self.record()
        git(self.primary, "remote", "set-url", "origin", str(self.tmp / "nowhere.git"))
        r = self.wt("finish", "demo", "task1", "--release")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("cannot assess preservation", r.stderr)
        self.assertEqual(self.record(), before)
        self.assertEqual(self.wt("list").returncode, 0)

    def test_the_reflog_check_does_not_depend_on_the_record_naming_the_primary(self):
        path, _ = self.start()
        self.commit_in(path)
        self.land(path)
        self.commit_in(path, "h")
        git(path, "reset", "-q", "--hard", "origin/jp/f/task1")
        rec_path = self.owners / "demo" / "task1.json"
        rec_path.write_text("\n".join(l for l in rec_path.read_text().splitlines() if '"primary"' not in l) + "\n")
        r = self.wt("finish", "demo", "task1", "--release")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no preservation basis", r.stderr)
        self.assertIn('"released": false', self.record())

    def test_a_never_pushed_branch_records_no_upstream(self):
        path, _ = self.start()
        self.commit_in(path)
        r = self.wt("finish", "demo", "task1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('"upstream": ""', self.record())
        self.assertIn('"unpreserved_at_finish": 1', self.record())

    def test_the_worktree_root_may_not_be_the_primaries_directory(self):
        env = dict(os.environ, AI_SCRATCH_CONFIG_DIR=str(self.cfg), WT_ROOT=str(self.primaries),
                   WT_PRIMARIES=str(self.primaries), WT_OWNER="session-A")
        r = subprocess.run(["bash", str(WT), "start", "demo", "tf", "--no-fetch"], capture_output=True, text=True, env=env)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.primary / "tf").exists())
        self.assertEqual(git(self.primary, "status", "--porcelain"), "")

    def test_a_worktree_root_under_a_temp_directory_is_refused_as_configuration(self):
        for root in ("/tmp/wt-root-test", "/private/tmp/wt-root-test", "/var/tmp/wt-root-test"):
            with self.subTest(root=root):
                env = dict(os.environ, AI_SCRATCH_CONFIG_DIR=str(self.cfg), WT_ROOT=root,
                           WT_PRIMARIES=str(self.primaries), WT_OWNER="session-A")
                for cmd in (["start", "demo", "tt", "--no-fetch"], ["list"]):
                    r = subprocess.run(["bash", str(WT), *cmd], capture_output=True, text=True, env=env)
                    self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                    self.assertIn("temp directory", r.stderr)
                    self.assertIn("WT_ROOT", r.stderr)
                self.assertFalse(Path(root).exists())
        self.assertEqual(git(self.primary, "status", "--porcelain"), "")

    def test_a_missing_top_level_prefix_resolves_to_a_single_slash_path(self):
        # On Linux /private does not exist, so the nearest existing ancestor of
        # /private/tmp/x is "/" and a naive join produced "//private/tmp/x", which no
        # single-slash temp prefix matched. Exercise the resolver function directly with
        # a prefix that is missing on every platform.
        func = subprocess.run(
            ["sed", "-n", "/^physical_prefix() {/,/^}/p", str(WT)], capture_output=True, text=True
        ).stdout
        self.assertIn("printf", func)
        missing = f"/wt-missing-top-{os.getpid()}/private/tmp/x"
        r = subprocess.run(["bash", "-c", func + '\nphysical_prefix WT_ROOT "$1"', "_", missing],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, missing)
        self.assertNotIn("//", r.stdout)
        # the root itself still resolves to "/"
        r = subprocess.run(["bash", "-c", func + '\nphysical_prefix WT_ROOT /'], capture_output=True, text=True)
        self.assertEqual(r.stdout, "/")

    def test_a_worktree_root_inside_the_primaries_directory_is_refused_before_any_command(self):
        inside = self.primaries / "worktrees"
        env = dict(os.environ, AI_SCRATCH_CONFIG_DIR=str(self.cfg), WT_ROOT=str(inside),
                   WT_PRIMARIES=str(self.primaries), WT_OWNER="session-A")
        r = subprocess.run(["bash", str(WT), "list"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("beside or inside the canonical checkouts", r.stderr)
        self.assertFalse(inside.exists())
        # and the other way round
        env["WT_ROOT"] = str(self.tmp)
        r = subprocess.run(["bash", str(WT), "list"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("inside WT_ROOT", r.stderr)

    def test_a_temp_root_set_in_the_config_file_is_refused_too(self):
        (self.cfg / "config").write_text(f"AI_SCRATCH_OWNERS = {self.owners}\nWT_ROOT = /tmp/from-config\n")
        env = dict(os.environ, AI_SCRATCH_CONFIG_DIR=str(self.cfg), WT_PRIMARIES=str(self.primaries), WT_OWNER="session-A")
        env.pop("WT_ROOT", None)
        r = subprocess.run(["bash", str(WT), "start", "demo", "tc", "--no-fetch"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("~/.ai-scratch/config", r.stderr)
        self.assertFalse(Path("/tmp/from-config").exists())

    def test_dot_dot_through_missing_components_cannot_escape_the_guards(self):
        allowed = self.tmp / "allowed"; allowed.mkdir()
        cases = {
            "primaries via ..": f"{allowed}/missing/../../portaj/worktrees",
            "temp via ..": f"{allowed}/missing/../../../../../../../tmp/x",
            "dot component": f"{allowed}/missing/./x",
        }
        for name, root in cases.items():
            with self.subTest(case=name):
                env = dict(os.environ, AI_SCRATCH_CONFIG_DIR=str(self.cfg), WT_ROOT=root,
                           WT_PRIMARIES=str(self.primaries), WT_OWNER="session-A")
                r = subprocess.run(["bash", str(WT), "start", "demo", "tx", "--no-fetch"], capture_output=True, text=True, env=env)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("unresolvable", r.stderr)
                self.assertFalse((allowed / "missing").exists())
                self.assertFalse((self.primaries / "worktrees").exists())
        # a symlink alias of the primaries directory is seen through
        alias = self.tmp / "alias"; alias.symlink_to(self.primaries)
        env = dict(os.environ, AI_SCRATCH_CONFIG_DIR=str(self.cfg), WT_ROOT=str(alias / "worktrees"),
                   WT_PRIMARIES=str(self.primaries), WT_OWNER="session-A")
        r = subprocess.run(["bash", str(WT), "list"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("beside or inside the canonical checkouts", r.stderr)
        # and the same via the config file
        (self.cfg / "config").write_text(f"AI_SCRATCH_OWNERS = {self.owners}\nWT_ROOT = {allowed}/missing/../../portaj/worktrees\n")
        env = dict(os.environ, AI_SCRATCH_CONFIG_DIR=str(self.cfg), WT_PRIMARIES=str(self.primaries), WT_OWNER="session-A")
        env.pop("WT_ROOT", None)
        r = subprocess.run(["bash", str(WT), "list"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        # allowed control: a not-yet-existing plain root under the fixture works
        env = dict(os.environ, AI_SCRATCH_CONFIG_DIR=str(self.cfg), WT_ROOT=str(allowed / "new" / "portaj"),
                   WT_PRIMARIES=str(self.primaries), WT_OWNER="session-A")
        (self.cfg / "config").write_text(f"AI_SCRATCH_OWNERS = {self.owners}\n")
        r = subprocess.run(["bash", str(WT), "start", "demo", "ok1", "--no-fetch"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((allowed / "new" / "portaj" / "demo" / "ok1").is_dir())

    def test_a_missing_but_registered_worktree_is_reported_not_recreated(self):
        path, _ = self.start()
        shutil.rmtree(path)
        r = self.wt("start", "demo", "task1", "--no-fetch")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("still registered", r.stderr)
        self.assertIn("worktree remove", r.stderr)
        self.assertFalse(path.exists())

    def test_list_names_a_malformed_record(self):
        (self.owners / "demo").mkdir(parents=True)
        (self.owners / "demo" / "broken.json").write_text("not json\n")
        out = self.wt("list").stdout
        self.assertRegex(out, r"demo/broken\s.*MALFORMED\s+fix .*broken\.json")

    def test_tilde_and_relative_roots_from_config(self):
        home = self.tmp / "home"
        home.mkdir()
        (self.cfg / "config").write_text(f"AI_SCRATCH_OWNERS = {self.owners}\nWT_ROOT = ~/wtroot\n")
        env = dict(os.environ, AI_SCRATCH_CONFIG_DIR=str(self.cfg), WT_PRIMARIES=str(self.primaries),
                   WT_OWNER="session-A", HOME=str(home))
        env.pop("WT_ROOT", None)
        r = subprocess.run(["bash", str(WT), "start", "demo", "t1", "--no-fetch"], capture_output=True, text=True, env=env, cwd=str(self.tmp))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((home / "wtroot" / "demo" / "t1" / ".git").exists())
        self.assertFalse((self.tmp / "~").exists())
        (self.cfg / "config").write_text(f"AI_SCRATCH_OWNERS = {self.owners}\nWT_ROOT = relative/root\n")
        r = subprocess.run(["bash", str(WT), "start", "demo", "t2", "--no-fetch"], capture_output=True, text=True, env=env, cwd=str(self.tmp))
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.tmp / "relative").exists())

    def _plan_checks(self, stdout: str) -> str:
        """The printed plan minus comments and the removal line, runnable under set -e."""
        lines = [l for l in stdout.splitlines() if l and not l.startswith("#") and "worktree remove" not in l
                 and not l.startswith("recorded") and not l.startswith("  ")]
        return "set -e\n" + "\n".join(lines) + "\n"

    def test_the_printed_plan_runs_and_stops_on_a_lock_or_a_quote_in_the_branch(self):
        path, _ = self.start("quoted", "--branch", "jp/f/it's")
        self.commit_in(path)
        self.land(path)
        r = self.wt("finish", "demo", "quoted", "--release")
        self.assertEqual(r.returncode, 0, r.stderr)
        plan = self._plan_checks(r.stdout)
        self.assertEqual(subprocess.run(["bash", "-c", plan], capture_output=True, text=True).returncode, 0, plan)
        git(self.primary, "worktree", "lock", "--reason", "in use", str(path))
        self.assertNotEqual(subprocess.run(["bash", "-c", plan], capture_output=True, text=True).returncode, 0,
                            "a locked worktree passed the plan's first check")
        git(self.primary, "worktree", "unlock", str(path))
        self.assertTrue(path.exists())

    def test_a_plain_finish_after_a_release_withdraws_it_and_says_so(self):
        path, _ = self.start()
        self.commit_in(path)
        self.land(path)
        self.assertEqual(self.wt("finish", "demo", "task1", "--release").returncode, 0)
        r = self.wt("finish", "demo", "task1", "--note", "again")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("WITHDRAWN", r.stderr)
        self.assertIn('"released": false', self.record())

    def test_the_sweep_consumes_the_records_wt_writes(self):
        done, _ = self.start("done")
        self.commit_in(done)
        self.land(done)
        self.assertEqual(self.wt("finish", "demo", "done", "--release").returncode, 0)
        busy, _ = self.start("busy")
        subprocess.run(["find", str(self.wt_root), "-exec", "touch", "-t", OLD, "{}", ";"], capture_output=True)
        env = dict(os.environ, AI_SCRATCH_CONFIG_DIR=str(self.cfg))
        env.pop("AI_SCRATCH_ROOT", None)
        out = subprocess.run(["bash", str(SWEEP), "--root", str(self.wt_root / "demo"), "--verbose"],
                             capture_output=True, text=True, env=env, timeout=120).stdout
        self.assertRegex(out, r"FREE\s+done\b")
        self.assertRegex(out, r"KEEP\s+busy\s.*owner record not released")


class TestWorkspaces(WtFixture):
    """WT_WORKSPACES: primaries nested in plain parent directories, and `relocate`."""

    def make_repo(self, path: Path) -> Path:
        path.mkdir(parents=True)
        git(path, "init", "-q")
        # Explicit and portable: do not depend on init.defaultBranch (unset means master).
        git(path, "symbolic-ref", "HEAD", "refs/heads/main")
        git(path, "config", "user.email", "t@example.invalid")
        git(path, "config", "user.name", "Test")
        (path / "f").write_text("a\n")
        git(path, "add", "f")
        git(path, "commit", "-qm", "init")
        return path

    def move_into_workspace(self, ws: str = "demo") -> Path:
        """Simulate the reorganisation: primaries/demo becomes primaries/<ws>/demo."""
        stage = self.tmp / "stage"
        shutil.move(str(self.primary), str(stage))
        (self.primaries / ws).mkdir(exist_ok=True)
        new = self.primaries / ws / "demo"
        shutil.move(str(stage), str(new))
        return new

    def snapshot(self) -> dict:
        return {p.name: p.read_text() for p in (self.owners / "demo").glob("*")}

    def test_default_behaviour_is_unchanged_without_workspaces(self):
        path, _ = self.start()
        self.assertEqual(git(path, "rev-parse", "--git-common-dir"), str(Path(os.path.realpath(self.primary)) / ".git"))
        r = self.wt("start", "nope", "t", "--no-fetch")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(f"no primary checkout at {self.primaries}/nope", r.stderr)
        # An unrelated WT_WORKSPACES entry does not change a plain primary.
        (self.primaries / "ws").mkdir()
        r = self.wt("start", "demo", "t2", "--no-fetch", WT_WORKSPACES="ws")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_nested_primary_is_found_through_workspaces(self):
        self.make_repo(self.primaries / "ws" / "other")
        r = self.wt("start", "other", "t", "--no-fetch")
        self.assertNotEqual(r.returncode, 0)
        r = self.wt("start", "other", "t", "--no-fetch", WT_WORKSPACES="ws")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('"primary": "%s"' % os.path.realpath(self.primaries / "ws" / "other"), (self.owners / "other" / "t.json").read_text())

    def test_workspaces_come_from_the_config_file_when_the_environment_is_silent(self):
        self.make_repo(self.primaries / "ws" / "other")
        with (self.cfg / "config").open("a") as fh:
            fh.write("WT_WORKSPACES = ws\n")
        r = self.wt("start", "other", "t", "--no-fetch")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_plain_directory_with_a_nested_primary_of_the_same_name_resolves_to_the_nested_one(self):
        new = self.move_into_workspace("demo")
        self.assertFalse((self.primaries / "demo" / ".git").exists())
        self.assertNotEqual(self.wt("start", "demo", "t", "--no-fetch").returncode, 0)
        (self.primaries / "elsewhere").mkdir()
        r = self.wt("start", "demo", "t", "--no-fetch", WT_WORKSPACES="elsewhere")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not a git working tree", r.stderr)
        self.assertIn("WT_WORKSPACES", r.stderr)
        r = self.wt("start", "demo", "t", "--no-fetch", WT_WORKSPACES="demo")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('"primary": "%s"' % os.path.realpath(new), self.record("t"))

    def test_two_matching_workspaces_are_refused_by_name(self):
        self.make_repo(self.primaries / "ws1" / "other")
        self.make_repo(self.primaries / "ws2" / "other")
        r = self.wt("start", "other", "t", "--no-fetch", WT_WORKSPACES="ws1 ws2")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("ambiguous", r.stderr)
        self.assertIn("ws1/other", r.stderr)
        self.assertIn("ws2/other", r.stderr)
        self.assertFalse((self.owners / "other").exists() and any((self.owners / "other").iterdir()))

    def test_a_direct_git_primary_wins_over_workspaces(self):
        self.make_repo(self.primaries / "ws" / "demo")
        r = self.wt("start", "demo", "t2", "--no-fetch", WT_WORKSPACES="ws")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('"primary": "%s"' % os.path.realpath(self.primary), self.record("t2"))

    def test_bad_workspace_names_are_a_configuration_error(self):
        for bad in ("a/b", "..", "-x", "a..b", "/abs"):
            with self.subTest(bad=bad):
                r = self.wt("list", WT_WORKSPACES=f"ok {bad}")
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("WT_WORKSPACES", r.stderr)

    def test_start_fails_fast_when_the_primary_directory_is_not_a_git_tree(self):
        (self.primaries / "plain").mkdir()
        (self.primaries / "elsewhere").mkdir()
        for env in ({}, {"WT_WORKSPACES": "elsewhere"}):
            with self.subTest(env=env):
                r = self.wt("start", "plain", "t", "--no-fetch", **env)
                self.assertNotEqual(r.returncode, 0)
                # (the test tree may sit inside an enclosing repository, which the unchanged
                # default path reports as a linked worktree rather than "not a git working tree")
                self.assertRegex(r.stderr, r"plain is (not a git working tree|itself a linked worktree)")
                self.assertNotIn("worktree root", r.stderr)
                self.assertFalse((self.wt_root / "plain" / "t").exists())
                self.assertFalse((self.owners / "plain").exists() and any((self.owners / "plain").iterdir()))

    def prepare_moved(self):
        """Two tasks started before the move, the primary then moved and repaired."""
        a, _ = self.start("t1")
        b, _ = self.start("t2")
        new = self.move_into_workspace("demo")
        git(new, "worktree", "repair", str(a), str(b))
        return a, b, new

    def test_relocate_dry_run_writes_nothing(self):
        self.prepare_moved()
        before = self.snapshot()
        r = self.wt("relocate", "demo", "--dry-run", WT_WORKSPACES="demo")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(re.findall(r": updated ", r.stdout)), 2, r.stdout)
        self.assertIn("2 updated, 0 already-current, 0 skipped (dry run, nothing written)", r.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_relocate_rewrites_only_the_primary_and_fixes_the_repository_gate(self):
        a, b, new = self.prepare_moved()
        old_rec = self.record("t1")
        r = self.wt("check", "demo", "t1", "--no-fetch", WT_WORKSPACES="demo")
        self.assertIn("FAIL  repository: record names primary", r.stdout)
        r = self.wt("relocate", "demo", WT_WORKSPACES="demo")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("2 updated, 0 already-current, 0 skipped", r.stdout)
        new_rec = self.record("t1")
        old_p, new_p = os.path.realpath(self.primaries / "demo"), os.path.realpath(new)
        self.assertEqual(new_rec, old_rec.replace(f'"primary": "{old_p}"', f'"primary": "{new_p}"'))
        self.assertIn(f'"primary": "{new_p}"', new_rec)
        self.assertEqual(sorted(p.name for p in (self.owners / "demo").iterdir()), ["t1.json", "t2.json"])
        r = self.wt("check", "demo", "t1", "--no-fetch", WT_WORKSPACES="demo")
        self.assertNotIn("FAIL  repository", r.stdout)
        self.assertIn(f"PASS  repository is {new_p}", r.stdout)
        r = self.wt("relocate", "demo", WT_WORKSPACES="demo")
        self.assertIn("0 updated, 2 already-current, 0 skipped", r.stdout)

    def test_relocate_skips_a_record_whose_worktree_belongs_to_another_repo(self):
        a, b, new = self.prepare_moved()
        other = self.make_repo(self.primaries / "ws" / "other")
        stray = self.tmp / "stray"
        git(other, "worktree", "add", "-q", "-b", "stray", str(stray))
        rec = self.owners / "demo" / "t2.json"
        rec.write_text(rec.read_text().replace(f'"worktree": "{os.path.realpath(b)}"', f'"worktree": "{os.path.realpath(stray)}"'))
        before = rec.read_text()
        r = self.wt("relocate", "demo", WT_WORKSPACES="demo ws")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, r"demo/t2: skipped: .*belongs to .*ws/other")
        self.assertIn("demo/t1: updated", r.stdout)
        self.assertEqual(rec.read_text(), before)

    def test_relocate_handles_a_missing_worktree_only_when_the_old_primary_is_gone(self):
        a, b, new = self.prepare_moved()
        git(new, "worktree", "remove", str(b))
        r = self.wt("relocate", "demo", "--dry-run", WT_WORKSPACES="demo")
        self.assertIn("demo/t2: updated", r.stdout)
        # The stored primary is still a git work tree: leave the record and say why.
        other = self.make_repo(self.primaries / "ws" / "other")
        rec = self.owners / "demo" / "t2.json"
        rec.write_text(rec.read_text().replace(f'"primary": "{os.path.realpath(self.primaries / "demo")}"', f'"primary": "{os.path.realpath(other)}"'))
        r = self.wt("relocate", "demo", WT_WORKSPACES="demo")
        self.assertRegex(r.stdout, r"demo/t2: skipped: .*still a git work tree")

    def test_relocate_makes_no_repository_changes_and_rejects_bad_input(self):
        a, b, new = self.prepare_moved()
        refs = git(new, "for-each-ref")
        wts = git(new, "worktree", "list", "--porcelain")
        self.assertEqual(self.wt("relocate", "demo", WT_WORKSPACES="demo").returncode, 0)
        self.assertEqual(git(new, "for-each-ref"), refs)
        self.assertEqual(git(new, "worktree", "list", "--porcelain"), wts)
        self.assertNotEqual(self.wt("relocate", "demo", "--bogus", WT_WORKSPACES="demo").returncode, 0)
        self.assertNotEqual(self.wt("relocate", WT_WORKSPACES="demo").returncode, 0)


class TestOwner(WtFixture):
    """wt.sh owner: is a branch someone's active work? Read-only; 0 free, 1 owned, 2 unknown."""

    SID = "0a1b2c3d-1111-2222-3333-444455556666"
    OWNER = f"impl-01 ({SID})"

    def owner(self, branch: str, head: str, *extra: str, **env: str):
        return self.wt("owner", "demo", branch, "--head", head, *extra,
                       WT_SESSION_DIRS=str(self.tmp / "sessions"), **env)

    def session(self, status: str, pid: int | None = None) -> None:
        d = self.tmp / "sessions"
        d.mkdir(exist_ok=True)
        (d / "1.json").write_text(
            '{"pid":%d,"sessionId":"%s","cwd":"/x","status":"%s"}\n' % (pid or os.getpid(), self.SID, status))

    def pushed(self, task: str = "task1"):
        """A task worktree whose one commit is pushed: the reviewed head."""
        path, _ = self.start(task, owner=self.OWNER)
        self.commit_in(path)
        git(path, "push", "-q", "-u", "origin", "HEAD")
        return path, git(path, "rev-parse", "HEAD"), git(path, "rev-parse", "--abbrev-ref", "HEAD")

    def test_no_record_for_the_branch_is_unknown(self):
        head = git(self.primary, "rev-parse", "HEAD")
        r = self.owner("jp/f/nobody", head)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("unknown: no ownership record", r.stdout)

    def test_a_released_record_is_free(self):
        path, head, branch = self.pushed()
        self.land(path)
        self.assertEqual(self.wt("finish", "demo", "task1", "--release", owner=self.OWNER).returncode, 0)
        self.session("busy")
        r = self.owner(branch, head)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("free: released", r.stdout)

    def test_the_branch_checked_out_in_the_primary_is_owned(self):
        head = git(self.primary, "rev-parse", "HEAD")
        r = self.owner("human-branch", head)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("checked out in the primary", r.stdout)

    def test_uncommitted_work_is_owned_even_when_the_session_is_gone(self):
        path, head, branch = self.pushed()
        (path / "wip").write_text("x\n")
        r = self.owner(branch, head, "--since", "1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("uncommitted work", r.stdout)

    def test_an_unpublished_commit_is_owned(self):
        path, head, branch = self.pushed()
        self.commit_in(path, "h")
        r = self.owner(branch, head, "--since", "1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("not in the reviewed head", r.stdout)

    def test_a_checkout_behind_the_reviewed_head_holds_nothing(self):
        path, head, branch = self.pushed()
        other = self.tmp / "other"
        subprocess.run(["git", "clone", "-q", str(self.remote), str(other)], check=True)
        git(other, "checkout", "-q", branch)
        self.commit_in(other, "later")
        git(other, "push", "-q", "origin", "HEAD")
        git(self.primary, "fetch", "-q", "origin")
        self.session("busy", pid=2 ** 22 + 12345)   # the owner's session has ended
        r = self.owner(branch, git(other, "rev-parse", "HEAD"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_clean_worktree_of_a_session_that_has_ended_is_free(self):
        _, head, branch = self.pushed()
        self.session("busy", pid=2 ** 22 + 12345)   # registry entry, no such process
        r = self.owner(branch, head)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("has ended", r.stdout)

    def test_a_session_no_registry_knows_is_never_free(self):
        import time
        path, head, branch = self.pushed()      # no registry file at all
        now = int(time.time())
        self.backdate(path, now - 500000)
        for extra in ((), ("--since", str(now - 120)), ("--since", str(now - 400000))):
            r = self.owner(branch, head, *extra)
            self.assertEqual(r.returncode, 2, f"{extra}: {r.stdout}{r.stderr}")
            self.assertIn("no session registry shows", r.stdout)

    def test_a_registry_entry_without_a_process_id_is_not_taken_for_ended(self):
        _, head, branch = self.pushed()
        d = self.tmp / "sessions"
        d.mkdir(exist_ok=True)
        for body in ('{"sessionId":"%s","status":"idle"}', '{"pid":null,"sessionId":"%s"}', '{"pid":0,"sessionId":"%s"}'):
            (d / "1.json").write_text(body % self.SID + "\n")
            for extra in ((), ("--since", "1")):
                r = self.owner(branch, head, *extra)
                self.assertNotEqual(r.returncode, 0, f"{body} {extra}: {r.stdout}{r.stderr}")
        # ... and one live entry among them still wins.
        (d / "2.json").write_text('{"pid":%d,"sessionId":"%s","status":"idle"}\n' % (os.getpid(), self.SID))
        r = self.owner(branch, head)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def test_a_process_that_exists_but_cannot_be_signalled_is_live(self):
        _, head, branch = self.pushed()
        self.session("idle", pid=1)             # init: another user's process unless we are root
        r = self.owner(branch, head)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def live_within_grace(self, owner: str) -> None:
        import time
        path, _ = self.start("task1", owner=owner)
        self.commit_in(path)
        git(path, "push", "-q", "-u", "origin", "HEAD")
        head, branch = git(path, "rev-parse", "HEAD"), git(path, "rev-parse", "--abbrev-ref", "HEAD")
        now = int(time.time())
        self.backdate(path, now - 1000)
        self.session("idle")
        r = self.owner(branch, head, "--since", str(now - 5))
        self.assertEqual(r.returncode, 1, f"{owner!r}: {r.stdout}{r.stderr}")
        self.assertIn("live session", r.stdout)
        self.assertIn("(idle)", r.stdout)

    def test_a_bare_session_id_is_recognized(self):
        self.live_within_grace(self.SID)

    def test_a_session_id_in_other_decoration_is_recognized(self):
        self.live_within_grace(f"impl-01 [{self.SID}]")

    def test_a_shortened_session_id_is_recognized(self):
        self.live_within_grace(f"impl-01 ({self.SID[:8]})")

    def test_an_untracked_file_counts_when_the_checkout_hides_untracked_files(self):
        path, head, branch = self.pushed()
        git(path, "config", "status.showUntrackedFiles", "no")
        (path / "wip").write_text("x\n")
        self.session("busy", pid=2 ** 22 + 12345)
        r = self.owner(branch, head, "--since", "1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("uncommitted work", r.stdout)

    def test_an_unpublished_commit_counts_when_the_checkout_is_gone(self):
        path, head, branch = self.pushed()
        self.commit_in(path, "h")                      # local only
        git(self.primary, "worktree", "remove", "--force", str(path))
        self.session("busy", pid=2 ** 22 + 12345)
        r = self.owner(branch, head, "--since", "1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("local branch", r.stdout)

    def test_a_gone_checkout_with_nothing_unpublished_follows_the_session_rules(self):
        path, head, branch = self.pushed()
        git(self.primary, "worktree", "remove", "--force", str(path))
        self.session("busy", pid=2 ** 22 + 12345)
        r = self.owner(branch, head)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_local_branch_that_cannot_be_compared_is_unknown(self):
        path, head, branch = self.pushed()
        self.session("busy", pid=2 ** 22 + 12345)
        r = self.owner(branch, "0123456789abcdef0123456789abcdef01234567")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("cannot be compared", r.stdout)

    def test_a_branch_in_the_middle_of_a_rebase_is_owned(self):
        path, head, branch = self.pushed()
        self.session("busy", pid=2 ** 22 + 12345)
        # A rebase stopped at an edit: HEAD is detached, the branch name lives in rebase-merge.
        subprocess.run(["git", "-C", str(path), "-c", "sequence.editor=sed -i.bak 's/^pick/edit/'",
                        "rebase", "-i", "HEAD~1"], check=True, capture_output=True)
        self.assertEqual(git(path, "rev-parse", "--abbrev-ref", "HEAD"), "HEAD")
        r = self.owner(branch, head, "--since", "1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("rebase or bisect", r.stdout)

    def bisecting(self, repo_dir: Path) -> None:
        """Three more commits, then a bisect that leaves HEAD detached in the middle."""
        for name in ("b1", "b2", "b3"):
            self.commit_in(repo_dir, name)
        subprocess.run(["git", "-C", str(repo_dir), "bisect", "start", "HEAD", "HEAD~3"],
                       check=True, capture_output=True)
        self.assertEqual(git(repo_dir, "rev-parse", "--abbrev-ref", "HEAD"), "HEAD")

    def test_a_branch_being_bisected_in_a_task_worktree_is_owned(self):
        path, head, branch = self.pushed()
        self.session("busy", pid=2 ** 22 + 12345)
        self.bisecting(path)
        r = self.owner(branch, git(path, "rev-parse", branch), "--since", "1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def test_a_branch_being_bisected_in_the_primary_is_owned(self):
        path, head, branch = self.pushed()
        self.session("busy", pid=2 ** 22 + 12345)
        git(self.primary, "worktree", "remove", "--force", str(path))
        git(self.primary, "checkout", "-q", branch)
        self.bisecting(self.primary)
        r = self.owner(branch, git(self.primary, "rev-parse", branch), "--since", "1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("primary", r.stdout)

    def test_a_submodule_change_counts_when_the_checkout_ignores_submodules(self):
        import time
        sub = self.tmp / "subsrc"
        subprocess.run(["git", "init", "-q", str(sub)], check=True)
        (sub / "f").write_text("1\n")
        git(sub, "add", "-A"); git(sub, "commit", "-q", "-m", "sub")
        path, _ = self.start("task1", owner=self.OWNER)
        subprocess.run(["git", "-C", str(path), "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "sub"],
                       check=True, capture_output=True)
        git(path, "commit", "-q", "-m", "add sub")
        git(path, "push", "-q", "-u", "origin", "HEAD")
        head, branch = git(path, "rev-parse", "HEAD"), git(path, "rev-parse", "--abbrev-ref", "HEAD")
        now = int(time.time())
        self.backdate(path, now - 1000)
        self.session("busy", pid=2 ** 22 + 12345)
        self.assertEqual(self.owner(branch, head, "--since", str(now - 500)).returncode, 0)   # control
        (path / "sub" / "f").write_text("changed\n")
        git(path, "config", "diff.ignoreSubmodules", "all")
        self.assertEqual(git(path, "status", "--porcelain"), "")       # hidden from a plain status
        r = self.owner(branch, head, "--since", str(now - 500))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("uncommitted work", r.stdout)

    def test_a_file_withheld_from_status_is_not_free(self):
        import time
        path, head, branch = self.pushed()
        now = int(time.time())
        self.session("busy", pid=2 ** 22 + 12345)
        tracked = git(path, "ls-files").splitlines()[0]
        git(path, "update-index", "--assume-unchanged", tracked)
        (path / tracked).write_text("edited behind git's back\n")
        self.assertEqual(git(path, "status", "--porcelain"), "")
        self.backdate(path, now - 1000)
        r = self.owner(branch, head, "--since", str(now - 500))
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("withheld", r.stdout)

    def test_an_entry_in_the_record_folder_that_is_not_a_readable_record_is_unknown(self):
        _, head, branch = self.pushed()
        self.session("busy", pid=2 ** 22 + 12345)
        self.assertEqual(self.owner(branch, head).returncode, 0)        # control
        bad = self.owners / "demo" / "bad.json"
        bad.mkdir()
        r = self.owner(branch, head)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        bad.rmdir()
        bad.symlink_to(self.tmp / "nowhere.json")                      # dangling link
        r = self.owner(branch, head)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        bad.unlink()
        if os.geteuid() != 0:
            bad.write_text("{}\n"); bad.chmod(0)
            r = self.owner(branch, head)
            bad.chmod(0o600)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_an_unfinished_merge_is_owned(self):
        path, head, branch = self.pushed()
        self.session("busy", pid=2 ** 22 + 12345)
        import time
        now = int(time.time())
        self.backdate(path, now - 1000)
        self.assertEqual(self.owner(branch, head, "--since", str(now - 500)).returncode, 0)   # control
        gd = Path(git(path, "rev-parse", "--absolute-git-dir"))
        (gd / "MERGE_HEAD").write_text(head + "\n")
        r = self.owner(branch, head, "--since", str(now - 500))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("unfinished git operation", r.stdout)

    def test_an_option_without_its_value_is_a_usage_error_not_a_hang(self):
        _, head, branch = self.pushed()
        for opt in ("--head", "--since", "--grace-idle", "--grace-busy"):
            args = ["owner", "demo", branch] + ([] if opt == "--head" else ["--head", head]) + [opt]
            r = self.wt(*args)     # a hang ends in the fixture's timeout
            self.assertEqual(r.returncode, 2, f"{opt}: {r.stdout}{r.stderr}")
            self.assertIn("needs a value", r.stderr)

    def backdate(self, path: Path, when: int) -> None:
        """Make the worktree's git files older than <when>, as if nothing touched it since."""
        gd = Path(git(path, "rev-parse", "--absolute-git-dir"))
        for f in ("index", "HEAD", "logs/HEAD"):
            if (gd / f).exists():
                os.utime(gd / f, (when, when))

    def test_a_live_session_keeps_the_branch_inside_its_grace(self):
        import time
        path, head, branch = self.pushed()
        now = int(time.time())
        self.backdate(path, now - 1000)
        self.session("idle")
        r = self.owner(branch, head, "--since", str(now - 5))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("live session", r.stdout)
        self.assertIn("(idle)", r.stdout)
        r = self.owner(branch, head, "--since", str(now - 5), "--grace-idle", "1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("left the branch untouched", r.stdout)

    def test_git_activity_after_the_review_keeps_the_branch_owned_past_any_grace(self):
        import time
        _, head, branch = self.pushed()          # the commit is the activity
        self.session("idle")
        r = self.owner(branch, head, "--since", str(int(time.time()) - 100000), "--grace-idle", "1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("git activity", r.stdout)

    def test_a_busy_session_inside_its_longer_grace_is_owned_and_an_idle_one_past_its_shorter_grace_is_free(self):
        import time
        path, head, branch = self.pushed()
        now = int(time.time())
        self.backdate(path, now - 1000)
        since = str(now - 120)
        self.session("busy")
        r = self.owner(branch, head, "--since", since)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("live session", r.stdout)
        self.assertIn("(busy)", r.stdout)
        self.session("idle")
        r = self.owner(branch, head, "--since", since)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_live_session_without_a_review_time_is_owned(self):
        _, head, branch = self.pushed()
        self.session("idle")
        r = self.owner(branch, head)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)

    def test_a_malformed_record_is_unknown(self):
        _, head, branch = self.pushed()
        (self.owners / "demo" / "broken.json").write_text("{ not json\n")
        r = self.owner(branch, head)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_usage_errors_are_not_mistaken_for_owned(self):
        _, head, branch = self.pushed()
        self.assertEqual(self.wt("owner", "demo", branch).returncode, 2)
        self.assertEqual(self.wt("owner", "demo", branch, "--head", "abc").returncode, 2)
        self.assertEqual(self.wt("owner", "nosuchrepo", branch, "--head", head).returncode, 2)

    def test_owner_writes_nothing(self):
        path, head, branch = self.pushed()
        gd = Path(git(path, "rev-parse", "--absolute-git-dir"))
        before = (self.record(), git(self.primary, "for-each-ref"), (gd / "index").stat().st_mtime_ns)
        r = self.owner(branch, head, "--since", "1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(before, (self.record(), git(self.primary, "for-each-ref"), (gd / "index").stat().st_mtime_ns))


if __name__ == "__main__":
    unittest.main()
