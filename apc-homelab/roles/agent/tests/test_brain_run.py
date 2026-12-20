"""Tests for the brain-run dispatcher and the process job.

The templates only use plain {{ name }} substitutions, so a regex stands in for Jinja here.
Run:  python3 -m unittest discover -s apc-homelab/roles/agent/tests
"""
import json
import os
import re
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"


def render(template, variables):
    text = (TEMPLATES / template).read_text()

    def sub(match):
        return str(variables[match.group(1)])

    return re.sub(r"\{\{\s*(\w+)\s*\}\}", sub, text)


def write_script(path, text):
    path.write_text(text)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


class DispatcherTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.jobs = root / "jobs"
        self.jobs.mkdir()
        self.dispatcher = root / "brain-run"
        write_script(self.dispatcher, render("brain-run.sh.j2", {"brain_run_dir": self.jobs}))
        # A job that reports exactly what it was given.
        write_script(self.jobs / "echo-job", '#!/usr/bin/env bash\necho "ran with $# args: $*"\n')
        write_script(self.jobs / "fail-job", "#!/usr/bin/env bash\nexit 7\n")
        (self.jobs / "not-executable").write_text("#!/usr/bin/env bash\necho nope\n")
        (self.jobs / "lib").mkdir()

    def run_request(self, request):
        env = {"PATH": os.environ["PATH"]}
        if request is not None:
            env["SSH_ORIGINAL_COMMAND"] = request
        return subprocess.run([str(self.dispatcher)], env=env, capture_output=True, text=True)

    def test_runs_a_listed_job(self):
        r = self.run_request("echo-job")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "ran with 0 args:"))

    def test_passes_one_argument(self):
        r = self.run_request("echo-job post_123-A")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "ran with 1 args: post_123-A"))

    def test_accepts_the_cd_prefix_n8n_adds(self):
        for prefix in ["cd / ; ", "cd '/' ; ", 'cd "/" ; ', "cd / && ", "cd '/' && ", 'cd "/" && ']:
            with self.subTest(prefix=prefix):
                r = self.run_request(prefix + "echo-job")
                self.assertEqual((r.returncode, r.stdout.strip()), (0, "ran with 0 args:"))
        r = self.run_request("cd / ; echo-job post_1")
        self.assertEqual(r.stdout.strip(), "ran with 1 args: post_1")

    def test_job_exit_code_comes_through(self):
        self.assertEqual(self.run_request("fail-job").returncode, 7)

    def test_refuses_everything_that_is_not_a_plain_request(self):
        for request in [
            None,
            "",
            "echo-job; id",
            "echo-job && id",
            "echo-job $(id)",
            "echo-job `id`",
            "echo-job | cat",
            "echo-job\nid",
            "echo-job\n",
            "echo-job a b",
            "echo-job  a",
            "echo-job ../x",
            "echo-job a.b",
            "echo-job 'a'",
            "ECHO-JOB",
            "echo_job",
            "../echo-job",
            "/bin/sh",
            "bash -c id",
            "echo-job " + "a" * 65,
            " echo-job",
            "echo-job ",
            "cd /tmp ; echo-job",
            "cd /etc && echo-job",
            "cd / ; echo-job ; id",
            "cd / ; cd / ; echo-job",
            "cd / ; ",
            "cd /",
            "cd / ;echo-job",
            "cd  / ; echo-job",
            "cd / ; echo-job\nid",
        ]:
            with self.subTest(request=request):
                r = self.run_request(request)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertEqual(r.stdout, "")

    def test_refusal_shows_what_was_received(self):
        r = self.run_request("cd /tmp ; echo-job")
        self.assertEqual(r.returncode, 2)
        self.assertIn("got cd\\ /tmp\\ \\;\\ echo-job", r.stderr)
        long = self.run_request("x " * 100)
        self.assertLess(len(long.stderr), 250)

    def test_refuses_unknown_jobs_folders_and_non_executables(self):
        for request in ["nothing", "lib", "not-executable"]:
            with self.subTest(request=request):
                r = self.run_request(request)
                self.assertEqual(r.returncode, 2)
                self.assertIn("unknown job", r.stderr)


class ProcessJobTest(unittest.TestCase):
    """The move-and-summarize job still does what the old single script did."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.inbox = root / "inbox"
        self.clips = root / "vaults" / "make" / "Input" / "Clippings"
        self.inbox.mkdir()
        self.clips.mkdir(parents=True)
        self.home = root / "home"
        self.home.mkdir()
        self.log = root / "claude-args.txt"
        claude = root / "claude"
        write_script(claude, '#!/usr/bin/env bash\nprintf "%s\\n" "$@" > "' + str(self.log) + '"\n')
        self.script = root / "process"
        write_script(self.script, render("brain-run-jobs/process.sh.j2", {
            "inbox_dir": self.inbox,
            "vault_root": root / "vaults",
            "vault_name": "make",
            "claude_bin": claude,
            "claude_headless_settings": root / "settings.json",
        }))

    def run_job(self, *args):
        env = {"PATH": os.environ["PATH"], "HOME": str(self.home)}
        return subprocess.run([str(self.script), *args], env=env, capture_output=True, text=True)

    def test_moves_notes_and_never_overwrites(self):
        (self.inbox / "Idea.md").write_text("summary: \n")
        (self.clips / "Idea.md").write_text("summary: kept\n")
        r = self.run_job()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("moved 1 note(s)", r.stdout)
        self.assertEqual((self.clips / "Idea.md").read_text(), "summary: kept\n")
        self.assertTrue((self.clips / "Idea (2).md").exists())
        self.assertFalse((self.inbox / "Idea.md").exists())

    def test_skips_unexpected_filenames(self):
        (self.inbox / "bad$name.md").write_text("summary: \n")
        r = self.run_job()
        self.assertIn("skip 'bad$name.md'", r.stderr)
        self.assertTrue((self.inbox / "bad$name.md").exists())

    def test_runs_claude_only_when_a_summary_is_empty(self):
        (self.clips / "Done.md").write_text("---\nsummary: written\n---\n")
        r = self.run_job()
        self.assertIn("0 clipping(s) waiting", r.stdout)
        self.assertFalse(self.log.exists())

        (self.clips / "Todo.md").write_text('---\nsummary: ""\n---\n')
        r = self.run_job()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("1 clipping(s) waiting", r.stdout)
        args = self.log.read_text().splitlines()
        self.assertIn("--restricted", args)
        self.assertEqual(args[args.index("--tools") + 1], "Read,Edit,Write,Glob,Grep")

    def test_takes_no_argument(self):
        self.assertEqual(self.run_job("extra").returncode, 2)


class VaultReviewJobTest(unittest.TestCase):
    """The dispatcher, the vault-review wrapper and the Python script work together."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        jobs = root / "jobs"
        (jobs / "lib").mkdir(parents=True)
        self.vault = root / "vaults" / "make"
        (self.vault / "Resources").mkdir(parents=True)
        (self.vault / "Other").mkdir()
        (self.vault / "Resources" / "Gardens.md").write_text("gardens and soil [[Other/Soil]]")
        (self.vault / "Other" / "Soil.md").write_text("soil notes")
        (self.vault / "Other" / "Lonely.md").write_text("no links")
        script = Path(__file__).resolve().parents[1] / "files" / "vault_review.py"
        (jobs / "lib" / "vault_review.py").write_text(script.read_text())
        write_script(jobs / "vault-review", render("brain-run-jobs/vault-review.sh.j2", {
            "brain_run_dir": jobs,
            "vault_root": root / "vaults",
            "vault_name": "make",
            "vault_review_folders": "Resources,To Organize",
            "vault_review_exclude": "",
            "vault_review_pick_skip": "SKILL.md",
            "claude_bin": "",
            "claude_headless_settings": "",
        }))
        self.dispatcher = root / "brain-run"
        write_script(self.dispatcher, render("brain-run.sh.j2", {"brain_run_dir": jobs}))
        self.home = root / "home"
        self.home.mkdir()

    def call(self, request):
        env = {"PATH": os.environ["PATH"], "HOME": str(self.home), "SSH_ORIGINAL_COMMAND": request}
        return subprocess.run([str(self.dispatcher)], env=env, capture_output=True, text=True)

    def test_review_runs_through_the_dispatcher(self):
        r = self.call("vault-review")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Note of the week: Resources/Gardens", r.stdout)
        self.assertNotIn("Unlinked", r.stdout)
        self.assertEqual(sorted(p.name for p in self.vault.rglob("*.md")), ["Gardens.md", "Lonely.md", "Soil.md"])

    def test_picks_are_remembered_in_the_home_cache_and_skip_patterns_apply(self):
        (self.vault / "Resources" / "SKILL.md").write_text("tool file")
        first = self.call("vault-review")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertNotIn("SKILL", first.stdout)
        state = json.loads((self.home / ".cache" / "brain-run-vault-review.json").read_text())
        self.assertEqual(state["pick"], "Resources/Gardens.md")
        self.assertEqual(self.call("vault-review").stdout, first.stdout)

    def test_only_tool_files_in_the_folders_gives_a_message_and_exit_3(self):
        (self.vault / "Resources" / "Gardens.md").rename(self.vault / "Resources" / "SKILL.md")
        r = self.call("vault-review")
        self.assertEqual(r.returncode, 3)
        self.assertIn("No notes to pick from in Resources, To Organize (tool files are skipped).", r.stdout)

    def test_a_second_review_while_one_runs_is_refused(self):
        import fcntl
        lock_dir = self.home / ".cache"
        lock_dir.mkdir()
        with open(lock_dir / "brain-run-vault-review.lock", "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            r = self.call("vault-review")
        self.assertEqual(r.returncode, 75)
        self.assertIn("another review is still running", r.stderr)

    def test_takes_no_argument(self):
        self.assertEqual(self.call("vault-review now").returncode, 2)


class NewslettersJobTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        jobs = root / "jobs"
        (jobs / "lib").mkdir(parents=True)
        files = Path(__file__).resolve().parents[1] / "files"
        for name in ("vault_review.py", "newsletters.py"):
            (jobs / "lib" / name).write_text((files / name).read_text())
        self.inbox, self.input = root / "inbox", root / "vaults" / "make" / "Input"
        self.inbox.mkdir()
        self.input.mkdir(parents=True)
        write_script(jobs / "newsletters", render("brain-run-jobs/newsletters.sh.j2", {
            "brain_run_dir": jobs, "inbox_dir": self.inbox, "vault_root": root / "vaults", "vault_name": "make",
            "claude_bin": "", "claude_headless_settings": "",
        }))
        self.dispatcher = root / "brain-run"
        write_script(self.dispatcher, render("brain-run.sh.j2", {"brain_run_dir": jobs}))
        self.home = root / "home"
        self.home.mkdir()

    def call(self, request):
        env = {"PATH": os.environ["PATH"], "HOME": str(self.home), "SSH_ORIGINAL_COMMAND": request}
        return subprocess.run([str(self.dispatcher)], env=env, capture_output=True, text=True)

    def test_runs_through_the_dispatcher_and_turns_an_unlisted_sender_into_a_clipping(self):
        (self.inbox / "mail-1.txt").write_text("From: A <a@blog.example>\nSubject: Hello\nDate: 2026-12-18T00:00:00Z\n\nBody text.\n")
        r = self.call("cd / ; newsletters")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(p.name for p in self.inbox.iterdir()), ["Hello.md"])
        self.assertTrue((self.input / "Newsletters" / "What I care about.md").exists())

    def test_takes_no_argument(self):
        self.assertEqual(self.call("newsletters now").returncode, 2)


if __name__ == "__main__":
    unittest.main()
