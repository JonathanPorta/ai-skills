"""Behavioural tests for the tracker skill's renderer and scaffolder.

They run the real scripts against the shipped example state and disposable
copies of it. Each case guards a way a tracker could silently lie: a rendered
file that no longer matches its state, a PR link where an issue is required,
a chip that reads as linked without an issue, a scaffold that renders with
placeholders still in it.
"""

from __future__ import annotations

from copy import deepcopy
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
try:
    from tests._fixtures import mkdtemp
except ImportError:  # discovered with -s tests: the tests dir itself is on sys.path
    from _fixtures import mkdtemp

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "tracker"
RENDER = SKILL / "scripts" / "render_tracker.py"
NEW = SKILL / "scripts" / "new_tracker.py"
MIGRATE = SKILL / "scripts" / "migrate_tracker.py"
EXAMPLE = SKILL / "assets" / "example"
SHA = "0123abcdef0123abcdef0123abcdef0123abcdef"

sys.path.insert(0, str(SKILL / "scripts"))
import render_tracker  # noqa: E402


def run(script: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True, timeout=120, env=env)


PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def fake_renderers(tmp: Path, rsvg: str | None = "ok") -> tuple[Path, Path]:
    """A bin directory holding a stand-in rsvg-convert and a tripwire inkscape.

    The inkscape stand-in drops a marker and fails: on macOS the real one is a
    GUI application, so nothing in the tracker may ever start it.
    """
    bindir, marker = tmp / "bin", tmp / "inkscape-was-launched"
    bindir.mkdir()
    scripts = {"inkscape": f'#!/bin/sh\n: > "{marker}"\nexit 1\n'}
    if rsvg == "ok":
        scripts["rsvg-convert"] = (
            "#!/bin/sh\n"
            'if [ "${1:-}" = "--version" ]; then echo "rsvg-convert version 9.9.9"; exit 0; fi\n'
            f'printf \'%s\\n\' "$@" > "{tmp}/rsvg-args"\n'
            f'/bin/cat > "{tmp}/rsvg-stdin"\n'
            "printf '\\211PNG\\r\\n\\032\\n'\n")
    elif rsvg == "broken":
        scripts["rsvg-convert"] = "#!/bin/sh\n/bin/cat > /dev/null\necho 'no such font backend' >&2\nexit 3\n"
    for name, body in scripts.items():
        (bindir / name).write_text(body)
        (bindir / name).chmod(0o755)
    return bindir, marker


class TrackerFixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(mkdtemp(prefix="tracker-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.dir = self.tmp / "Tracker"
        shutil.copytree(EXAMPLE, self.dir)
        self.state_path = self.dir / "example-project-state.json"
        self.state = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.config = json.loads((self.dir / "config.json").read_text(encoding="utf-8"))

    def write_state(self, state: dict) -> None:
        self.state_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")


class RenderTests(TrackerFixture):
    def test_renders_html_svg_and_check_passes(self):
        result = run(RENDER, "--tracker-dir", str(self.dir))
        self.assertEqual(result.returncode, 0, result.stderr)
        html = (self.dir / "example-project-mindmap.html").read_text(encoding="utf-8")
        svg = (self.dir / "example-project-mindmap.svg").read_text(encoding="utf-8")
        self.assertIn("<title>Example project mind map</title>", html)
        self.assertIn("a.download='example-project-mindmap.svg'", html)
        self.assertIn("Status snapshot: November 3 · main 0123abc", svg)
        self.assertEqual(svg.count('class="focus-node"'), 2)
        self.assertEqual(svg.count("ACCEPTANCE GATES"), 1)
        check = run(RENDER, "--tracker-dir", str(self.dir), "--check")
        self.assertEqual(check.returncode, 0, check.stderr)

    def test_render_is_deterministic(self):
        first = render_tracker.render(self.state, self.config, state_path=self.state_path)
        second = render_tracker.render(deepcopy(self.state), dict(self.config), state_path=self.state_path)
        self.assertEqual(first, second)

    def test_check_fails_after_state_changes(self):
        self.assertEqual(run(RENDER, "--tracker-dir", str(self.dir)).returncode, 0)
        self.state["workstreams"]["02"]["stages"]["testing"] = "complete"
        self.write_state(self.state)
        result = run(RENDER, "--tracker-dir", str(self.dir), "--check")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Generated files differ", result.stderr)

    def test_check_and_png_cannot_be_combined(self):
        result = run(RENDER, "--tracker-dir", str(self.dir), "--check", "--png")
        self.assertEqual(result.returncode, 2)

    def test_third_stage_label_and_note_are_configurable(self):
        self.config.update({"issues_label": "Approval", "issues_note": "Approval ✓ means the owner approved that scope."})
        svg = render_tracker.render(self.state, self.config, state_path=self.state_path)[".svg"]
        self.assertIn(">APPROVAL</text>", svg)
        self.assertNotIn(">ISSUES</text>", svg)
        self.assertIn("Approval ✓ means the owner approved that scope.", svg)
        self.assertIn('text-anchor="start">Approval</text>', svg)

    def test_issue_chip_links_only_when_an_issue_is_attached(self):
        svg = render_tracker.render(self.state, self.config, state_path=self.state_path)[".svg"]
        self.assertIn('data-issue-link="02"', svg)
        self.assertNotIn('data-issue-link="01"', svg)
        self.assertIn('data-issue-link="02.t2"', svg)
        self.assertIn("https://github.com/example/project/issues/7", svg)

    def test_slug_and_project_derive_from_filename_and_heading(self):
        config = {"workstream_count": 2}
        outputs = render_tracker.render(self.state, config, state_path=self.state_path)
        self.assertIn("<h1>Example project mind map</h1>", outputs[".html"])
        self.assertEqual(render_tracker.tracker_slug(config, self.state_path), "example")
        with self.assertRaisesRegex(ValueError, "config.slug is required"):
            render_tracker.tracker_slug(config, self.tmp / "state.json")

    def test_project_name_cannot_inject_attributes(self):
        self.config["project"] = 'Demo" onmouseover="alert(1)" x="'
        html = render_tracker.render(self.state, self.config, state_path=self.state_path)[".html"]
        self.assertNotIn('onmouseover="alert(1)"', html)
        self.assertIn('aria-label="Zoomable Demo&quot; onmouseover=&quot;alert(1)&quot; x=&quot; mind map"', html)
        self.assertIn("<h1>Demo&quot; onmouseover=&quot;alert(1)&quot; x=&quot; project mind map</h1>", html)
        self.state["workstreams"]["01"]["title"] = 'Plain "quoted" title'
        html = render_tracker.render(self.state, self.config, state_path=self.state_path)[".html"]
        self.assertIn("01 · Plain &quot;quoted&quot; title</option>", html)

    def test_text_is_escaped_not_markup(self):
        self.state["workstreams"]["01"]["title"] = 'Foundation <script>alert(1)</script> & "quotes"'
        svg = render_tracker.render(self.state, self.config, state_path=self.state_path)[".svg"]
        self.assertNotIn("<script>alert(1)</script>", svg)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt; &amp;", svg)


class PngExportTests(TrackerFixture):
    """The PNG comes from rsvg-convert, a command-line renderer with no GUI.

    Inkscape's command line is its desktop application: under an agent sandbox it
    aborts while registering with the window server, and outside one it can sit
    on a system dialog forever. The tripwire proves it is never started.
    """

    def test_png_is_rendered_by_rsvg_convert_and_inkscape_is_never_launched(self):
        bindir, marker = fake_renderers(self.tmp)
        env = dict(os.environ, PATH=f"{bindir}{os.pathsep}{os.environ['PATH']}")
        result = run(RENDER, "--tracker-dir", str(self.dir), "--png", env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("and PNG", result.stdout)
        self.assertEqual((self.dir / "example-project-mindmap.png").read_bytes(), PNG_MAGIC)
        svg = (self.dir / "example-project-mindmap.svg").read_text(encoding="utf-8")
        self.assertEqual((self.tmp / "rsvg-stdin").read_text(encoding="utf-8"), svg, "the SVG just rendered is what gets rasterised")
        self.assertIn("--format=png", (self.tmp / "rsvg-args").read_text().splitlines())
        self.assertFalse(marker.exists(), "Inkscape must never be launched")

    def test_png_without_rsvg_convert_is_refused_and_inkscape_is_no_fallback(self):
        bindir, marker = fake_renderers(self.tmp, rsvg=None)
        result = run(RENDER, "--tracker-dir", str(self.dir), "--png", env=dict(os.environ, PATH=str(bindir)))
        self.assertEqual(result.returncode, 1)
        self.assertIn("rsvg-convert", result.stderr)
        self.assertFalse(marker.exists(), "Inkscape must never be launched, even when it is the only renderer installed")
        self.assertFalse((self.dir / "example-project-mindmap.png").exists())

    def test_a_failed_export_reports_the_renderer_error_and_writes_no_png(self):
        bindir, _ = fake_renderers(self.tmp, rsvg="broken")
        result = run(RENDER, "--tracker-dir", str(self.dir), "--png", env=dict(os.environ, PATH=str(bindir)))
        self.assertEqual(result.returncode, 1)
        self.assertIn("rsvg-convert PNG export failed: no such font backend", result.stderr)
        self.assertFalse((self.dir / "example-project-mindmap.png").exists())

    @unittest.skipUnless(shutil.which("rsvg-convert"), "rsvg-convert (librsvg) is not installed")
    def test_the_real_rsvg_convert_renders_the_page_at_its_declared_size(self):
        result = run(RENDER, "--tracker-dir", str(self.dir), "--png")
        self.assertEqual(result.returncode, 0, result.stderr)
        png = (self.dir / "example-project-mindmap.png").read_bytes()
        self.assertTrue(png.startswith(PNG_MAGIC))
        svg = (self.dir / "example-project-mindmap.svg").read_text(encoding="utf-8")
        declared = tuple(int(n) for n in re.search(r'<svg[^>]* width="(\d+)" height="(\d+)"', svg).groups())
        self.assertEqual(declared[0], 4200)
        self.assertEqual((int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")), declared)


class ValidationTests(TrackerFixture):
    def assert_rejected(self, state: dict, config: dict | None = None, pattern: str = ""):
        with self.assertRaisesRegex(ValueError, pattern):
            render_tracker.validate(state, config or self.config)

    def test_rejects_unknown_stage_status_and_color(self):
        state = deepcopy(self.state)
        state["workstreams"]["01"]["stages"]["testing"] = "done"
        self.assert_rejected(state, pattern="expected complete, partial or pending")
        state = deepcopy(self.state)
        state["workstreams"]["01"]["tasks"]["t1"]["color_stage"] = "approval"
        self.assert_rejected(state, pattern="unknown stage")

    def test_rejects_pull_request_where_an_issue_is_required(self):
        state = deepcopy(self.state)
        state["workstreams"]["02"]["github_issues"] = [{
            "repository": "example/project", "number": 8,
            "url": "https://github.com/example/project/pull/8",
        }]
        self.assert_rejected(state, pattern="url must match the GitHub repository and issue number")

    def test_rejects_unsafe_evidence_urls(self):
        for value in ("javascript:alert(1)", "http://example.com/x", "https://user:pw@example.com/x", ""):
            state = deepcopy(self.state)
            state["workstreams"]["01"]["evidence_url"] = value
            with self.subTest(value=value):
                self.assert_rejected(state, pattern="absolute HTTPS URL")

    def test_rejects_mismatched_workstream_count_and_unknown_config_keys(self):
        self.assert_rejected(self.state, {"workstream_count": 3}, "workstream_count must match")
        self.assert_rejected(self.state, {"workstream_count": 2, "colour": "red"}, "unknown")
        self.assert_rejected(self.state, {"workstream_count": 2, "slug": "Not A Slug"}, "config.slug")

    def test_rejects_missing_associations_and_wrong_schema_version(self):
        state = deepcopy(self.state)
        del state["workstreams"]["01"]["tasks"]["t1"]["github_issues"]
        self.assert_rejected(state, pattern="github_issues")
        state = deepcopy(self.state)
        state["schema_version"] = 1
        self.assert_rejected(state, pattern="Unsupported schema_version")

    def test_rejects_duplicate_json_keys_and_multiline_text(self):
        self.state_path.write_text('{"schema_version": 2, "schema_version": 2}', encoding="utf-8")
        result = run(RENDER, "--tracker-dir", str(self.dir))
        self.assertEqual(result.returncode, 1)
        self.assertIn("Duplicate JSON key", result.stderr)
        state = deepcopy(self.state)
        state["project"]["tagline"] = "two\nlines"
        self.assert_rejected(state, pattern="single-line string")

    def test_example_matches_the_shipped_schema_shape(self):
        schema = json.loads((SKILL / "assets" / "state.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(set(schema["required"]), set(self.state))
        self.assertEqual(schema["properties"]["schema_version"]["const"], 2)


class ScaffoldTests(TrackerFixture):
    def test_scaffold_renders_and_finish_would_refuse_placeholders(self):
        target = self.tmp / "Projects" / "Demo" / "Tracker"
        result = run(NEW, "--tracker-dir", str(target), "--project", "Demo", "--slug", "demo",
                     "--repository", "example/demo", "--commit", SHA, "--date", "2026-11-03", "--workstreams", "3")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(p.name for p in target.iterdir()),
                         [".gitignore", "README.md", "config.json", "demo-project-state.json"])
        config = json.loads((target / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(config["workstream_count"], 3)
        state = json.loads((target / "demo-project-state.json").read_text(encoding="utf-8"))
        self.assertEqual(list(state["workstreams"]), ["01", "02", "03"])
        self.assertEqual(state["snapshot"]["evidence_ref"], SHA[:7])
        self.assertIn("TODO", (target / "demo-project-state.json").read_text(encoding="utf-8"))
        rendered = run(RENDER, "--tracker-dir", str(target))
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        self.assertTrue((target / "demo-project-mindmap.html").exists())

    def test_scaffold_refuses_existing_tracker_and_bad_inputs(self):
        self.assertEqual(run(NEW, "--tracker-dir", str(self.dir), "--project", "X", "--slug", "x",
                             "--repository", "a/b", "--commit", SHA, "--date", "2026-11-03").returncode, 1)
        self.assertEqual(run(NEW, "--tracker-dir", str(self.tmp / "new"), "--project", "X", "--slug", "Bad Slug",
                             "--repository", "a/b", "--commit", SHA, "--date", "2026-11-03").returncode, 1)
        self.assertEqual(run(NEW, "--tracker-dir", str(self.tmp / "new"), "--project", "X", "--slug", "x",
                             "--repository", "a/b", "--commit", "abc", "--date", "2026-11-03").returncode, 1)


HUB_STUB = """#!/usr/bin/env python3
import argparse, json, pathlib, sys
parser = argparse.ArgumentParser()
parser.add_argument('--check', action='store_true')
parser.add_argument('--root', action='append', default=[])
args = parser.parse_args()
print('HUB_ARGS=' + json.dumps(sys.argv[1:]))
root = pathlib.Path(__file__).resolve().parents[2]
config = json.loads((root / 'Projects' / 'TrackerHub' / 'config.json').read_text())
roots = dict(a.split('=', 1) for a in args.root)
work = root
if len(config['repositories']) > 1:
    work = pathlib.Path(roots.get(config['repositories'][1]['repository']) or (root / 'Projects' / 'TrackerHub' / config['repositories'][1]['root'])).resolve()
if not work.is_dir():
    print('Tracker build failed: missing work vault ' + str(work), file=sys.stderr)
    raise SystemExit(1)
maps = sorted(str(p.relative_to(root)) for p in root.rglob('*mindmap.html') if 'Tracker' in p.parts)
catalog = json.dumps({'maps': maps}, indent=1) + '\\n'
if args.check:
    if (root / 'Projects' / 'TrackerHub' / 'catalog.json').read_text() != catalog:
        raise SystemExit('stale')
    print('Checked %d maps' % len(maps))
else:
    (root / 'Projects' / 'TrackerHub' / 'catalog.json').write_text(catalog)
    (root / 'tracker-mindmaps.html').write_text('<!doctype html>' + catalog)
    print('Bundled %d maps' % len(maps))
"""
HUB_CONFIG = {"schema_version": 1, "repositories": [
    {"repository": "X/reference-notes", "root": "../..", "group": "personal"},
    {"repository": "X/shared-notes", "root": "../../../Work", "group": "work"}]}
BEGIN = SKILL / "scripts" / "tracker-begin.sh"
FINISH = SKILL / "scripts" / "tracker-finish.sh"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


def new_repo(path: Path) -> None:
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main", ".")
    git(path, "config", "user.email", "t@example.invalid")
    git(path, "config", "user.name", "Test")


class WorkflowFixture(unittest.TestCase):
    """A disposable notes vault (with origin and a stub TrackerHub) and a work vault."""

    def setUp(self) -> None:
        self.tmp = Path(mkdtemp(prefix="tracker-wf-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.origin = self.tmp / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        # The vaults sit in their own parent: wt.sh refuses a worktree root inside the
        # primaries directory, and tracker-begin sets WT_PRIMARIES to the vault's parent.
        self.notes = self.tmp / "vaults" / "notes"
        new_repo(self.notes)
        hub = self.notes / "Projects" / "TrackerHub"
        hub.mkdir(parents=True)
        (hub / "build.py").write_text(HUB_STUB)
        (hub / "config.json").write_text(json.dumps(HUB_CONFIG))
        self.tracker_rel = Path("Projects") / "Example" / "Tracker"
        shutil.copytree(EXAMPLE, self.notes / self.tracker_rel)
        (self.notes / self.tracker_rel / "README.md").write_text("# Example\n\n**Snapshot: 2026-11-03.**\n")
        git(self.notes, "add", "-A")
        git(self.notes, "commit", "-qm", "seed")
        git(self.notes, "remote", "add", "origin", str(self.origin))
        git(self.notes, "push", "-q", "-u", "origin", "main")
        git(self.notes, "remote", "set-head", "origin", "main")
        self.work = self.tmp / "vaults" / "work"
        new_repo(self.work)
        (self.work / "note.md").write_text("work\n")
        git(self.work, "add", "-A")
        git(self.work, "commit", "-qm", "seed")
        self.scratch = self.tmp / "scratch"
        self.wt_root = self.tmp / "worktrees"
        self.owners = self.tmp / "owners"
        cfg = self.tmp / "cfg"
        cfg.mkdir()
        (cfg / "config").write_text(f"AI_SCRATCH_OWNERS = {self.owners}\n")
        self.env = dict(os.environ, TRACKER_NOTES_REPO=str(self.notes), TRACKER_WORK_REPO=str(self.work),
                        AI_SCRATCH_ROOT=str(self.scratch), TRACKER_NO_PNG="1",
                        WT_ROOT=str(self.wt_root), AI_SCRATCH_CONFIG_DIR=str(cfg), WT_OWNER="test-session",
                        GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="t@example.invalid",
                        GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="t@example.invalid")

    def run_script(self, script: Path, *args: str, env_extra: dict | None = None) -> subprocess.CompletedProcess:
        env = dict(self.env)
        if env_extra:
            env.update(env_extra)
        # Exercise the supported system shell even if a newer Bash is on PATH.
        shell = "/bin/bash" if sys.platform == "darwin" else "bash"
        return subprocess.run([shell, str(script), *args], capture_output=True, text=True, timeout=120, env=env)

    def begin(self) -> dict:
        result = self.run_script(BEGIN, "--project", "Example", "--date", "2026-11-03")
        self.assertEqual(result.returncode, 0, result.stderr)
        return dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)

    def change_state(self, tracker_dir: Path) -> None:
        state_path = tracker_dir / "example-project-state.json"
        state = json.loads(state_path.read_text())
        state["workstreams"]["02"]["stages"]["testing"] = "complete"
        state_path.write_text(json.dumps(state, ensure_ascii=False))


class WorkflowTests(WorkflowFixture):
    def test_begin_and_finish_commit_tracker_then_hub(self):
        out = self.begin()
        worktree, tracker_dir = Path(out["TRACKER_WORKTREE"]), Path(out["TRACKER_DIR"])
        self.assertEqual(out["TRACKER_EXISTS"], "1")
        task = "tracker-example-20261103"
        self.assertEqual(worktree, self.wt_root / "notes" / task)
        self.assertEqual(Path(out["TRACKER_WORK_SIBLING"]), self.wt_root / "work" / task)
        self.assertTrue(Path(out["TRACKER_WORK_SIBLING"]).is_dir())
        for repo in ("notes", "work"):
            record = json.loads((self.owners / repo / f"{task}.json").read_text())
            self.assertEqual(record["owner_session"], "test-session")
            self.assertEqual(Path(record["worktree"]), self.wt_root / repo / task)
        self.assertFalse(self.scratch.exists(), "nothing is placed in the scratch root (/private/tmp)")
        self.assertEqual(git(self.notes, "symbolic-ref", "--short", "HEAD"), "main", "the primary stays on its branch")
        self.assertEqual(git(self.work, "symbolic-ref", "--short", "HEAD"), "main")
        self.change_state(tracker_dir)
        result = self.run_script(FINISH, "--tracker-dir", str(tracker_dir), "--no-push")
        self.assertEqual(result.returncode, 0, result.stderr)
        log = git(worktree, "log", "--format=%s", "-3")
        self.assertEqual(log.splitlines(), ["docs: Rebuild TrackerHub With The Example Tracker",
                                            "docs: Update The Example Project Tracker", "seed"])
        self.assertIn("HUB_COMMIT=", result.stdout)
        hub_calls = [json.loads(line.removeprefix('HUB_ARGS='))
                     for line in result.stdout.splitlines() if line.startswith('HUB_ARGS=')]
        root_args = ['--root', 'X/shared-notes=' + out['TRACKER_WORK_SIBLING']]
        self.assertEqual(hub_calls, [root_args, root_args + ['--check']])
        self.assertTrue(worktree.exists(), "finish never removes worktrees")
        self.assertIn("wt.sh finish", result.stdout)

    def test_finish_refuses_the_live_checkout_and_unowned_worktrees(self):
        result = self.run_script(FINISH, "--tracker-dir", str(self.notes / self.tracker_rel), "--no-push")
        self.assertEqual(result.returncode, 2)
        self.assertIn("not a wt.sh task worktree with an unreleased ownership record", result.stderr)
        foreign = self.tmp / "foreign"
        git(self.notes, "worktree", "add", "-q", "-b", "docs/foreign", str(foreign))
        result = self.run_script(FINISH, "--tracker-dir", str(foreign / self.tracker_rel), "--no-push")
        self.assertEqual(result.returncode, 2)
        self.assertTrue((foreign / self.tracker_rel).exists())

    def test_begin_never_creates_anything_at_the_config_path_and_needs_the_work_vault(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        hub = self.notes / "Projects" / "TrackerHub"
        (hub / "Link").symlink_to(outside, target_is_directory=True)
        for day, root in (("05", "../../../../../escape"), ("06", "Link/Work")):
            config = dict(HUB_CONFIG)
            config["repositories"] = [HUB_CONFIG["repositories"][0],
                                      {"repository": "X/shared-notes", "root": root, "group": "work"}]
            (hub / "config.json").write_text(json.dumps(config))
            git(self.notes, "add", "-A")
            git(self.notes, "commit", "-qm", "root " + root)
            git(self.notes, "push", "-q")
            result = self.run_script(BEGIN, "--project", "Example", "--date", f"2026-11-{day}")
            self.assertEqual(result.returncode, 0, result.stderr)
            out = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
            self.assertEqual(Path(out["TRACKER_WORK_SIBLING"]), self.wt_root / "work" / f"tracker-example-202611{day}")
            self.assertFalse((self.tmp / "escape").exists())
            self.assertEqual(sorted(p.name for p in outside.iterdir()), [], "nothing at the symlink target")
        result = self.run_script(BEGIN, "--project", "Example", "--date", "2026-11-04",
                                 env_extra={"TRACKER_WORK_REPO": str(self.tmp / "nowhere")})
        self.assertEqual(result.returncode, 2)
        self.assertIn("work vault is not at", result.stderr)
        result = self.run_script(BEGIN, "--project", "Example", "--scratch", str(self.scratch))
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.scratch.exists())

    def test_finish_requires_the_hub_sibling_before_committing(self):
        out = self.begin()
        worktree, tracker_dir = Path(out["TRACKER_WORKTREE"]), Path(out["TRACKER_DIR"])
        self.change_state(tracker_dir)
        git(self.work, "worktree", "remove", "--force", out["TRACKER_WORK_SIBLING"])
        result = self.run_script(FINISH, "--tracker-dir", str(tracker_dir), "--no-push")
        self.assertEqual(result.returncode, 1)
        self.assertIn("work-vault sibling is missing", result.stderr)
        self.assertEqual(git(worktree, "log", "--format=%s", "-1"), "seed")
        self.assertIn("example-project-state.json", git(worktree, "status", "--porcelain"))

    def test_finish_refuses_a_stale_png_and_a_dangling_png_reference(self):
        out = self.begin()
        worktree, tracker_dir = Path(out["TRACKER_WORKTREE"]), Path(out["TRACKER_DIR"])
        self.change_state(tracker_dir)
        (tracker_dir / "example-project-mindmap.png").write_bytes(b"\x89PNG stale")
        result = self.run_script(FINISH, "--tracker-dir", str(tracker_dir), "--no-push")
        self.assertEqual(result.returncode, 1)
        self.assertIn("would ship stale", result.stderr)
        self.assertEqual(git(worktree, "log", "--format=%s", "-1"), "seed")
        (tracker_dir / "example-project-mindmap.png").unlink()
        (tracker_dir / "README.md").write_text("# Example\n\n**Snapshot: 2026-11-03.**\n\n![map](example-project-mindmap.png)\n")
        result = self.run_script(FINISH, "--tracker-dir", str(tracker_dir), "--no-push")
        self.assertEqual(result.returncode, 1)
        self.assertIn("references example-project-mindmap.png", result.stderr)
        self.assertEqual(git(worktree, "log", "--format=%s", "-1"), "seed")

    def test_finish_renders_the_png_with_rsvg_convert_and_never_launches_inkscape(self):
        out = self.begin()
        worktree, tracker_dir = Path(out["TRACKER_WORKTREE"]), Path(out["TRACKER_DIR"])
        self.change_state(tracker_dir)
        bindir, marker = fake_renderers(self.tmp)
        self.env.pop("TRACKER_NO_PNG")
        result = self.run_script(FINISH, "--tracker-dir", str(tracker_dir), "--no-push",
                                 env_extra={"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(marker.exists(), "Inkscape must never be launched, not even for its version")
        self.assertIn("PNG rendered with rsvg-convert version 9.9.9.", git(worktree, "log", "--format=%b", "-1", "HEAD~1"))
        rel = (tracker_dir / "example-project-mindmap.png").relative_to(worktree).as_posix()
        self.assertIn(rel, git(worktree, "show", "--name-only", "--format=", "HEAD~1").splitlines())

    def test_finish_refuses_a_stale_png_when_inkscape_is_the_only_renderer_installed(self):
        out = self.begin()
        worktree, tracker_dir = Path(out["TRACKER_WORKTREE"]), Path(out["TRACKER_DIR"])
        self.change_state(tracker_dir)
        bindir, marker = fake_renderers(self.tmp, rsvg=None)
        kept = [d for d in os.environ["PATH"].split(os.pathsep) if d and not (Path(d) / "rsvg-convert").exists()]
        path = os.pathsep.join([str(bindir), *kept])
        if not all(shutil.which(tool, path=path) for tool in ("git", "python3")):
            self.skipTest("git and python3 are only installed beside rsvg-convert here")
        self.env.pop("TRACKER_NO_PNG")
        (tracker_dir / "example-project-mindmap.png").write_bytes(b"\x89PNG stale")
        result = self.run_script(FINISH, "--tracker-dir", str(tracker_dir), "--no-push", env_extra={"PATH": path})
        self.assertEqual(result.returncode, 1)
        self.assertIn("would ship stale", result.stderr)
        self.assertIn("rsvg-convert", result.stderr)
        self.assertFalse(marker.exists(), "Inkscape must never be launched as a fallback")
        self.assertEqual(git(worktree, "log", "--format=%s", "-1"), "seed")

    def test_finish_pushes_but_removes_nothing_and_hands_off_to_wt(self):
        out = self.begin()
        worktree, tracker_dir = Path(out["TRACKER_WORKTREE"]), Path(out["TRACKER_DIR"])
        sibling = Path(out["TRACKER_WORK_SIBLING"])
        self.change_state(tracker_dir)
        result = self.run_script(FINISH, "--tracker-dir", str(tracker_dir), "--no-pr")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("docs/example-tracker-20261103", git(self.notes, "branch", "-r", "--list", "origin/*"))
        self.assertTrue(worktree.exists())
        self.assertTrue(sibling.exists())
        self.assertIn("finish notes tracker-example-20261103 --pr", result.stdout)
        self.assertIn("check  work tracker-example-20261103 --for-removal", result.stdout)
        record = json.loads((self.owners / "notes" / "tracker-example-20261103.json").read_text())
        self.assertFalse(record["released"], "release is wt.sh finish's job, after the merge")
        self.assertTrue((self.notes / self.tracker_rel).exists(), "the live checkout is untouched")


class PortableWorkflowTests(WorkflowFixture):
    def save_config(self, config):
        (self.notes / '.tracker-workflow.json').write_text(json.dumps(config))
        git(self.notes, 'add', '-A')
        git(self.notes, 'commit', '-qm', 'configure tracker')
        git(self.notes, 'push', '-q')

    def test_configured_layout_branch_and_generic_companion(self):
        target = self.notes / 'Research Projects' / 'Example' / 'Tracker'
        target.parent.mkdir(parents=True)
        shutil.move(str(self.notes / self.tracker_rel), str(target))
        self.save_config({'schema_version': 1, 'projects_dir': 'Research Projects',
                          'branch_prefix': 'team/docs',
                          'hub': {'companion_repository': 'X/shared-notes',
                                  'companion_checkout': '../work'}})
        self.env.pop('TRACKER_WORK_REPO')
        out = self.begin()
        self.assertEqual(out['TRACKER_BRANCH'], 'team/docs/example-tracker-20261103')
        self.assertEqual(out['TRACKER_EXISTS'], '1')
        self.assertEqual(Path(out['TRACKER_DIR']).relative_to(out['TRACKER_WORKTREE']),
                         Path('Research Projects/Example/Tracker'))
        self.change_state(Path(out['TRACKER_DIR']))
        result = self.run_script(FINISH, '--tracker-dir', out['TRACKER_DIR'], '--no-push')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('HUB_COMMIT=', result.stdout)
        self.assertEqual(git(self.notes, 'branch', '--show-current'), 'main')

    def test_no_hub_and_single_repository_hub_do_not_require_a_companion(self):
        self.env.pop('TRACKER_WORK_REPO')
        hub = self.notes / 'Projects/TrackerHub'
        (hub / 'config.json').write_text(json.dumps({'repositories': [HUB_CONFIG['repositories'][0]]}))
        git(self.notes, 'add', '-A')
        git(self.notes, 'commit', '-qm', 'local hub')
        git(self.notes, 'push', '-q')
        out = self.begin()
        self.assertNotIn('TRACKER_WORK_SIBLING', out)
        self.change_state(Path(out['TRACKER_DIR']))
        result = self.run_script(FINISH, '--tracker-dir', out['TRACKER_DIR'], '--no-push')
        self.assertEqual(result.returncode, 0, result.stderr)
        hub_calls = [json.loads(line.removeprefix('HUB_ARGS='))
                     for line in result.stdout.splitlines() if line.startswith('HUB_ARGS=')]
        self.assertEqual(hub_calls, [[], ['--check']], 'a local-only hub receives no root argument')
        self.assertIn('HUB_COMMIT=', result.stdout)
        self.assertEqual(git(Path(out['TRACKER_WORKTREE']), 'status', '--porcelain'), '')
        shutil.rmtree(hub)
        git(self.notes, 'add', '-A')
        git(self.notes, 'commit', '-qm', 'no hub')
        git(self.notes, 'push', '-q')
        result = self.run_script(BEGIN, '--project', 'Example', '--date', '2026-11-04')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('TRACKER_WORK_SIBLING=', result.stdout)
        no_hub = dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)
        self.change_state(Path(no_hub['TRACKER_DIR']))
        result = self.run_script(FINISH, '--tracker-dir', no_hub['TRACKER_DIR'], '--no-push')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('TRACKER_COMMIT=', result.stdout)
        self.assertNotIn('HUB_COMMIT=', result.stdout)
        self.assertNotIn('HUB_ARGS=', result.stdout)

    def test_explicit_missing_or_escaping_config_fails_before_worktree_creation(self):
        result = self.run_script(BEGIN, '--project', 'Example', '--config', str(self.tmp / 'absent.json'))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('explicit config does not exist', result.stderr)
        self.save_config({'schema_version': 1, 'projects_dir': '../escape'})
        result = self.run_script(BEGIN, '--project', 'Example')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('must stay inside', result.stderr)
        self.assertFalse(self.wt_root.exists())

    def test_empty_config_requires_schema_version(self):
        self.save_config({})
        result = self.run_script(BEGIN, '--project', 'Example')
        self.assertEqual(result.returncode, 2)
        self.assertIn('schema_version must be 1', result.stderr)
        self.assertFalse(self.wt_root.exists())

    def test_hub_output_paths_are_literal_and_do_not_stage_unrelated_files(self):
        out = self.begin()
        worktree = Path(out['TRACKER_WORKTREE'])
        self.change_state(Path(out['TRACKER_DIR']))
        # A legal filename that is also Git pathspec magic must remain literal.
        literal = ':(top)**'
        (worktree / literal).write_text('expected artifact\n')
        (worktree / 'unrelated-note.md').write_text('must stay untracked\n')
        (worktree / '.tracker-workflow.json').write_text(json.dumps({
            'schema_version': 1, 'hub': {'outputs': [literal]}}))
        result = self.run_script(FINISH, '--tracker-dir', out['TRACKER_DIR'], '--no-push')
        self.assertEqual(result.returncode, 0, result.stderr)
        committed = git(worktree, 'show', '--pretty=format:', '--name-only', 'HEAD').splitlines()
        self.assertEqual(committed, [literal])
        self.assertIn('?? unrelated-note.md', git(worktree, 'status', '--porcelain'))
        self.assertIn('?? .tracker-workflow.json', git(worktree, 'status', '--porcelain'))

    def test_finish_rejects_worktree_symlink_escape_and_malformed_hub(self):
        out = self.begin()
        worktree = Path(out['TRACKER_WORKTREE'])
        tracker_dir = Path(out['TRACKER_DIR'])
        self.change_state(tracker_dir)
        outside = self.tmp / 'outside'
        outside.mkdir()
        (worktree / 'Export').symlink_to(outside, target_is_directory=True)
        config = {'schema_version': 1, 'hub': {'outputs': ['Export/catalog.json']}}
        (worktree / '.tracker-workflow.json').write_text(json.dumps(config))
        result = self.run_script(FINISH, '--tracker-dir', str(tracker_dir), '--no-push')
        self.assertEqual(result.returncode, 2)
        self.assertIn('escapes through a symlink', result.stderr)
        self.assertEqual(git(worktree, 'log', '--format=%s', '-1'), 'seed')
        (worktree / '.tracker-workflow.json').unlink()
        (worktree / 'Projects/TrackerHub/config.json').write_text('[]')
        result = self.run_script(FINISH, '--tracker-dir', str(tracker_dir), '--no-push')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('hub configuration must be an object', result.stderr)
        self.assertNotIn('Traceback', result.stderr)


class OwnershipTests(WorkflowFixture):
    def test_finish_refuses_another_sessions_worktree_and_begin_needs_an_owner(self):
        out = self.begin()
        tracker_dir = Path(out["TRACKER_DIR"])
        self.change_state(tracker_dir)
        result = self.run_script(FINISH, "--tracker-dir", str(tracker_dir), "--no-push",
                                 env_extra={"WT_OWNER": "another-session"})
        self.assertEqual(result.returncode, 2)
        self.assertIn("owned by another-session", result.stderr)
        self.assertEqual(git(Path(out["TRACKER_WORKTREE"]), "log", "--format=%s", "-1"), "seed")
        env = {k: v for k, v in self.env.items() if k != "WT_OWNER"}
        result = subprocess.run(["bash", str(BEGIN), "--project", "Example", "--date", "2026-11-09"],
                                capture_output=True, text=True, timeout=120, env=env)
        self.assertEqual(result.returncode, 2)
        self.assertIn("set WT_OWNER", result.stderr)

    def test_work_worktree_follows_the_primary_head_without_a_remote(self):
        out = self.begin()
        sibling = Path(out["TRACKER_WORK_SIBLING"])
        (self.work / "local.md").write_text("local only\n")
        git(self.work, "add", "-A")
        git(self.work, "commit", "-qm", "local")
        self.begin()
        self.assertEqual(git(sibling, "rev-parse", "HEAD"), git(self.work, "rev-parse", "HEAD"))

    def test_work_worktree_uses_its_own_branch_and_follows_the_published_default(self):
        work_origin = self.tmp / "work-origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(work_origin)], check=True)
        git(self.work, "remote", "add", "origin", str(work_origin))
        git(self.work, "push", "-q", "-u", "origin", "main")
        git(self.work, "remote", "set-head", "origin", "main")
        out = self.begin()
        sibling = Path(out["TRACKER_WORK_SIBLING"])
        self.assertEqual(git(sibling, "symbolic-ref", "--short", "HEAD"), "docs/example-tracker-20261103-hub-input")
        (self.work / "later.md").write_text("published later\n")
        git(self.work, "add", "-A")
        git(self.work, "commit", "-qm", "later")
        git(self.work, "push", "-q")
        self.begin()
        self.assertEqual(git(sibling, "rev-parse", "HEAD"), git(self.work, "rev-parse", "origin/main"))
        self.assertEqual(git(self.work, "symbolic-ref", "--short", "HEAD"), "main")


class InPlaceTests(WorkflowFixture):
    """Notes repositories that publish in place: the live checkout is edited, nothing else."""

    CONFIG = SKILL / "scripts" / "workflow_config.py"

    def save_config(self, config):
        (self.notes / ".tracker-workflow.json").write_text(json.dumps(config))
        git(self.notes, "add", "-A")
        git(self.notes, "commit", "-qm", "configure tracker")
        git(self.notes, "push", "-q")

    def in_place(self):
        self.save_config({"schema_version": 1, "publication": "in-place"})

    def settings(self, config):
        (self.tmp / "cfg.json").write_text(json.dumps(config))
        return run(self.CONFIG, "--repo", str(self.notes), "--config", str(self.tmp / "cfg.json"))

    def snapshot(self):
        return (git(self.notes, "rev-parse", "HEAD"), git(self.notes, "branch", "--list"),
                git(self.notes, "worktree", "list"))

    def test_config_publication_default_valid_and_invalid(self):
        result = self.settings({"schema_version": 1})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("tracker_publication=pull-request", result.stdout.splitlines())
        result = self.settings({"schema_version": 1, "publication": "in-place"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("tracker_publication=in-place", result.stdout.splitlines())
        for bad in ("direct", 1, "", None, ["in-place"]):
            result = self.settings({"schema_version": 1, "publication": bad})
            self.assertEqual(result.returncode, 2, repr(bad))
            self.assertIn("publication", result.stderr)

    def test_pull_request_begin_reports_its_publication(self):
        out = self.begin()
        self.assertEqual(out["TRACKER_PUBLICATION"], "pull-request")

    def test_begin_in_place_creates_and_requires_nothing(self):
        self.in_place()
        before = self.snapshot()
        self.env.pop("WT_OWNER")
        result = self.run_script(BEGIN, "--project", "Example", "--date", "2026-11-03",
                                 env_extra={"TRACKER_WT": str(self.tmp / "nowhere" / "wt.sh")})
        self.assertEqual(result.returncode, 0, result.stderr)
        out = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        self.assertEqual(out["TRACKER_PUBLICATION"], "in-place")
        self.assertEqual(Path(out["TRACKER_WORKTREE"]), self.notes)
        self.assertEqual(Path(out["TRACKER_DIR"]), self.notes / self.tracker_rel)
        self.assertNotIn("TRACKER_BRANCH", out)
        self.assertIn("live checkout", result.stdout)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.owners.exists(), "no ownership record")
        self.assertFalse(self.wt_root.exists())

    def test_begin_in_place_refuses_a_linked_worktree_without_reporting_a_path(self):
        self.in_place()
        linked = self.tmp / "linked"
        git(self.notes, "worktree", "add", "-q", "-b", "docs/linked", str(linked))
        before = self.snapshot()
        result = self.run_script(BEGIN, "--notes", str(linked), "--project", "Example")
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("live checkout", result.stderr)
        for key in ("TRACKER_WORKTREE", "TRACKER_DIR", "TRACKER_PUBLICATION"):
            self.assertNotIn(key, result.stdout)
        self.assertEqual(self.snapshot(), before)
        # The primary checkout of the same repository is still accepted.
        result = self.run_script(BEGIN, "--notes", str(self.notes), "--project", "Example")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("TRACKER_WORKTREE=" + str(self.notes), result.stdout.splitlines())

    def test_begin_in_place_still_validates_the_project(self):
        self.in_place()
        result = self.run_script(BEGIN, "--project", "../Escape")
        self.assertEqual(result.returncode, 2)

    def test_finish_in_place_renders_and_leaves_everything_uncommitted(self):
        self.in_place()
        tracker_dir = self.notes / self.tracker_rel
        self.change_state(tracker_dir)
        (self.notes / "unrelated.md").write_text("keep\n")
        before = self.snapshot()
        hub_before = {p: (self.notes / p).read_text() if (self.notes / p).exists() else None
                      for p in ("Projects/TrackerHub/catalog.json", "tracker-mindmaps.html")}
        stub = self.tmp / "stubbin"
        stub.mkdir()
        for name in ("gh", "git-push-marker"):
            (stub / name).write_text(f'#!/bin/sh\n: > "{self.tmp}/{name}.called"\nexit 1\n')
            (stub / name).chmod(0o755)
        self.env.pop("WT_OWNER")
        result = self.run_script(FINISH, "--tracker-dir", str(tracker_dir),
                                 "--no-push", "--title", "ignored", "--no-pr",
                                 env_extra={"PATH": f"{stub}{os.pathsep}{os.environ['PATH']}",
                                            "TRACKER_WT": str(self.tmp / "nowhere" / "wt.sh")})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.snapshot(), before)
        status = git(self.notes, "status", "--porcelain")
        self.assertIn("example-project-state.json", status)
        self.assertIn("example-project-mindmap.html", status)
        self.assertIn("?? unrelated.md", status)
        self.assertEqual(git(self.notes, "diff", "--cached", "--name-only"), "", "nothing staged")
        for p, text in hub_before.items():
            self.assertEqual((self.notes / p).read_text() if (self.notes / p).exists() else None, text)
        self.assertNotIn("HUB_ARGS=", result.stdout)
        self.assertFalse((self.tmp / "gh.called").exists())
        self.assertIn("live checkout", result.stdout)
        self.assertIn("pending", result.stdout)
        self.assertIn("ignored", result.stdout)
        self.assertFalse(self.owners.exists())

    def test_finish_in_place_refuses_a_linked_worktree(self):
        self.in_place()
        linked = self.tmp / "linked"
        git(self.notes, "worktree", "add", "-q", "-b", "docs/linked", str(linked))
        self.change_state(linked / self.tracker_rel)
        before = git(linked, "status", "--porcelain")
        result = self.run_script(FINISH, "--tracker-dir", str(linked / self.tracker_rel))
        self.assertEqual(result.returncode, 2)
        self.assertIn("live checkout", result.stderr)
        self.assertEqual(git(linked, "status", "--porcelain"), before)
        self.assertEqual(git(linked, "log", "--format=%s", "-1"), "configure tracker")

    def test_finish_in_place_keeps_the_stale_png_refusal(self):
        self.in_place()
        tracker_dir = self.notes / self.tracker_rel
        self.change_state(tracker_dir)
        (tracker_dir / "example-project-mindmap.png").write_bytes(b"\x89PNG stale")
        bindir, _ = fake_renderers(self.tmp, rsvg=None)
        kept = [d for d in os.environ["PATH"].split(os.pathsep) if d and not (Path(d) / "rsvg-convert").exists()]
        path = os.pathsep.join([str(bindir), *kept])
        if not all(shutil.which(tool, path=path) for tool in ("git", "python3")):
            self.skipTest("git and python3 are only installed beside rsvg-convert here")
        self.env.pop("TRACKER_NO_PNG")
        result = self.run_script(FINISH, "--tracker-dir", str(tracker_dir), env_extra={"PATH": path})
        self.assertEqual(result.returncode, 1)
        self.assertIn("would ship stale", result.stderr)


class MigrationTests(unittest.TestCase):
    """Round-trip: an old-style tracker built from the example must migrate back to it."""

    PANELS = {"01": "alpha", "02": "beta", "03": "gamma"}
    CALLOUTS = {"01": "one", "02": "two", "03": "three", "04": "four", "05": "five", "06": "six"}
    GATES = {"01": "gate-one", "02": "gate-two", "03": "gate-three", "04": "gate-four", "05": "gate-five"}
    LITERALS = {
        "project.heading": "EXAMPLE / THE WHOLE PROJECT", "project.tagline": "SCOPE  /  BUILD  /  SHIP",
        "project.center_title": "EXAMPLE", "project.center_repository": "example/project",
        "project.center_line_1": "line one", "project.center_line_2": "line two",
        "project.center_line_3": "line three", "project.center_line_4": "line four",
        "project.acceptance_heading": "MILESTONES / EVIDENCE", "project.later_scope": "Later: more.",
        "project.excluded_scope": "Excluded: less.",
    }

    def setUp(self) -> None:
        self.tmp = Path(mkdtemp(prefix="tracker-mig-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.dir = self.tmp / "Projects" / "Example" / "Tracker"
        (self.dir / "templates").mkdir(parents=True)
        self.expected = json.loads((EXAMPLE / "example-project-state.json").read_text(encoding="utf-8"))
        old = json.loads(json.dumps(self.expected))
        old["schema_version"] = 1
        project = old["project"]
        for key in list(self.LITERALS) + ["project.subtitle"]:
            project.pop(key.split(".")[1], None)
        project["context_panels"] = {self.PANELS[k]: v for k, v in project["context_panels"].items()}
        project["callouts"] = {self.CALLOUTS[k]: v for k, v in project["callouts"].items()}
        old["acceptance"] = {self.GATES[k]: v for k, v in old["acceptance"].items()}
        for ws in old["workstreams"].values():
            ws["stages"] = {("planning" if k == "issues" else k): v for k, v in ws["stages"].items()}
            ws["github_issues"] = [i["url"] for i in ws["github_issues"]]
            for task in ws["tasks"].values():
                if task["color_stage"] == "issues":
                    task["color_stage"] = "planning"
                task["github_issues"] = [i["url"] for i in task["github_issues"]]
                task["evidence_note"] = "carried note for " + task["title"]
        (self.dir / "example-project-state.json").write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
        (self.dir / "config.json").write_text('{"workstream_count": 2}', encoding="utf-8")
        template = (SKILL / "assets" / "templates" / "mindmap.svg.template").read_text(encoding="utf-8")
        for name, literal in self.LITERALS.items():
            template = template.replace("{{" + name + "}}", literal)
        template = template.replace("{{project.subtitle}} · {{@snapshot_caption}}", "Scope → ship · {{@snapshot_caption}}")
        for k, v in self.PANELS.items():
            template = template.replace("{{project.context_panels." + k + ".", "{{project.context_panels." + v + ".")
        for k, v in self.CALLOUTS.items():
            template = template.replace("{{project.callouts." + k + ".", "{{project.callouts." + v + ".")
        for k, v in self.GATES.items():
            template = template.replace("{{acceptance." + k + ".", "{{acceptance." + v + ".")
        template = template.replace("{{@issues_name}}", "Planning").replace("{{@issues_note}}", "Planning ✓ means a ticket exists.")
        (self.dir / "templates" / "mindmap.svg.template").write_text(template, encoding="utf-8")
        (self.dir / "render_tracker.py").write_text(
            "STAGES = ('scoping', 'discovery', 'planning', 'implementation', 'testing', 'delivery')\n"
            "CAPTION = {'@snapshot_caption': f'Status snapshot: {month} {day.day} · example main {ref}'}\n", encoding="utf-8")
        (self.dir / "test_tracker.py").write_text("# old tests\n", encoding="utf-8")
        (self.dir / "config.schema.json").write_text("{}", encoding="utf-8")
        (self.dir / "README.md").write_text(
            "# Example\n\n**Snapshot: 2026-11-03.**\n\n## Refresh\n\nold instructions\n\n"
            "## Evidence limits\n\nKeep this section.\n", encoding="utf-8")

    def test_round_trip_recovers_the_example_state(self):
        result = run(MIGRATE, "--tracker-dir", str(self.dir), "--project", "Example", "--slug", "example")
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads((self.dir / "example-project-state.json").read_text(encoding="utf-8"))
        config = json.loads((self.dir / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(config, {"workstream_count": 2, "project": "Example", "slug": "example", "ref_label": "example main",
                                  "issues_label": "Planning", "issues_note": "Planning ✓ means a ticket exists."})
        self.assertEqual(state["schema_version"], 2)
        for name, literal in self.LITERALS.items():
            self.assertEqual(state["project"][name.split(".")[1]], literal)
        self.assertEqual(state["project"]["subtitle"], "Scope → ship")
        self.assertEqual(state["project"]["context_panels"], self.expected["project"]["context_panels"])
        self.assertEqual(state["project"]["callouts"], self.expected["project"]["callouts"])
        self.assertEqual(state["acceptance"], self.expected["acceptance"])
        self.assertEqual(state["workstreams"], self.expected["workstreams"])
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()),
                         ["README.md", "config.json", "example-project-mindmap.html", "example-project-mindmap.svg",
                          "example-project-state.json"])
        readme = (self.dir / "README.md").read_text(encoding="utf-8")
        self.assertIn("## Evidence notes carried from the previous renderer", readme)
        self.assertIn("carried note for Build", readme)
        self.assertNotIn("old instructions", readme)
        self.assertIn("## Evidence limits\n\nKeep this section.", readme, "sections after the old refresh block survive")
        self.assertLess(readme.index("## Evidence limits"), readme.index("## Evidence notes carried"))
        self.assertIn("render_tracker.py", readme)
        check = run(RENDER, "--tracker-dir", str(self.dir), "--check")
        self.assertEqual(check.returncode, 0, check.stderr)

    def test_unmatched_maintenance_section_is_reported_not_replaced(self):
        readme = self.dir / "README.md"
        readme.write_text(
            "# Example\n\n**Snapshot: 2026-11-03.**\n\n## Sources and maintenance\n\nEvidence prose to keep.\n\n"
            "```sh\npython3 render_tracker.py --png\npython3 -m unittest -v test_tracker.py\n```\n", encoding="utf-8")
        result = run(MIGRATE, "--tracker-dir", str(self.dir), "--project", "Example", "--slug", "example")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("'## Sources and maintenance' still invokes the old per-directory renderer", result.stderr)
        text = readme.read_text(encoding="utf-8")
        self.assertIn("Evidence prose to keep.", text, "an unrecognised section is never replaced wholesale")
        self.assertIn("## Refresh", text)

    def test_dry_run_writes_nothing_and_missing_text_is_an_error(self):
        before = sorted(p.name for p in self.dir.rglob("*"))
        result = run(MIGRATE, "--tracker-dir", str(self.dir), "--project", "Example", "--slug", "example", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(p.name for p in self.dir.rglob("*")), before)
        template = self.dir / "templates" / "mindmap.svg.template"
        template.write_text(template.read_text(encoding="utf-8").replace('y="85"', 'y="86"'), encoding="utf-8")
        result = run(MIGRATE, "--tracker-dir", str(self.dir), "--project", "Example", "--slug", "example", "--dry-run")
        self.assertEqual(result.returncode, 1)
        self.assertIn("cannot recover project.heading", result.stderr)

    def test_invalid_migrated_state_fails_before_anything_is_deleted(self):
        state_path = self.dir / "example-project-state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["workstreams"]["01"]["tasks"]["t1"]["github_issues"] = ["https://github.com/example/project/pull/1"]
        state_path.write_text(json.dumps(state), encoding="utf-8")
        before = sorted(p.name for p in self.dir.rglob("*"))
        result = run(MIGRATE, "--tracker-dir", str(self.dir), "--project", "Example", "--slug", "example")
        self.assertEqual(result.returncode, 1)
        self.assertIn("not a GitHub issue URL", result.stderr)
        self.assertEqual(sorted(p.name for p in self.dir.rglob("*")), before)
        state["workstreams"]["01"]["tasks"]["t1"]["github_issues"] = []
        state["workstreams"]["01"]["stages"]["planning"] = "done"
        state_path.write_text(json.dumps(state), encoding="utf-8")
        result = run(MIGRATE, "--tracker-dir", str(self.dir), "--project", "Example", "--slug", "example")
        self.assertEqual(result.returncode, 1)
        self.assertIn("expected complete, partial or pending", result.stderr)
        self.assertEqual(sorted(p.name for p in self.dir.rglob("*")), before)


class ScriptSyntaxTests(unittest.TestCase):
    def test_shell_scripts_parse_and_refuse_without_arguments(self):
        for name in ("tracker-begin.sh", "tracker-finish.sh"):
            with self.subTest(script=name):
                script = SKILL / "scripts" / name
                self.assertEqual(subprocess.run(["bash", "-n", str(script)], capture_output=True).returncode, 0)
                result = subprocess.run(["bash", str(script)], capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 2)
                self.assertIn("required", result.stderr)


if __name__ == "__main__":
    unittest.main()
