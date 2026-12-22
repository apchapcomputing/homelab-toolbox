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
        self.note("A.md", "[[Template note]]")
        self.note("Templates/Template note.md", "[[A]]")
        self.note(".obsidian/ignored.md")
        self.note(".trash/old.md")
        notes, out, inc = self.graph(skip={"Templates"})
        self.assertEqual(notes, ["A.md"])
        # A skipped folder is not part of the graph, so its links connect nothing.
        self.assertEqual(vr.find_orphans(notes, out, inc), ["A.md"])


class PickAndShortlistTest(VaultCase):
    def pick(self, notes, folders, week, **kw):
        return vr.pick_note(notes, folders, week, **kw)[0]

    def test_pick_is_stable_per_week_and_inside_the_folders(self):
        for i in range(30):
            self.note("Resources/R%02d.md" % i)
            self.note("To Organize/T%02d.md" % i)
            self.note("Other/O%02d.md" % i)
        notes, _, _ = self.graph()
        folders = ["Resources", "To Organize"]
        picks = {w: self.pick(notes, folders, w) for w in ("2026-W01", "2026-W02", "2026-W03", "2026-W04")}
        for week, pick in picks.items():
            self.assertEqual(pick, self.pick(notes, folders, week))
            self.assertTrue(pick.startswith(("Resources/", "To Organize/")), pick)
        self.assertGreater(len(set(picks.values())), 1)

    def test_pick_with_nothing_in_the_folders(self):
        self.note("Other/A.md")
        notes, _, _ = self.graph()
        self.assertEqual(vr.pick_note(notes, ["Resources"], "2026-W01"), (None, False))
        self.assertEqual(vr.pick_note(notes, [], "2026-W01"), (None, False))

    def test_folder_prefix_must_be_a_whole_folder(self):
        self.note("Resources old/A.md")
        notes, _, _ = self.graph()
        self.assertIsNone(self.pick(notes, ["Resources"], "2026-W01"))

    def test_skip_patterns(self):
        skip = "SKILL.md,_*,*/skills/*,*/Templates*/*,Reading list.md".split(",")
        for path, skipped in [
            ("Resources/AI Tools/skills/populate-insight/SKILL.md", True),
            ("Resources/AI Tools/anything/skill.md", True),
            ("Resources/Deep/SKILL.md", True),
            ("Resources/Deep/skill.MD", True),
            ("Resources/Deep/SKILLS.md", False),
            ("Resources/AI Tools/0 Extras/Templates/Form.md", True),
            ("Resources/AI Tools/Templates old/Form.md", True),
            ("Resources/Craft/_creation_prompt.md", True),
            ("Resources/Craft/not_underscore_first.md", False),
            ("Resources/AI Tools/skills.md", False),
            ("skills/a.md", True),
            ("Resources/Reading list.md", True),
            ("Resources/My Reading list.md", False),
            ("Resources/Reference/Skills for life.md", False),
        ]:
            with self.subTest(path=path):
                self.assertEqual(vr.is_skipped(path, skip), skipped)
        self.assertFalse(vr.is_skipped("Resources/A.md", ["", "  "]))

    def test_skipped_notes_are_never_picked(self):
        self.note("Resources/Tools/skills/x/SKILL.md")
        self.note("Resources/Tools/AGENTS.md")
        self.note("Resources/Real note.md")
        notes, _, _ = self.graph()
        for week in ["2026-W%02d" % i for i in range(1, 40)]:
            self.assertEqual(self.pick(notes, ["Resources"], week, skip=["SKILL.md", "AGENTS.md"]), "Resources/Real note.md")
        self.assertIsNone(self.pick(notes[:0] + ["Resources/Tools/AGENTS.md"], ["Resources"], "2026-W01", skip=["AGENTS.md"]))

    def pick_counts(self, notes, **kw):
        counts = {n: 0 for n in notes}
        for i in range(2000):
            counts[self.pick(notes, ["Resources"], "w%d" % i, **kw)] += 1
        return counts

    def test_notes_with_no_links_are_favoured(self):
        self.note("Resources/Lonely.md")
        self.note("Resources/Hub.md", "[[Resources/Spoke]]")
        self.note("Resources/Spoke.md")
        notes, out, inc = self.graph()
        counts = self.pick_counts(notes, outgoing=out, incoming=inc)
        self.assertGreater(counts["Resources/Lonely.md"], 3 * counts["Resources/Hub.md"])
        self.assertGreater(counts["Resources/Lonely.md"], 3 * counts["Resources/Spoke.md"])
        self.assertGreater(counts["Resources/Hub.md"], 0)  # linked notes can still come up

    def test_new_notes_are_favoured(self):
        for n in ("Old", "New"):
            self.note("Resources/%s.md" % n)
        notes, out, inc = self.graph()
        now = 1_800_000_000
        added = {"Resources/Old.md": now - 400 * 86400, "Resources/New.md": now - 2 * 86400}
        counts = self.pick_counts(notes, outgoing=out, incoming=inc, added=added, now=now)
        self.assertGreater(counts["Resources/New.md"], 1.5 * counts["Resources/Old.md"])
        self.assertGreater(counts["Resources/Old.md"], 0)

    def git(self, *args):
        import subprocess
        subprocess.run(["git", "-C", str(self.vault.parent), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                       check=True, capture_output=True)

    def test_added_time_comes_from_git_and_not_from_file_dates(self):
        import os
        self.git("init", "-q")
        # The git repository is the folder above the vault, as on the Dell (/srv/vaults/.git).
        self.note("Resources/Old ünï.md", "x")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "one", "--date=2020-01-01T00:00:00")
        self.note("Resources/Later.md", "y")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "two", "--date=2026-01-01T00:00:00")
        self.note("Resources/Uncommitted.md", "z")
        os.utime(self.vault / "Resources" / "Old ünï.md")  # file dates say "now" for every note
        notes, _, _ = self.graph()
        added = vr.note_added_times(self.vault, notes)
        self.assertEqual(set(added), set(notes))
        self.assertLess(added["Resources/Old ünï.md"], added["Resources/Later.md"])
        self.assertAlmostEqual(added["Resources/Uncommitted.md"], (self.vault / "Resources" / "Uncommitted.md").stat().st_mtime, delta=1)
        self.assertGreater(added["Resources/Uncommitted.md"], added["Resources/Later.md"])

    def test_added_time_without_git(self):
        self.note("Resources/A.md")
        self.assertEqual(vr.git_added_times(self.vault), {})
        self.assertIn("Resources/A.md", vr.note_added_times(self.vault, ["Resources/A.md"]))

    def test_notes_picked_before_wait_until_everything_was_picked(self):
        for n in "ABC":
            self.note("Resources/%s.md" % n)
        notes, _, _ = self.graph()
        for i in range(50):
            self.assertEqual(self.pick(notes, ["Resources"], "w%d" % i, seen=["Resources/A.md", "Resources/B.md"]), "Resources/C.md")
        note, wrapped = vr.pick_note(notes, ["Resources"], "w", seen=list(notes))
        self.assertIn(note, notes)
        self.assertTrue(wrapped)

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

    def snapshot(self):
        return {str(p.relative_to(self.vault)): p.read_bytes() if p.is_file() else None
                for p in sorted(self.vault.rglob("*"))}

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
        self.assertIn("Note of the week: To Organize/Sourdough starter (links to 0 notes, linked from 0)", out)
        self.assertIn("Suggested links (by Claude):", out)
        self.assertIn("- Recipes/Sourdough bread: same starter", out)
        self.assertNotIn("Unlinked", out)

        # Claude gets no tools and an unrelated note stays out of what it sees.
        args = self.args_file.read_text().splitlines()
        self.assertEqual(args[args.index("--tools") + 1], "")
        self.assertIn("--restricted", args)
        self.assertEqual(args[args.index("--settings") + 1], "/etc/brain/x.json")
        prompt = self.prompt_file.read_text()
        self.assertIn("Feeding a sourdough starter", prompt)
        self.assertNotIn("Trams and tiles", prompt)

    def test_the_vault_is_left_exactly_as_it_was(self):
        before = self.snapshot()
        claude = self.fake_claude('{"links": [{"note": "Recipes/Sourdough bread.md", "reason": "r"}]}')
        self.assertEqual(self.run_main("--claude-bin", claude)[0], 0)
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual(self.snapshot(), before)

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

    def test_excluded_folders_are_never_suggested(self):
        self.note("Templates/Sourdough template.md", "---\ntags: [baking]\n---\nsourdough starter")
        claude = self.fake_claude('{"links": []}')
        self.assertEqual(self.run_main("--claude-bin", claude)[0], 0)
        self.assertIn("Templates/Sourdough template.md", self.prompt_file.read_text())
        self.assertEqual(self.run_main("--claude-bin", claude, "--exclude", "Templates")[0], 0)
        self.assertNotIn("Templates/Sourdough template.md", self.prompt_file.read_text())

    def test_no_notes_in_the_folders_is_an_error(self):
        code, out, err = self.run_main("--folders", "Nowhere")
        self.assertEqual(code, 3)
        self.assertIn("No notes to pick from in Nowhere.", out)
        self.assertIn("no notes to pick from", err)

    def test_only_tool_files_means_a_message_not_another_note(self):
        self.note("Resources/skills/a/SKILL.md", "tool")
        self.note("Resources/AGENTS.md", "tool")
        # "Hub.md" and the other notes outside the folders must not be picked instead.
        code, out, err = self.run_main("--folders", "Resources", "--pick-skip", "SKILL.md,AGENTS.md")
        self.assertEqual(code, 3)
        self.assertIn("No notes to pick from in Resources (tool files are skipped).", out)
        self.assertNotIn("Note of the week", out)

    def test_tool_files_are_skipped_in_a_run_but_still_suggested_as_links(self):
        self.note("Resources/skills/a/SKILL.md", "---\ntags: [baking]\n---\nsourdough starter checklist")
        claude = self.fake_claude('{"links": [{"note": "Resources/skills/a/SKILL.md", "reason": "same starter"}]}')
        for week in ("2026-W50", "2026-W51", "2026-W52"):
            code, out, err = self.run_main("--claude-bin", claude, "--pick-skip", "SKILL.md", "--week", week)
            self.assertEqual(code, 0, err)
            self.assertNotIn("Note of the week: Resources/skills", out)
        self.assertIn("Resources/skills/a/SKILL.md", self.prompt_file.read_text())
        self.assertIn("- Resources/skills/a/SKILL: same starter", out)


class StateTest(EndToEndTest.__bases__[0]):
    """Remembering past picks (--state)."""

    def setUp(self):
        super().setUp()
        for i in range(6):
            self.note("Resources/N%d.md" % i, "note %d" % i)
        self.state = Path(self.tmp.name) / "cache" / "state.json"

    def run_week(self, week):
        argv = ["--vault", str(self.vault), "--folders", "Resources", "--week", week, "--state", str(self.state)]
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(vr.main(argv), 0)
        return out.getvalue().split("Note of the week: ")[1].split(" (")[0] + ".md"

    def test_weeks_do_not_repeat_until_every_note_was_picked(self):
        picks = [self.run_week("2026-W%02d" % i) for i in range(1, 7)]
        self.assertEqual(sorted(picks), ["Resources/N%d.md" % i for i in range(6)])
        # All six were picked, so history restarts and a seventh week may pick any note again.
        self.assertIn(self.run_week("2026-W07"), picks)
        self.assertEqual(json.loads(self.state.read_text())["seen"], [json.loads(self.state.read_text())["pick"]])

    def test_same_week_keeps_the_note_and_does_not_use_up_another(self):
        first = self.run_week("2026-W10")
        self.assertEqual(self.run_week("2026-W10"), first)
        self.assertEqual(self.run_week("2026-W10"), first)
        self.assertEqual(json.loads(self.state.read_text())["seen"], [first])

    def test_unreadable_state_is_ignored(self):
        self.state.parent.mkdir(parents=True)
        self.state.write_text("{not json")
        self.run_week("2026-W10")
        self.assertEqual(json.loads(self.state.read_text())["week"], "2026-W10")

    def test_without_state_nothing_is_written(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(vr.main(["--vault", str(self.vault), "--folders", "Resources", "--week", "2026-W10"]), 0)
        self.assertFalse(self.state.exists())

    def test_the_state_file_is_outside_the_vault_and_the_vault_is_unchanged(self):
        before = {str(p.relative_to(self.vault)): p.read_bytes() for p in self.vault.rglob("*") if p.is_file()}
        self.run_week("2026-W10")
        after = {str(p.relative_to(self.vault)): p.read_bytes() for p in self.vault.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

    def test_missing_vault(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(vr.main(["--vault", str(self.vault / "missing")]), 2)


if __name__ == "__main__":
    unittest.main()
