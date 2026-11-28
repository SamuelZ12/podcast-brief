# podcast-brief

Your agent reads every new episode of the podcasts you follow and tells you what matters to you.

It has two parts:

- **`podcast-brief fetch`**, a CLI that finds new episodes of the shows in `shows.yaml`, saves their full transcripts to disk in one format, and records what it has processed. It makes no LLM calls and does no scheduling.
- **A [skill](skills/podcast-brief/SKILL.md)** your coding agent follows to turn those transcripts into the brief: notes on each episode against your interests, then the strongest findings across all of them, each attributed to the speaker who said it.

A brief looks like this (an invented episode):

```markdown
**Pricing is the cheapest growth lever you are ignoring** (The Example Show, "How we tripled revenue without new users", https://exa.ai/library/podcast/abc123def45/episode/xyz987uvw65)
- Sam Guest: moving from per-seat to usage pricing raised revenue per account 2.8x in two quarters, with churn flat at 3%.
- Sam Guest: they tested 4 price points on 600 new signups before touching existing customers.

Also new: 6 other episodes, one line each.
Problems: 1 transcript truncated; 1 episode had no transcript and will be retried.
```

## Setup

Requirements: [uv](https://docs.astral.sh/uv/) (it downloads the Python version pinned in `.python-version` on first run) and an [Exa](https://exa.ai) API key (create one in the [Exa dashboard](https://dashboard.exa.ai)). Optional fallbacks, used only when Exa has no complete transcript: [`yt-dlp`](https://github.com/yt-dlp/yt-dlp) for YouTube captions, and [vidscribe](https://github.com/SamuelZ12/vidscribe) for local transcription (Apple Silicon). Without them, those fallbacks are skipped and reported in the manifest.

```bash
git clone https://github.com/SamuelZ12/podcast-brief.git && cd podcast-brief
echo 'EXA_API_KEY=<your key>' > .env       # gitignored
cp shows.example.yaml shows.yaml           # gitignored; edit to taste
uv run --env-file .env podcast-brief resolve   # find Exa ids for new shows
uv run --env-file .env podcast-brief fetch
```

## Write the brief

Install the skill in your agent (Claude Code, Codex, Cursor, Pi and others):

```bash
npx skills add SamuelZ12/podcast-brief
```

Then, from your clone, ask the agent for a podcast brief. On the first run it asks what you care about and saves the answer to `interests.md` (gitignored). To get the brief daily, schedule that same request with cron or your agent's scheduler. Without the skill, hand the manifest's transcript paths to whatever writes your brief.

## Usage

```bash
uv run --env-file .env podcast-brief resolve             # fill exa_id for shows that lack one
uv run --env-file .env podcast-brief fetch               # default window (see below)
uv run --env-file .env podcast-brief fetch --since 72h   # or 3d, 90m, 2026-11-01
uv run --env-file .env podcast-brief fetch --show "Hard Fork" --show Acquired --no-fallback
```

`EXA_API_KEY` is required. uv doesn't load `.env` on its own, so pass `--env-file .env` (or set `UV_ENV_FILE=.env`). Without the key, both commands exit with code 2 before any Exa call, because keyless calls hit Exa's free daily cap. Set `EXA_MCP_URL` to send the same calls to another endpoint, such as a local proxy in front of Exa's MCP.

`fetch` writes progress to stderr. Stdout gets a one-line summary and then the manifest path. Exit codes: 1 when the run was aborted by Exa's rate limit, the shows file is missing, or a `--show` is unknown; 2 when `EXA_API_KEY` is missing.

`fetch` options: `--root DIR` holds `shows.yaml`, `data/` and `state/` (default `.`). `--shows FILE` sets the show list. `--limit N` checks only the first N shows. `--no-fallback` uses Exa only. `--keep-days N` deletes transcripts saved more than N days ago (default 7; `0` keeps them all). `resolve` takes `--shows FILE` (default `./shows.yaml`), so pair it with `fetch --root`/`--shows` when your list lives elsewhere.

Transcripts are a short-lived working copy for your own reading: each run deletes those saved more than 7 days ago, which is long enough to write the brief from them. Use of Exa's content is subject to Exa's terms; this repo does not include or redistribute transcripts, and its test fixtures are invented.

## Sources

1. **Exa** (`https://mcp.exa.ai/mcp`, hosted MCP over JSON-RPC, key sent as `Authorization: Bearer <key>`). Exa transcripts have speaker names.
   - Show pages (`exa.ai/library/podcast/<showId>`) list recent episodes with their air dates. They are fetched 10 per call to keep the call count down.
   - Episode pages carry metadata and the transcript.
2. **YouTube captions** via `yt-dlp`. The video is matched by title (and duration) on the show's `youtube` channel if one is configured, otherwise through YouTube search.
3. **Local transcription** with [vidscribe](https://github.com/SamuelZ12/vidscribe) (default `~/.local/bin/vidscribe`, where its installer puts it; override with `$VIDSCRIBE`). It runs on the audio from Exa's "Listen to the audio" link or the matching RSS enclosure. These transcripts have no speaker names.

Fallbacks run only when Exa has no transcript or a truncated one. A transcript counts as truncated when its last timestamp ends more than 2 minutes before the episode's duration. The first complete transcript wins. If every source is truncated, the longest one is saved with `truncated: true`. Shows with no `exa_id` but an `rss` URL are discovered from the feed and transcribed locally.

## Window and state

- `--since` sets the cutoff explicitly. Episodes are compared by air date (UTC day).
- With no `--since`, the first run uses the last 48h. Later runs look back 7 days before the last run, but never earlier than the earliest cutoff any run has used. The overlap is there because Exa indexes episodes days after they air: on 2026-11-04 its newest episodes were 2 days old, and some daily shows were 4+ days behind.
- `state/seen.json`:
  - `episodes`: processed episodes, keyed by `<showId>__<episodeId>`. Reruns skip them.
  - `failures`: episodes with no transcript from any source. These are retried on later runs, even outside the window, up to 3 attempts.
  - `last_run` and `window_start`. These are not advanced when a run is aborted.
- A show is never dropped for being quiet.

## Output

`data/transcripts/YYYY-MM-DD/<showId>__<episodeId>.md` (the date is the air date):

```markdown
---
show: The Example Show
show_id: abc123def45
episode_id: xyz987uvw65
title: How we tripled revenue without new users ...
url: https://exa.ai/library/podcast/abc123def45/episode/xyz987uvw65
published: '2026-11-01T13:31:36+00:00'
duration: '87:46.756'
duration_seconds: 5266.756
transcript_end_seconds: 5264.684
hosts: [Alex Host]
guests: [Sam Guest]
tags: [startups, product]
source: exa            # exa | youtube | vidscribe
speaker_names: true    # false for youtube/vidscribe ("Unknown speaker")
fetched_at: '2026-11-05T03:51:36+00:00'
truncated: false
---

# How we tripled revenue without new users ...

## Transcript

**Alex Host · 00:00.331–00:03.754**

Welcome back to the show ...

## Episode Description
...
```

Every source uses the same block format: `**Speaker · MM:SS.mmm–MM:SS.mmm**`, where minutes can exceed 59.

`data/runs/<YYYY-MM-DDTHHMMSSZ>.json` holds one manifest per run:

| Field | Contents |
|---|---|
| `new` | Saved transcripts: path, show, title, published, source, truncated, notes from failed sources |
| `truncated` | Paths of transcripts saved with `truncated: true` |
| `failures` | Episodes with no transcript: error, attempt count, whether they will be retried |
| `show_failures` | Shows whose episode list couldn't be read (unresolved, Exa error) |
| `aborted` | Rate-limit reason, or `null` |
| `exa` | Calls, 429s and retries |
| also | `run_at`, `cutoff`, `shows_checked`, `episodes_found`, `pruned` (old transcripts deleted) |

## shows.yaml

Copy `shows.example.yaml` to `shows.yaml` (gitignored, so your list stays yours). Fields:

```yaml
shows:
- name: Hard Fork          # required
  exa_id: p92lv69h8sg      # filled by `resolve`
  exa_title: Hard Fork     # what `resolve` matched, for review
  hint: Kevin Roose Casey Newton   # optional, extra words for the resolver's search
  rss: https://...         # optional; default is the RSS link on the Exa show page
  youtube: https://www.youtube.com/@hardfork   # optional, for caption matching
  tags: [ai, tech, news]
```

`resolve` searches `site:exa.ai/library/podcast <name> <hint>` and picks the show whose Exa title best matches the name (score ≥ 0.6). It prints what it matched and rewrites `shows.yaml` after each show (comments are not kept). Re-check a show with `resolve --force "<name>"`. Shows Exa doesn't have can still be followed through `rss` alone; their episodes are transcribed locally, and `resolve` lists them as `NOT FOUND` each time.

## Tests

```bash
uv run pytest
```

Unit tests use saved fixtures in `tests/fixtures/` and make no network calls.

## Known limits

- If Exa still returns `429` with a `Retry-After` longer than 2 minutes (a daily cap), the run stops at once (it does not sleep) and records `aborted` in the manifest. Short per-second 429s are retried.
- YouTube may return `429` for auto-generated captions (seen on 2026-11-04; manual captions still downloaded). The YouTube fallback then fails and the run falls through to vidscribe.
- vidscribe runs at about 5–6x realtime on an Apple Silicon Mac (7.5 min of audio in 81 s), so a 2-hour episode takes about 20 minutes.

## License

[MIT](LICENSE)
