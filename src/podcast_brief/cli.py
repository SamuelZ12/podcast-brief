"""podcast-brief CLI: `fetch` new transcripts, `resolve` Exa show ids."""

from __future__ import annotations

import argparse
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .exa import Exa, MissingKey
from .parse import ExaError
from .pipeline import Run, default_cutoff
from .shows import load_shows, resolve_show, save_shows


def parse_since(value: str, now: datetime) -> datetime:
    """'72h', '3d', '90m' (relative to now) or an ISO date/datetime."""
    m = re.fullmatch(r"(\d+)\s*([mhd])", value.strip())
    if m:
        unit = {"m": "minutes", "h": "hours", "d": "days"}[m[2]]
        return now - timedelta(**{unit: int(m[1])})
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"bad --since {value!r}: use 72h, 3d, 90m or 2026-11-01") from None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def keep_days(value: str) -> int:
    if not value.isdigit() or int(value) > 3650:
        raise argparse.ArgumentTypeError(f"bad --keep-days {value!r}: use a whole number of days from 0 to 3650")
    return int(value)


def select(shows: list[dict], wanted: list[str] | None) -> list[dict]:
    if not wanted:
        return shows
    keys = {w.lower() for w in wanted}
    picked = [s for s in shows if s["name"].lower() in keys or (s.get("exa_id") or "") in keys]
    missing = keys - {s["name"].lower() for s in picked} - {s.get("exa_id") for s in picked}
    if missing:
        sys.exit(f"unknown show(s): {', '.join(sorted(missing))}")
    return picked


def read_shows(path: Path) -> list[dict]:
    if not path.exists():
        sys.exit(f"no shows file at {path}: copy shows.example.yaml (in the repo) there and edit it")
    return load_shows(path)


def cmd_fetch(args) -> int:
    root = Path(args.root).resolve()
    shows = select(read_shows(Path(args.shows or root / "shows.yaml")), args.show)
    if args.limit:
        shows = shows[: args.limit]
    run = Run(root=root, exa=Exa(), use_fallbacks=not args.no_fallback)
    cutoff = (parse_since(args.since, run.now) if args.since
              else default_cutoff(run.state.last_run, run.state.window_start, run.now))
    print(f"cutoff {cutoff.isoformat(timespec='seconds')}, {len(shows)} shows", file=sys.stderr)
    manifest = run.run(shows, cutoff)
    try:
        manifest["pruned"] = run.prune(args.keep_days) if args.keep_days else 0
    except OSError as e:  # the manifest must still be written: its episodes are already marked seen
        manifest["pruned"] = 0
        print(f"could not delete old transcripts: {e}", file=sys.stderr)
    path = run.write_manifest(manifest)
    print(f"found {manifest['episodes_found']} new, saved {len(manifest['new'])}, "
          f"truncated {len(manifest['truncated'])}, failed {len(manifest['failures'])}, "
          f"show failures {len(manifest['show_failures'])}"
          + (f", deleted {manifest['pruned']} older than {args.keep_days} days" if manifest["pruned"] else "")
          + (f", ABORTED ({manifest['aborted']})" if manifest["aborted"] else ""))
    print(path)
    return 1 if manifest["aborted"] else 0


def cmd_resolve(args) -> int:
    path = Path(args.shows)
    shows = read_shows(path)
    targets = select(shows, args.names) if args.names else shows
    exa, unresolved = Exa(), []
    for show in targets:
        if show.get("exa_id") and not args.force:
            continue
        try:
            hit = resolve_show(exa, show["name"], show.get("hint", ""))
        except ExaError as e:
            print(f"{show['name']}: {e}", file=sys.stderr)
            hit = None
        if hit:
            show["exa_id"], show["exa_title"] = hit[0], hit[1]
            print(f"{show['name']}: {hit[0]} ({hit[1]}, score {hit[2]:.2f})")
        else:
            unresolved.append(show["name"])
            print(f"{show['name']}: NOT FOUND")
        save_shows(path, shows)  # after each show, so an interrupted resolve keeps its progress
    if unresolved:
        print(f"unresolved: {', '.join(unresolved)}", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="podcast-brief", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fetch", help="fetch transcripts of new episodes")
    f.add_argument("--since", help="cutoff: 72h, 3d, 90m or ISO date (default: 7 days before the last run, else last 48h)")
    f.add_argument("--root", default=".", help="directory holding shows.yaml, data/ and state/ (default: .)")
    f.add_argument("--shows", help="shows file (default: ROOT/shows.yaml)")
    f.add_argument("--show", action="append", help="only this show (name or exa_id); repeatable")
    f.add_argument("--limit", type=int, help="only the first N shows")
    f.add_argument("--no-fallback", action="store_true", help="Exa only: skip YouTube and local transcription")
    f.add_argument("--keep-days", type=keep_days, default=7,
                   help="delete transcripts saved more than N days ago (default: 7; 0 keeps them all)")
    f.set_defaults(func=cmd_fetch)

    r = sub.add_parser("resolve", help="find Exa show ids for shows.yaml entries and write them back")
    r.add_argument("names", nargs="*", help="only these shows (default: all without exa_id)")
    r.add_argument("--shows", default="shows.yaml")
    r.add_argument("--force", action="store_true", help="re-resolve shows that already have an exa_id")
    r.set_defaults(func=cmd_resolve)

    args = p.parse_args(argv)
    try:
        return args.func(args)
    except MissingKey as e:
        print(f"podcast-brief: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
