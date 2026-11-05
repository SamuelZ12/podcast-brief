"""shows.yaml loading/saving and Exa showId resolution."""

from __future__ import annotations

import difflib
import sys
from pathlib import Path

import yaml

from .exa import Exa
from .parse import SHOW_URL_RE, ExaError, normalize_title, parse_search_results, parse_show_page

MIN_MATCH = 0.6


def load_shows(path: Path) -> list[dict]:
    data = yaml.safe_load(path.read_text()) or {}
    shows = data.get("shows") or []
    for s in shows:
        if not s.get("name"):
            raise ValueError(f"{path}: every show needs a name: {s!r}")
    return shows


KEY_ORDER = ("name", "exa_id", "exa_title", "hint", "rss", "youtube", "tags")


def save_shows(path: Path, shows: list[dict]) -> None:
    header = "# Shows to scan. exa_id is filled by `podcast-brief resolve`; rss/youtube are optional fallbacks.\n"
    ordered = [{k: s[k] for k in (*KEY_ORDER, *sorted(s.keys() - set(KEY_ORDER))) if k in s} for s in shows]
    tmp = path.with_suffix(".tmp")
    tmp.write_text(header + yaml.safe_dump({"shows": ordered}, sort_keys=False, allow_unicode=True,
                                           width=200, default_flow_style=None))
    tmp.replace(path)


def match_score(name: str, title: str) -> float:
    """How well an Exa show title matches a configured show name (0..1).
    Exa titles often add a tagline ("Lenny's Podcast: Product | Growth | Career"), so a title that
    starts with every word of the name scores high."""
    n, t = normalize_title(name), normalize_title(title)
    if not n or not t:
        return 0.0
    ratio = difflib.SequenceMatcher(None, n, t).ratio()
    if t == n:
        return 1.0
    if t.startswith(n + " ") or n.startswith(t + " "):
        return 0.9 + 0.09 * ratio
    if set(n.split()) <= set(t.split()):
        return 0.7 + 0.1 * ratio
    return ratio


def resolve_show(exa: Exa, name: str, hint: str = "") -> tuple[str, str, float] | None:
    """Return (show_id, exa_title, score) for the best matching Exa show, or None."""
    query = f"site:exa.ai/library/podcast {name} {hint}".strip()
    text = exa.search(query, f"The podcast show page for '{name}' on exa.ai/library/podcast", 10)
    titles: dict[str, str | None] = {}
    for title, url in parse_search_results(text):
        m = SHOW_URL_RE.fullmatch(url.rstrip("/"))
        if not m:
            continue
        if m[2] is None:
            titles[m[1]] = title
        else:
            titles.setdefault(m[1], None)
    best = None
    for i, (show_id, title) in enumerate(titles.items()):
        if title is None:
            if i >= 3:  # episode-only hits further down rarely matter; skip the extra fetch
                continue
            try:
                title = parse_show_page(exa.fetch(f"https://exa.ai/library/podcast/{show_id}", 4000)).title
            except ExaError as e:
                print(f"resolve: {show_id}: {e}", file=sys.stderr)
                continue
        score = match_score(name, title)
        if best is None or score > best[2]:
            best = (show_id, title, score)
    return best if best and best[2] >= MIN_MATCH else None
