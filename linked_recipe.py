"""The creator's written recipe, linked from a video's description.

Many cooks put exact amounts on their own site and say them only roughly in
the video. When the description links such a page, the video pipeline fetches
it and gives its Schema.org recipe to Chef next to the transcript.

Precedence (see chef.build_recipe_user_payload): the written recipe's
ingredient amounts win over amounts from the transcript or on-screen text.
The video stays the recipe's source (``url``) and attribution; the page is
only recorded in ``isBasedOn``, and the library shows it as the recipe's
"Based on" link (``linkedRecipe``, see kitchen/recipes.py schema_based_on).

Outbound fetch rules:
- at most one link per video: the best-ranked candidate, and no second try
  when it fails;
- candidates are http(s) links from the first 8 KiB of the description that
  pass url_safety's shape checks; social networks, video sites, link
  shorteners, link-in-bio pages, shops and affiliate links are skipped;
- a candidate needs a recipe cue (in its URL, or on its line of the
  description) to be fetched at all;
- the fetch goes through web_recipe_fetcher (url_safety.safe_get: public IPs
  only, DNS pinned, every redirect re-checked) with a 10 s timeout and a
  2 MiB body cap;
- the page counts only when it has a JSON-LD Recipe with ingredients; what
  Chef sees from it is trimmed to fixed limits.
Any failure is logged and the video is imported as before.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, unquote, urlparse

from helpers import setup_logger
from url_safety import iter_text_urls
from web_recipe_fetcher import fetch_web_recipe

logger = setup_logger(__name__)

FETCH_TIMEOUT = 10
MAX_PAGE_BYTES = 2 * 1024 * 1024
_MAX_INGREDIENTS = 80
_MAX_STEPS = 40
_MAX_DEPTH = 8
_MAX_LINE = 300
_MAX_STEP = 600

# Hosts (and their subdomains) that never hold the creator's written recipe.
SKIP_HOSTS = frozenset({
    # social and video
    "instagram.com", "tiktok.com", "facebook.com", "fb.com", "fb.me", "fb.watch", "youtube.com",
    "youtu.be", "twitter.com", "x.com", "threads.net", "pinterest.com", "pin.it", "snapchat.com",
    "linkedin.com", "reddit.com", "whatsapp.com", "wa.me", "t.me", "telegram.me", "discord.gg",
    "discord.com", "twitch.tv", "vimeo.com", "dailymotion.com", "spotify.com", "podcasts.apple.com",
    "patreon.com", "substack.com", "onlyfans.com",
    # link shorteners and link-in-bio pages
    "bit.ly", "tinyurl.com", "goo.gl", "ow.ly", "buff.ly", "rebrand.ly", "cutt.ly", "is.gd",
    "shorturl.at", "lnkd.in", "t.co", "tiny.cc", "rb.gy", "linktr.ee", "beacons.ai", "bio.link",
    "linkin.bio", "campsite.bio", "lnk.bio", "hoo.be", "stan.store", "msha.ke",
    # shops, affiliate and payment
    "amazon.com", "amazon.co.uk", "amazon.de", "amazon.fr", "amazon.ca", "amazon.it", "amazon.es",
    "amzn.to", "amzn.eu", "a.co", "geni.us", "ebay.com", "etsy.com", "aliexpress.com", "walmart.com",
    "target.com", "rstyle.me", "shopstyle.com", "liketoknow.it", "shopltk.com", "howl.me", "kit.co",
    "shareasale.com", "awin1.com", "skimresources.com", "go.skimresources.com", "prf.hn",
    "click.linksynergy.com", "anrdoezrs.net", "jdoqocy.com", "tkqlhce.com", "dpbolvw.net",
    "paypal.com", "paypal.me", "venmo.com", "ko-fi.com", "buymeacoffee.com", "gofundme.com",
    "cash.app", "apps.apple.com", "play.google.com",
})
_AFFILIATE_PARAMS = frozenset({"tag", "aff", "aff_id", "affid", "affiliate", "affiliate_id", "irclickid"})
_AFFILIATE_PATH = re.compile(r"/(?:go|aff|affiliate|out|shop)/", re.IGNORECASE)
_RECIPE_IN_URL = re.compile(r"recipe|recette|receta|rezept|ricetta|receita|מתכון", re.IGNORECASE)
_RECIPE_CUE = re.compile(
    r"recipe|ingredients|written|printable|recette|receta|rezept|ricetta|receita|מתכון|מצרכים|רכיבים",
    re.IGNORECASE,
)


def _host(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _skipped(url: str) -> bool:
    host = _host(url)
    parts = host.split(".")
    if any(".".join(parts[i:]) in SKIP_HOSTS for i in range(len(parts) - 1)):
        return True
    parsed = urlparse(url)
    if any(k.lower() in _AFFILIATE_PARAMS for k, _ in parse_qsl(parsed.query)):
        return True
    return bool(_AFFILIATE_PATH.search(parsed.path))


def _line_around(text: str, start: int, url: str) -> str:
    """The link's line without the link; the line above too when the link
    stands alone ("Full recipe:" then the link on the next line)."""
    begin = text.rfind("\n", 0, start) + 1
    end = text.find("\n", start)
    line = text[begin:end if end >= 0 else len(text)].replace(url, " ")
    if begin > 0 and not re.search(r"\w", line):
        prev_begin = text.rfind("\n", 0, begin - 1) + 1
        line = text[prev_begin:begin] + line
    return line


def candidate_links(description: str | None) -> list[str]:
    """Links worth fetching, best first. Only these may be fetched."""
    scored: list[tuple[int, int, str]] = []
    seen: set[str] = set()
    for position, (url, start) in enumerate(iter_text_urls(description)):
        if url in seen or _skipped(url):
            continue
        seen.add(url)
        parsed = urlparse(url)
        score = 0
        if _RECIPE_IN_URL.search(unquote(parsed.path + "?" + parsed.query)):
            score += 3
        if _RECIPE_CUE.search(_line_around(description, start, url)):
            score += 2
        score += 1 if parsed.path.strip("/") else -1
        if score >= 2:
            scored.append((-score, position, url))
    return [url for _, _, url in sorted(scored)]


def _text(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _steps(value) -> list[str]:
    out: list[str] = []

    def walk(node, depth: int = 0) -> None:
        # A page controls this shape: bound the depth as well as the count.
        if len(out) >= _MAX_STEPS or depth > _MAX_DEPTH:
            return
        if isinstance(node, str):
            if node.strip():
                out.append(_text(node, _MAX_STEP))
        elif isinstance(node, list):
            for item in node:
                walk(item, depth + 1)
        elif isinstance(node, dict):
            if node.get("itemListElement"):
                walk(node["itemListElement"], depth + 1)
            elif node.get("text") or node.get("name"):
                out.append(_text(node.get("text") or node.get("name"), _MAX_STEP))

    walk(value)
    return out


def summarize(structured: dict, url: str) -> dict | None:
    """What Chef sees of a page's Schema.org recipe, or None without ingredients."""
    lines = structured.get("recipeIngredient") or structured.get("ingredients") or []
    if isinstance(lines, str):
        lines = [lines]
    ingredients = [_text(line, _MAX_LINE) for line in lines if isinstance(line, str) and line.strip()]
    if not ingredients:
        return None
    return {
        "url": url,
        "name": _text(structured.get("name"), 200),
        "recipeYield": _text(structured.get("recipeYield"), 100),
        "recipeIngredient": ingredients[:_MAX_INGREDIENTS],
        "recipeInstructions": _steps(structured.get("recipeInstructions")),
    }


def find_linked_recipe(description: str | None, *, fetch=fetch_web_recipe) -> dict | None:
    """Fetch the best-ranked linked page once; its recipe summary, or None.

    Optional enrichment: nothing here may fail the video import, so a
    malformed link or page yields None.
    """
    try:
        return _find_linked_recipe(description, fetch)
    except Exception as exc:  # noqa: BLE001 - see the docstring
        logger.info("[LinkedRecipe] not used: %s", type(exc).__name__)
        return None


def _find_linked_recipe(description: str | None, fetch) -> dict | None:
    candidates = candidate_links(description)
    if not candidates:
        return None
    url = candidates[0]
    try:
        page = fetch(url, timeout=FETCH_TIMEOUT, max_bytes=MAX_PAGE_BYTES)
    except Exception as exc:
        logger.info("[LinkedRecipe] %s not used: %s", _host(url), exc)
        return None
    structured = page.get("structured") if isinstance(page, dict) else None
    summary = summarize(structured, url) if isinstance(structured, dict) else None
    if summary:
        logger.info("[LinkedRecipe] using the written recipe on %s (%d ingredients)",
                    _host(url), len(summary["recipeIngredient"]))
    else:
        logger.info("[LinkedRecipe] %s has no recipe with ingredients", _host(url))
    return summary
