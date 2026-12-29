"""repo-cache.sh: on-demand clones the scratch sweep can reclaim safely.

Every case uses a temporary scratch root, config and owners directory, and local
bare repositories as remotes through REPO_CACHE_URL_BASE. No network.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
try:
    from tests._fixtures import mkdtemp
except ImportError:  # discovered with -s tests: the tests dir itself is on sys.path
    from _fixtures import mkdtemp

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "ai-scratch" / "scripts"
CACHE = SCRIPTS / "repo-cache.sh"
SWEEP = SCRIPTS / "scratch-sweep.sh"
NAME = "prrq-checkout--github.com--acme--demo"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.email=t@example.invalid",
                           "-c", "user.name=Test", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


class RepoCacheTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(mkdtemp(prefix="repo-cache-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / "scratch" / "root"
        self.root.mkdir(parents=True)
        self.owners = self.tmp / "owners"
        self.cfg = self.tmp / "cfg"
        self.cfg.mkdir()
        (self.cfg / "config").write_text(
            f"AI_SCRATCH_ROOT = {self.root}\nAI_SCRATCH_OWNERS = {self.owners}\n")
        self.remotes = self.tmp / "remotes"
        self.remote = self.make_remote("acme", "demo")
        self.entry = self.root / NAME
        self.record_path = self.owners / ".prrq-checkout-cache" / f"{NAME}.json"

    def make_remote(self, owner: str, repo: str) -> Path:
        bare = self.remotes / "github.com" / owner / f"{repo}.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        git(bare, "symbolic-ref", "HEAD", "refs/heads/main")
        seed = self.tmp / f"seed-{owner}-{repo}"
        subprocess.run(["git", "init", "-q", str(seed)], check=True)
        (seed / "f").write_text(f"{owner}/{repo}\n")
        git(seed, "add", "f")
        git(seed, "commit", "-qm", "init")
        git(seed, "push", "-q", str(bare), "HEAD:refs/heads/main")
        return bare

    def env(self, **extra: str) -> dict:
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("PRRQ_", "REPO_CACHE_", "GIT_")) and k != "AI_SCRATCH_ROOT"}
        env.update(AI_SCRATCH_CONFIG_DIR=str(self.cfg), REPO_CACHE_URL_BASE=str(self.remotes),
                   AI_SCRATCH_GITHUB_CHECK="0", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        env.update(extra)
        return env

    def run_cache(self, *args: str, **extra: str):
        return subprocess.run(["bash", str(CACHE), *args], capture_output=True, text=True,
                              env=self.env(**extra), timeout=60)

    def prepare(self):
        r = self.run_cache("prepare", "acme/demo")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, f"{self.entry}\n")
        return r

    def record(self) -> dict:
        return json.loads(self.record_path.read_text())

    def assert_released(self, value: bool) -> None:
        self.assertEqual((self.record()["complete"], self.record()["released"]), (value, value))

    def release(self):
        r = self.run_cache("release", "acme/demo")
        self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)
        return r

    def assert_refused(self, why: str) -> None:
        before = self.record_path.read_text()
        r = self.release()
        self.assertIn(why, r.stderr)
        self.assertEqual(self.record_path.read_text(), before)

    def test_lookup_miss_exits_1_and_writes_nothing(self) -> None:
        for args, extra in ((("path", "acme/demo"), {}), ((), {"PRRQ_FIX_REPO": "acme/demo"})):
            r = self.run_cache(*args, **extra)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", ""))
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertFalse(self.owners.exists())

    def test_prepare_creates_a_full_clone_and_an_in_use_record(self) -> None:
        r = self.run_cache(PRRQ_FIX_REPO="acme/demo", PRRQ_CHECKOUT_PREPARE="1")
        self.assertEqual((r.returncode, r.stdout), (0, f"{self.entry}\n"), r.stderr)
        self.assertEqual((self.entry / "f").read_text(), "acme/demo\n")
        self.assertFalse((self.entry / ".git" / "objects" / "info" / "alternates").exists())
        rec = self.record()
        self.assertEqual(rec["worktree"], str(self.entry))
        self.assertEqual(rec["owner_session"], "prrq checkout cache")
        self.assertIn("acme/demo", rec["purpose"])
        self.assert_released(False)
        self.assertEqual(self.run_cache("path", "acme/demo").stdout, f"{self.entry}\n")
        self.assertEqual([p.name for p in self.root.iterdir()], [NAME])

    def test_second_prepare_reuses_the_clone_and_takes_it_back_into_use(self) -> None:
        self.prepare()
        (self.entry / ".git" / "marker").write_text("x")
        self.release()
        self.assert_released(True)
        self.prepare()
        self.assertTrue((self.entry / ".git" / "marker").exists())
        self.assert_released(False)

    def test_without_the_test_base_gh_is_used_for_the_clone(self) -> None:
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        gh = bin_dir / "gh"
        gh.write_text("#!/bin/sh\n"
                      '[ "$1 $2 $3" = "repo clone github.com/acme/demo" ] || exit 1\n'
                      f'git clone -q "{self.remote}" "$4" || exit 1\n'
                      'git -C "$4" config remote.origin.url git@github.com:acme/demo.git\n')
        gh.chmod(0o755)
        r = self.run_cache("prepare", "acme/demo", REPO_CACHE_URL_BASE="",
                           PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
        self.assertEqual((r.returncode, r.stdout), (0, f"{self.entry}\n"), r.stderr)

    def test_case_variants_share_one_entry(self) -> None:
        self.prepare()
        r = self.run_cache("prepare", "Acme/Demo", "--host", "GitHub.com")
        self.assertEqual((r.returncode, r.stdout), (0, f"{self.entry}\n"), r.stderr)

    def test_origin_forms(self) -> None:
        self.prepare()
        for url in ("https://github.com/acme/demo", "https://github.com/Acme/Demo.git",
                    "git@github.com:acme/demo.git", "ssh://git@github.com/acme/demo"):
            git(self.entry, "remote", "set-url", "origin", url)
            self.assertEqual(self.run_cache("path", "acme/demo").returncode, 0, url)

    def test_a_clone_of_another_repository_is_not_returned_or_touched(self) -> None:
        self.prepare()
        for url in ("https://github.com/acme/other.git", "https://elsewhere.example/acme/demo.git",
                    "https://github.com/acme/demo/extra"):
            git(self.entry, "remote", "set-url", "origin", url)
            r = self.run_cache("path", "acme/demo")
            self.assertEqual((r.returncode, r.stdout), (1, ""), url)
            r = self.run_cache("prepare", "acme/demo")
            self.assertNotEqual(r.returncode, 0, url)
            self.assertEqual(r.stdout, "")
        self.assertEqual(git(self.entry, "config", "--get", "remote.origin.url"),
                         "https://github.com/acme/demo/extra")

    def test_prepare_recreates_a_deleted_entry(self) -> None:
        self.prepare()
        self.release()
        shutil.rmtree(self.entry)
        self.prepare()
        self.assertTrue((self.entry / "f").exists())
        self.assert_released(False)

    def test_concurrent_prepares_yield_one_clone(self) -> None:
        procs = [subprocess.Popen(["bash", str(CACHE), "prepare", "acme/demo"], text=True,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env())
                 for _ in range(4)]
        for p in procs:
            out, err = p.communicate(timeout=60)
            self.assertEqual((p.returncode, out), (0, f"{self.entry}\n"), err)
        self.assertEqual([p.name for p in self.root.iterdir()], [NAME])
        self.assertEqual(git(self.entry, "status", "--porcelain"), "")

    def test_a_dead_holders_lock_is_taken_over_and_a_live_one_is_waited_for(self) -> None:
        lock = self.record_path.parent / f"{NAME}.lock"
        lock.mkdir(parents=True)
        (lock / "pid").write_text(f"{os.getpid()}\n")
        r = self.run_cache("prepare", "acme/demo", REPO_CACHE_WAIT_SECONDS="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("lock", r.stderr)
        self.assertFalse(self.entry.exists())
        done = subprocess.Popen(["true"])
        done.wait()
        (lock / "pid").write_text(f"{done.pid}\n")
        self.prepare()
        self.assertFalse(lock.exists())

    def test_failed_clone_leaves_nothing(self) -> None:
        r = self.run_cache("prepare", "acme/missing")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(r.stdout, "")
        self.assertEqual(len(r.stderr.splitlines()), 1, r.stderr)
        self.assertEqual(list(self.root.iterdir()), [])
        self.assertEqual([p for p in self.owners.rglob("*") if p.is_file() or p.suffix == ".lock"], [])

    def test_release_refuses_a_linked_worktree(self) -> None:
        self.prepare()
        git(self.entry, "worktree", "add", "-q", "--detach", str(self.entry / ".git" / "wt" / "a"))
        self.assert_refused("worktree")

    def test_release_refuses_a_dirty_tree(self) -> None:
        self.prepare()
        (self.entry / "untracked").write_text("x")
        git(self.entry, "config", "status.showUntrackedFiles", "no")
        self.assert_refused("uncommitted")
        (self.entry / "untracked").unlink()
        (self.entry / "f").write_text("changed\n")
        self.assert_refused("uncommitted")

    def test_release_refuses_unpublished_commits(self) -> None:
        self.prepare()
        git(self.entry, "checkout", "-q", "--detach")
        git(self.entry, "commit", "-qm", "detached", "--allow-empty")
        self.assert_refused("commit")
        git(self.entry, "checkout", "-q", "main")  # now only the reflog names it
        self.assert_refused("commit")
        git(self.entry, "reflog", "expire", "--expire=now", "--all")
        git(self.entry, "branch", "side")
        git(self.entry, "checkout", "-q", "side")
        git(self.entry, "commit", "-qm", "on a branch", "--allow-empty")
        git(self.entry, "checkout", "-q", "main")
        self.assert_refused("commit")

    def test_release_refuses_a_stash(self) -> None:
        self.prepare()
        (self.entry / "f").write_text("changed\n")
        git(self.entry, "stash", "-q")
        self.assert_refused("stash")

    def grow_remote(self, files: int) -> None:
        """Add <files> tracked files after one that sorts first in the index."""
        seed = self.tmp / "seed-acme-demo"
        (seed / "0-first").write_text("first\n")
        (seed / "d").mkdir()
        for i in range(files):
            (seed / "d" / f"{i:05d}").write_text("")
        git(seed, "add", "-A")
        git(seed, "commit", "-qm", "many files")
        git(seed, "push", "-q", str(self.remote), "HEAD:refs/heads/main")

    def test_release_refuses_a_hidden_index_flag_in_a_large_repository(self) -> None:
        # A listing far larger than a pipe buffer, with the flagged entry first:
        # a reader that stops at the first match must not turn into "clean".
        self.grow_remote(12000)
        self.prepare()
        for flag in ("--assume-unchanged", "--skip-worktree"):
            git(self.entry, "update-index", flag, "0-first")
            (self.entry / "0-first").write_text("edited\n")
            self.assertEqual(git(self.entry, "status", "--porcelain"), "")
            for _ in range(5):
                self.assert_refused("index flags")
            git(self.entry, "update-index", flag.replace("--", "--no-"), "0-first")
            git(self.entry, "checkout", "-q", "--", "0-first")
        self.release()
        self.assert_released(True)

    def test_release_refuses_a_stash_among_many_branches(self) -> None:
        self.prepare()
        tip = git(self.entry, "rev-parse", "HEAD")
        subprocess.run(["git", "-C", str(self.entry), "update-ref", "--stdin"], check=True, text=True,
                       input="".join(f"create refs/heads/b{i:05d} {tip}\n" for i in range(12000)))
        (self.entry / "f").write_text("changed\n")
        git(self.entry, "stash", "-q")
        for _ in range(3):
            self.assert_refused("stash")

    def test_the_sweep_keeps_an_in_use_entry_and_offers_a_released_one(self) -> None:
        self.prepare()
        for p in [self.entry, *self.entry.rglob("*")]:
            os.utime(p, (1_700_000_000, 1_700_000_000), follow_symlinks=False)

        def sweep() -> str:
            r = subprocess.run(["bash", str(SWEEP), "--verbose", "--older-than", "0"],
                               capture_output=True, text=True, timeout=60,
                               env=self.env(TMPDIR=str(self.tmp)))
            self.assertEqual(r.returncode, 0, r.stderr)
            return r.stdout

        import time
        time.sleep(1)
        self.assertRegex(sweep(), rf"KEEP +{NAME} .*not released")
        self.release()
        self.assertRegex(sweep(), rf"FREE +{NAME} ")

    def test_invalid_names_are_refused(self) -> None:
        bad = ["demo", "a/b/c", "../demo", "acme/..", "acme/.hidden", "-a/demo", "acme/-x",
               "acme/a..b", "a c/demo", "acme/demo;x", "acme/", "/demo", "a--b/demo", "acme/x.git"]
        for name in bad:
            r = self.run_cache("prepare", name)
            self.assertEqual((r.returncode, r.stdout), (2, ""), name)
        for host in ("../x", ".x", "-x", "a/b", "h:1"):
            r = self.run_cache("prepare", "acme/demo", "--host", host)
            self.assertEqual(r.returncode, 2, host)
        r = self.run_cache(PRRQ_FIX_REPO="acme/demo", PRRQ_CHECKOUT_PREPARE="1", PRRQ_CHECKOUT_RELEASE="1")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_symlinked_entry_is_never_followed(self) -> None:
        self.prepare()
        elsewhere = self.tmp / "human"
        self.entry.rename(elsewhere)
        self.entry.symlink_to(elsewhere)
        self.assertEqual(self.run_cache("path", "acme/demo").returncode, 1)
        self.assertNotEqual(self.run_cache("prepare", "acme/demo").returncode, 0)

    def test_no_scratch_root_exits_nonzero_with_one_line(self) -> None:
        for body in (f"AI_SCRATCH_OWNERS = {self.owners}\n",
                     f"AI_SCRATCH_ROOT = {self.tmp}/absent\nAI_SCRATCH_OWNERS = {self.owners}\n"):
            (self.cfg / "config").write_text(body)
            for action in ("path", "prepare", "release"):
                r = self.run_cache(action, "acme/demo")
                self.assertEqual((r.returncode, r.stdout), (2, ""), action)
                self.assertEqual(len(r.stderr.splitlines()), 1, r.stderr)


if __name__ == "__main__":
    unittest.main()
