"""Unit tests for devloop. No network, no git remote, no Claude: Todoist, GitHub, git, Telegram
and Claude are fakes.

Run: python3 -m unittest discover -s apc-homelab/roles/devloop/tests
"""

import threading
import datetime as dt
import importlib.util
import sys
import tempfile
import unittest
import zoneinfo
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "files" / "devloop.py"
spec = importlib.util.spec_from_file_location("devloop", SRC)
dl = importlib.util.module_from_spec(spec)
sys.modules["devloop"] = dl
spec.loader.exec_module(dl)


class Pure(unittest.TestCase):
    def test_protected_paths_at_any_depth(self):
        for p in (".github/workflows/ci.yml", "apps/web/.env.local", ".env", "pkg/CLAUDE.md",
                  "CODEOWNERS", "docs/CODEOWNERS", ".husky/pre-commit", "a/.husky/x", "sub/.git/config",
                  ".claude/settings.json", "ui/.claude/commands/x.md", ".mcp.json"):
            self.assertTrue(dl.is_protected(p), p)
        for p in ("src/env.ts", "app/page.tsx", "README.md", "docs/github.md", "environment.md"):
            self.assertFalse(dl.is_protected(p), p)

    def test_spec_size(self):
        self.assertEqual(dl.spec_size("## Size\nS\n"), "S")
        self.assertEqual(dl.spec_size("## Size\n**M** because\n"), "M")
        self.assertEqual(dl.spec_size("no size"), "")

    def test_deadline_crosses_midnight(self):
        tz = zoneinfo.ZoneInfo("America/New_York")
        now = dt.datetime(2026, 12, 10, 23, 0, tzinfo=tz)
        self.assertEqual(dl.next_deadline(now, "07:00"), dt.datetime(2026, 12, 11, 7, 0, tzinfo=tz))
        early = dt.datetime(2026, 12, 11, 2, 0, tzinfo=tz)
        self.assertEqual(dl.next_deadline(early, "07:00"), dt.datetime(2026, 12, 11, 7, 0, tzinfo=tz))

    def test_parse_telegram(self):
        ups = [tg_msg(10, "defaults are fine", reply=99), tg_msg(11, "button is ugly"),
               tg_msg(12, "hi from stranger", user=8), tg_msg(13, "other chat", chat=6), tg_msg(14, "/start")]
        off, answers, feedback = dl.parse_telegram(ups, 5, 7, {"99": "T3"})
        self.assertEqual(off, 15)
        self.assertEqual(answers, [("T3", "defaults are fine")])
        self.assertEqual(feedback, ["button is ugly"])

    def test_route_feedback(self):
        self.assertEqual(dl.route_feedback("logo too big", ["Questward"]), ("Questward", "logo too big"))
        two = ["Questward", "Other"]
        self.assertEqual(dl.route_feedback("other: fix the nav", two), ("Other", "fix the nav"))
        self.assertEqual(dl.route_feedback("logo too big", two), (None, "logo too big"))
        self.assertEqual(dl.route_feedback("Note: logo too big", two), (None, "Note: logo too big"))

    def test_review_passes_for(self):
        all4 = ["qe", "prodsec", "devops", "ux"]
        self.assertEqual(dl.review_passes_for(all4, ["lib/x.ts"]), ["qe", "prodsec"])
        self.assertEqual(dl.review_passes_for(all4, ["app/page.tsx", "package.json"]), all4)
        self.assertEqual(dl.review_passes_for(all4, ["supabase/migrations/1.sql"]), ["qe", "prodsec", "devops"])
        self.assertEqual(dl.review_passes_for([], ["app/page.tsx"]), [])

    def test_checks_verdict(self):
        v = dl.checks_verdict
        self.assertEqual(v({}, []), ("missing", "no checks ran on this commit"))
        self.assertEqual(v({"lint": "success", "test": "success"}, []), ("passed", "lint, test"))
        self.assertEqual(v({"lint": "success", "test": "failure"}, []), ("failed", "test"))
        self.assertEqual(v({"lint": "success", "test": "pending"}, []), ("pending", "test"))
        req = ["lint", "test", "build"]
        self.assertEqual(v({"lint": "success", "test": "success"}, req), ("missing", "build"))
        self.assertEqual(v({"lint": "success", "test": "pending"}, req), ("pending", "test"))
        self.assertEqual(v({"lint": "failure", "test": "pending"}, req), ("failed", "lint"))
        # With required checks named, an unrelated check (say, an AI review) doesn't decide.
        ok = {"lint": "success", "test": "success", "build": "success", "Claude review": "failure"}
        self.assertEqual(v(ok, req)[0], "passed")
        self.assertEqual(dl.worst("success", "failure"), "failure")
        self.assertEqual(dl.worst("pending", "success"), "pending")

    def test_review_verdict(self):
        good = {"sha": "a" * 40, "passes": ["qe", "prodsec"], "outcome": "approve", "errors": {}}
        self.assertTrue(dl.review_verdict([good], "a" * 40, ["qe", "prodsec"])[0])
        self.assertTrue(dl.review_verdict([], "a" * 40, [])[0])          # reviews turned off
        for rounds, sha, passes, why in (
                ([], "a" * 40, ["qe"], "missing"),
                ([good], "b" * 40, ["qe", "prodsec"], "stale"),
                ([{**good, "errors": {"prodsec": "boom"}, "outcome": "incomplete"}], "a" * 40,
                 ["qe", "prodsec"], "incomplete: prodsec"),
                ([good], "a" * 40, ["qe", "prodsec", "ux"], "missing: ux"),
                ([{**good, "outcome": "changes", "findings": [{"severity": "high"}]}], "a" * 40,
                 ["qe", "prodsec"], "changes requested: 1")):
            ok, text = dl.review_verdict(rounds, sha, passes)
            self.assertFalse(ok, why)
            self.assertIn(why, text)

    def test_telegram_answers_reach_claude_when_project_is_shared(self):
        comments = [{"content": f"{dl.BOT}\nI need answers", "posted_uid": "9"},
                    {"content": f"{dl.TG_MARK}\nuse the default", "posted_uid": "9"},
                    {"content": "from a stranger", "posted_uid": "666"}]
        text = dl.format_comments(comments, ["1"])
        self.assertIn("answer sent from Telegram", text)
        self.assertIn("use the default", text)
        self.assertNotIn("stranger", text)


STUB_CLAUDE = """#!/bin/sh
# Stand-in for claude: records its arguments and the ANTHROPIC_* env, writes the result file.
dir=$(dirname "$0")
for a in "$@"; do printf '%s\\n' "$a"; done > "$dir/args.txt"
env | grep '^ANTHROPIC_' > "$dir/env.txt"
echo '{"outcome":"approve","summary":"ok","findings":[]}' > "$dir/run/result.json"
echo '{"result":"done"}'
"""


class RunClaude(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "run").mkdir()
        (self.tmp / "wt").mkdir()
        stub = self.tmp / "claude"
        stub.write_text(STUB_CLAUDE)
        stub.chmod(0o755)
        self.cfg = dl.Config({**dl.DEFAULTS, "claude_bin": str(stub),
                              "ollama_url": "http://gpu:11434", "ollama_model": "qwen3.5"})

    def run_it(self, local):
        return dl.run_claude(self.cfg, "review", self.tmp / "wt", self.tmp / "wt" / ".git",
                             "review this", self.tmp / "run", local=local)

    def test_local_run_points_claude_at_ollama(self):
        self.assertEqual(self.run_it(local=True)["outcome"], "approve")
        args = (self.tmp / "args.txt").read_text().splitlines()
        self.assertEqual(args[args.index("--model") + 1], "qwen3.5")
        self.assertEqual(args[args.index("--setting-sources") + 1], "project,local")
        self.assertEqual(args[-3:], ["--permission-mode", "dontAsk", "review this"])
        self.assertIn("Bash(git diff:*)", args[args.index("--allowedTools") + 1])
        # Write(path) rules don't match in Claude Code; the result file needs an Edit(path) rule.
        allowed = args[args.index("--allowedTools") + 1].split(",")
        self.assertIn("Edit(/" + str(self.tmp / "run" / "result.json") + ")", allowed)
        self.assertFalse([a for a in allowed if a.startswith("Write(")])
        self.assertIn("Edit(/" + str(self.tmp / "wt") + "/.husky/**)", args[args.index("--disallowedTools") + 1])
        env = (self.tmp / "env.txt").read_text()
        self.assertIn("ANTHROPIC_BASE_URL=http://gpu:11434", env)
        self.assertIn("ANTHROPIC_AUTH_TOKEN=ollama", env)
        self.assertEqual((self.tmp / "run" / "backend.txt").read_text(), "ollama qwen3.5\n")

    def stub(self, body):
        stub = self.tmp / "claude"
        stub.write_text("#!/bin/sh\ndir=$(dirname \"$0\")\n" + body)

    def test_exit_1_with_a_done_result_is_a_failure(self):
        self.stub('echo \'{"outcome":"approve","findings":[]}\' > "$dir/run/result.json"\n'
                  'echo \'{"is_error":false}\'\nexit 1\n')
        with self.assertRaisesRegex(dl.ClaudeFailed, "exited 1"):
            self.run_it(local=False)

    def test_is_error_with_a_done_result_is_a_failure(self):
        self.stub('echo \'{"outcome":"approve","findings":[]}\' > "$dir/run/result.json"\n'
                  'echo \'{"type":"result","subtype":"success","is_error":true}\'\n')
        with self.assertRaisesRegex(dl.ClaudeFailed, "with an error"):
            self.run_it(local=False)

    def test_a_result_left_by_an_earlier_run_does_not_count(self):
        (self.tmp / "run" / "result.json").write_text('{"outcome":"approve","findings":[]}')
        self.stub('echo \'{"is_error":false}\'\n')
        with self.assertRaisesRegex(dl.ClaudeFailed, "no result.json"):
            self.run_it(local=False)

    def test_claude_run_has_no_model_override(self):
        self.run_it(local=False)
        self.assertNotIn("--model", (self.tmp / "args.txt").read_text().splitlines())
        self.assertEqual((self.tmp / "env.txt").read_text(), "")
        self.assertEqual((self.tmp / "run" / "backend.txt").read_text(), "claude\n")


def tg_msg(uid, text, chat=5, user=7, reply=None):
    m = {"chat": {"id": chat}, "from": {"id": user}, "text": text}
    if reply:
        m["reply_to_message"] = {"message_id": reply}
    return {"update_id": uid, "message": m}


# ------------------------------------------------------------------ fakes

SECTIONS = {"backlog": "s-back", "ready": "s-ready", "working": "s-work", "review": "s-rev", "live": "s-live"}


class FakeTD:
    def __init__(self):
        self.tasks_ = []            # Todoist task dicts
        self.comments_ = {}         # task id -> [comment dicts]
        self.moves, self.replies, self.added = [], [], []

    def project(self, pid):
        return {"id": pid, "is_shared": False}

    def sections(self, pid):
        names = dl.DEFAULTS["sections"]
        return [{"id": SECTIONS[k], "name": names[k]} for k in SECTIONS] + [{"id": "s-v1", "name": "v1 Backlog"}]

    def tasks(self, pid):
        return [dict(t) for t in self.tasks_]

    def task(self, tid, section, body="## Size\nM\n", title=None):
        self.tasks_.append({"id": tid, "content": title or f"task {tid}", "description": body,
                            "section_id": SECTIONS[section], "added_by_uid": "1"})

    def comments(self, tid):
        return list(self.comments_.get(tid, []))

    def comment(self, tid, text):
        self.comments_.setdefault(tid, []).append({"content": f"{dl.BOT}\n{text}", "posted_uid": "1",
                                                   "posted_at": f"z{len(self.moves)}"})

    def reply(self, tid, text):
        self.replies.append((tid, text))

    def set_description(self, tid, text):
        for t in self.tasks_:
            if t["id"] == tid:
                t["description"] = text

    def move(self, tid, section_id):
        self.moves.append((tid, section_id))
        for t in self.tasks_:
            if t["id"] == tid:
                t["section_id"] = section_id

    def add_task(self, pid, section_id, content, description):
        tid = f"new{len(self.added)}"
        self.added.append((content, section_id))
        self.tasks_.append({"id": tid, "content": content, "description": description,
                            "section_id": section_id, "added_by_uid": "1"})
        return {"id": tid}

    def section_of(self, tid):
        sid = next(t["section_id"] for t in self.tasks_ if t["id"] == tid)
        return {v: k for k, v in SECTIONS.items()}[sid]


class FakeGH:
    def __init__(self):
        self.prs, self.opened = {}, []
        self.pr_comments, self.labels, self.ci = [], set(), {}
        self.head_override = None       # simulates a push to the PR after devloop pushed
        self.git = None
        self.previews = {}              # sha -> {"state": ready|failed|waiting, "url", "log_url"}
        self.prod = {"state": "waiting"}   # what the production deployment of a merged commit looks like

    def default_branch(self, repo):
        return "main"

    def find_pr(self, repo, branch):
        return self.prs.get(branch)

    def open_pr(self, repo, head, base, title, body, draft=True):
        sha = self.head_override or (self.git.sha if self.git else "")
        pr = {"html_url": f"https://gh/pr/{head}", "number": 50, "state": "open", "base": {"ref": base},
              "title": title, "body": body, "draft": draft, "node_id": "PR_1", "head": {"sha": sha}}
        self.prs[head] = pr
        self.opened.append(pr)
        return pr

    def set_draft(self, pr, draft):
        pr["draft"] = draft

    def comment_pr(self, repo, number, text):
        self.pr_comments.append(text)

    def label_pr(self, repo, number, label, on):
        (self.labels.add if on else self.labels.discard)(label)

    def checks(self, repo, sha):
        return dict(self.ci)

    def open_prs(self, repo, base):
        return [p for p in self.prs.values() if p["state"] == "open"]

    def is_ancestor(self, repo, branch, sha):
        return sha == "released"

    def preview_url(self, repo, ref):
        return "https://develop.preview"

    def preview(self, repo, sha, production_env):
        return {"url": "", "log_url": "", **self.previews.get(sha, {"state": "waiting"})}

    def production(self, repo, sha, production_env):
        return {"sha": "", "url": "", "log_url": "", **self.prod}


class FakeGit:
    def __init__(self, tmp):
        self.tmp, self.ran, self.porcelain = Path(tmp), [], " M src/a.ts\n"
        self.diff_names = "src/a.ts\n"
        self.commits = 0

    @property
    def sha(self):
        return f"{self.commits:040d}"

    def sync(self, repo):
        return self.tmp

    def ensure_base(self, clone, s):
        pass

    def worktree(self, clone, s, mode, resume=False):
        self.ran.append(("worktree", mode, resume))
        return self.tmp

    def prepare(self, wt):
        return self.tmp / ".git"

    def has_local_branch(self, clone, b):
        return True

    def has_commits(self, clone, s):
        return True

    def push(self, clone, branch):
        self.ran.append(("push", branch))

    def remove_worktree(self, *a):
        pass

    def run(self, *args, cwd=None, auth=False):
        self.ran.append(args)
        if args[0] == "status":
            out, self.porcelain = self.porcelain, ""      # clean after a commit
            return out
        if args[0] == "diff":
            return self.diff_names
        if args[0] == "commit":
            self.commits += 1
        if args[0] == "rev-parse":
            return self.sha + "\n"
        return ""


class FakeTG:
    chat_id, user_id = 5, 7

    def __init__(self):
        self.sent, self.pending = [], []

    def send(self, text, html=False):
        self.sent.append(text)
        return [1000 + len(self.sent)]

    def updates(self, offset):
        return self.pending


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        raw = {**dl.DEFAULTS, "todoist_project_id": "P", "repo": "o/r", "name": "Questward", "workdir": self.tmp}
        self.cfg = dl.Config(raw)
        self.td, self.gh, self.git, self.tg = FakeTD(), FakeGH(), FakeGit(self.tmp), FakeTG()
        self.gh.git = self.git
        self.state = dl.State(Path(self.tmp) / "state.json")
        self.loop = dl.Devloop(self.cfg, self.td, self.gh, self.git, False, self.state, self.tg, "Questward")
        self.calls, self.replies, self.labels = [], {}, []
        orig = dl.run_claude

        def fake(cfg, mode, cwd, git_dir, prompt, run_dir, local=False, label=""):
            self.calls.append((mode, local, prompt))
            self.labels.append(label or mode)
            r = self.replies.get(mode)
            if callable(r):
                r = r(prompt, local)
            if isinstance(r, BaseException):
                raise r
            return r
        dl.run_claude = fake
        self.addCleanup(setattr, dl, "run_claude", orig)

    def modes(self):
        return [m for m, _, _ in self.calls]


class Refine(Base):
    def test_ready_moves_to_ready(self):
        self.td.task("T1", "backlog", body="make a login page")
        self.replies["refine"] = {"outcome": "ready", "spec": "## Context\nx\n## Size\nS", "summary": "ok"}
        self.loop.load()
        self.loop.refine()
        self.assertEqual(self.td.section_of("T1"), "ready")
        self.assertIn("## Original request\nmake a login page", self.td.tasks_[0]["description"])

    def test_questions_go_to_todoist_and_telegram(self):
        self.td.task("T2", "backlog")
        self.replies["refine"] = {"outcome": "needs_human", "spec": "## Context\nx",
                                  "questions": [{"question": "Which price?", "default": "$5"}]}
        self.loop.load()
        self.loop.refine()
        self.assertEqual(self.td.section_of("T2"), "backlog")
        self.assertIn("Which price?", self.td.comments_["T2"][-1]["content"])
        self.assertIn("Which price?", self.tg.sent[-1])
        self.assertEqual(self.state.get("asked", {}), {"1001": "T2"})
        # It doesn't ask twice: its own comment is the newest.
        self.calls.clear()
        self.loop.load()
        self.loop.refine()
        self.assertEqual(self.calls, [])


    def test_build_refines_only_answered_tasks(self):
        self.td.task("NEW", "backlog")                      # never refined
        self.td.task("WAIT", "backlog")                     # asked, no reply
        self.td.comment("WAIT", "questions")
        self.td.task("ANS", "backlog")                      # asked, you replied
        self.td.comment("ANS", "questions")
        self.td.comments_["ANS"].append({"content": "ok", "posted_uid": "1", "posted_at": "zz"})
        self.replies["refine"] = {"outcome": "ready", "spec": "## Context\nx\n## Size\nS", "summary": "ok"}
        self.loop.load()
        self.loop.refine(answered_only=True)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.td.section_of("ANS"), "ready")
        self.assertEqual(self.td.section_of("NEW"), "backlog")
        # The evening refine still takes new tasks.
        self.loop.load()
        self.loop.refine()
        self.assertEqual(self.td.section_of("NEW"), "ready")


class Implement(Base):
    def test_review_passes_then_fix_then_pr(self):
        self.td.task("T3", "ready")
        self.git.porcelain = " M app/page.tsx\n"
        self.git.diff_names = "app/page.tsx\n"
        self.replies["implement"] = {"outcome": "done", "commit_message": "feat: x", "pr_title": "feat: x",
                                     "pr_body": "body"}
        self.replies["fix"] = {"outcome": "done", "commit_message": "fix: empty state", "notes": "added it"}
        rounds = {"n": 0}

        def review(prompt, local):
            if "UX designer" in prompt:
                rounds["n"] += 1
                if rounds["n"] == 1:
                    self.git.porcelain = " M app/page.tsx\n"     # the fix will change a file
                    return {"outcome": "changes", "summary": "no empty state", "findings": [
                        {"severity": "high", "file": "app/page.tsx", "issue": "no empty state", "fix": "add one"}]}
            return {"outcome": "approve", "summary": "fine", "findings": []}
        self.replies["review"] = review
        self.loop.load()
        self.loop.implement()
        self.assertEqual(self.modes(), ["implement", "review", "review", "review", "fix", "review", "review", "review"])
        self.assertEqual(self.labels, ["implement", "qe review", "prodsec review", "ux review", "fix",
                                       "qe review (round 2)", "prodsec review (round 2)", "ux review (round 2)"])
        self.assertEqual(self.td.section_of("T3"), "review")
        body = self.gh.opened[0]["body"]
        self.assertIn("## Automated review", body)
        self.assertIn("(qe, prodsec, ux)", body)
        self.assertIn("(ux) app/page.tsx: no empty state", body)
        self.assertEqual(self.gh.opened[0]["base"]["ref"], "develop")
        self.assertIn(("push", dl.branch_name("task T3", "T3")), self.git.ran)

    def implement_with(self, review):
        self.td.task("G1", "ready")
        self.replies["implement"] = {"outcome": "done", "commit_message": "feat: x", "pr_body": "body"}
        self.replies["fix"] = {"outcome": "done", "commit_message": "fix: y", "notes": "fixed"}
        self.replies["review"] = review
        self.loop.load()
        self.loop.implement()
        return self.gh.prs.get(dl.branch_name("task G1", "G1"))

    def test_failed_prodsec_review_keeps_the_pr_a_draft_and_blocked(self):
        def review(prompt, local):
            if "product security engineer" in prompt:
                raise dl.ClaudeFailed("prodsec crashed")
            return {"outcome": "approve", "summary": "fine", "findings": []}
        pr = self.implement_with(review)
        self.assertIn("prodsec review (retry)", self.labels)        # one retry
        self.assertTrue(pr["draft"])
        self.assertIn("devloop: blocked", self.gh.labels)
        self.assertIn("incomplete: prodsec did not finish", self.gh.pr_comments[-1])
        self.assertIn("**(blocked)**", pr["body"])
        self.assertNotIn("approve.", pr["body"].split("**Round 1**")[1].split("\n")[0])
        self.assertEqual(self.state.get("verify", {}), {})
        self.assertIn("blocked", self.tg.sent[-1])

    def test_the_last_fix_is_reviewed_before_the_pr_can_be_ready(self):
        self.cfg.raw["max_review_rounds"] = 1
        seen = []

        def review(prompt, local):
            seen.append(self.git.sha)
            if "QA engineer" in prompt and len(set(seen)) == 1:
                self.git.porcelain = " M src/a.ts\n"
                return {"outcome": "changes", "summary": "bug", "findings": [
                    {"severity": "high", "file": "src/a.ts", "issue": "off by one"}]}
            return {"outcome": "approve", "summary": "fine", "findings": []}
        pr = self.implement_with(review)
        self.assertEqual(self.modes(), ["implement", "review", "review", "fix", "review", "review"])
        self.assertEqual(seen[-1], self.git.sha)                       # the final commit was reviewed
        self.assertTrue(pr["draft"])
        self.assertNotIn("not reviewed again", pr["body"])
        self.assertEqual(self.state.get("verify", {})["todoist:G1"]["sha"], self.git.sha)

    def test_findings_left_after_the_last_fix_block_the_pr(self):
        self.cfg.raw["max_review_rounds"] = 1

        def review(prompt, local):
            if "QA engineer" in prompt:
                self.git.porcelain = " M src/a.ts\n"
                return {"outcome": "changes", "summary": "bug", "findings": [
                    {"severity": "medium", "file": "src/a.ts", "issue": "still wrong"}]}
            return {"outcome": "approve", "summary": "fine", "findings": []}
        pr = self.implement_with(review)
        self.assertEqual(self.modes().count("fix"), 1)
        self.assertTrue(pr["draft"])
        self.assertIn("changes requested", self.gh.pr_comments[-1])

    def test_ci_decides_when_the_draft_becomes_ready(self):
        ok = {"outcome": "approve", "summary": "fine", "findings": []}
        self.cfg.raw["required_checks"] = ["lint", "test", "build"]
        pr = self.implement_with(lambda p, l: ok)
        self.assertTrue(pr["draft"])
        self.assertEqual(self.td.section_of("G1"), "review")
        self.gh.ci = {"lint": "success", "test": "pending"}
        self.loop.load()
        self.loop.sync_reviews()
        self.assertTrue(pr["draft"])                                    # still waiting
        self.gh.ci = {"lint": "success", "test": "success", "build": "success"}
        self.loop.load()
        self.loop.sync_reviews()
        self.assertFalse(pr["draft"])
        self.assertIn("Verified `" + self.git.sha, self.gh.pr_comments[-1])
        self.assertEqual(self.state.get("verify", {}), {})

    def test_failed_ci_blocks(self):
        pr = self.implement_with(lambda p, l: {"outcome": "approve", "summary": "fine", "findings": []})
        self.gh.ci = {"test": "failure", "lint": "success"}
        self.loop.load()
        self.loop.sync_reviews()
        self.assertTrue(pr["draft"])
        self.assertIn("CI failed", self.gh.pr_comments[-1])
        self.assertIn("devloop: blocked", self.gh.labels)

    def test_a_push_after_review_makes_it_stale(self):
        pr = self.implement_with(lambda p, l: {"outcome": "approve", "summary": "fine", "findings": []})
        pr["head"]["sha"] = "f" * 40
        self.gh.ci = {"test": "success"}
        self.loop.load()
        self.loop.sync_reviews()
        self.assertTrue(pr["draft"])
        self.assertIn("stale", self.gh.pr_comments[-1])

    def test_missing_ci_blocks_after_the_timeout(self):
        pr = self.implement_with(lambda p, l: {"outcome": "approve", "summary": "fine", "findings": []})
        self.loop.load()
        self.loop.sync_reviews()
        self.assertEqual(self.gh.pr_comments, [])                       # not yet
        v = self.state.get("verify", {})
        v["todoist:G1"]["since"] -= 61 * 60
        self.state.put("verify", v)
        self.loop.load()
        self.loop.sync_reviews()
        self.assertTrue(pr["draft"])
        self.assertIn("never reported", self.gh.pr_comments[-1])

    def test_protected_change_fails_task(self):
        self.td.task("T4", "ready")
        self.git.porcelain = " M .husky/pre-commit\n"
        self.replies["implement"] = {"outcome": "done"}
        self.loop.load()
        self.loop.implement()
        self.assertEqual(self.td.section_of("T4"), "ready")
        self.assertEqual(self.state.failures("todoist:T4"), 1)
        self.assertFalse(any(a[:1] == ("commit",) for a in self.git.ran))
        self.assertTrue(self.loop.stop)

    def test_usage_limit_keeps_the_work(self):
        self.td.task("T5", "ready")
        self.replies["implement"] = dl.UsageLimit("You've hit your limit")
        self.loop.load()
        self.loop.implement()
        self.assertEqual(self.td.section_of("T5"), "ready")
        self.assertEqual(self.state.failures("todoist:T5"), 0)
        self.assertEqual(self.state.resume("todoist:T5")["stage"], "implement")

    def test_dependencies_and_feedback_first(self):
        self.td.task("A", "ready", body="## Dependencies\ntodoist:B\n")
        self.td.task("B", "backlog")
        self.td.task("C", "ready")
        self.state.put("feedback_tasks", ["C"])
        self.loop.load()
        self.assertEqual([s.task_id for s in self.loop.in_section("ready")], ["C", "A"])
        a = next(s for s in self.loop.board.stories if s.task_id == "A")
        self.assertTrue(self.loop.blocked_by(a))
        self.state.mark_merged("todoist:B")
        self.assertFalse(self.loop.blocked_by(a))


class Local(Base):
    def test_local_only_for_small_first_try_and_listed_modes(self):
        self.cfg.raw.update(ollama_url="http://gpu:11434", ollama_model="qwen3.5")
        self.loop._ollama = True
        small = dl.Story("S1", "ready", "t", "## Size\nS\n", "1", "o/r", "main", "develop")
        medium = dl.Story("M1", "ready", "t", "## Size\nM\n", "1", "o/r", "main", "develop")
        self.assertTrue(self.loop.use_local("implement", small))
        self.assertFalse(self.loop.use_local("implement", medium))
        self.state.fail(small.key)
        self.assertFalse(self.loop.use_local("implement", small))
        self.assertTrue(self.loop.use_local("review"))
        self.assertFalse(self.loop.use_local("refine"))
        self.loop._ollama = False
        self.assertFalse(self.loop.use_local("review"))

    def test_failed_local_review_falls_back_to_claude(self):
        self.td.task("T6", "ready")
        self.cfg.raw.update(ollama_url="http://gpu:11434", ollama_model="qwen3.5")
        self.loop._ollama = True
        self.replies["implement"] = {"outcome": "done", "commit_message": "feat: y", "pr_body": "b"}

        def review(prompt, local):
            if local:
                raise dl.ClaudeFailed("ollama said no")
            return {"outcome": "approve", "summary": "ok", "findings": []}
        self.replies["review"] = review
        self.loop.load()
        self.loop.implement()
        self.assertEqual([(m, l) for m, l, _ in self.calls],
                         [("implement", False), ("review", True), ("review", False), ("review", True), ("review", False)])
        self.assertEqual(self.td.section_of("T6"), "review")


class BranchNames(unittest.TestCase):
    def test_named_for_the_task(self):
        self.assertEqual(dl.branch_name("B003 · Build the quest and stage editor", "x1"),
                         "feat/B003-quest-and-stage-editor")
        self.assertEqual(dl.branch_name("B005 · Enforce one primary and one secondary project", "x1"),
                         "feat/B005-one-primary-and-one-secondary-project")

    def test_without_a_code_the_task_id_keeps_it_unique(self):
        self.assertEqual(dl.branch_name("Add login", "Z9"), "feat/add-login-Z9")
        self.assertEqual(dl.branch_name("fix: logo is too big", "Z9"), "fix/logo-is-too-big-Z9")

    def test_slug_is_short_and_safe(self):
        name = dl.branch_name("B010 · " + "Quest " * 30 + "of the ../ weird $chars", "x1")
        self.assertLessEqual(len(name), 60)
        self.assertRegex(name, r"^feat/B010-[a-z0-9-]+$")
        self.assertFalse(name.endswith("-"))

    def test_a_pinned_branch_survives_a_renamed_task(self):
        s = dl.Story("T1", "ready", "New title", "", "1", "o/r", "main", "develop", pinned_branch="feat/old-name-T1")
        self.assertEqual(s.branch, "feat/old-name-T1")


class SyncAndTriage(Base):
    def test_a_pr_opened_on_the_old_branch_name_is_still_found(self):
        self.td.task("T8", "review", title="B008 · Build the map")
        self.gh.prs["claude/task-T8"] = {"number": 4, "state": "closed", "merged_at": "x",
                                         "base": {"ref": "develop"}, "merge_commit_sha": "abc"}
        self.loop.load()
        self.loop.sync_reviews()
        self.assertEqual(self.state.branches().get("T8"), "claude/task-T8")
        self.assertTrue(self.state.is_merged("todoist:T8"))

    def test_merged_then_released(self):
        self.td.task("T7", "review")
        self.gh.prs["claude/task-T7"] = {"number": 3, "state": "closed", "merged_at": "x",
                                         "base": {"ref": "develop"}, "merge_commit_sha": "abc"}
        self.loop.load()
        self.loop.sync_reviews()
        self.assertTrue(self.state.is_merged("todoist:T7"))
        self.assertEqual(self.td.section_of("T7"), "review")
        self.gh.prs["claude/task-T7"]["merge_commit_sha"] = "released"
        self.gh.prod = {"state": "deployed", "sha": "d" * 40, "url": "https://prod"}
        self.loop.load()
        self.loop.sync_reviews()
        self.assertEqual(self.td.section_of("T7"), "live")
        kinds = [j["kind"] for j in self.state.get("journal", [])]
        self.assertEqual(kinds, ["merged", "released"])

    def test_triage_makes_fix_tasks_that_run_first(self):
        self.td.task("OLD", "ready")
        self.state.put("feedback", [{"at": "1", "app": "Questward", "text": "logo too big"},
                                    {"at": "2", "app": "Other", "text": "not mine"}])
        self.replies["triage"] = {"outcome": "done", "summary": "1 fix", "tasks": [
            {"title": "fix: shrink logo", "body": "## Size\nS", "ready": True}]}
        self.loop.load()
        self.loop.triage()
        self.assertIn("logo too big", self.calls[0][2])
        self.assertNotIn("not mine", self.calls[0][2])
        self.assertEqual(self.td.added, [("fix: shrink logo", SECTIONS["ready"])])
        self.assertEqual([q["text"] for q in self.state.get("feedback", [])], ["not mine"])
        self.assertEqual(self.loop.in_section("ready")[0].title, "fix: shrink logo")


class Alerts(Base):
    """Telegram is for things you can act on: test a preview, fix a stuck build, know what is live."""

    def verified_pr(self):
        self.td.task("G1", "ready", title="Add login")
        self.replies["implement"] = {"outcome": "done", "commit_message": "feat: x", "pr_body": "body"}
        self.replies["review"] = {"outcome": "approve", "summary": "fine", "findings": []}
        self.loop.load()
        self.loop.implement()
        self.gh.ci = {"test": "success"}
        self.tg.sent.clear()
        return self.gh.prs[dl.branch_name("Add login", "G1")]

    def poll(self):
        self.loop.load()
        self.loop.sync_reviews()

    # ---- preview ready to test
    def test_verified_pr_is_announced_only_when_its_preview_is_ready(self):
        pr = self.verified_pr()
        self.poll()                                   # CI passed: the PR is ready for review...
        self.assertFalse(pr["draft"])
        self.assertEqual(self.tg.sent, [])            # ...but there is nothing to test yet
        self.poll()
        self.assertEqual(self.tg.sent, [])
        self.gh.previews[pr["head"]["sha"]] = {"state": "ready", "url": "https://q-git-g1.vercel.app"}
        self.poll()
        self.assertEqual(len(self.tg.sent), 1)
        self.assertIn("Ready to test: Add login", self.tg.sent[0])
        self.assertIn("https://q-git-g1.vercel.app", self.tg.sent[0])
        self.assertIn(pr["html_url"], self.tg.sent[0])
        self.poll()
        self.assertEqual(len(self.tg.sent), 1)        # once

    def test_preview_of_another_commit_does_not_count(self):
        pr = self.verified_pr()
        self.gh.previews["f" * 40] = {"state": "ready", "url": "https://old"}
        self.poll()
        self.poll()
        self.assertEqual(self.tg.sent, [])
        self.assertIn(pr["head"]["sha"], [w["sha"] for w in self.state.get("previews", {}).values()])

    def test_a_push_after_verification_cancels_the_announcement(self):
        pr = self.verified_pr()
        self.poll()
        pr["head"]["sha"] = "e" * 40
        self.gh.previews["e" * 40] = {"state": "ready", "url": "https://yours"}
        self.poll()
        self.assertEqual(self.tg.sent, [])
        self.assertEqual(self.state.get("previews", {}), {})

    def test_failed_preview_needs_you(self):
        pr = self.verified_pr()
        self.poll()
        self.gh.previews[pr["head"]["sha"]] = {"state": "failed", "log_url": "https://vercel/log"}
        self.poll()
        self.assertIn("Needs you", self.tg.sent[0])
        self.assertIn("https://vercel/log", self.tg.sent[0])
        self.poll()
        self.assertEqual(len(self.tg.sent), 1)

    def test_no_preview_after_the_timeout_says_so(self):
        self.verified_pr()
        self.poll()
        w = self.state.get("previews", {})
        w["todoist:G1"]["since"] -= 31 * 60
        self.state.put("previews", w)
        self.poll()
        self.assertIn("no preview appeared", self.tg.sent[0])

    def test_a_lost_telegram_message_is_sent_on_the_next_poll(self):
        pr = self.verified_pr()
        self.poll()
        self.gh.previews[pr["head"]["sha"]] = {"state": "ready", "url": "https://p"}
        self.tg.send = lambda text, html=False: []    # Telegram is down
        self.poll()
        self.assertNotEqual(self.state.get("previews", {}), {})
        del self.tg.send                              # back up
        self.poll()
        self.assertEqual(len(self.tg.sent), 1)

    # ---- production deployment confirmed for the commit
    def merged_to_main(self, tid="T7", title="Add login", sha="m" * 40):
        self.td.task(tid, "review", title=title)
        self.gh.prs[f"claude/task-{tid}"] = {"number": 3, "state": "closed", "merged_at": "x",
                                             "base": {"ref": "develop"}, "merge_commit_sha": sha}
        self.loop.load()
        self.loop.sync_reviews()                      # merged into develop
        self.gh.is_ancestor = lambda repo, branch, s: True      # develop reached main
        self.tg.sent.clear()

    def test_merge_to_main_alone_is_not_live(self):
        self.merged_to_main()
        self.poll()                                   # on main, no deployment yet
        self.assertEqual(self.td.section_of("T7"), "review")
        self.assertEqual(self.tg.sent, [])
        self.assertEqual(sum("production deployment" in c["content"] for c in self.td.comments("T7")), 1)
        self.poll()
        self.assertEqual(sum("production deployment" in c["content"] for c in self.td.comments("T7")), 1)

    def test_live_is_announced_for_the_exact_deployed_commit(self):
        self.merged_to_main("T7", "Add login")
        self.merged_to_main("T8", "Fix logo", sha="n" * 40)
        self.gh.prod = {"state": "deployed", "sha": "a1b2c3d4e5f6" + "0" * 28, "url": "https://app.example"}
        self.poll()
        self.assertEqual(self.td.section_of("T7"), "live")
        self.assertEqual(self.td.section_of("T8"), "live")
        self.assertEqual(len(self.tg.sent), 1)        # one message for the commit, not one per task
        self.assertIn("a1b2c3d4e5f6", self.tg.sent[0])
        self.assertIn("- Add login", self.tg.sent[0])
        self.assertIn("- Fix logo", self.tg.sent[0])
        self.assertIn("a1b2c3d4e5f6", self.td.comments("T7")[-1]["content"])
        self.poll()
        self.assertEqual(len(self.tg.sent), 1)

    def test_failed_production_deploy_needs_you_once(self):
        self.merged_to_main()
        self.gh.prod = {"state": "failed", "sha": "c" * 40, "log_url": "https://vercel/prod-log"}
        self.poll()
        self.poll()
        self.assertEqual(self.td.section_of("T7"), "review")
        self.assertEqual(len(self.tg.sent), 1)
        self.assertIn("Needs you", self.tg.sent[0])
        self.assertIn("cccccccccccc", self.tg.sent[0])
        self.assertIn("https://vercel/prod-log", self.tg.sent[0])
        self.gh.prod = {"state": "deployed", "sha": "d" * 40, "url": ""}      # fixed and redeployed
        self.poll()
        self.assertEqual(self.td.section_of("T7"), "live")

    def test_no_deployment_after_the_timeout_says_so_once(self):
        self.merged_to_main()
        self.poll()
        waiting = self.state.get("deploying", {})
        waiting["todoist:T7"] -= 31 * 60
        self.state.put("deploying", waiting)
        self.poll()
        self.poll()
        self.assertEqual(len(self.tg.sent), 1)
        self.assertIn("not confirmed live", self.tg.sent[0])
        self.assertEqual(self.td.section_of("T7"), "review")

    def test_apps_without_deployments_go_live_on_merge(self):
        self.cfg.raw["require_production_deploy"] = False
        self.merged_to_main()
        self.poll()
        self.assertEqual(self.td.section_of("T7"), "live")
        self.assertEqual(self.tg.sent, [])            # nothing proves it is deployed, so nothing is claimed

    def test_github_error_leaves_the_task_for_the_next_poll(self):
        self.merged_to_main()

        def boom(*a):
            raise dl.ApiError(502, "bad gateway")
        self.gh.production = boom
        self.poll()
        self.assertEqual(self.td.section_of("T7"), "review")
        self.assertEqual(self.tg.sent, [])

    # ---- the inbox timer is what polls
    def test_inbox_polls_github_and_telegram(self):
        pr = self.verified_pr()
        self.gh.previews[pr["head"]["sha"]] = {"state": "ready", "url": "https://p"}
        r = RunnerTests.runner(self)
        r.run_inbox()
        r.run_inbox()
        self.assertEqual(len(self.tg.sent), 1)


class PreviewQA(Alerts):
    QA = {"supabase_url": "https://testtesttesttesttest.supabase.co", "anon_key": "a", "email": "q@x",
          "preview_host_suffix": "-team.vercel.app", "production_supabase_ref": "prodprodprodprodprod"}

    def setUp(self):
        super().setUp()
        self.cfg.raw["qa"] = self.QA
        self.broken: list[dict] = []
        for name, value in (("qa_browser_state", lambda *a: {"cookies": []}),
                            ("qa_smoke", lambda *a: (["/dashboard"], self.broken)),
                            ("read_secret", lambda *a, **k: "s")):
            self.addCleanup(setattr, dl, name, getattr(dl, name))
            setattr(dl, name, value)

    def ready(self):
        pr = self.verified_pr()
        self.poll()                                   # CI passed: queued for QA
        self.gh.previews[pr["head"]["sha"]] = {"state": "ready", "url": "https://a-team.vercel.app"}
        return pr

    def test_pass_is_reported_once(self):
        pr = self.ready()
        self.replies["qa"] = {"outcome": "pass", "summary": "all good", "findings": []}
        self.loop.qa()
        self.loop.qa()
        self.assertEqual(self.modes().count("qa"), 1)
        self.assertFalse(pr["draft"])
        self.assertTrue(any("Preview QA passed" in c for c in self.gh.pr_comments))

    def test_failure_gets_one_fix_then_blocks_without_publishing_details(self):
        pr = self.ready()
        self.replies["qa"] = {"outcome": "fail", "summary": "broken",
                              "findings": [{"severity": "high", "issue": "SECRET-DETAIL"}]}

        def fix(prompt, local):
            self.git.porcelain = " M src/a.ts\n"
            return {"outcome": "done", "commit_message": "fix: qa"}
        self.replies["fix"] = fix
        push = self.git.push

        def pushed(clone, branch):                    # GitHub moves the PR head with the push
            push(clone, branch)
            pr["head"]["sha"] = self.git.sha
        self.git.push = pushed
        self.loop.qa()
        self.assertIn("fix", self.modes())
        self.assertTrue(pr["draft"])                  # back to draft until CI passes again
        self.assertNotIn("devloop: blocked", self.gh.labels)
        self.poll()
        self.gh.previews[self.git.sha] = {"state": "ready", "url": "https://a-team.vercel.app"}
        self.loop.load()
        self.loop.qa()
        self.assertEqual(self.modes().count("qa"), 2)
        self.assertEqual(self.modes().count("fix"), 1)
        self.assertTrue(pr["draft"])
        self.assertIn("devloop: blocked", self.gh.labels)
        self.assertFalse(any("SECRET-DETAIL" in c for c in self.gh.pr_comments))


    def test_a_server_error_fails_without_a_qa_session(self):
        self.ready()
        self.broken = [{"severity": "high", "file": "/dashboard", "issue": "GET /dashboard answered 500"}]
        self.replies["fix"] = {"outcome": "needs_human", "questions": []}
        self.loop.qa()
        self.assertNotIn("qa", self.modes())
        self.assertIn("fix", self.modes())
        self.assertIn("devloop: blocked", self.gh.labels)

    def test_shared_database_with_new_migrations_is_reported_not_fixed(self):
        self.cfg.raw["qa"] = {**self.QA, "allow_production_db": True}
        self.ready()
        self.broken = [{"severity": "high", "file": "/dashboard", "issue": "GET /dashboard answered 500"}]
        self.loop.adds_migrations = lambda s, pr: True
        self.loop.qa()
        self.assertNotIn("fix", self.modes())
        self.assertNotIn("devloop: blocked", self.gh.labels)
        self.assertTrue(any("migrations" in m for m in map(str, self.tg.sent)))


class RunLock(unittest.TestCase):
    def test_a_timed_run_waits_and_the_inbox_does_not(self):
        with tempfile.TemporaryDirectory() as d:
            held, mine = open(f"{d}/lock", "w"), open(f"{d}/lock", "w")
            self.addCleanup(held.close)
            self.addCleanup(mine.close)
            self.assertTrue(dl.take_lock(held, 0))
            self.assertFalse(dl.take_lock(mine, 0))
            release = threading.Timer(0.2, held.close)
            release.start()
            self.assertTrue(dl.take_lock(mine, 10))
            release.join()


class QALogin(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.built_for = "testtesttesttesttest"
        self.addCleanup(setattr, dl, "fetch", dl.fetch)

        def fake(url, headers, data=None):
            self.sent.append(url)
            if "token" in url:
                return 200, '{"access_token":"%s"}' % ("x" * 3000), []
            return 200, f'"https://{self.built_for}.supabase.co"', []
        dl.fetch = fake

    def state(self, url="https://a-team.vercel.app", **over):
        return dl.qa_browser_state({**PreviewQA.QA, **over}, url, "bypass", "pw")

    def test_session_is_chunked_into_cookies(self):
        names = [c["name"] for c in self.state()["cookies"]]
        self.assertEqual(names, ["sb-testtesttesttesttest-auth-token.0", "sb-testtesttesttesttest-auth-token.1"])

    def test_refuses_a_preview_on_the_production_database(self):
        self.built_for = "prodprodprodprodprod"
        with self.assertRaisesRegex(RuntimeError, "not testing it"):
            self.state()
        self.assertFalse([u for u in self.sent if "token" in u])

    def test_production_database_needs_an_explicit_opt_in(self):
        self.built_for = "prodprodprodprodprod"
        url = "https://prodprodprodprodprod.supabase.co"
        with self.assertRaisesRegex(RuntimeError, "allow_production_db"):
            self.state(supabase_url=url)
        self.assertEqual(self.sent, [])
        self.assertTrue(self.state(supabase_url=url, allow_production_db=True)["cookies"])

    def test_sends_no_secret_to_another_host(self):
        with self.assertRaisesRegex(RuntimeError, "not one of"):
            self.state(url="https://evil.vercel.app")
        self.assertEqual(self.sent, [])


class DeploymentReading(unittest.TestCase):
    """GitHub.preview and GitHub.production against canned API answers."""

    def gh(self, deps, statuses, ancestors=()):
        gh = dl.GitHub.__new__(dl.GitHub)

        def rest(method, path, body=None):
            if "/statuses" in path:
                return statuses[int(path.split("/deployments/")[1].split("/")[0])]
            if "/status?" in path:
                return {"statuses": []}
            return deps
        gh.rest = rest
        gh.is_ancestor = lambda repo, branch, sha: (branch, sha) in ancestors
        return gh

    def st(self, *states, url="https://x.example"):
        return [{"state": s, "environment_url": url if s == "success" else "", "log_url": "https://log"} for s in states]

    def test_preview_ready_failed_waiting(self):
        sha = "a" * 40
        d = [{"id": 1, "sha": sha, "environment": "Preview"}, {"id": 2, "sha": "b" * 40, "environment": "Preview"}]
        self.assertEqual(self.gh(d, {1: self.st("success", "pending"), 2: []}).preview("o/r", sha, "Production")["url"],
                         "https://x.example")
        self.assertEqual(self.gh(d, {1: self.st("failure"), 2: []}).preview("o/r", sha, "Production")["state"], "failed")
        self.assertEqual(self.gh(d, {1: self.st("in_progress"), 2: []}).preview("o/r", sha, "Production")["state"], "waiting")
        self.assertEqual(self.gh([], {}).preview("o/r", sha, "Production")["state"], "waiting")
        prod = [{"id": 1, "sha": sha, "environment": "Production"}]
        self.assertEqual(self.gh(prod, {1: self.st("success")}).preview("o/r", sha, "Production")["state"], "waiting")

    def test_vercel_status_and_bot_comment_stand_in_for_deployments(self):
        sha, url = "a" * 40, "https://app-git-x-team.vercel.app"
        state, author = ["success"], [{"login": "vercel[bot]", "type": "Bot"}]

        def rest(method, path, body=None):
            if "/deployments" in path:
                return []
            if "/status?" in path:
                return {"statuses": [{"context": "Vercel", "state": state[0]}]}
            if path.endswith("/pulls"):
                return [{"number": 3, "state": "open", "head": {"sha": sha}}]
            return [{"user": author[0], "body": f"[Preview]({url})"}]
        gh = dl.GitHub.__new__(dl.GitHub)
        gh.rest = rest
        self.assertEqual(gh.preview("o/r", sha, "Production")["url"], url)
        author[0] = {"login": "stranger", "type": "User"}       # anyone can comment on a public repo
        self.assertEqual(gh.preview("o/r", sha, "Production")["state"], "waiting")
        state[0] = "pending"
        self.assertEqual(gh.preview("o/r", sha, "Production")["state"], "waiting")

    def test_production_needs_a_successful_deploy_of_a_commit_that_contains_the_change(self):
        m = "m" * 40
        newer, older = "n" * 40, "o" * 40            # newest first, as GitHub returns them
        deps = [{"id": 1, "sha": newer}, {"id": 2, "sha": older}]
        contains = {(newer, m)}
        gh = self.gh(deps, {1: self.st("success"), 2: self.st("success")}, contains)
        got = gh.production("o/r", m, "Production")
        self.assertEqual((got["state"], got["sha"]), ("deployed", newer))    # the older one predates the change
        self.assertEqual(self.gh(deps, {1: self.st("pending"), 2: self.st("success")}, contains)
                         .production("o/r", m, "Production")["state"], "waiting")
        self.assertEqual(self.gh(deps, {1: self.st("failure"), 2: self.st("success")}, contains)
                         .production("o/r", m, "Production")["state"], "failed")
        self.assertEqual(self.gh([{"id": 2, "sha": older}], {2: self.st("success")}, contains)
                         .production("o/r", m, "Production")["state"], "waiting")

    def test_a_redeploy_after_a_failure_counts_and_superseded_still_counts(self):
        m = "m" * 40
        deps = [{"id": 1, "sha": "n" * 40}, {"id": 2, "sha": m}]
        gh = self.gh(deps, {1: self.st("success"), 2: self.st("failure")}, {("n" * 40, m)})
        self.assertEqual(gh.production("o/r", m, "Production")["sha"], "n" * 40)
        gh = self.gh([{"id": 2, "sha": m}], {2: self.st("inactive", "success")})   # newer deploy made it inactive
        self.assertEqual(gh.production("o/r", m, "Production")["state"], "deployed")

class Recovery(Base):
    """A run that died leaves its task In Progress; the next run recovers it."""

    def stuck(self, tid="R1", with_pr=False, rounds=True, sha=None):
        import hashlib
        self.td.task(tid, "working")
        body = self.td.tasks_[-1]["description"]
        head = sha or "a" * 40
        approved = [{"round": 1, "sha": head, "passes": ["qe"], "findings": [], "notes": {}, "errors": {},
                     "outcome": "approve"}]
        self.state.set_attempt(f"todoist:{tid}", {"spec": hashlib.sha256(body.encode()).hexdigest(),
                                                   "stage": "review", "result": {"outcome": "done"},
                                                   "rounds": approved if rounds else [], "sha": head})
        if with_pr:
            self.gh.prs[dl.branch_name(f"task {tid}", tid)] = {"number": 9, "state": "open", "draft": True, "node_id": "n",
                                                 "html_url": "https://gh/pr/9", "base": {"ref": "develop"},
                                                 "head": {"sha": head}}

    def recover(self):
        self.loop.load()
        self.loop.sync_reviews()

    def test_an_existing_pr_with_a_recorded_approval_is_adopted_and_still_needs_ci(self):
        self.stuck(with_pr=True)
        self.recover()
        self.assertEqual(self.td.section_of("R1"), "review")
        self.assertEqual(self.state.get("verify", {})["todoist:R1"]["sha"], "a" * 40)
        self.assertTrue(self.gh.prs[dl.branch_name("task R1", "R1")]["draft"])
        self.assertIsNone(self.state.attempt("todoist:R1"))
        self.gh.ci = {"Tests passed": "success"}
        self.recover()
        self.assertFalse(self.gh.prs[dl.branch_name("task R1", "R1")]["draft"])

    def test_an_existing_pr_with_no_review_record_is_blocked_not_trusted(self):
        self.stuck(with_pr=True, rounds=False)
        self.recover()
        self.assertEqual(self.td.section_of("R1"), "review")
        self.assertTrue(self.gh.prs[dl.branch_name("task R1", "R1")]["draft"])
        self.assertIn("devloop: blocked", self.gh.labels)
        self.assertEqual(self.state.get("verify", {}), {})
        self.assertIn("no record of reviewing", self.gh.pr_comments[-1])

    def test_a_pr_pushed_to_after_the_review_is_blocked(self):
        self.stuck(with_pr=True)
        self.gh.prs[dl.branch_name("task R1", "R1")]["head"]["sha"] = "b" * 40
        self.recover()
        self.assertIn("stale", self.gh.pr_comments[-1])
        self.assertEqual(self.state.get("verify", {}), {})

    def test_no_pr_but_work_on_the_branch_resumes_at_the_review(self):
        self.stuck()
        self.recover()
        self.assertEqual(self.td.section_of("R1"), "ready")
        saved = self.state.resume("todoist:R1")
        self.assertEqual(saved["stage"], "review")
        self.assertEqual(len(saved["rounds"]), 1)
        self.assertIn("continues from the work kept", self.td.comments("R1")[-1]["content"])

    def test_the_recovered_task_carries_on_without_coding_again(self):
        self.stuck()
        self.replies["review"] = {"outcome": "approve", "summary": "ok", "findings": []}
        self.recover()
        self.loop.implement()
        self.assertEqual(self.modes().count("implement"), 0)
        self.assertEqual(self.td.section_of("R1"), "review")
        self.assertEqual(len(self.gh.opened), 1)

    def test_no_pr_and_no_record_goes_back_to_ready_with_a_reason(self):
        self.td.task("R2", "working")
        self.recover()
        self.assertEqual(self.td.section_of("R2"), "ready")
        self.assertIsNone(self.state.resume("todoist:R2"))
        self.assertIn("starts again", self.td.comments("R2")[-1]["content"])

    def test_an_edited_spec_discards_the_old_attempt(self):
        self.stuck()
        self.td.set_description("R1", "## Size\nL\nnew")
        self.recover()
        self.assertIsNone(self.state.resume("todoist:R1"))
        self.assertIn("starts again", self.td.comments("R1")[-1]["content"])

    def test_a_merged_pr_goes_to_review_for_the_normal_sync(self):
        self.stuck(with_pr=True)
        pr = self.gh.prs[dl.branch_name("task R1", "R1")]
        pr.update(state="closed", merged_at="x", merge_commit_sha="abc")
        self.recover()
        self.assertTrue(self.state.is_merged("todoist:R1"))
        self.assertEqual(self.td.section_of("R1"), "review")

    def test_a_crash_while_opening_the_pr_leaves_a_recoverable_attempt(self):
        self.td.task("R3", "ready")
        self.replies["implement"] = {"outcome": "done", "commit_message": "feat: x", "pr_body": "b"}
        self.replies["review"] = {"outcome": "approve", "summary": "ok", "findings": []}
        self.gh.open_pr = lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt())   # a kill, not an error
        self.loop.load()
        with self.assertRaises(KeyboardInterrupt):
            self.loop.implement()
        att = self.state.attempt("todoist:R3")
        self.assertEqual(att["stage"], "review")
        self.assertEqual(att["rounds"][0]["outcome"], "approve")
        self.assertEqual(att["sha"], self.git.sha)

    def test_a_finished_implement_leaves_no_attempt(self):
        self.td.task("R4", "ready")
        self.replies["implement"] = {"outcome": "done", "commit_message": "feat: x", "pr_body": "b"}
        self.replies["review"] = {"outcome": "approve", "summary": "ok", "findings": []}
        self.loop.load()
        self.loop.implement()
        self.assertIsNone(self.state.attempt("todoist:R4"))
        self.assertEqual(self.td.section_of("R4"), "review")

    def test_comment_once_does_not_repeat_itself(self):
        self.loop.comment_once("X", "same words")
        self.loop.comment_once("X", "same words")
        self.loop.comment_once("X", "other words")
        self.assertEqual(len(self.td.comments("X")), 2)

    def test_an_interrupted_triage_finishes_without_asking_claude_again(self):
        self.state.put("feedback", [{"at": "1", "app": "Questward", "text": "logo too big"}])
        self.replies["triage"] = {"outcome": "done", "summary": "2 fixes", "tasks": [
            {"title": "fix: a", "body": "## Size\nS", "ready": True},
            {"title": "fix: b", "body": "## Size\nS", "ready": False}]}
        real = self.td.add_task

        def dies_on_second(*a):
            if len(self.td.added) == 1:
                raise OSError("killed")
            return real(*a)
        self.td.add_task = dies_on_second
        self.loop.load()
        self.loop.triage()
        self.assertEqual([t for t, _ in self.td.added], ["fix: a"])
        self.assertEqual(len(self.state.get("feedback", [])), 1)          # still queued
        self.td.add_task = real
        self.calls.clear()
        self.loop.stop = False
        self.loop.triage()
        self.assertEqual(self.calls, [])                              # no second Claude run
        self.assertEqual([t for t, _ in self.td.added], ["fix: a", "fix: b"])
        self.assertEqual(self.state.get("feedback", []), [])
        self.assertEqual(self.state.get("triage_plan", {}), {})


class RunnerTests(Base):
    def runner(self, labels=("Questward",)):
        r = dl.Runner(Path("/dev/null"), [{"name": n} for n in labels], self.cfg, self.state, "td", "gh",
                      self.tg, False)
        r._loops = [self.loop]
        orig = dl.Todoist
        dl.Todoist = lambda *a: self.td
        self.addCleanup(setattr, dl, "Todoist", orig)
        return r

    def test_telegram_answer_and_feedback(self):
        self.state.put("asked", {"555": "T8"})
        self.tg.pending = [tg_msg(1, "use default", reply=555), tg_msg(2, "logo too big")]
        self.runner().poll_telegram()
        self.assertEqual(self.td.replies, [("T8", "use default")])
        self.assertEqual([(f["app"], f["text"]) for f in self.state.get("feedback", [])],
                         [("Questward", "logo too big")])
        self.assertEqual(self.state.get("tg_offset", 0), 3)

    def test_unrouted_feedback_asks_which_app(self):
        self.tg.pending = [tg_msg(1, "logo too big")]
        self.runner(("Questward", "Other")).poll_telegram()
        self.assertEqual(self.state.get("feedback", []), [])
        self.assertIn("Which app", self.tg.sent[-1])

    def test_summary(self):
        self.td.task("T9", "backlog")
        self.td.comment("T9", "I need answers")
        self.state.note("pr", "Questward: task x https://gh/pr/1")
        self.state.note("failed", "Questward: task y (implement): boom")
        self.runner().run_summary()
        text = self.tg.sent[-1]
        self.assertIn("PRs opened as drafts (1)", text)
        self.assertIn("Waiting on you (1)", text)
        self.assertIn("Problems (1)", text)
        self.assertIn("develop preview https://develop.preview", text)
        self.assertEqual(self.state.get("journal", None), [])

    def test_claude_failure_stops_the_cycle(self):
        self.td.task("T10", "ready")
        self.git.porcelain = ""
        self.replies["implement"] = {"outcome": "done"}     # changed no files -> failure
        self.assertTrue(self.runner().cycle(triage=True, refine="all", implement=True))


class GitFormats(unittest.TestCase):
    """pin_config must keep a SHA-256 clone readable (the first real run broke on this)."""

    def test_sha256_clone_survives_pin_config(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            remote = Path(tmp) / "remote.git"
            env = {"PATH": "/usr/bin:/bin", "HOME": tmp, "GIT_CONFIG_GLOBAL": "/dev/null",
                   "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x",
                   "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}
            sh = lambda *a, cwd=None: subprocess.run(["git", *a], cwd=cwd, env=env, check=True,
                                                     capture_output=True, text=True).stdout
            sh("init", "-q", "-b", "main", "--object-format=sha256", str(remote))
            sh("commit", "-q", "--allow-empty", "-m", "x", cwd=remote)
            cfg = dl.Config({**dl.DEFAULTS, "workdir": tmp, "git_base_url": "file://" + tmp})
            git = dl.Git(cfg, "token")
            git.sync("remote")                 # clones file://<tmp>/remote.git
            path = git.clone_path("remote")
            self.assertEqual(git.formats[path], {"objectformat": "sha256"})
            git.sync("remote")                 # fetch --prune after a pin: failed before the fix
            self.assertEqual(git.run("rev-parse", "--show-object-format", cwd=path).strip(), "sha256")
            self.assertEqual(len(git.run("rev-parse", "origin/main", cwd=path).strip()), 64)
            # A fresh devloop process (no memory of the clone) reads the pinned config correctly too.
            again = dl.Git(cfg, "token")
            again.sync("remote")
            self.assertEqual(again.formats[path], {"objectformat": "sha256"})


if __name__ == "__main__":
    unittest.main()


class QuestionFormat(unittest.TestCase):
    QS = [{"topic": "Split the task", "question": "Split this into three smaller tasks?",
           "default": "Yes. This one covers quests & stages <first>.", "why": "It is more than a day."},
          {"question": "No topic here?", "default": ""}]

    def test_telegram_is_escaped_html_with_topics_and_suggestions(self):
        msg = dl.questions_telegram("Questward", "B002 · Data <model>", "refine", "https://t/x?a=1&b=2", self.QS)
        self.assertIn("<b>B002 · Data &lt;model&gt;</b>", msg)
        self.assertIn("2 questions before I can refine it", msg)
        self.assertIn("<b>1. Split the task</b>\nSplit this into three smaller tasks?", msg)
        self.assertIn("👉 <i>Suggested:</i> Yes. This one covers quests &amp; stages &lt;first&gt;.", msg)
        self.assertIn("<b>2.</b> No topic here?", msg)
        self.assertNotIn("It is more than a day", msg)          # the why stays in Todoist
        self.assertIn('href="https://t/x?a=1&amp;b=2"', msg)
        self.assertNotIn("Reply to this message", msg)

    def test_todoist_comment_has_the_why(self):
        c = dl.questions_comment("refine", self.QS)
        self.assertIn("**1. Split the task**", c)
        self.assertIn("→ Suggested: Yes.", c)
        self.assertIn("_Why: It is more than a day._", c)
        self.assertNotIn("Reply with a comment", c)

    def test_long_html_splits_between_questions(self):
        tg = dl.Telegram.__new__(dl.Telegram)
        tg.chat_id, sent = 5, []
        tg._call = lambda method, body: sent.append(body) or {"message_id": len(sent)}
        qs = [{"topic": f"T{i}", "question": "x" * 900, "default": "y"} for i in range(8)]
        ids = tg.send(dl.questions_telegram("A", "t", "refine", "https://u", qs), html=True)
        self.assertEqual(ids, list(range(1, len(sent) + 1)))
        self.assertGreater(len(sent), 1)
        for body in sent:
            self.assertLessEqual(len(body["text"]), 4000)
            self.assertEqual(body["text"].count("<b>"), body["text"].count("</b>"))
            self.assertEqual(body["parse_mode"], "HTML")

    def test_implement_keeps_the_prd_current(self):
        self.assertIn("Keep docs/prd.md current", dl.IMPLEMENT_PROMPT)
        self.assertIn("docs/prd.md", dl.REVIEW_ROLES["qe"][1])

    def test_prompts_ask_for_plain_questions(self):
        for p in (dl.REFINE_PROMPT, dl.IMPLEMENT_PROMPT, dl.TRIAGE_PROMPT, dl.FIX_PROMPT):
            self.assertIn('"topic": 2 to 5 words', p)

