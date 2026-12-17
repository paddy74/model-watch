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

The scheduled task only ever pushes to `site`, so `main` can stay protected.

## Layout

| Path | Branch | What it is |
|---|---|---|
| `template.html` | main | The page: Feed, Flagships, Models, Compare, Providers and Tools tabs, a light and dark theme button, Lucide icons (ISC license) embedded from Iconify's package |
| `scripts/tracker.py` | main | Commands: `weekly`, `apply`, `reviewed`, `news`, `finish`, `bundle`, `validate` |
| `logos/` | main | One square logo per provider, named after the provider's `id` (`openai.svg`). The files are lettered placeholders; replace a file to change a logo |
| `tests/test_tracker.py` | main | Thirteen tests on sample data; one more validates the real data when `site/` is present |
| `AGENTS.md` | main | Rules for coding agents, including "publish the page when you change it" |
| `site/models.json` | site | The single source of truth: providers, access routes, models, change log |
| `site/fingerprints.json` | site | What each watched page looked like at its last review. Script state; the page never loads it |

### What the data file holds

- `providers`: the model providers, meaning the organizations that develop the models. Each has who they are (`about`, `based_in`, `founded`), their `family` name, their own `app` and `coding_tool`, the lineup `summary`, and `harnesses` (how each access route treats the models).
- `tools`: multi-model tools such as OpenCode and GitHub Copilot, which sell an app or paid service that runs models from several providers. Some are owned by a model provider; the card's `maker` field says who, and `maker_id` names a tracked provider so the page can link the tool and the provider to each other. Tools and cloud platforms are shown on the Tools tab; providers on the Providers tab. Entries with `kind` set to `cloud platform` (Amazon Bedrock, Microsoft Foundry, Google's platform, OpenRouter) are shown as a separate group.
- `models`, `changelog`: the model cards and the feed.
- Family links on a model, all optional and shown in the Models tab's Family tree view: `line` (its product line, such as Astra), `based_on` (the id of the model it was built from, which may belong to another provider) with `relation` (the wording, such as "Adapted from"), `based_on_name` (a parent the tracker does not follow, shown greyed out), `replaces` (the id of the model it supersedes), and `twin_of` with `twin_note` (the same model released twice). Only record a link a source states. Validation rejects a link to a model that is not tracked.
- `summary`: the one or two sentences at the top of the Feed, with the date they were written. The weekly run writes it; `news` lists the changes it has not covered yet.

The scheduled task maintains `models` every week, and re-checks a provider or tool only when the script flags it (see "What a model is still needed for"). The provider facts (`about`, `based_in`, `founded`, `family`) are updated by hand through a patch. `watch` lists the official pages the script re-reads for an entry, and `watch_name` the name it expects to find on them.

## Commands

```
python3 scripts/tracker.py weekly              # catalog sync and page review; prints one line saying what needs a model
python3 scripts/tracker.py apply PATCH         # merge a small patch file into the data; saves nothing if the result is invalid
                                               # add --new-models for the patch that answers pending.json
python3 scripts/tracker.py reviewed [ID ...]   # record that those entries (default: all listed) were reviewed
python3 scripts/tracker.py news                # change notes the Feed summary does not cover yet
python3 scripts/tracker.py finish NAME EMAIL   # tests, validation, then commit and push the site branch if needed
python3 scripts/tracker.py bundle [FOLDER]     # build the site: page, data and logos. No folder: a local preview in preview/
python3 scripts/tracker.py validate            # check the data file
python3 -m unittest discover tests
```

## Publishing

There are two places the site is published. Each is published whole: the current page from `main` together with the current data from `site`. A change to either one triggers a publish of both.

| Destination | Page | Data |
|---|---|---|
| Claude artifact "Model Watch" (private) | Published by hand in the session that changed `template.html`, and again by every scheduled run; GitHub cannot publish to a Claude artifact | The scheduled task publishes the whole bundle on every successful run, so the artifact also catches up with data that GitHub changed |
| GitHub Pages (public) | `pages.yml` runs when `template.html` changes on `main` | `pages.yml` runs when `models.json` changes on `site` |

## How an update works

Everything that can be decided by a script is. A model is called only for the two jobs below, and only when the script says there is something to do.

1. **`weekly` (script).** Does two things and prints one line, for example `{"pending_models": 0, "entries_to_review": 1, "review_ids": ["zed"]}`.
   - The catalog sync downloads the public OpenRouter catalog, updates prices and context sizes, writes a feed line when a price moves, marks a model as retiring when the catalog gives it an expiration date, and lists newly appeared models in `pending.json`.
   - The page review re-reads the official pages listed under `watch` for the four main providers and every tool, and compares each with its saved fingerprint: the address it lands on, its title (dates ignored), whether the product name is still there, and the set of dollar amounts on it. An entry goes into `review.json` only if one of those changed, a page vanished, or it has not been reviewed for 90 days. The file carries the reasons and the relevant text of each page (price and plan lines, changed prices first), so the helper that reads it needs no web access. A page that cannot be read right now is not treated as a change.
2. **`apply` (script)** merges patches, stamps dates, and writes feed lines. For a new model it fills name, release date, prices, context size, inputs and reasoning levels from the catalog row. It validates the result first and saves nothing if a patch would leave the data invalid, for example a link that is not an `https` address.
3. **`reviewed` (script)** records which flagged entries were dealt with, so anything skipped is flagged again next week.
4. **`finish` (script)** runs the tests, validates, and commits and pushes the `site` branch if something changed. Its last line ends with what moved: `data changed`, `fingerprints only` or `nothing changed`.
5. **`bundle` (script)** builds the site that gets published: the page as `index.html`, `models.json` and the logos. GitHub Pages, the scheduled task and the local preview all use it, so what gets published is defined in one place. Given a folder, it refuses to copy a page or logo that differs from what is committed.

### What a model is still needed for

- **A new model's card text.** `pending.json` gives the helper the catalog description and what the maker's own pages say about the model. The patch holds only what a script cannot know:

  ```json
  {"models": [{"openrouter_id": "openai/...", "tier": "balanced", "best_for": "...", "notes": "...",
               "access": "...", "sources": ["https://..."]}]}
  ```

- **Reading a flagged page** and saying what actually changed, as a patch of changed fields only:

  ```json
  {"providers": [{"id": "openai", "watch_outs": "..."}], "tools": [{"id": "zed", "price_short": "..."}]}
  ```

- **Publishing to the artifact**, which only a Claude session can do.

### Known limits of the review gate

- A change with no trace on the watched pages (for example an acquisition announced elsewhere) is caught only by the 90-day re-read.
- Two watched pages show no prices to a script (Cline's and JetBrains' main pricing pages), so each has a second page watched alongside it.

## Running it twice

Every step is safe to repeat. The page review flags the same entries until `reviewed` has run. The catalog sync finds the same pending models until a patch has been applied with `--new-models`; no other patch moves that marker. `apply` with the same patch changes nothing the second time, and a patch that changes nothing leaves the page's "Updated" date alone.

`models.json` is state, not a cache: first-seen dates, the change log and the written descriptions cannot be rebuilt from a fresh run. That is why it is committed to the `site` branch after each update.

## Sources and their limits

- **Numbers** (price, context size) come from the OpenRouter catalog. On 2026-12-08 every tracked price matched the provider's own published rate. Models without an `openrouter_id` (DeepSeek, open-weight models, app-only variants) keep hand-entered provider numbers, because catalog prices for those reflect third-party hosts.
- **Descriptions and access notes** come from each provider's documentation, with third-party coverage where the provider is silent. Each model card lists its sources.
- **Not caught by the catalog:** plan and app changes (what each subscription includes), and models that never reach the catalog. The review gate covers plan changes that show on a watched page; the 90-day re-read covers the rest.

## Scheduled task

A Claude scheduled task named "Model Watch weekly update" runs every Friday at 6:37 in the morning, Eastern time, on Claude Sonnet 5.5. Each run starts in a fresh session in Anthropic's cloud and:

1. Clones `main` and checks out `site` into `site/`.
2. Runs `weekly`.
3. Only if models are pending, has one helper on Claude Haiku 5.5 write the card text, then runs `apply`.
4. Only if entries are flagged, has Haiku helpers read them in batches of four, runs `apply`, then `reviewed`.
5. Runs `news` and, if any change note is not yet covered by the Feed summary, writes a new one (two sentences at most, facts from the change list only) and applies it. The page stops showing a summary once it is 30 days old.
6. Runs `finish`. Unless it fails, runs `bundle` and publishes the result to the Model Watch artifact: the page, the data and the logos, exactly as committed. It never edits the page, and never commits to or pushes `main`.

In a week with nothing new, the model's whole job is to run four commands and publish the bundle.

Why weekly: major releases have been landing two to four times a month, mostly midweek, so the page stays at most a few days behind.

The task's full prompt lives in the task itself; edit it there, not here.

**Known gap:** a model that the catalog lists only as a variant (for example a free-only listing) is not reported as pending.

## GitHub automation

| File | Branch | Trigger | What it does |
|---|---|---|---|
| `.github/workflows/tests.yml` | main | Every push and pull request to `main` | Runs the tests and validates the real data |
| `.github/workflows/pages.yml` | main | A change to `template.html` or `logos/`, a request from the two workflows below, or by hand | Publishes the page and the data to GitHub Pages |
| `.github/workflows/update-data.yml` | main | By hand (a daily schedule is written but commented out) | The scripted part of a data update, with no model: `weekly`, then `finish`, then a request to republish |
| `.github/workflows/publish-on-data.yml` | site | A push to `site` that changes `models.json` | Asks `pages.yml` to republish, so a push by the Claude task reaches GitHub Pages |

GitHub Pages must be switched on once: repository Settings, Pages, Source "GitHub Actions". On a private repository that needs a paid GitHub plan, and the published site is public either way.

The Claude scheduled task and `update-data.yml` can both run. Neither can lose the other's work: `finish` replays its commit on top of whatever was pushed meanwhile, and gives up without pushing only if both changed the same lines.

## Open decisions

- Whether to add more providers (for example Alibaba Qwen). Add a provider entry with its catalog prefix and the check picks up its models.

## License

- Code on `main`: MIT. See `LICENSE`.
- Data on `site` (`models.json`): Creative Commons Attribution 4.0 International. See `LICENSE` on that branch.
- Bundled icons, fonts and provider trademarks: see `THIRD-PARTY-NOTICES.md`.
