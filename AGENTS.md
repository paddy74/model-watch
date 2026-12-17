# Model Watch: notes for coding agents

Read `README.md` first. The short version:

- `main` holds code only. The page is `template.html`. The data lives on the `site` branch as `models.json`, checked out into `site/` with `git worktree add site site`.
- The page and the data are published together to the Claude artifact "Model Watch" (slug `97e1d6e1-a0ac-447e-9f2e-3a3470902033`). The page goes up as `index.html`, the data as `models.json`.
- **If you change `template.html`, publish it in the same session:** run the tests, commit, then run `bundle FOLDER` and publish the files it lists to that artifact. Do not wait for the scheduled task: it republishes the page from `main` unchanged, but only in a week when the data changed.
- Do not edit `models.json` by hand. Use `python3 scripts/tracker.py apply PATCH`, which stamps dates and change log lines.
- Never push to `main`, tag, or open a pull request unless the owner asks. The scheduled task pushes only to `site`.
- Commit messages follow Conventional Commits (https://www.conventionalcommits.org/en/v1.0.0/): short, imperative, with a minimal body. `finish` writes the data commits in that form.
- Spell out all acronyms in files and messages for the owner.
- Preview locally with `python3 scripts/tracker.py bundle`, then serve the `preview/` folder as it prints. To publish, use `bundle FOLDER` and publish every file it lists; never assemble the files by hand.
- Script first: anything a script can decide stays in `scripts/tracker.py`. A model is used only for card text and for reading pages the script flagged.
- Keep it small: standard library only, bare minimum tests, no build step.
- Versions: always pin the latest stable release (the long-term-support one where a project has such a thing) of every action, runtime and package, and verify it before writing it down; never pin from memory. For a GitHub action, read its tags with `git ls-remote --tags --refs https://github.com/actions/NAME` and use the newest major tag. For Python, use the newest release line listed as stable at https://endoflife.date/api/python.json. Last verified 2026-12-11: checkout 7, setup-python 7, configure-pages 6, upload-pages-artifact 5, deploy-pages 5, Python 3.15.
- Page wording is website copy, not chat: sentence case, readable dates (`Dec 11, 2026`), no system phrasing such as "Showing 12 of 23". The style is Source Serif 4 for names and headings, Source Sans 3 for everything else, and a plum accent; keep cards, flags and icons on one shared pattern.
- Provider logos live in `logos/<provider id>.svg`. Publish that folder with the page.
