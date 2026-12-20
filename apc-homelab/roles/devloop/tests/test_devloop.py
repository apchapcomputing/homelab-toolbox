"""Unit tests for devloop. No network, no git remote, no Claude: Todoist, GitHub, git, Telegram
and Claude are fakes.

Run: python3 -m unittest discover -s apc-homelab/roles/devloop/tests
"""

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
        self.assertEqual(answers, [("T3", "defaults are fine", 10)])
        self.assertEqual(feedback, [("button is ugly", 11)])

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


class FakeGit:
    def __init__(self, tmp):
        self.tmp, self.ran, self.porcelain = Path(tmp), [], " M src/a.ts\n"
        self.diff_names = "src/a.ts\n"
        self.commits = 0
        self.lost = set()                   # commits that are no longer on the branch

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

    def has_commit(self, clone, sha, branch):
        return sha not in self.lost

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
        self.assertIn(("push", "claude/task-T3"), self.git.ran)

    def implement_with(self, review):
        self.td.task("G1", "ready")
        self.replies["implement"] = {"outcome": "done", "commit_message": "feat: x", "pr_body": "body"}
        self.replies["fix"] = {"outcome": "done", "commit_message": "fix: y", "notes": "fixed"}
        self.replies["review"] = review
        self.loop.load()
        self.loop.implement()
        return self.gh.prs.get("claude/task-G1")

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
        run = self.loop.journal.get("Questward", "T5", dl.spec_of(self.td.tasks_[0]["description"]))
        self.assertEqual(run.stage, "wip")
        self.assertEqual(run.commit_sha, self.git.sha)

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


class SyncAndTriage(Base):
    def test_merged_then_released(self):
        self.td.task("T7", "review")
        self.gh.prs["claude/task-T7"] = {"number": 3, "state": "closed", "merged_at": "x",
                                         "base": {"ref": "develop"}, "merge_commit_sha": "abc"}
        self.loop.load()
        self.loop.sync_reviews()
        self.assertTrue(self.state.is_merged("todoist:T7"))
        self.assertEqual(self.td.section_of("T7"), "review")
        self.gh.prs["claude/task-T7"]["merge_commit_sha"] = "released"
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


class Died(BaseException):
    """The process dies here: nothing catches it, as with a SIGKILL or a power cut."""


class JournalTests(unittest.TestCase):
    def test_a_run_is_keyed_by_app_task_and_spec(self):
        j = dl.Journal(":memory:")
        self.assertEqual(j.begin("A", "1", "v1").attempts, 1)
        j.advance("A", "1", "v1", "coded", "abc", note="x")
        run = j.begin("A", "1", "v1")                      # a second attempt keeps its progress
        self.assertEqual((run.stage, run.commit_sha, run.attempts, run.detail), ("coded", "abc", 2, {"note": "x"}))
        self.assertEqual(j.begin("A", "1", "v2").stage, "started")        # a new spec starts over
        self.assertIsNone(j.get("B", "1", "v1"))                           # another app is separate
        self.assertTrue(run.reached("wip") and not run.reached("reviewed"))

    def test_a_finished_run_starts_over_when_the_task_comes_back(self):
        j = dl.Journal(":memory:")
        j.begin("A", "1", "v1")
        j.advance("A", "1", "v1", "done", "abc", 7)
        run = j.begin("A", "1", "v1")
        self.assertEqual((run.stage, run.commit_sha, run.pr_number, run.attempts), ("started", "", 0, 1))

    def test_once_runs_once_and_remembers_the_reference(self):
        j, calls = dl.Journal(":memory:"), []
        self.assertEqual(j.once("A", "k", lambda: calls.append(1) or "id7"), "id7")
        self.assertEqual(j.once("A", "k", lambda: calls.append(1) or "id8"), "id7")
        self.assertEqual(len(calls), 1)

    def test_once_after_a_failed_write_tries_again(self):
        j = dl.Journal(":memory:")
        with self.assertRaises(ValueError):
            j.once("A", "k", lambda: (_ for _ in ()).throw(ValueError("down")))
        self.assertEqual(j.once("A", "k", lambda: "ok"), "ok")

    def test_once_checks_the_outside_world_after_a_crash_between_write_and_record(self):
        j = dl.Journal(":memory:")
        j.db.execute("INSERT INTO effects (app, key, status, updated_at) VALUES ('A', 'k', 'pending', 'x')")
        self.assertEqual(j.once("A", "k", lambda: self.fail("wrote twice"), seen=lambda: "found"), "found")
        self.assertEqual(j.once("A", "k", lambda: self.fail("wrote twice")), "found")

    def test_prune_drops_old_rows_only(self):
        j = dl.Journal(":memory:")
        j.begin("A", "old", "v")
        j.db.execute("UPDATE runs SET updated_at='2000-01-01T00:00:00+00:00'")
        j.begin("A", "new", "v")
        j.prune(30)
        self.assertIsNone(j.get("A", "old", "v"))
        self.assertIsNotNone(j.get("A", "new", "v"))

    def test_journal_survives_a_restart(self):
        path = Path(tempfile.mkdtemp()) / "journal.db"
        dl.Journal(path).begin("A", "1", "v")
        self.assertEqual(dl.Journal(path).get("A", "1", "v").stage, "started")


class Recovery(Base):
    """A run dies after it moved the task to In Progress. The next run finds it there."""

    def restart(self):
        """A new process: fresh objects, same board, same journal, same state file."""
        self.loop = dl.Devloop(self.cfg, self.td, self.gh, self.git, False, dl.State(Path(self.tmp) / "state.json"),
                               self.tg, "Questward", journal=self.loop.journal)
        self.loop.load()
        return self.loop

    def comments(self, tid):
        return [c["content"] for c in self.td.comments_.get(tid, [])]

    def die_once_on(self, mode):
        fired = []

        def reply(prompt, local):
            if not fired:
                fired.append(1)
                raise Died()
            return {"outcome": "approve", "summary": "fine", "findings": []}
        self.replies[mode] = reply

    def test_died_during_review_carries_on_from_the_commit_without_coding_again(self):
        self.td.task("R1", "ready")
        self.replies["implement"] = {"outcome": "done", "commit_message": "feat: x", "pr_body": "body"}
        self.die_once_on("review")
        self.loop.load()
        with self.assertRaises(Died):
            self.loop.implement()
        self.assertEqual(self.td.section_of("R1"), "working")
        run = self.loop.journal.get("Questward", "R1", dl.spec_of("## Size\nM\n"))
        self.assertEqual((run.stage, run.commit_sha), ("coded", self.git.sha))

        loop = self.restart()
        loop.recover()
        self.assertEqual(self.td.section_of("R1"), "ready")
        self.assertIn("carry on from it", self.comments("R1")[-1])
        loop.implement()
        self.assertEqual(self.modes().count("implement"), 1)                # not coded a second time
        self.assertEqual(self.td.section_of("R1"), "review")
        self.assertEqual(len(self.gh.opened), 1)
        self.assertEqual(self.loop.journal.get("Questward", "R1", dl.spec_of("## Size\nM\n")).stage, "done")

    def implement_to_the_pr(self, task):
        self.td.task(task, "ready")
        self.replies["implement"] = {"outcome": "done", "commit_message": "feat: x", "pr_body": "body"}
        self.replies["review"] = {"outcome": "approve", "summary": "fine", "findings": []}
        self.loop.load()

    def opened_comments(self, task):
        return [c for c in self.comments(task) if "Opened" in c]

    def test_died_after_the_pr_opened_adopts_it_and_starts_its_verification(self):
        self.implement_to_the_pr("R2")
        real, fired = self.td.move, []

        def move(tid, sid):
            if sid == SECTIONS["review"] and not fired:
                fired.append(1)
                raise Died()
            real(tid, sid)
        self.td.move = move
        with self.assertRaises(Died):
            self.loop.implement()
        self.assertEqual(self.td.section_of("R2"), "working")
        self.assertEqual(len(self.gh.opened), 1)
        self.assertTrue(self.gh.opened[0]["draft"])
        self.assertEqual(self.state.get("verify", {}), {})                  # nobody was going to verify it

        loop = self.restart()
        loop.recover()
        self.assertEqual(self.td.section_of("R2"), "review")
        self.assertEqual(loop.state.get("verify", {})["todoist:R2"]["sha"], self.git.sha)
        self.assertEqual(len(self.opened_comments("R2")), 1)
        self.assertEqual(len(self.gh.opened), 1)
        self.assertEqual(self.modes().count("implement"), 1)
        self.gh.ci = {"ci": "success"}
        self.cfg.raw["required_checks"] = []
        loop.sync_reviews()                                                  # and CI can now make it ready
        self.assertFalse(self.gh.prs["claude/task-R2"]["draft"])

    def test_died_after_the_hand_over_started_finishes_it_without_a_second_comment(self):
        self.implement_to_the_pr("R3")
        real, fired = self.loop.journal.advance, []

        def advance(app, task, spec, stage=None, *a, **kw):
            if stage == "done" and not fired:
                fired.append(1)
                raise Died()
            return real(app, task, spec, stage, *a, **kw)
        self.loop.journal.advance = advance
        with self.assertRaises(Died):
            self.loop.implement()
        self.assertEqual(self.td.section_of("R3"), "review")
        self.assertEqual(len(self.opened_comments("R3")), 1)
        self.loop.journal.advance = real

        loop = self.restart()
        loop.recover()                                   # a Review task the journal says was not finished
        self.assertEqual(len(self.opened_comments("R3")), 1)
        self.assertEqual(loop.journal.get("Questward", "R3", dl.spec_of("## Size\nM\n")).stage, "done")
        loop.recover()
        self.assertEqual(len(self.opened_comments("R3")), 1)

    def test_a_pr_with_no_record_of_its_review_is_adopted_but_blocked(self):
        self.td.task("B1", "working")
        self.gh.prs["claude/task-B1"] = {"html_url": "https://gh/pr/9", "number": 9, "state": "open",
                                         "base": {"ref": "develop"}, "draft": True, "head": {"sha": "x"}}
        self.loop.load()
        self.loop.recover()
        self.assertEqual(self.td.section_of("B1"), "review")
        self.assertIn("devloop: blocked", self.gh.labels)
        self.assertTrue(self.gh.prs["claude/task-B1"]["draft"])
        self.assertEqual(self.state.get("verify", {}), {})
        self.assertIn("no record", self.comments("B1")[-1])

    def test_died_in_the_second_review_round_keeps_the_first_round_and_its_fix(self):
        self.td.task("RR", "ready")
        self.replies["implement"] = {"outcome": "done", "commit_message": "feat: x", "pr_body": "body"}
        self.replies["fix"] = {"outcome": "done", "commit_message": "fix: y", "notes": "fixed it"}
        state = {"round": 1, "died": False}

        def review(prompt, local):
            if state["round"] == 1:
                if "QA engineer" in prompt:
                    self.git.porcelain = " M src/a.ts\n"            # the fix will change a file
                    return {"outcome": "changes", "summary": "bug", "findings": [
                        {"severity": "high", "file": "src/a.ts", "issue": "off by one"}]}
                if "product security engineer" in prompt:
                    state["round"] = 2                              # round 1 is complete after prodsec
            elif not state["died"]:
                state["died"] = True
                raise Died()
            return {"outcome": "approve", "summary": "fine", "findings": []}
        self.replies["review"] = review
        self.loop.load()
        with self.assertRaises(Died):
            self.loop.implement()
        self.assertEqual(self.modes(), ["implement", "review", "review", "fix", "review"])

        loop = self.restart()
        loop.recover()
        loop.implement()
        # Round 1 and its fix are not redone: only round 2's two reviews run after the restart.
        self.assertEqual(self.modes(), ["implement", "review", "review", "fix", "review", "review", "review"])
        body = self.gh.opened[0]["body"]
        self.assertIn("**Round 1**", body)
        self.assertIn("**Round 2**", body)
        self.assertIn("Fix: fixed it", body)
        self.assertEqual(self.td.section_of("RR"), "review")
        self.assertEqual(len(self.gh.opened), 1)

    def test_died_right_after_an_approving_round_does_not_review_again(self):
        self.implement_to_the_pr("AP")
        real, fired = self.loop.journal.advance, []

        def advance(app, task, spec, stage=None, *a, **kw):
            if stage == "reviewed" and not fired:
                fired.append(1)
                raise Died()
            return real(app, task, spec, stage, *a, **kw)
        self.loop.journal.advance = advance
        with self.assertRaises(Died):
            self.loop.implement()
        self.assertEqual(self.modes(), ["implement", "review", "review"])
        self.loop.journal.advance = real

        loop = self.restart()
        loop.recover()
        loop.implement()
        self.assertEqual(self.modes(), ["implement", "review", "review"])    # the approval was kept
        self.assertEqual(self.td.section_of("AP"), "review")
        self.assertIn("approved", self.gh.opened[0]["body"])

    def test_a_comment_posted_but_not_recorded_is_not_posted_again(self):
        self.td.task("C1", "ready")
        self.loop.load()
        s = self.loop.in_section("ready")[0]
        self.td.comment("C1", "hello")
        self.loop.journal.db.execute("INSERT INTO effects (app, key, status, updated_at) "
                                     "VALUES ('Questward', 'C1:k', 'pending', 'x')")
        self.loop.say(s, "k", "hello")
        self.assertEqual(len(self.comments("C1")), 1)

    def test_nothing_saved_goes_back_to_ready_with_the_reason(self):
        self.td.task("N1", "working")
        self.loop.load()
        self.loop.recover()
        self.assertEqual(self.td.section_of("N1"), "ready")
        self.assertIn("start this task again", self.comments("N1")[-1])
        self.assertIn("recovered", [j["kind"] for j in self.state.get("journal", [])])

    def test_a_failed_move_is_retried_without_a_second_comment(self):
        self.td.task("N2", "working")
        real, fired = self.td.move, []

        def move(tid, sid):
            if not fired:
                fired.append(1)
                raise dl.ApiError(500, "down")
            real(tid, sid)
        self.td.move = move
        self.loop.load()
        with self.assertRaises(dl.ApiError):
            self.loop.recover()
        self.restart().recover()
        self.assertEqual(self.td.section_of("N2"), "ready")
        self.assertEqual(len(self.comments("N2")), 1)

    def test_a_saved_commit_that_is_gone_starts_over(self):
        self.td.task("L1", "working")
        spec = dl.spec_of("## Size\nM\n")
        self.loop.journal.begin("Questward", "L1", spec)
        self.loop.journal.advance("Questward", "L1", spec, "coded", "gone", result={}, rounds=[])
        self.git.lost.add("gone")
        self.loop.load()
        self.loop.recover()
        self.assertEqual(self.td.section_of("L1"), "ready")
        self.assertIn("no longer on the branch", self.comments("L1")[-1])
        self.assertEqual(self.loop.journal.get("Questward", "L1", spec).stage, "started")

    def test_progress_on_an_older_spec_is_not_reused(self):
        self.td.task("V1", "working", body="## Size\nS\nnew spec")
        old = dl.spec_of("## Size\nS\nold spec")
        self.loop.journal.begin("Questward", "V1", old)
        self.loop.journal.advance("Questward", "V1", old, "coded", "c9", result={}, rounds=[])
        self.loop.load()
        self.loop.recover()
        self.assertIn("start this task again", self.comments("V1")[-1])

    def test_an_old_closed_pr_is_not_adopted(self):
        self.td.task("O1", "working")
        self.gh.prs["claude/task-O1"] = {"html_url": "u", "number": 3, "state": "closed", "base": {"ref": "develop"}}
        self.loop.load()
        self.loop.recover()
        self.assertEqual(self.td.section_of("O1"), "ready")
        # And a Ready task with a closed PR is coded again: that is what "move it to Ready" asks for.
        self.replies["implement"] = {"outcome": "done", "commit_message": "feat: x", "pr_body": "b"}
        self.replies["review"] = {"outcome": "approve", "summary": "ok", "findings": []}
        self.loop.load()
        self.loop.implement()
        self.assertEqual(self.modes().count("implement"), 1)

    def test_an_open_pr_on_a_ready_task_is_adopted_not_coded_again(self):
        self.td.task("A1", "ready")
        self.gh.prs["claude/task-A1"] = {"html_url": "https://gh/pr/9", "number": 9, "state": "open",
                                         "base": {"ref": "develop"}, "draft": True, "head": {"sha": "x"}}
        self.loop.load()
        self.loop.implement()
        self.assertEqual(self.calls, [])
        self.assertEqual(self.td.section_of("A1"), "review")
        self.assertIn("https://gh/pr/9", self.comments("A1")[-1])

    def test_a_usage_limit_during_review_resumes_at_the_review(self):
        self.td.task("U1", "ready")
        self.replies["implement"] = {"outcome": "done", "commit_message": "feat: x", "pr_body": "b"}
        self.replies["review"] = dl.UsageLimit("limit")
        self.loop.load()
        self.loop.implement()
        self.assertEqual(self.td.section_of("U1"), "ready")
        self.assertEqual(self.loop.journal.get("Questward", "U1", dl.spec_of("## Size\nM\n")).stage, "coded")
        self.replies["review"] = {"outcome": "approve", "summary": "ok", "findings": []}
        loop = self.restart()
        loop.implement()
        self.assertEqual(self.modes().count("implement"), 1)
        self.assertEqual(self.td.section_of("U1"), "review")

    def test_a_push_that_fails_keeps_the_code_for_the_retry(self):
        self.td.task("P1", "ready")
        self.replies["implement"] = {"outcome": "done", "commit_message": "feat: x", "pr_body": "b"}
        self.replies["review"] = {"outcome": "approve", "summary": "ok", "findings": []}
        real, fired = self.git.push, []

        def push(clone, branch):
            if not fired:
                fired.append(1)
                raise RuntimeError("git push failed: network")
            real(clone, branch)
        self.git.push = push
        self.loop.load()
        self.loop.implement()
        self.assertEqual(self.td.section_of("P1"), "ready")
        self.assertEqual(self.state.failures("todoist:P1"), 1)
        loop = self.restart()
        loop.stop = False
        loop.implement()
        self.assertEqual(self.modes().count("implement"), 1)
        self.assertEqual(self.td.section_of("P1"), "review")

    def test_dry_run_changes_nothing(self):
        self.td.task("D1", "working")
        self.loop.dry = True
        self.loop.load()
        self.loop.recover()
        self.assertEqual(self.td.section_of("D1"), "working")
        self.assertEqual(self.comments("D1"), [])

    def test_the_summary_lists_what_was_recovered(self):
        self.td.task("S1", "working")
        self.loop.load()
        self.loop.recover()
        r = RunnerTests.runner(self)
        self.assertIn("Recovered after an interruption (1)", r.summary_text(dt.datetime(2026, 12, 18, 7, 30)))


class RetrySafe(Base):
    def runner(self):
        r = dl.Runner(Path("/dev/null"), [{"name": "Questward"}], self.cfg, self.state, "td", "gh",
                      self.tg, False, self.loop.journal)
        r._loops = [self.loop]
        orig = dl.Todoist
        dl.Todoist = lambda *a: self.td
        self.addCleanup(setattr, dl, "Todoist", orig)
        return r

    def test_a_telegram_answer_read_twice_is_posted_once(self):
        self.state.put("asked", {"555": "T8"})
        self.tg.pending = [tg_msg(1, "use default", reply=555)]
        r = self.runner()
        r.poll_telegram()
        self.state.put("tg_offset", 0)            # the process died before it saved the offset
        r.poll_telegram()
        self.assertEqual(self.td.replies, [("T8", "use default")])

    def test_feedback_read_twice_is_queued_once(self):
        self.tg.pending = [tg_msg(1, "logo too big")]
        r = self.runner()
        r.poll_telegram()
        self.state.put("tg_offset", 0)
        r.poll_telegram()
        self.assertEqual([f["text"] for f in self.state.get("feedback", [])], ["logo too big"])

    def test_triage_that_dies_halfway_reuses_its_plan_and_makes_each_task_once(self):
        self.state.put("feedback", [{"at": "1", "app": "Questward", "text": "logo too big"}])
        self.replies["triage"] = {"outcome": "done", "summary": "2 fixes", "tasks": [
            {"title": "fix: logo", "body": "## Size\nS", "ready": True},
            {"title": "fix: nav", "body": "## Size\nS", "ready": False}]}
        real, n = self.td.add_task, []

        def add_task(*a):
            n.append(1)
            if len(n) == 2:
                raise dl.ApiError(500, "down")
            return real(*a)
        self.td.add_task = add_task
        self.loop.load()
        self.loop.triage()
        self.assertTrue(self.loop.stop)
        self.assertEqual([t[0] for t in self.td.added], ["fix: logo"])
        self.assertEqual(len(self.state.get("feedback", [])), 1)           # still queued, and claimed

        self.loop.load()
        self.loop.triage()
        self.assertEqual(self.modes().count("triage"), 1)                   # the plan was kept
        self.assertEqual([t[0] for t in self.td.added], ["fix: logo", "fix: nav"])
        self.assertEqual(self.state.get("feedback", []), [])
        self.assertEqual(len(self.state.get("feedback_tasks", [])), 2)

    def test_a_task_made_before_the_crash_is_found_not_made_again(self):
        self.state.put("feedback", [{"at": "1", "app": "Questward", "text": "logo too big", "batch": "b1"}])
        notes = "- logo too big"
        desc = dl.compose_body("## Size\nS", f"Feedback sent on Telegram:\n{notes}")
        self.td.task("made", "ready", body=desc, title="fix: logo")
        j = self.loop.journal
        j.once("Questward", "fb:b1:plan", lambda: dl.json.dumps(
            {"summary": "", "tasks": [{"title": "fix: logo", "body": "## Size\nS", "ready": True}]}))
        j.db.execute("INSERT INTO effects (app, key, status, updated_at) VALUES ('Questward', 'fb:b1:task0', 'pending', 'x')")
        self.loop.load()
        self.loop.triage()
        self.assertEqual(self.td.added, [])
        self.assertEqual(self.state.get("feedback_tasks", []), ["made"])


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

