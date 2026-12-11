# Academic Literature Minimal

A deliberately small, source-bound Skill for the Bohrium academic-literature-retrieval challenge.

## Files

- `SKILL.md` — the complete instructions used by the Agent.
- `README.md` — this usage note.
- `GITHUB_URL.txt` — public location of this work.

There are no executable scripts, no bundled test answers, and no network dependency. The Agent reads `/input/case.json` and the retained sources, then writes `/app/output/result.json`.

## Use

1. Place `SKILL.md` at the Skill root (the platform installs it under `/skills/weekly-skill`).
2. Run the official Agent with the fixed case input.
3. Read `/app/output/result.json`.

The Skill requires no installation, configuration, API key, or external package.

## Example

The synthetic interface example is in `SKILL.md`. It is illustrative and must not be treated as a formal case result.

## Limits

Works best when the case supplies searchable paper metadata or retained database responses. It cannot recover papers absent from the supplied material, and it does not invent missing metadata.

## GitHub

Public source: https://github.com/workeveryday114/-/tree/main/literature-retrieval-v4
