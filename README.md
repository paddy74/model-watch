# Model Watch

A one-page tracker of current language models from the leading providers. One data file goes in, one static page comes out. Python standard library only; no dependencies.

## Two branches

| Branch | Holds | Who writes to it |
|---|---|---|
| `main` | Code only: scripts, page template, tests, this file | You |
| `site` | `models.json` (the data) and `index.html` (the built page) | The scheduled run |

The two branches share no history. On `main`, the `site/` folder is ignored; it is where the `site` branch gets checked out as a second working folder:

```
git worktree add site site
```

The scheduled run only ever pushes to `site`, so `main` can stay protected. Set `MODEL_WATCH_SITE` to use a different folder.

## Layout

| Path | Branch | What it is |
|---|---|---|
| `scripts/tracker.py` | main | Three commands: `check`, `apply`, `build` |
| `template.html` | main | The page. It reads the data that the build step embeds |
| `tests/test_tracker.py` | main | Six tests. They use sample data, so they pass without the site branch; one extra test validates the real data when `site/` is present |
| `site/models.json` | site | The single source of truth: providers, access routes, models, change log |
| `site/index.html` | site | Built page (this is what gets published) |

## Commands

```
python3 scripts/tracker.py check          # sync numbers from the public catalog, list unseen models
python3 scripts/tracker.py apply PATCH    # merge a small patch file into the data
python3 scripts/tracker.py build          # validate and write site/index.html
python3 -m unittest discover tests
```

## How an update works

1. **`check` (script, no model cost).** Downloads the public OpenRouter model catalog, which lists every provider's models with prices and context sizes. For tracked models it updates price and context size and writes a change log line when a price moves. Models from tracked providers that appeared since the last run go to `pending.json`. It prints `PENDING n`.
2. **Write a patch (the only step that needs a model, and only when `n` is above zero).** Read `pending.json`, decide which entries are worth a card (skip snapshots, variants and niche models), and write a patch holding only the fields a script cannot know: `best_for`, `notes`, `tier`, `access`, `sources`, plus `status` changes for retired models. One page fetch per new model, from the provider's own documentation.
3. **`apply` (script).** Merges the patch, stamps `first_seen` and `updated`, and writes the change log lines. Dates and log entries never come from the model. Apply also marks the pending models as handled, so run it even with an empty patch (`{}`) when none of them deserve a card.
4. **Test and build (script), then commit and push inside `site/`.**

Patch shape:

```json
{"models": [{"id": "provider-model-name", "provider": "openai", "name": "...", "openrouter_id": "openai/...",
             "status": "current", "tier": "balanced", "best_for": "...", "notes": "...", "access": "...",
             "sources": ["https://..."]}],
 "providers": [{"id": "openai", "watch_outs": "..."}],
 "changelog": [{"provider": "xai", "text": "Plans renamed"}]}
```

## Running it twice

Every step is safe to repeat. `build` always gives the same page for the same data. `check` run twice finds the same pending models until `apply` has run. `apply` with the same patch changes nothing the second time.

`models.json` is state, not a cache: first-seen dates, the change log and the written descriptions cannot be rebuilt from a fresh run. That is why it is committed to the `site` branch after each update.

## Sources and their limits

- **Numbers** (price, context size) come from the OpenRouter catalog. On 2026-12-08 every tracked price matched the provider's own published rate. Models without an `openrouter_id` (DeepSeek, open-weight models, app-only variants) keep hand-entered provider numbers, because catalog prices for those reflect third-party hosts.
- **Descriptions and access notes** come from each provider's documentation, with third-party coverage where the provider is silent. Each model card lists its sources.
- **Not caught by the script:** plan and app changes (what each subscription includes), and models that never reach the catalog. The monthly review below covers those.

## Planned scheduled task (not created yet)

**Interval: weekly, Friday morning.** Major releases have been landing two to four times a month, mostly midweek, so a weekly run keeps the page at most a few days behind. Daily runs would mostly find nothing while still paying for a session each time.

Each run starts in a fresh session in Anthropic's cloud, so it needs this repository on GitHub, connected to Claude with permission to push.

Prompt for the weekly task:

> Clone the paddy74/model-watch repository and run `git worktree add site site`. Run `python3 scripts/tracker.py check`. If it prints a number above zero, hand `pending.json` and the patch shape from the README to one helper on the cheapest current model (Claude Haiku 5.5, low effort) with the instruction: keep at most the main new models, fetch one provider documentation page per model, return only the patch. Save its answer as `patch.json` and run `apply`. Then run the tests and the build. If anything in `site/` changed, commit it inside `site/` and push the `site` branch, then republish `site/index.html` to the Model Watch artifact. Never commit to or push `main`. Finish with a three-line summary of what changed. On the first run of each month, also give one helper per primary provider (OpenAI, Anthropic, Google, xAI) that provider's access notes and source links and ask for a patch only if something changed.

Model choice: the patch step is short extraction and summarizing, which the cheapest model handles. Input is capped by the script (300 characters of description per pending model). Step up one tier only if a patch fails validation twice.

## GitHub automation

| File | State | What it does |
|---|---|---|
| `.github/workflows/tests.yml` | On | Runs the tests on every push and pull request to `main`. When the `site` branch exists it also validates the real data and builds the page |
| `.github/disabled/update-site.yml` | Off | Scripted update and push to `site`, with no model step. GitHub ignores it in this folder. Move it into `.github/workflows/` to switch it on |

The Claude scheduled task above is what updates and publishes the site.

## Open decisions

- Where the page is served from. Today it is a Claude artifact that the run republishes. Because `site` holds a ready-to-serve `index.html`, GitHub Pages could serve that branch directly instead.
- Whether to add more providers (for example Alibaba Qwen). Add a provider entry with its catalog prefix and the check picks up its models.
