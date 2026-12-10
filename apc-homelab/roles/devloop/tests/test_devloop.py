"""Unit tests for devloop. No network, no git remote, no Claude: GitHub, git and Claude are fakes.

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
                  "CODEOWNERS", "docs/CODEOWNERS", ".husky/pre-commit", "a/.husky/x", "sub/.git/config"):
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
        def msg(uid, text, chat=5, user=7, reply=None):
            m = {"chat": {"id": chat}, "from": {"id": user}, "text": text}
            if reply:
                m["reply_to_message"] = {"message_id": reply}
            return {"update_id": uid, "message": m}
        ups = [msg(10, "defaults are fine", reply=99), msg(11, "button is ugly"),
               msg(12, "hi from stranger", user=8), msg(13, "other chat", chat=6), msg(14, "/start")]
        off, answers, feedback = dl.parse_telegram(ups, 5, 7, {"99": "o/r#3"})
        self.assertEqual(off, 15)
        self.assertEqual(answers, [("o/r#3", "defaults are fine")])
        self.assertEqual(feedback, ["button is ugly"])

    def test_summarize_checks(self):
        self.assertEqual(dl.summarize_checks([], []), ("none", []))
        ok = {"status": "completed", "conclusion": "success", "name": "t"}
        self.assertEqual(dl.summarize_checks([ok], []), ("success", []))
        self.assertEqual(dl.summarize_checks([ok, {"status": "in_progress"}], [])[0], "pending")
        bad = {"status": "completed", "conclusion": "failure", "name": "Tests passed",
               "output": {"title": "2 failed"}}
        self.assertEqual(dl.summarize_checks([ok, bad], []), ("failure", ["Tests passed (2 failed)"]))

    def test_review_passes_for(self):
        all4 = ["qe", "prodsec", "devops", "ux"]
        self.assertEqual(dl.review_passes_for(all4, ["lib/x.ts"]), ["qe", "prodsec"])
        self.assertEqual(dl.review_passes_for(all4, ["app/page.tsx", "package.json"]), all4)
        self.assertEqual(dl.review_passes_for(all4, ["supabase/migrations/1.sql"]), ["qe", "prodsec", "devops"])


# ------------------------------------------------------------------ fakes

class FakeGH:
    def __init__(self):
        self.calls, self.comments_posted, self.issues = [], [], []
        self.prs = {}            # branch -> pr dict
        self.check_result = ("success", [])
        self.merged = []

    def graphql(self, q, v):
        self.calls.append(("graphql", v))
        if "addProjectV2ItemById" in q:
            return {"addProjectV2ItemById": {"item": {"id": f"item-new-{len(self.calls)}"}}}
        return {}

    def rest(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "POST" and path.endswith("/pulls"):
            return {"html_url": "https://gh/epic-pr", "number": 99}
        return {}

    def comment(self, repo, n, body):
        self.comments_posted.append((n, body))

    def comments(self, repo, n):
        return []

    def set_body(self, *a):
        pass

    def close(self, repo, n):
        self.calls.append(("close", n))

    def issue_state(self, repo, n):
        return "closed"

    def find_pr(self, repo, branch):
        return self.prs.get(branch)

    def open_pr(self, repo, head, base, title, body):
        pr = {"html_url": f"https://gh/pr/{head}", "number": 50, "node_id": "N", "state": "open",
              "base": {"ref": base}, "head": {"sha": "abc"}, "body": body}
        self.prs[head] = pr
        return pr

    def enable_auto_merge(self, node):
        raise dl.GitHubError(422, "auto-merge off")

    def checks(self, repo, sha):
        return self.check_result

    def reviews_block(self, repo, n):
        return False

    def merge_pr(self, repo, n, sha):
        self.merged.append(n)

    def open_prs(self, repo, base="", head_branch=""):
        return []

    def pr_comments_since(self, *a):
        return []

    def create_issue(self, repo, title, body, labels):
        n = 200 + len(self.issues)
        issue = {"number": n, "node_id": f"I{n}", "title": title, "labels": labels}
        self.issues.append(issue)
        return issue

    def preview_url(self, repo, ref):
        return ""


class FakeGit:
    def __init__(self, tmp):
        self.tmp, self.ran, self.porcelain = Path(tmp), [], " M src/a.ts\n"

    def sync(self, repo):
        return self.tmp

    def ensure_epic(self, clone, s):
        pass

    def has_remote_branch(self, clone, b):
        return True

    def worktree(self, clone, s, mode, continue_branch=False):
        self.ran.append(("worktree", mode, continue_branch))
        return self.tmp

    def remove_worktree(self, *a):
        pass

    def run(self, *args, cwd=None):
        self.ran.append(args)
        return self.porcelain if args[0] == "status" else ""


class FakeTG:
    chat_id, user_id = 5, 7

    def __init__(self):
        self.sent, self.pending = [], []

    def send(self, text):
        self.sent.append(text)
        return 1000 + len(self.sent)

    def updates(self, offset):
        return self.pending


def story(n, status, epic="feature/x", night="Tonight", labels=(), body="## Size\nM\n"):
    return dl.Story(item_id=f"item{n}", status=status, epic_branch=epic, repo="o/r", number=n,
                    title=f"story {n}", body=body, url=f"https://gh/o/r/issues/{n}", state="OPEN",
                    author="me", default_branch="main", night=night, labels=tuple(labels))


class Loop(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        raw = {**dl.DEFAULTS, "project_owner": "o", "project_number": 1, "human_login": "me",
               "trusted_authors": ["me", "bot"], "workdir": self.tmp, "auto_merge_epic": True}
        self.cfg = dl.Config(raw)
        self.gh, self.git, self.tg = FakeGH(), FakeGit(self.tmp), FakeTG()
        self.loop = dl.Devloop(self.cfg, self.gh, self.git, False, self.tg)
        p = self.loop.project
        p.id, p.status_field_id = "P", "F"
        p.options = {v: f"opt-{v}" for v in self.cfg.status.values()}
        p.fields = {"Status": {"id": "F", "options": p.options},
                    "Night": {"id": "N", "options": {"Tonight": "t", "Later": "l"}},
                    "Epic branch": {"id": "E", "options": {}}}
        self.claude_calls = []
        self.replies = {}
        orig = dl.run_claude

        def fake(cfg, mode, cwd, prompt, run_dir, local=False):
            self.claude_calls.append((mode, local, prompt))
            r = self.replies.get(mode)
            if callable(r):
                r = r(prompt)
            if isinstance(r, Exception):
                raise r
            return r
        dl.run_claude = fake
        self.addCleanup(setattr, dl, "run_claude", orig)

    def S(self, key):
        return self.cfg.status[key]

    def test_feedback_first_tonight_only_and_stacking(self):
        a = story(1, self.S("ready"))
        b = story(2, self.S("ready"), labels=["feedback"])
        later = story(3, self.S("ready"), night="Later", epic="feature/y")
        self.loop.project.stories = [a, b, later]
        order = [s.number for s in self.loop.by_status("ready", tonight_only=True)]
        self.assertEqual(order, [2, 1])
        b.status = self.S("review")
        self.assertEqual(self.loop.epic_busy(a), "o/r#2")

    def test_green_pr_merges_into_epic_and_opens_epic_pr(self):
        s = story(4, self.S("review"))
        self.loop.project.stories = [s]
        self.gh.prs[s.branch] = {"number": 7, "state": "open", "merged_at": None, "html_url": "u",
                                 "base": {"ref": "feature/x"}, "head": {"sha": "abc"}}
        self.loop.sync_reviews()
        self.assertEqual(self.gh.merged, [7])
        self.assertEqual(s.status, self.S("done"))
        self.assertIn(("close", 4), self.gh.calls)
        epic_pr = [c for c in self.gh.calls if c[0] == "POST" and c[1].endswith("/pulls")]
        self.assertTrue(epic_pr and epic_pr[0][2]["draft"] and epic_pr[0][2]["base"] == "main")

    def test_red_ci_goes_back_to_ready_then_human(self):
        s = story(5, self.S("review"))
        self.loop.project.stories = [s]
        self.gh.check_result = ("failure", ["Tests passed"])
        self.gh.prs[s.branch] = {"number": 8, "state": "open", "merged_at": None, "html_url": "u",
                                 "base": {"ref": "feature/x"}, "head": {"sha": "abc"}}
        for _ in range(2):
            s.status = self.S("review")
            self.loop.sync_reviews()
            self.assertEqual(s.status, self.S("ready"))
        s.status = self.S("review")
        self.loop.sync_reviews()
        self.assertEqual(s.status, self.S("human"))
        self.assertEqual(self.gh.merged, [])

    def test_telegram_answer_and_feedback(self):
        s = story(6, self.S("human"))
        self.loop.project.stories = [s]
        self.loop.state.put("asked", {"555": s.key})
        self.tg.pending = [
            {"update_id": 1, "message": {"chat": {"id": 5}, "from": {"id": 7}, "text": "use default",
                                         "reply_to_message": {"message_id": 555}}},
            {"update_id": 2, "message": {"chat": {"id": 5}, "from": {"id": 7}, "text": "logo too big"}},
        ]
        self.loop.poll_telegram()
        self.assertEqual(s.status, self.S("refine"))
        self.assertTrue(any(dl.ANSWER_MARK in b and "use default" in b for _, b in self.gh.comments_posted))
        self.assertEqual([f["text"] for f in self.loop.state.get("feedback", [])], ["logo too big"])
        self.assertEqual(self.loop.state.get("tg_offset", 0), 3)

    def test_triage_creates_fix_stories_for_tonight(self):
        self.loop.project.stories = [story(1, self.S("done"))]
        self.loop.state.put("feedback", [{"at": "x", "text": "logo too big", "source": "telegram"}])
        self.replies["triage"] = {"outcome": "done", "summary": "1 fix", "stories": [
            {"title": "fix: shrink logo", "body": "## Size\nS", "ready": True}]}
        self.loop.triage()
        self.assertEqual(self.gh.issues[0]["labels"], ["feedback"])
        self.assertIn("logo too big", self.claude_calls[0][2])
        self.assertEqual(self.loop.state.get("feedback", None), [])
        values = [c[1] for c in self.gh.calls if c[0] == "graphql"]
        self.assertTrue(any(v.get("option") == "t" for v in values))       # Night = Tonight
        self.assertTrue(any(v.get("text") == "feature/x" for v in values))  # Epic branch

    def test_implement_runs_reviews_and_one_fix_round(self):
        s = story(9, self.S("ready"))
        self.loop.project.stories = [s]
        self.git.porcelain = " M app/page.tsx\n"
        self.replies["implement"] = {"outcome": "done", "commit_message": "feat: x", "pr_title": "feat: x",
                                     "pr_body": "body"}
        rounds = {"n": 0}

        def review(prompt):
            rounds["n"] += 1
            if "UX designer" in prompt and rounds["n"] <= 3:
                return {"outcome": "fix", "findings": [{"file": "app/page.tsx", "problem": "no empty state",
                                                        "fix": "add one"}], "notes": ""}
            return {"outcome": "pass", "findings": [], "notes": "ok"}
        self.replies["review"] = review
        self.loop.implement(tonight_only=True)
        modes = [m for m, _, _ in self.claude_calls]
        self.assertEqual(modes, ["implement", "review", "review", "review", "implement", "review", "review", "review"])
        self.assertEqual(s.status, self.S("review"))
        self.assertIn("## Review passes", self.gh.prs[s.branch]["body"])

    def test_protected_change_fails_story(self):
        s = story(10, self.S("ready"))
        self.loop.project.stories = [s]
        self.git.porcelain = " M apps/web/.env.local\n"
        self.replies["implement"] = {"outcome": "done"}
        self.loop.implement()
        self.assertEqual(s.status, self.S("ready"))
        self.assertEqual(self.loop.state.failures(s.key), 1)
        self.assertNotIn(("commit",), [a[:1] for a in self.git.ran if isinstance(a, tuple)])

    def test_local_model_only_for_small_first_try(self):
        self.cfg.raw.update(ollama_url="http://gpu:11434", ollama_model="qwen3.5")
        self.loop._ollama = True
        small, medium = story(11, "", body="## Size\nS\n"), story(12, "", body="## Size\nM\n")
        self.assertTrue(self.loop.use_local("implement", small))
        self.assertFalse(self.loop.use_local("implement", medium))
        self.loop.state.fail(small.key)
        self.assertFalse(self.loop.use_local("implement", small))
        self.assertTrue(self.loop.use_local("review"))
        self.assertFalse(self.loop.use_local("refine"))
        self.loop._ollama = False
        self.assertFalse(self.loop.use_local("review"))

    def test_summary_lists_night(self):
        self.loop.project.stories = [story(13, self.S("human"))]
        self.loop.state.note("merged", "o/r#4 story 4 into feature/x")
        self.loop.state.note("failed", "o/r#5 implement: boom")
        self.loop.summary()
        text = self.tg.sent[-1]
        self.assertIn("Merged (1)", text)
        self.assertIn("Waiting on you (1)", text)
        self.assertIn("Problems (1)", text)
        self.assertEqual(self.loop.state.get("journal", None), [])


if __name__ == "__main__":
    unittest.main()
