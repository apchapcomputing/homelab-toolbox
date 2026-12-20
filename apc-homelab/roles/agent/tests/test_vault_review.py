"""Tests for the weekly vault review (files/vault_review.py).

Run:  python3 -m unittest discover -s apc-homelab/roles/agent/tests
"""
import contextlib
import importlib.util
import io
import json
import stat
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "files" / "vault_review.py"
spec = importlib.util.spec_from_file_location("vault_review", SCRIPT)
vr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vr)


class VaultCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.vault = Path(self.tmp.name) / "make"
        self.vault.mkdir()

    def note(self, rel, text=""):
        path = self.vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return rel

    def graph(self, skip=()):
        notes = vr.list_notes(self.vault, set(skip))
        out, inc = vr.build_graph(self.vault, notes)
        return notes, out, inc


class LinkGraphTest(VaultCase):
    def test_wikilink_forms_all_count(self):
        self.note("A.md", "see [[B]], [[C|alias]], [[D#Heading]], [[E^block]] and ![[F]]")
        for name in "BCDEF":
            self.note(name + ".md")
        notes, out, inc = self.graph()
        self.assertEqual(out["A.md"], {"B.md", "C.md", "D.md", "E.md", "F.md"})
        self.assertEqual(vr.find_orphans(notes, out, inc), [])

    def test_resolves_by_name_anywhere_and_by_path(self):
        self.note("Index.md", "[[Deep Note]] and [[Resources/Topic/Path Note]] and [[Topic/Path Note]]")
        self.note("Resources/Topic/Deep Note.md")
        self.note("Resources/Topic/Path Note.md")
        notes, out, inc = self.graph()
        self.assertEqual(out["Index.md"], {"Resources/Topic/Deep Note.md", "Resources/Topic/Path Note.md"})

    def test_matching_ignores_case_and_md_suffix(self):
        self.note("A.md", "[[b note.md]]")
        self.note("B Note.md")
        _, out, _ = self.graph()
        self.assertEqual(out["A.md"], {"B Note.md"})

    def test_markdown_links_relative_and_encoded(self):
        self.note("Folder/A.md", "[x](B.md) [y](../Top%20Note.md#sec) [web](https://example.com/Z.md) [m](mailto:a@b.md)")
        self.note("Folder/B.md")
        self.note("Top Note.md")
        self.note("Z.md")
        _, out, _ = self.graph()
        self.assertEqual(out["Folder/A.md"], {"Folder/B.md", "Top Note.md"})

    def test_links_in_code_do_not_count(self):
        self.note("A.md", "`[[B]]`\n```\n[[C]]\n```\n~~~\n[[D]]\n~~~\n")
        for name in "BCD":
            self.note(name + ".md")
        notes, out, inc = self.graph()
        self.assertEqual(out["A.md"], set())
        self.assertEqual(vr.find_orphans(notes, out, inc), ["A.md", "B.md", "C.md", "D.md"])

    def test_orphan_means_no_incoming_and_no_outgoing(self):
        self.note("Hub.md", "[[Leaf]]")
        self.note("Leaf.md")
        self.note("Pointer.md", "[[Hub]]")
        self.note("Alone.md", "no links here")
        self.note("Broken.md", "[[Does Not Exist]]")
        self.note("Self.md", "[[Self]]")
        notes, out, inc = self.graph()
        # A link to a missing note and a link to itself do not connect a note to the vault.
        self.assertEqual(vr.find_orphans(notes, out, inc), ["Alone.md", "Broken.md", "Self.md"])

    def test_same_name_twice_counts_for_both(self):
        self.note("A.md", "[[Twin]]")
        self.note("One/Twin.md")
        self.note("Two/Twin.md")
        notes, out, inc = self.graph()
        self.assertEqual(vr.find_orphans(notes, out, inc), [])

    def test_hidden_folders_and_skipped_folders_are_ignored(self):
        self.note("A.md", "[[Report]]")
        self.note("Reviews/2026-W01 vault review.md", "[[A]]")
        self.note("Reviews/Report.md")
        self.note(".obsidian/ignored.md")
        self.note(".trash/old.md")
        self.note("Templates/T.md")
        notes, out, inc = self.graph(skip={"Reviews", "Templates"})
        self.assertEqual(notes, ["A.md"])
        # The report folder is not part of the graph, so reports never hide an unlinked note.
        self.assertEqual(vr.find_orphans(notes, out, inc), ["A.md"])


class PickAndShortlistTest(VaultCase):
    def test_pick_is_stable_per_week_and_inside_the_folders(self):
        for i in range(30):
            self.note("Resources/R%02d.md" % i)
            self.note("To Organize/T%02d.md" % i)
            self.note("Other/O%02d.md" % i)
        notes, _, _ = self.graph()
        folders = ["Resources", "To Organize"]
        picks = {w: vr.pick_note(notes, folders, w) for w in ("2026-W01", "2026-W02", "2026-W03", "2026-W04")}
        for week, pick in picks.items():
            self.assertEqual(pick, vr.pick_note(notes, folders, week))
            self.assertTrue(pick.startswith(("Resources/", "To Organize/")), pick)
        self.assertGreater(len(set(picks.values())), 1)

    def test_pick_with_nothing_in_the_folders(self):
        self.note("Other/A.md")
        notes, _, _ = self.graph()
        self.assertIsNone(vr.pick_note(notes, ["Resources"], "2026-W01"))
        self.assertIsNone(vr.pick_note(notes, [], "2026-W01"))

    def test_folder_prefix_must_be_a_whole_folder(self):
        self.note("Resources old/A.md")
        notes, _, _ = self.graph()
        self.assertIsNone(vr.pick_note(notes, ["Resources"], "2026-W01"))

    def test_tags_from_frontmatter_and_body(self):
        text = "---\ntags: [Garden, soil]\n---\nbody #compost and a url page#section and `#code`"
        self.assertEqual(vr.tags_of(text), {"garden", "soil", "compost"})
        self.assertEqual(vr.tags_of("---\ntags:\n  - a\n  - \"#b\"\nother: 1\n---\n"), {"a", "b"})
        self.assertEqual(vr.tags_of("---\ntag: one, two\n---\n"), {"one", "two"})

    def test_shortlist_ranks_shared_tags_and_words_and_skips_linked_notes(self):
        chosen = self.note("To Organize/Sourdough starter.md",
                           "---\ntags: [baking]\n---\nFeeding a sourdough starter with flour and water.")
        self.note("Recipes/Sourdough bread.md", "---\ntags: [baking]\n---\nBread from the starter.")
        self.note("Recipes/Flour notes.md", "Which flour feeds a starter best.")
        self.note("Recipes/Already linked.md", "---\ntags: [baking]\n---\nsourdough starter")
        self.note("Travel/Lisbon.md", "Trams and tiles.")
        notes, _, _ = self.graph()
        found = vr.shortlist(self.vault, chosen, notes, linked={"Recipes/Already linked.md"})
        paths = [c["path"] for c in found]
        self.assertEqual(paths[0], "Recipes/Sourdough bread.md")
        self.assertIn("Recipes/Flour notes.md", paths)
        self.assertNotIn("Recipes/Already linked.md", paths)
        self.assertNotIn("Travel/Lisbon.md", paths)
        self.assertNotIn(chosen, paths)

    def test_shortlist_is_capped(self):
        chosen = self.note("To Organize/Topic.md", "topic")
        for i in range(60):
            self.note("Other/Topic %d.md" % i, "topic")
        notes, _, _ = self.graph()
        self.assertEqual(len(vr.shortlist(self.vault, chosen, notes, set())), vr.SHORTLIST_SIZE)


class SuggestionParsingTest(unittest.TestCase):
    allowed = ["Recipes/Bread.md", "Garden/Soil.md"]

    def test_keeps_only_paths_from_the_shortlist(self):
        answer = ('Here you go:\n```json\n{"links": ['
                  '{"note": "Recipes/Bread", "reason": "same starter"},'
                  '{"note": "garden/soil.md", "reason": "  water\\n  ratio "},'
                  '{"note": "Invented/Note.md", "reason": "made up"},'
                  '{"note": "Recipes/Bread.md", "reason": "duplicate"},'
                  '"junk"]}\n```')
        got = vr.parse_suggestions(answer, self.allowed)
        self.assertEqual(got, [
            {"path": "Recipes/Bread.md", "reason": "same starter"},
            {"path": "Garden/Soil.md", "reason": "water ratio"},
        ])

    def test_empty_answer_versus_unusable_answer(self):
        self.assertEqual(vr.parse_suggestions('{"links": []}', self.allowed), [])
        for bad in [None, "", "no json here", "{broken", '{"links": "x"}', "[1, 2]"]:
            self.assertIsNone(vr.parse_suggestions(bad, self.allowed), bad)

    def test_limit(self):
        allowed = ["N%d.md" % i for i in range(9)]
        answer = json.dumps({"links": [{"note": a, "reason": "r"} for a in allowed]})
        self.assertEqual(len(vr.parse_suggestions(answer, allowed)), vr.MAX_SUGGESTIONS)


class EndToEndTest(VaultCase):
    def setUp(self):
        super().setUp()
        self.note("To Organize/Sourdough starter.md", "---\ntags: [baking]\n---\nFeeding a sourdough starter.")
        self.note("Recipes/Sourdough bread.md", "---\ntags: [baking]\n---\nBread from the starter.")
        self.note("Travel/Lisbon.md", "Trams and tiles.")
        self.note("Hub.md", "[[Travel/Lisbon]]")
        self.bin = Path(self.tmp.name)
        self.args_file = self.bin / "claude-args.txt"
        self.prompt_file = self.bin / "claude-prompt.txt"

    def fake_claude(self, reply, exit_code=0):
        script = self.bin / "claude"
        reply_file = self.bin / "reply.txt"
        reply_file.write_text(reply)
        script.write_text(
            '#!/usr/bin/env bash\nprintf "%s\\n" "$@" > "' + str(self.args_file) + '"\n'
            'cat > "' + str(self.prompt_file) + '"\n'
            'cat "' + str(reply_file) + '"\nexit ' + str(exit_code) + "\n"
        )
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
        return str(script)

    def run_main(self, *extra):
        argv = ["--vault", str(self.vault), "--folders", "Resources,To Organize", "--week", "2026-W52", *extra]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = vr.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_full_run_with_claude(self):
        claude = self.fake_claude('{"links": [{"note": "Recipes/Sourdough bread.md", "reason": "same starter"}]}')
        code, out, err = self.run_main("--claude-bin", claude, "--settings", "/etc/brain/x.json")
        self.assertEqual(code, 0, err)
        self.assertIn("Vault review 2026-W52", out)
        self.assertIn("Note of the week: To Organize/Sourdough starter", out)
        self.assertIn("by Claude", out)
        self.assertIn("- Recipes/Sourdough bread: same starter", out)
        self.assertIn("Unlinked notes: 2 of 4", out)
        self.assertIn("Full report: Reviews/2026-W52 vault review.md", out)

        report = (self.vault / "Reviews" / "2026-W52 vault review.md").read_text()
        self.assertIn("type: vault-review", report)
        self.assertIn("[[To Organize/Sourdough starter]] (links to 0 notes, linked from 0)", report)
        self.assertIn("- [[Recipes/Sourdough bread]]: same starter", report)

        # Claude gets no tools and an unrelated note stays out of what it sees.
        args = self.args_file.read_text().splitlines()
        self.assertEqual(args[args.index("--tools") + 1], "")
        self.assertIn("--restricted", args)
        self.assertEqual(args[args.index("--settings") + 1], "/etc/brain/x.json")
        prompt = self.prompt_file.read_text()
        self.assertIn("Feeding a sourdough starter", prompt)
        self.assertNotIn("Trams and tiles", prompt)

    def test_the_report_does_not_hide_unlinked_notes_next_week(self):
        claude = self.fake_claude('{"links": [{"note": "Recipes/Sourdough bread.md", "reason": "r"}]}')
        self.run_main("--claude-bin", claude)
        code, out, _ = self.run_main("--claude-bin", claude)
        self.assertEqual(code, 0)
        self.assertIn("Unlinked notes: 2 of 4", out)

    def test_falls_back_to_keywords_when_claude_fails(self):
        claude = self.fake_claude("", exit_code=1)
        code, out, err = self.run_main("--claude-bin", claude)
        self.assertEqual(code, 0)
        self.assertIn("keyword match only", out)
        self.assertIn("- Recipes/Sourdough bread", out)
        self.assertIn("no usable answer from Claude", err)

    def test_falls_back_when_claude_is_not_configured_or_missing(self):
        for claude in ["", str(self.bin / "does-not-exist")]:
            with self.subTest(claude=claude):
                code, out, _ = self.run_main("--claude-bin", claude)
                self.assertEqual(code, 0)
                self.assertIn("keyword match only", out)

    def test_dry_run_writes_nothing(self):
        code, out, _ = self.run_main("--dry-run")
        self.assertEqual(code, 0)
        self.assertNotIn("Full report", out)
        self.assertFalse((self.vault / "Reviews").exists())

    def test_no_notes_in_the_folders_is_an_error(self):
        code, out, err = self.run_main("--folders", "Nowhere")
        self.assertEqual(code, 3)
        self.assertIn("No notes found in Nowhere", out)
        self.assertIn("no notes found", err)

    def test_bad_arguments(self):
        for extra in (["--out-dir", "../x"], ["--out-dir", "a/b"], ["--out-dir", ""]):
            with self.subTest(extra=extra):
                code, _, _ = self.run_main(*extra)
                self.assertEqual(code, 2)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(vr.main(["--vault", str(self.vault / "missing")]), 2)


if __name__ == "__main__":
    unittest.main()
