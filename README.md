# Model Watch

A one-page tracker of current language models from the leading providers. One data file goes in, one static page comes out. Python standard library only; no dependencies.

## How it is split

| Part | Lives in | Published as | Updated by |
|---|---|---|---|
| The page | `template.html` on `main` | `index.html` in the artifact | Whoever changes the template, in the same session |
| The data | `models.json` on `site` | `models.json` in the artifact | The weekly scheduled task |

The page loads `models.json` when it opens, so there is no build step and neither part can make the other stale: a new page picks up the current data, and new data shows in the current page.

The two branches share no history. On `main`, the `site/` folder is ignored; it is where the `site` branch gets checked out as a second working folder:

```
git worktree add site site
```

The scheduled task only ever pushes to `site`, so `main` can stay protected. Set `MODEL_WATCH_SITE` to use a different folder.

## Layout

| Path | Branch | What it is |
|---|---|---|
| `template.html` | main | The page: Feed, Models, Compare and Providers tabs, a light and dark theme button, Lucide icons (ISC license) embedded from Iconify's package |
| `scripts/tracker.py` | main | Commands: `check`, `apply`, `validate`, `preview` |
| `tests/test_tracker.py` | main | Six tests on sample data; one more validates the real data when `site/` is present |
| `AGENTS.md` | main | Rules for coding agents, including "publish the page when you change it" |
| `site/models.json` | site | The single source of truth: providers, access routes, models, change log |

### What the data file holds

- `providers`: the model makers. Each has who they are (`about`, `based_in`, `founded`), their `family` name, their own `app` and `coding_tool`, the lineup `summary`, and `harnesses` (how each access route treats the models).
- `tools`: independent tools such as OpenCode, which sell an app or paid service that runs other makers' models but make no models themselves. Entries with `kind` set to `cloud platform` (Amazon Bedrock, Microsoft Foundry, Google's platform, OpenRouter) are shown as a separate group.
- `models`, `changelog`: the model cards and the feed.

The scheduled task maintains `models` every week. On the first Friday of each month it also re-checks the four main providers' access notes and every entry in `tools`. The provider facts (`about`, `based_in`, `founded`, `family`) are updated by hand through a patch.

## Commands

```
python3 scripts/tracker.py check          # sync numbers from the public catalog, list unseen models
python3 scripts/tracker.py apply PATCH    # merge a small patch file into the data
python3 scripts/tracker.py validate       # check the data file
python3 scripts/tracker.py preview        # copy the page beside the data, then serve site/ locally
python3 -m unittest discover tests
```

## Publishing

- **Page:** after changing `template.html`, publish it to the Model Watch artifact as `index.html`, leaving `models.json` alone. This is a manual step in the session that made the change; GitHub cannot publish to a Claude artifact.
- **Data:** the scheduled task publishes `site/models.json` to the artifact as `models.json`, leaving `index.html` alone.

## How an update works

1. **`check` (script, no model cost).** Downloads the public OpenRouter model catalog, which lists every provider's models with prices and context sizes. For tracked models it updates price and context size and writes a change log line when a price moves. Models from tracked providers that appeared since the last run go to `pending.json`. It prints `PENDING n`.
2. **Write a patch (the only step that needs a model, and only when `n` is above zero).** Read `pending.json`, decide which entries are worth a card (skip snapshots, variants and niche models), and write a patch holding only the fields a script cannot know: `best_for`, `notes`, `tier`, `access`, `sources`, plus `status` changes for retired models. One page fetch per new model, from the provider's own documentation.
3. **`apply` (script).** Merges the patch, stamps `first_seen` and `updated`, and writes the change log lines. Dates and log entries never come from the model. Apply also marks the pending models as handled, so run it even with an empty patch (`{}`) when none of them deserve a card.
4. **Test and validate (script), then commit and push `models.json` inside `site/` and publish it.**

Patch shape:

```json
{"models": [{"id": "provider-model-name", "provider": "openai", "name": "...", "openrouter_id": "openai/...",
             "status": "current", "tier": "balanced", "best_for": "...", "notes": "...", "access": "...",
             "sources": ["https://..."]}],
 "providers": [{"id": "openai", "watch_outs": "..."}],
 "tools": [{"id": "opencode", "pricing": "..."}],
 "changelog": [{"provider": "xai", "text": "Plans renamed"}]}
```

## Running it twice

Every step is safe to repeat. `check` run twice finds the same pending models until `apply` has run. `apply` with the same patch changes nothing the second time.

`models.json` is state, not a cache: first-seen dates, the change log and the written descriptions cannot be rebuilt from a fresh run. That is why it is committed to the `site` branch after each update.

## Sources and their limits

- **Numbers** (price, context size) come from the OpenRouter catalog. On 2026-12-08 every tracked price matched the provider's own published rate. Models without an `openrouter_id` (DeepSeek, open-weight models, app-only variants) keep hand-entered provider numbers, because catalog prices for those reflect third-party hosts.
- **Descriptions and access notes** come from each provider's documentation, with third-party coverage where the provider is silent. Each model card lists its sources.
- **Not caught by the script:** plan and app changes (what each subscription includes), and models that never reach the catalog. The monthly review below covers those.

## Scheduled task

A Claude scheduled task named "Model Watch weekly update" runs every Friday at 6:37 in the morning, Eastern time, on Claude Sonnet 5.5. It was created on 2026-12-09. Each run starts in a fresh session in Anthropic's cloud and:

1. Clones `main` and checks out `site` into `site/`.
2. Runs `check`. If new models are pending, one helper on Claude Haiku 5.5 writes the patch, and `apply` merges it (an empty patch when none deserve a card).
3. On the first Friday of each month, re-reads the access notes for OpenAI, Anthropic, Google and xAI, and re-checks the independent tools and cloud platforms in batches of four, patching only what changed.
4. Runs the tests and validates the data. On failure it stops without pushing.
5. If the data really changed, commits and pushes `models.json` to `site`, then publishes that one file to the Model Watch artifact. It never touches the page, and never commits to or pushes `main`.

Why weekly: major releases have been landing two to four times a month, mostly midweek, so the page stays at most a few days behind. Daily runs would mostly find nothing while still paying for a session each time.

The task's full prompt lives in the task itself; edit it there, not here.

**Known gap:** a model that the catalog lists only as a variant (for example a free-only listing) is not reported as pending. The monthly review is the backstop.

## GitHub automation

| File | State | What it does |
|---|---|---|
| `.github/workflows/tests.yml` | On | Runs the tests on every push and pull request to `main`. When the `site` branch exists it also validates the real data |
| `.github/disabled/update-data.yml` | Off | Scripted data update and push to `site`, with no model step. GitHub ignores it in this folder. Move it into `.github/workflows/` to switch it on |

The Claude scheduled task above is what updates and publishes the data.

## Open decisions

- Whether to add more providers (for example Alibaba Qwen). Add a provider entry with its catalog prefix and the check picks up its models.
