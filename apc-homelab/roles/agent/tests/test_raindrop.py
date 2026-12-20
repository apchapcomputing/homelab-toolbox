"""Tests for the raindrop job (raindrop.py and its dispatcher path).

Run:  python3 -m unittest discover -s apc-homelab/roles/agent/tests
"""
import contextlib
import http.server
import io
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

FILES = Path(__file__).resolve().parents[1] / "files"
sys.path.insert(0, str(FILES))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import raindrop as rd  # noqa: E402
from test_brain_run import render, write_script  # noqa: E402

PROCESS_PENDING = re.compile(r"^summary:[ \t]*(\"\")?[ \t]*$", re.M)   # what `process` greps for
SAFE_NAME = re.compile(r"^[A-Za-z0-9._ ()-]+\.md$")                     # what `process` accepts


def bookmark(id=1, **over):
    item = {"id": id, "title": "A good read", "link": "https://example.com/post", "type": "link",
            "excerpt": "An excerpt.", "note": "", "tags": [], "created": "2026-12-01T10:00:00.000Z",
            "lastUpdate": "2026-12-02T10:00:00.000Z", "highlights": []}
    item.update(over)
    return item


ARTICLE_PAGE = """<html><head><title>T</title><script>var x = 'SCRIPT';</script></head><body>
<nav>NAVIGATION</nav><header>Site banner</header>
<article><h1>The big idea</h1><p>First paragraph with enough words to count as the real article text. %s</p>
<ul><li>one point</li><li>another point</li></ul><p>Second &amp; last paragraph.</p>
<form>EMAIL FORM</form></article><footer>FOOTER</footer></body></html>""" % ("More words. " * 60)


class ParseTest(unittest.TestCase):
    def test_a_good_bookmark_is_cleaned(self):
        text = json.dumps(bookmark(7, tags=["#Big Ideas", "2026", "a/b", "x" * 80, "Big-Ideas"],
                                   highlights=[{"text": " quote ", "note": " mine "}, {"text": ""}, "junk"]))
        item = rd.parse_item(text, "7")
        self.assertEqual((item["id"], item["title"], item["link"]), ("7", "A good read", "https://example.com/post"))
        self.assertEqual(item["tags"], ["Big-Ideas", "a/b", "x" * 60])
        self.assertEqual(item["highlights"], [{"text": "quote", "note": "mine"}])

    def test_curly_single_quotes_become_straight(self):
        item = rd.parse_item(json.dumps(bookmark(7, title="Don\u2019t panic", note="I don\u2019t want to be an influencer.",
                                                 excerpt="It\u2019s \u2018fine\u2019",
                                                 highlights=[{"text": "I don\u2019t", "note": "that\u2019s mine"}])), "7")
        self.assertEqual((item["title"], item["note"], item["excerpt"]), ("Don't panic", "I don't want to be an influencer.", "It's 'fine'"))
        self.assertEqual(item["highlights"], [{"text": "I don't", "note": "that's mine"}])
        note = rd.build_note(item, "2026-12-20")
        self.assertNotRegex(note, "[\u2018\u2019]")
        self.assertIn("> I don't", note)

    def test_double_curly_quotes_are_left_alone(self):
        item = rd.parse_item(json.dumps(bookmark(7, note="\u201cquoted\u201d")), "7")
        self.assertEqual(item["note"], "\u201cquoted\u201d")

    def test_unusable_files_are_refused(self):
        for bad in ["not json", "[1]", json.dumps(bookmark(8)), json.dumps(bookmark(7, link="ftp://x/y")),
                    json.dumps(bookmark(7, link="javascript:alert(1)")), json.dumps(bookmark(7, link="https://u:p@host/x")),
                    json.dumps(bookmark(7, link=""))]:
            self.assertIsNone(rd.parse_item(bad, "7"), bad)

    def test_a_missing_title_falls_back_to_the_link(self):
        self.assertEqual(rd.parse_item(json.dumps(bookmark(7, title="")), "7")["title"], "https://example.com/post")

    def test_medium(self):
        m = lambda **o: rd.medium(rd.parse_item(json.dumps(bookmark(1, **o)), "1"))
        self.assertEqual(m(), "article")
        self.assertEqual(m(link="https://www.youtube.com/watch?v=x"), "video")
        self.assertEqual(m(link="https://example.com/a", type="video"), "video")
        self.assertEqual(m(link="https://podcasts.apple.com/us/podcast/x"), "podcast")
        self.assertEqual(m(type="document"), "document")


class NoteTest(unittest.TestCase):
    def note(self, text="", why="", **over):
        item = rd.parse_item(json.dumps(bookmark(5, **over)), "5")
        return rd.build_note(item, "2026-12-20", text, why)

    def test_frontmatter_follows_the_clipping_format_and_has_an_empty_summary(self):
        note = self.note(tags=["economics"], note="why I saved it")
        head = note.split("---\n")[1]
        self.assertIn('title: "A good read"', head)
        self.assertIn('source: "https://example.com/post"', head)
        self.assertIn("created: 2026-12-01\n", head)
        self.assertIn("medium: article\n", head)
        self.assertIn("tags:\n  - sourceℹ/raindrop\n  - economics\n", head)
        self.assertIn("raindrop_id: 5\n", head)
        self.assertIn("raindrop_last_update: 2026-12-02T10:00:00.000Z\n", head)
        self.assertEqual(len(PROCESS_PENDING.findall(head)), 1)

    def test_a_hostile_title_cannot_break_the_frontmatter(self):
        note = self.note(title='Evil"\nsummary: done\n---\ninjected: yes')
        head = note.split("\n---\n")[0]
        self.assertEqual(head.count("\n---"), 0)
        self.assertEqual(len(PROCESS_PENDING.findall(head)), 1)
        self.assertNotIn("\ninjected: yes", head)

    def test_my_note_and_highlights_come_before_the_excerpt_and_site_text(self):
        note = self.note("The page text.", note="Mine, in my words.", excerpt="Their excerpt.",
                         highlights=[{"text": "Line one\nLine two", "note": "so true"}])
        order = [note.index(s) for s in ("## My note", "## My highlights", "## Excerpt", "## Site text")]
        self.assertEqual(order, sorted(order))
        self.assertIn("> Line one\n> Line two\n>\n> **Note:** so true", note)
        self.assertIn("Mine, in my words.", note)
        self.assertTrue(note.rstrip().endswith("The page text."))

    def test_a_missing_page_is_said_plainly(self):
        self.assertIn("> Site text not saved: the site answered 404.", self.note(why="the site answered 404"))
        self.assertNotIn("Site text", self.note(why=""))


class SiteTextTest(unittest.TestCase):
    def test_the_article_is_kept_and_the_rest_of_the_page_is_not(self):
        text = rd.site_text(ARTICLE_PAGE)
        self.assertIn("## The big idea", text)
        self.assertIn("First paragraph", text)
        self.assertIn("- one point", text)
        self.assertIn("Second & last paragraph.", text)
        for junk in ("SCRIPT", "NAVIGATION", "FOOTER", "EMAIL FORM", "Site banner"):
            self.assertNotIn(junk, text)

    def test_without_an_article_element_the_body_is_used(self):
        page = "<html><body><nav>NAV</nav><div><p>%s</p></div></body></html>" % ("Plain words here. " * 60)
        text = rd.site_text(page)
        self.assertIn("Plain words here.", text)
        self.assertNotIn("NAV", text)

    def test_menus_and_language_lists_are_dropped_but_real_bullet_lists_stay(self):
        menu = "".join("<li>Lang%d</li>" % i for i in range(12))
        real = "".join("<li>A full sentence-length point number %d that says something useful.</li>" % i for i in range(9))
        short_few = "<li>one</li><li>two</li><li>three</li>"
        page = "<article><p>%s</p><ul>%s</ul><ul>%s</ul><ul>%s</ul></article>" % ("Intro words. " * 50, menu, real, short_few)
        text = rd.site_text(page)
        self.assertNotIn("Lang3", text)
        self.assertIn("point number 8", text)
        self.assertIn("- two", text)

    def test_a_short_article_still_beats_nothing_and_broken_html_is_survived(self):
        self.assertEqual(rd.site_text("<article><p>Short.</p></article>"), "Short.")
        self.assertIsInstance(rd.site_text("<<<>>> <p unclosed <b"), str)   # no crash
        self.assertEqual(rd.site_text(""), "")

    def test_text_is_cut_and_cannot_fake_an_unprocessed_summary_line(self):
        page = "<article><p>summary:</p><p>%s</p></article>" % ("word " * 20000)
        text = rd.site_text(page)
        self.assertLessEqual(len(text), rd.MAX_SITE_TEXT)
        self.assertEqual(PROCESS_PENDING.findall(text), [])


class GuardTest(unittest.TestCase):
    def resolver(self, ip):
        return lambda host, port, proto=0: [(2, 1, 6, "", (ip, port))]

    def test_private_and_special_addresses_are_refused(self):
        for ip in ["127.0.0.1", "10.0.0.5", "192.168.1.1", "172.16.0.1", "169.254.169.254", "100.100.100.100",
                   "0.0.0.0", "::1", "fe80::1", "::ffff:127.0.0.1", "fd00::1"]:
            with self.assertRaises(rd.Refused, msg=ip):
                rd.check_url("https://x.example/", resolver=self.resolver(ip))

    def test_a_public_address_passes(self):
        rd.check_url("https://x.example/a?b=1", resolver=self.resolver("93.184.216.34"))
        rd.check_url("http://x.example:8080/", resolver=self.resolver("2606:2800:220:1::1"))

    def test_one_private_answer_among_public_ones_refuses(self):
        def mixed(host, port, proto=0):
            return [(2, 1, 6, "", ("93.184.216.34", port)), (2, 1, 6, "", ("10.0.0.1", port))]
        with self.assertRaises(rd.Refused):
            rd.check_url("https://x.example/", resolver=mixed)

    def test_bad_schemes_and_credentials_are_refused_and_dns_failure_may_pass_later(self):
        for url in ["file:///etc/passwd", "ftp://x.example/", "gopher://x.example/", "https://u:p@x.example/", "http:///nohost"]:
            with self.assertRaises(rd.Refused, msg=url):
                rd.check_url(url, resolver=self.resolver("93.184.216.34"))

        def fail(host, port, proto=0):
            raise socket.gaierror("no such name")
        with self.assertRaises(ConnectionError):
            rd.check_url("https://x.example/", resolver=fail)

    def test_a_redirect_to_a_private_address_is_refused_before_it_is_requested(self):
        handler = rd._GuardedRedirects(lambda url: rd.check_url(url, resolver=self.resolver("127.0.0.1")))
        req = urllib.request.Request("https://x.example/start")
        with self.assertRaises(rd.Refused):
            handler.redirect_request(req, None, 302, "Found", {}, "http://127.0.0.1:5678/")


class _Page(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        route = {"/ok": (200, "text/html; charset=utf-8", ARTICLE_PAGE.encode()),
                 "/pdf": (200, "application/pdf", b"%PDF"),
                 "/gone": (404, "text/html", b"no"),
                 "/boom": (503, "text/html", b"no"),
                 "/big": (200, "text/html", b"<p>" + b"x" * (rd.MAX_PAGE_BYTES + 5000) + b"</p>")}
        status, kind, body = route.get(self.path, (404, "text/html", b""))
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class FetchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Page)
        cls.base = "http://127.0.0.1:%d" % cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def fetch(self, path):
        return rd.fetch_page(self.base + path, check=lambda url: None, timeout=5)   # the guard is tested above

    def test_a_page_is_fetched(self):
        self.assertIn("The big idea", rd.site_text(self.fetch("/ok")))

    def test_the_real_guard_refuses_this_machine(self):
        with self.assertRaises(rd.Refused):
            rd.fetch_page(self.base + "/ok")

    def test_other_content_and_client_errors_are_never_retried_and_server_errors_are(self):
        with self.assertRaises(rd.Refused):
            self.fetch("/pdf")
        with self.assertRaises(rd.Refused):
            self.fetch("/gone")
        with self.assertRaises(ConnectionError):
            self.fetch("/boom")

    def test_a_huge_page_is_cut(self):
        self.assertLessEqual(len(self.fetch("/big")), rd.MAX_PAGE_BYTES)


class RunCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.inbox, self.vault, self.state = root / "inbox", root / "vault", root / "cache" / "state.json"
        self.clips = self.vault / "Input" / "Clippings"
        self.inbox.mkdir()
        self.clips.mkdir(parents=True)
        self.fetched = []
        self.outcome = lambda url: ARTICLE_PAGE

    def put(self, id, **over):
        (self.inbox / ("raindrop-%s.json" % id)).write_text(json.dumps(bookmark(id, **over)))

    def fetch(self, url):
        self.fetched.append(url)
        out = self.outcome(url)
        if isinstance(out, Exception):
            raise out
        return out

    def run_main(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rd.main(["--inbox", str(self.inbox), "--vault", str(self.vault), "--state", str(self.state), *extra], fetch=self.fetch)
        return code, out.getvalue(), err.getvalue()

    def notes(self):
        return sorted(p for p in self.inbox.glob("*.md"))

    def waiting(self):
        return sorted(p.name for p in self.inbox.glob("raindrop-*.json"))


class RunTest(RunCase):
    def test_imports_a_bookmark_with_its_site_text_and_annotations(self):
        self.put(1, note="Why I kept it.", highlights=[{"text": "A line", "note": "yes"}], tags=["ideas"])
        code, out, err = self.run_main()
        self.assertEqual(code, 0, err)
        (path,) = self.notes()
        self.assertEqual(path.name, "A good read.md")
        self.assertRegex(path.name, SAFE_NAME)
        text = path.read_text()
        for expected in ("raindrop_id: 1", "## My note\nWhy I kept it.", "> A line", "## Site text", "The big idea", "  - ideas"):
            self.assertIn(expected, text)
        self.assertEqual(self.waiting(), [])
        self.assertEqual(self.fetched, ["https://example.com/post"])
        self.assertIn("imported 1, already had 0", out)

    def test_a_bookmark_already_imported_is_skipped_but_an_older_note_elsewhere_is_not(self):
        (self.clips / "Already clipped.md").write_text("---\ntitle: x\nraindrop_id: 1\n---\nbody")
        self.put(1)
        (self.vault / "Input" / "Sources").mkdir()
        (self.vault / "Input" / "Sources" / "Old sync.md").write_text("---\nraindrop_id: 2\n---\nold note")
        self.put(2)
        (self.inbox / "Waiting clip.md").write_text("---\nraindrop_id: 3\n---\n")
        self.put(3)
        self.state.parent.mkdir()
        self.state.write_text(json.dumps({"ids": ["4"], "tries": {}}))
        self.put(4)
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertEqual([p.name for p in self.notes()], ["A good read.md", "Waiting clip.md"])
        self.assertIn("raindrop_id: 2", (self.inbox / "A good read.md").read_text())
        self.assertIn("imported 1, already had 3", out)
        self.assertEqual(self.waiting(), [])

    def test_running_again_does_not_import_twice_even_after_the_clipping_was_moved_away(self):
        self.put(1)
        self.run_main()
        self.notes()[0].unlink()          # filed away by the user
        self.put(1)
        self.assertIn("imported 0, already had 1", self.run_main()[1])
        self.assertEqual(self.notes(), [])

    def test_newest_first_and_only_up_to_the_limit_per_run(self):
        for i in range(1, 8):
            self.put(i, title="Post %d" % i, created="2026-12-%02dT10:00:00Z" % i)
        code, out, _ = self.run_main("--limit", "3")
        self.assertEqual(sorted(p.name for p in self.notes()), ["Post 5.md", "Post 6.md", "Post 7.md"])
        self.assertIn("4 more for the next run", out)
        self.assertEqual(len(self.waiting()), 4)
        self.run_main("--limit", "3")
        self.assertEqual(len(self.notes()), 6)

    def test_videos_and_podcasts_are_not_fetched(self):
        self.put(1, link="https://www.youtube.com/watch?v=abc")
        self.put(2, link="https://podcasts.apple.com/us/podcast/x/id1")
        self.run_main()
        self.assertEqual(self.fetched, [])
        self.assertEqual(len(self.notes()), 2)

    def test_a_page_that_is_refused_is_imported_at_once_with_the_reason(self):
        self.outcome = lambda url: rd.Refused("the site answered 404")
        self.put(1)
        self.run_main()
        self.assertIn("> Site text not saved: the site answered 404.", self.notes()[0].read_text())
        self.assertEqual(self.waiting(), [])

    def test_a_page_that_may_pass_later_is_tried_three_times_then_imported_without_text(self):
        self.outcome = lambda url: ConnectionError("timed out")
        self.put(1)
        for _ in range(2):
            code, out, err = self.run_main()
            self.assertEqual((code, self.notes(), self.waiting()), (0, [], ["raindrop-1.json"]))
            self.assertIn("kept for the next run", err)
        self.run_main()
        self.assertIn("could not be fetched: timed out", self.notes()[0].read_text())
        self.assertEqual(self.waiting(), [])
        self.assertEqual(json.loads(self.state.read_text())["tries"], {})

    def test_a_page_with_no_readable_text_is_imported_with_a_note_about_it(self):
        self.outcome = lambda url: "<html><body><script>x</script></body></html>"
        self.put(1)
        self.run_main()
        self.assertIn("the page has no readable text", self.notes()[0].read_text())

    def test_bad_files_are_removed_and_other_files_are_left_alone(self):
        (self.inbox / "raindrop-9.json").write_text("not json")
        (self.inbox / "raindrop-x.json").write_text("{}")
        (self.inbox / "mail-1.txt").write_text("keep")
        self.put(2)
        self.run_main()
        self.assertEqual(sorted(p.name for p in self.inbox.iterdir()), ["A good read.md", "mail-1.txt", "raindrop-x.json"])

    def test_a_symlink_is_not_followed(self):
        outside = Path(self.tmp.name) / "outside.json"
        outside.write_text(json.dumps(bookmark(3)))
        (self.inbox / "raindrop-3.json").symlink_to(outside)
        self.run_main()
        self.assertEqual(self.notes(), [])
        self.assertTrue(outside.exists())

    def test_hostile_titles_make_safe_clipping_names(self):
        self.put(1, title="../../etc/passwd: <b>x</b> | ?*")
        self.put(2, title="../../etc/passwd: <b>x</b> | ?*")
        self.run_main()
        for p in self.notes():
            self.assertRegex(p.name, SAFE_NAME)
            self.assertEqual(p.parent, self.inbox)

    def test_nothing_waiting_and_bad_arguments(self):
        self.assertEqual(self.run_main()[1].strip(), "no bookmarks waiting")
        self.assertEqual(self.run_main("--limit", "0")[0], 2)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(rd.main(["--inbox", str(self.inbox / "nope"), "--vault", str(self.vault), "--state", str(self.state)]), 2)

    def test_a_broken_state_file_is_started_again(self):
        self.state.parent.mkdir()
        self.state.write_text("{oops")
        self.put(1)
        code, _, err = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("starting it again", err)
        self.assertEqual(json.loads(self.state.read_text())["ids"], ["1"])


class DispatcherTest(RunCase):
    def setUp(self):
        super().setUp()
        root = Path(self.tmp.name)
        jobs = root / "jobs"
        (jobs / "lib").mkdir(parents=True)
        for name in ("vault_review.py", "newsletters.py", "raindrop.py", "sitecleanup.py"):
            (jobs / "lib" / name).write_text((FILES / name).read_text())
        write_script(jobs / "raindrop", render("brain-run-jobs/raindrop.sh.j2", {
            "brain_run_dir": jobs, "inbox_dir": self.inbox, "vault_root": root / "vault_root", "vault_name": "make",
            "raindrop_per_run": 2}))
        (root / "vault_root" / "make").mkdir(parents=True)
        self.dispatcher = root / "brain-run"
        write_script(self.dispatcher, render("brain-run.sh.j2", {"brain_run_dir": jobs}))
        self.home = root / "home"
        self.home.mkdir()

    def call(self, request):
        env = {"PATH": os.environ["PATH"], "HOME": str(self.home), "SSH_ORIGINAL_COMMAND": request}
        return subprocess.run([str(self.dispatcher)], env=env, capture_output=True, text=True)

    def test_runs_through_the_dispatcher_and_uses_the_per_run_setting(self):
        for i in (1, 2, 3):   # videos: no network is needed
            self.put(i, link="https://www.youtube.com/watch?v=%d" % i, created="2026-12-0%dT00:00:00Z" % i)
        r = self.call("cd / ; raindrop")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.notes()), 2)
        self.assertIn("1 more for the next run", r.stdout)
        self.assertTrue((self.home / ".cache" / "brain-run-raindrop.json").exists())

    def test_takes_no_argument(self):
        self.assertEqual(self.call("raindrop now").returncode, 2)


class ProcessPromptTest(unittest.TestCase):
    def test_the_process_job_links_related_notes_only_for_raindrop_clippings(self):
        text = (Path(__file__).resolve().parents[1] / "templates" / "brain-run-jobs" / "process.sh.j2").read_text()
        self.assertIn("frontmatter has raindrop_id", text)
        self.assertIn("Related notes", text)
        self.assertIn("do not force a link", text)
        self.assertIn("never edit or remove them", text)
        # The prompt sits in bash double quotes: a backtick or $( there would run as a command.
        prompt = text[text.index('"Process every note'):text.index('</dev/null')]
        self.assertNotIn("`", prompt)
        self.assertNotIn("$(", prompt)
        rendered = render("brain-run-jobs/process.sh.j2", {"inbox_dir": "/i", "vault_root": "/v", "vault_name": "make",
                                                          "claude_bin": "/c", "claude_headless_settings": "/s"})
        self.assertEqual(subprocess.run(["bash", "-n"], input=rendered, text=True, capture_output=True).returncode, 0)


class WorkflowFileTest(unittest.TestCase):
    def test_the_telegram_message_is_wired_in_and_holds_no_real_chat_id(self):
        path = Path(__file__).resolve().parents[3] / "n8n-workflows" / "raindrop-to-inbox.json"
        flow = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(flow["connections"]["Process (SSH)"]["main"][0][0]["node"], "Build Telegram message")
        self.assertEqual(flow["connections"]["Build Telegram message"]["main"][0][0]["node"], "Send to Telegram")
        self.assertEqual(flow["connections"]["Collections"]["main"][0][0]["node"], "Get bookmarks")
        code = [n for n in flow["nodes"] if n["name"] == "Collections"][0]["parameters"]["jsCode"]
        self.assertIn("'35117625'", code)
        self.assertIn("'33348091'", code)
        telegram = [n for n in flow["nodes"] if n["name"] == "Send to Telegram"][0]
        self.assertEqual(telegram["parameters"]["chatId"], "REPLACE_WITH_YOUR_TELEGRAM_CHAT_ID")


if __name__ == "__main__":
    unittest.main()
