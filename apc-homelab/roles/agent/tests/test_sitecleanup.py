"""Tests for tidying a web page's text before it is saved (sitecleanup.py, used by raindrop.py)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "files"))
import raindrop as rd  # noqa: E402
import sitecleanup as sc  # noqa: E402

PARAS = ["A real paragraph with enough words in it to be part of the article, number %d." % i for i in range(10)]

SHARE = ["### Share this:", "-", "Print (Opens in new window)", "Print", "-", "Email a link to a friend (Opens in new window)",
         "Email", "-", "Share on X (Opens in new window)", "X", "-", "Share on Facebook (Opens in new window)", "Facebook",
         "### Related Reading", "### Discover more from The Dewdrop", "Subscribe to get the latest posts sent to your email."]


class CleanTest(unittest.TestCase):
    def test_the_share_list_and_closing_blocks_go(self):
        out = sc.clean(PARAS + SHARE)
        self.assertEqual(out, PARAS)

    def test_a_lone_bullet_is_joined_to_its_text(self):
        out = sc.clean(["-", "first point", "-", "second point", "A paragraph."])
        self.assertEqual(out, ["- first point", "- second point", "A paragraph."])

    def test_stray_bullets_and_link_markers_go(self):
        self.assertEqual(sc.clean(["Text.", "(Link)", "Link", "***", "More text."]), ["Text.", "Link", "More text."])

    def test_the_article_itself_is_not_touched(self):
        lines = ["## Heading", "Share your thoughts with me, said the author. Print is not dead.", "- Email me", "X marks the spot."]
        self.assertEqual(sc.clean(lines), lines)

    def test_a_related_heading_early_in_the_page_is_kept(self):
        lines = ["## Related work", "It matters.", ] + PARAS
        self.assertEqual(sc.clean(lines), lines)

    def test_a_late_comments_block_goes_but_never_most_of_the_page(self):
        self.assertEqual(sc.clean(PARAS + ["### 12 Comments", "Someone said something."]), PARAS)
        short = ["### Comments", "x"] + PARAS[:1]     # the heading is early: nothing is cut
        self.assertEqual(sc.clean(short), short)

    def test_only_removes(self):
        lines = PARAS + SHARE
        out = sc.clean(lines)
        self.assertTrue(all(x in lines for x in out))

    def test_empty(self):
        self.assertEqual(sc.clean([]), [])


class SiteTextUsesItTest(unittest.TestCase):
    def test_a_real_looking_page(self):
        body = "".join("<p>%s</p>" % p for p in PARAS)
        page = ("<html><body><article><h1>Title</h1>%s<h3>Share this:</h3><ul>"
                "<li><a>Print (Opens in new window)</a><span>Print</span></li>"
                "<li><a>Share on X (Opens in new window)</a><span>X</span></li></ul>"
                "<h3>Related Reading</h3></article></body></html>" % body)
        text = rd.site_text(page)
        self.assertIn("number 9.", text)
        for junk in ("Share this", "Opens in new window", "Related Reading"):
            self.assertNotIn(junk, text)
        self.assertNotRegex(text, r"(?m)^-$")

    def test_apostrophes_are_straight_even_from_entities(self):
        page = "<html><body><article>%s<p>It&rsquo;s ‘quoted’ and don’t.</p></article></body></html>" % "".join("<p>%s</p>" % p for p in PARAS)
        text = rd.site_text(page)
        self.assertIn("It's 'quoted' and don't.", text)
        self.assertNotRegex(text, "[‘’]")


if __name__ == "__main__":
    unittest.main()
