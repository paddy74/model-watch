# Model Watch: notes for coding agents

Read `README.md` first. The short version:

- `main` holds code only. The page is `template.html`. The data lives on the `site` branch as `models.json`, checked out into `site/` with `git worktree add site site`.
- The page and the data are published together to GitHub Pages by `pages.yml`: a push to `main` that changes `template.html` or `logos/` republishes, and so does a data update. Nothing is published anywhere else.
- **The data layout is a contract.** `FIELDS` and `SCHEMA` in `scripts/tracker.py` list what the data may hold; `template.html` has the same `SCHEMA`. A new field goes into `FIELDS` in the same change. A breaking change (a renamed or removed field) bumps `SCHEMA` in `tracker.py`, `template.html` and the data (through an `apply` patch with `"schema": N`) together; the tests and the update workflow stop on any mismatch.
- Do not edit `models.json` by hand. Use `python3 scripts/tracker.py apply PATCH`, which stamps dates and change log lines.
- Never push to `main`, tag, or open a pull request unless the owner asks. The update workflow pushes only to `site`.
- Commit messages follow Conventional Commits (https://www.conventionalcommits.org/en/v1.0.0/): short, imperative, with a minimal body. `finish` writes the data commits in that form.
- Spell out all acronyms in files and messages for the owner.
- Preview locally with `python3 scripts/tracker.py bundle`, then serve the `preview/` folder as it prints.
- Script first: anything a script can decide stays in `scripts/tracker.py`. A model is used only through `scripts/model_steps.py`, for card text, for reading pages the script flagged, and for the Feed summary. Its prompts live there.
- Keep it small: standard library only, bare minimum tests, no build step.
- Versions: always pin the latest stable release (the long-term-support one where a project has such a thing) of every action, runtime and package, and verify it before writing it down; never pin from memory. For a GitHub action, read its tags with `git ls-remote --tags --refs https://github.com/actions/NAME` and use the newest major tag. For Python, use the newest release line listed as stable at https://endoflife.date/api/python.json. Last verified 2026-12-19: checkout 7, setup-python 7, configure-pages 6, upload-pages-artifact 5, deploy-pages 5, Python 3.15.
- Page wording is website copy, not chat: sentence case, readable dates (`Dec 11, 2026`), no system phrasing such as "Showing 12 of 23". The style is Source Serif 4 for names and headings, Source Sans 3 for everything else, and a plum accent; keep cards, flags and icons on one shared pattern.
- Provider logos live in `logos/<provider id>.svg`. Publish that folder with the page.
