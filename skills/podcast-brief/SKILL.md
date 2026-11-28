---
name: podcast-brief
description: Write a daily podcast brief from new episode transcripts, matched to the reader's interests. Use when asked for a podcast brief, or on a schedule after `podcast-brief fetch`.
---

# Podcast brief

Run every step from the root of a clone of [podcast-brief](https://github.com/SamuelZ12/podcast-brief), set up per its README (`.env` with the Exa key, `shows.yaml`). `docs/reference.md` documents the manifest and transcript fields.

1. **Fetch.** Run `uv run --env-file .env podcast-brief fetch`. The last stdout line is the manifest path. Read the manifest. On a non-zero exit, the brief is the error message; stop there.
2. **Nothing new.** If `new` is empty, the brief is one line saying so, plus the problems from step 6. Stop there.
3. **Interests.** Read `interests.md` in the repo root: one plain paragraph on what the reader cares about now. If the file is missing, ask the reader, save their answer there, and continue.
4. **Notes.** Take notes on every entry in `new`, from its whole transcript at `path`. With subagents available, give each transcript to its own subagent, along with the interests paragraph and the notes format below, so no transcript crowds out another. Transcript lines run to 12,000 characters, so check that the reader returned the file to its last line, reading in consecutive chunks when it caps output. Notes for one episode:
   - Relevance to the reader: high, medium or low, with a one-sentence reason.
   - The 3 to 5 most useful points for the reader, each at most two sentences, attributed to the speaker as labelled, keeping the concrete numbers, names and claims. Report the speaker's view as stated, with no opinion added.
   - A caution, when the frontmatter has `speaker_names: false`, the entry has `truncated: true`, or the labels contradict the content (a guest's lines labelled as the host's).
5. **Brief.** Compare the notes across episodes and lead with the strongest findings for this reader. Each finding names the show, episode title, link, speaker and the numbers, and carries its caution. Then list every other episode on one line each. The brief is complete when every entry in `new` appears in it once.
6. **Problems.** End with any non-zero `truncated`, `failures` (say whether `will_retry`), `show_failures` or `aborted` from the manifest, and any episode whose notes failed.

The repo is the fetch tool's working directory: leave its tracked files unchanged.
