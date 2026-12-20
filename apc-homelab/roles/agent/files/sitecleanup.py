#!/usr/bin/env python3
"""Tidies the plain text of a web page before it is saved into the vault.

Pages carry things that are not the article: "Share this" lists, "Related posts" and
"Discover more from ..." blocks, subscribe prompts, stray "-" bullets. This removes them with
fixed rules (no model), and only ever removes: the article's own sentences are never rewritten.

Input and output are a list of lines, as site_text() builds them. Standard library only.
"""
import re

SHARE_NAMES = {"print", "email", "x", "twitter", "facebook", "linkedin", "whatsapp", "reddit", "tumblr",
               "pinterest", "pocket", "telegram", "nextdoor", "mastodon", "bluesky", "threads", "copy link",
               "more", "like", "reblog", "share", "tweet", "flipboard", "sms", "skype"}

# A whole line that is only page furniture.
FURNITURE = re.compile(
    r"^(?:"
    r"\(\s*link\s*\)"                                         # (Link)
    r"|[-–—•·|*_=~.:]+"                                       # a stray bullet or rule
    r"|share(?: this)?[:\s]*|like this[:\s]*|like loading\.*|loading\.*"
    r"|subscribe to get the latest posts.*|subscribe to our newsletter.*|sign up for our newsletter.*"
    r"|enter your email.*|your email address.*|already a subscriber\??.*"
    r"|(?:skip|jump) to (?:main )?content"
    r"|advertisement|sponsored|sponsor a newsletter"
    r"|(?:read|view|leave|post) (?:more|comments?|a comment|a reply)"
    r"|click to (?:share|print|email).*|(?:opens?|open) in (?:a )?new (?:window|tab)"
    r")$", re.I)

# A heading that starts the page's closing furniture (related posts, sign-ups, comments, ...).
TAIL_HEADING = re.compile(
    r"^#{1,6}\s*(?:"
    r"share(?: this)?\b.*|like this\b.*|related\b.*|discover more\b.*|more from\b.*|more stories\b.*"
    r"|you (?:might|may|could) (?:also )?(?:like|enjoy).*|read next\b.*|keep reading\b.*|recommended\b.*"
    r"|leave (?:a )?(?:comment|reply)\b.*|(?:\d+\s+)?comments?\b.*|responses\b.*"
    r"|subscribe\b.*|sign up\b.*|join\b.*|talk to us\b.*|about the author\b.*|follow (?:us|me)\b.*"
    r"|popular (?:posts|stories)\b.*|latest (?:posts|stories)\b.*|newsletter\b.*"
    r")\s*:?\s*$", re.I)

TAIL_PART = 0.35   # a closing block only counts in the last 35% of the lines


def _is_share_line(line):
    return bool(re.search(r"\((?:opens?|open) in (?:a )?new (?:window|tab)\)\s*$", line, re.I))


def merge_bullets(lines):
    """`<li><p>text</p></li>` leaves a lone "-" above its text: join them."""
    out, pending = [], False
    for line in lines:
        if re.fullmatch(r"[-•·]", line):
            pending = True
            continue
        if pending and not line.startswith("#") and not line.startswith("- "):
            line = "- " + line
        pending = False
        out.append(line)
    return out


def drop_furniture(lines):
    out, after_share = [], False
    for line in lines:
        bare = re.sub(r"^[-•·*]\s+", "", line).strip()
        if _is_share_line(bare):                  # "Share on X (Opens in new window)"
            after_share = True
            continue
        if after_share and bare.lower() in SHARE_NAMES:   # the label repeated under it
            continue
        after_share = False
        if FURNITURE.match(bare):
            continue
        out.append(line)
    return out


def cut_tail(lines):
    """Drops everything from the first closing-block heading in the last part of the page.
    Never cuts if that would leave less than half of the text."""
    if not lines:
        return lines
    start = int(len(lines) * (1 - TAIL_PART))
    for i in range(start, len(lines)):
        if TAIL_HEADING.match(lines[i]):
            kept = lines[:i]
            if sum(len(x) for x in kept) * 2 >= sum(len(x) for x in lines):
                return kept
            return lines
    return lines


def clean(lines):
    """The article's lines without share lists, sign-up prompts, related-post blocks or stray bullets."""
    return cut_tail(drop_furniture(merge_bullets(list(lines))))
