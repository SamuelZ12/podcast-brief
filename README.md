# podcast-brief

Your agent reads every new episode of the podcasts you follow and tells you what matters to you. You get the few findings worth your time, each tied to the speaker who said it, without listening to hours of audio. It works from full transcripts instead of titles or show notes, and it fetches them with plain code, so no model runs until the brief is written.

- **Full transcripts.** From Exa's podcast index, with speaker names. YouTube captions and local transcription fill the gaps.
- **Cheap to run.** One real day of 43 shows took 20 Exa calls and found 15 new episodes. The fetch makes no LLM calls.
- **Any agent.** The brief step is a [skill](skills/podcast-brief/SKILL.md) for Claude Code, Codex, Cursor, Pi and others.
- **Safe to rerun.** Episodes already read are skipped. Failed ones are retried up to 3 times.
- **Short-lived copies.** Transcripts are deleted after 7 days.

A brief looks like this (an invented episode):

```markdown
**Pricing is the cheapest growth lever you are ignoring** (The Example Show, "How we tripled revenue without new users", https://exa.ai/library/podcast/abc123def45/episode/xyz987uvw65)
- Sam Guest: moving from per-seat to usage pricing raised revenue per account 2.8x in two quarters, with churn flat at 3%.
- Sam Guest: they tested 4 price points on 600 new signups before touching existing customers.

Also new: 6 other episodes, one line each.
Problems: 1 transcript truncated; 1 episode had no transcript and will be retried.
```

## Getting started

You need [uv](https://docs.astral.sh/uv/) and an [Exa](https://exa.ai) API key from the [Exa dashboard](https://dashboard.exa.ai).

```bash
git clone https://github.com/SamuelZ12/podcast-brief.git && cd podcast-brief
echo 'EXA_API_KEY=<your key>' > .env           # gitignored
cp shows.example.yaml shows.yaml               # gitignored; list your shows by name
uv run --env-file .env podcast-brief resolve   # finds each show on Exa
uv run --env-file .env podcast-brief fetch     # saves new transcripts, prints a manifest path
npx skills add SamuelZ12/podcast-brief         # installs the brief skill in your agent
```

Then open your agent in the clone and ask for a podcast brief. The first time, it asks what you care about and saves your answer to `interests.md` (gitignored). For a daily brief, schedule that same request with cron or your agent's scheduler.

The first `fetch` covers the last 48 hours. Later runs pick up from the last one.

## Going further

- **No agent?** `fetch` works alone: hand the manifest's transcript paths to whatever writes your brief.
- **Shows Exa lacks.** Add an `rss` URL to the show. Its episodes are transcribed on your machine with [vidscribe](https://github.com/SamuelZ12/vidscribe) (Apple Silicon), at about 20 minutes for a 2-hour episode.
- **YouTube captions** need [`yt-dlp`](https://github.com/yt-dlp/yt-dlp). Without it or vidscribe, those fallbacks are skipped and the manifest says so.
- **Keep transcripts longer** with `fetch --keep-days N`. `0` keeps them all.

Every flag, the transcript and manifest formats, the `shows.yaml` fields and the known limits are in [docs/reference.md](docs/reference.md).

Transcripts are a working copy for your own reading. Use of Exa's content is subject to Exa's terms. This repo does not include or redistribute transcripts, and its test fixtures are invented.

## Tests

```bash
uv run pytest
```

Unit tests use saved fixtures in `tests/fixtures/` and make no network calls.

## License

[MIT](LICENSE)
