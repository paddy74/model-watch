# Model Watch

A one-page tracker of current language models from the leading providers. One data file goes in, one static page comes out. Python standard library only; no dependencies.

## How it is split

| Part | Lives in | Published as | Updated by |
|---|---|---|---|
| The page | `template.html` on `main` | `index.html` on GitHub Pages | Whoever changes the template; a push to `main` republishes it |
| The data | `models.json` on `site` | `models.json` on GitHub Pages | The weekly update workflow |

The page loads `models.json` when it opens, so there is no build step and neither part can make the other stale: a new page picks up the current data, and new data shows in the current page.

The two branches share no history. On `main`, the `site/` folder is ignored; it is where the `site` branch gets checked out as a second working folder:

```
git worktree add site site
```

The update workflow only ever pushes to `site`, so `main` can stay protected.

## Layout

| Path | Branch | What it is |
|---|---|---|
| `template.html` | main | The page: Feed, Flagships, Models, Compare, Providers and Tools tabs, a light and dark theme button, Lucide icons (Internet Systems Consortium license) embedded from Iconify's package |
| `scripts/tracker.py` | main | Commands: `weekly`, `apply`, `reviewed`, `news`, `finish`, `bundle`, `validate`. Also holds the data contract (`FIELDS`, `SCHEMA`) |
| `scripts/model_steps.py` | main | The steps that need a model: new model cards, flagged entries, the Feed summary. Holds the prompts and everything that names the model provider |
| `logos/` | main | One square logo per provider, named after the provider's `id` (`openai.svg`). The files are lettered placeholders; replace a file to change a logo |
| `tests/` | main | Twenty-four offline tests on sample data; one more validates the real data when `site/` is present |
| `AGENTS.md` | main | Rules for coding agents |
| `site/models.json` | site | The single source of truth: providers, access routes, models, change log |
| `site/fingerprints.json` | site | What each watched page looked like at its last review. Script state; the page never loads it |

### What the data file holds

- `providers`: the model providers, meaning the organizations that develop the models. Each has who they are (`about`, `based_in`, `founded`), their `family` name, their own `app` and `coding_tool`, the lineup `summary`, and `harnesses` (how each access route treats the models).
- `tools`: multi-model tools such as OpenCode and GitHub Copilot, which sell an app or paid service that runs models from several providers. Some are owned by a model provider; the card's `maker` field says who, and `maker_id` names a tracked provider so the page can link the tool and the provider to each other. Tools and cloud platforms are shown on the Tools tab; providers on the Providers tab. Entries with `kind` set to `cloud platform` (Amazon Bedrock, Microsoft Foundry, Google's platform, OpenRouter) are shown as a separate group.
- `models`, `changelog`: the model cards and the feed.
- Family links on a model, all optional and shown in the Models tab's Family tree view: `line` (its product line, such as Astra), `based_on` (the id of the model it was built from, which may belong to another provider) with `relation` (the wording, such as "Adapted from"), `based_on_name` (a parent the tracker does not follow, shown greyed out), `replaces` (the id of the model it supersedes), and `twin_of` with `twin_note` (the same model released twice). Only record a link a source states. Validation rejects a link to a model that is not tracked.
- `summary`: the one or two sentences at the top of the Feed, with the date they were written. The weekly run writes it; `news` lists the changes it has not covered yet.

The weekly update maintains `models`, and re-checks a provider or tool only when the script flags it (see "What a model is still needed for"). The provider facts (`about`, `based_in`, `founded`, `family`) are updated by hand through a patch. `watch` lists the official pages the script re-reads for an entry, and `watch_name` the name it expects to find on them.

## Commands

```
python3 scripts/tracker.py weekly              # catalog sync and page review; prints one line saying what needs a model
python3 scripts/tracker.py apply PATCH         # merge a small patch file into the data; saves nothing if the result is invalid
                                               # add --new-models for the patch that answers pending.json
python3 scripts/tracker.py reviewed [ID ...]   # record that those entries (default: all listed) were reviewed
python3 scripts/tracker.py news                # change notes the Feed summary does not cover yet
python3 scripts/tracker.py finish NAME EMAIL   # tests, validation, then commit and push the site branch if needed
python3 scripts/tracker.py bundle [FOLDER]     # build the site: page, data and logos. No folder: a local preview in preview/
python3 scripts/tracker.py validate            # check the data file against the contract
python3 scripts/model_steps.py preflight       # check the model sign-in and that both models exist
python3 scripts/model_steps.py check           # work=yes if anything needs a model
python3 scripts/model_steps.py run             # the model steps; needs a sign-in (see "Weekly workflow")
python3 -m unittest discover tests
```

## Publishing

The site is published to GitHub Pages only, whole: the current page from `main` together with the current data from `site`. `pages.yml` runs when `template.html` or `logos/` changes on `main`, and when the update workflow pushes new data.

## The data contract

`FIELDS` in `scripts/tracker.py` lists every field the data may hold, and `SCHEMA` numbers the layout. The data carries the same `schema` number, and so does `template.html`.

- `validate` rejects data with an unknown field, a missing required field or another schema number, in models, providers, harnesses, tools, change notes and the Feed summary alike. Prices and token counts must be finite numbers of at least 0, and every address a plain `https` address: a plain host name, with no backslash or space that a browser could read differently. A test fails if the page reads a field that is not in `FIELDS`.
- The page shows "This page needs an update to show the current data." instead of drawing data in a layout it does not know.
- A breaking change (a renamed or removed field) bumps `SCHEMA` in all three places in one change, with an `apply` patch holding `{"schema": N}` for the data.

## How an update works

Everything that can be decided by a script is. A model is called only for the jobs under "What a model is still needed for", and only when the script says there is something to do.

1. **`weekly` (script).** Does two things and prints one line, for example `{"pending_models": 0, "entries_to_review": 1, "review_ids": ["zed"]}`.
   - The catalog sync downloads the public OpenRouter catalog, updates prices and context sizes, writes a feed line when a price moves, marks a model as retiring when the catalog gives it an expiration date, and lists newly appeared models in `pending.json`.
   - The page review re-reads the official pages listed under `watch` for the main providers, any other provider that lists pages to watch, and every tool, and compares each with its saved fingerprint: the address it lands on, its title (dates ignored), whether the product name is still there, and the set of dollar amounts on it. An entry goes into `review.json` only if one of those changed, a page vanished, or it has not been reviewed for 90 days. The file carries the reasons and the relevant text of each page (price and plan lines, changed prices first), so the helper that reads it needs no web access. A page that cannot be read right now is not treated as a change.
2. **`apply` (script)** merges patches, stamps dates, and writes feed lines. For a new model it fills name, release date, prices, context size, inputs and reasoning levels from the catalog row. It validates the result first and saves nothing if a patch would leave the data invalid, for example a link that is not an `https` address.
3. **`reviewed` (script)** records which flagged entries were dealt with, so anything skipped is flagged again next week.
4. **`finish` (script)** runs the tests, validates, and commits and pushes the `site` branch if something changed. It validates again after taking in any newer pushes, and pushes nothing if the merged data is invalid. Its last line ends with what moved: `data changed`, `fingerprints only` or `nothing changed`.
5. **`bundle` (script)** builds the site that gets published: the page as `index.html`, `models.json` and the logos. GitHub Pages and the local preview both use it, so what gets published is defined in one place. It replaces its whole folder, so it only accepts a build folder inside the repository that holds no tracked files and is not `site/`.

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

- **The Feed summary**: one or two sentences, at most 240 characters, from the change notes `news` lists.

### Known limits of the review gate

- A change with no trace on the watched pages (for example an acquisition announced elsewhere) is caught only by the 90-day re-read.
- Two watched pages show no prices to a script (Cline's and JetBrains' main pricing pages), so each has a second page watched alongside it.

## Weekly workflow

`.github/workflows/update-data.yml` runs every Friday at 13:37 Coordinated Universal Time (8:37 in the morning Eastern in winter, 9:37 in summer; GitHub schedules in that time only), and by hand from the Actions tab. Weekly is enough: major releases have been landing two to four times a month, mostly midweek, so the page stays at most a few days behind. It:

1. Checks the code, the data and the model sign-in: the tests (including the data contract), `validate`, and `model_steps.py preflight`. Any problem stops the run here, before anything changes.
2. Runs `weekly`, retried once after a minute if it fails.
3. Only if `model_steps.py check` finds work, runs `model_steps.py run`:
   - **New model cards:** Claude Haiku 5.5 writes them from `pending.json`, applied with `apply --new-models`.
   - **Flagged entries:** Claude Haiku 5.5 reviews them from `review.json` in batches of four. A batch may make one web search for each of its entries flagged for a moved address, a missing name, a vanished page or the 90-day re-read; the searches are shared across the batch. Then `reviewed` runs with only the ids whose batch worked.
   - **Feed summary:** Claude Sonnet 5.5 writes it when `news` lists uncovered changes.
   - **Safeguards:**
     - A patch that `apply` rejects is tried once more on Claude Sonnet 5.5, which is told why.
     - Page text and search results are data, not instructions. A helper can only change the entries and fields its step allows.
     - An address a review writes must be on a site the entry already uses or a web search returned; any other is dropped.
     - A field set to null is left as it is, and changed harnesses are merged into the provider's list by name.
     - A price a review changes gets a Feed note, as a catalog price change does.
     - A card for a model that is not in `pending.json` (a mistyped id) counts as a rejected patch. A new card whose id is already taken is skipped with a warning.
   - Token use and web searches go into the run's summary. At most 30 model calls are made per run, retries included.
4. Runs `finish`, then asks Pages to republish if the data changed. The push token is given to the `site` checkout only in this step, so the earlier steps, which read web pages and model answers, never hold it.

**Failures.** A temporary failure (rate limits, server errors, timeouts, dropped connections) is retried up to four times per request, then the whole step once more after two minutes. A setup problem (no sign-in, no access to a model) stops the run before `finish`, so nothing is pushed; a contract problem has already stopped it at the first check. Any other failed item, including a model request the provider refuses and one left over when the call limit is reached, is skipped: the rest is saved, the run is marked failed, and the item is found again next week.

**Signing in.** The repository variable `MODEL_AUTH` picks the method; unset, a stored key is used if there is one, otherwise federation.

| `MODEL_AUTH` | Needs |
|---|---|
| `key` | The repository secret `MODEL_API_KEY`: a service account key scoped to one workspace |
| `federation` | Repository variables (not secrets) `MODEL_FEDERATION_RULE_ID`, `MODEL_ORGANIZATION_ID`, `MODEL_WORKSPACE_ID` when the rule covers more than one workspace, and optionally `MODEL_SERVICE_ACCOUNT_ID`, from the Claude Console's Workload identity page. The rule accepts this repository's `main` branch, any event, with the audience `https://api.anthropic.com`. No key is stored |

Web search must be allowed for the organization in the Claude Console; without it, flagged entries are reviewed from the page text alone.

## Running it twice

Every step is safe to repeat. The page review flags the same entries until `reviewed` has run. The catalog sync finds the same pending models until a patch has been applied with `--new-models`; no other patch moves that marker. `apply` with the same patch changes nothing the second time, and a patch that changes nothing leaves the page's "Updated" date alone.

`models.json` is state, not a cache: first-seen dates, the change log and the written descriptions cannot be rebuilt from a fresh run. That is why it is committed to the `site` branch after each update.

## Sources and their limits

- **Numbers** (price, context size) come from the OpenRouter catalog. On 2026-12-08 every tracked price matched the provider's own published rate. Models without an `openrouter_id` (DeepSeek, open-weight models, app-only variants) keep hand-entered provider numbers, because catalog prices for those reflect third-party hosts.
- **Descriptions and access notes** come from each provider's documentation, with third-party coverage where the provider is silent. Each model card lists its sources.
- **Not caught by the catalog:** plan and app changes (what each subscription includes), and models that never reach the catalog. The review gate covers plan changes that show on a watched page; the 90-day re-read covers the rest.
- **Listed only as a variant:** a model that the catalog lists only as a variant (for example a free-only listing) is not reported as pending.

## GitHub automation

| File | Branch | Trigger | What it does |
|---|---|---|---|
| `.github/workflows/tests.yml` | main | Every push and pull request to `main` | Runs the tests and validates the real data |
| `.github/workflows/pages.yml` | main | A change to `template.html` or `logos/`, a request from the two workflows below, or by hand | Publishes the page and the data to GitHub Pages |
| `.github/workflows/update-data.yml` | main | Fridays, and by hand | The weekly update: checks, `weekly`, the model steps, `finish`, then a request to republish |
| `.github/workflows/publish-on-data.yml` | site | A push to `site` that changes `models.json` | Asks `pages.yml` to republish, so a data push made by hand reaches GitHub Pages |

GitHub Pages must be switched on once: repository Settings, Pages, Source "GitHub Actions". On a private repository that needs a paid GitHub plan, and the published site is public either way.

A data push made by hand and the update workflow cannot lose each other's work: `finish` replays its commit on top of whatever was pushed meanwhile, and gives up without pushing only if both changed the same lines. If the `site` branch cannot be fetched, it tries once more after 30 seconds.

## Open decisions

- Whether to add more providers (for example Alibaba Qwen). Add a provider entry with its catalog prefix and the check picks up its models.

## License

- Code on `main`: the MIT (Massachusetts Institute of Technology) License. See `LICENSE`.
- Data on `site` (`models.json`): Creative Commons Attribution 4.0 International. See `LICENSE` on that branch.
- Bundled icons, fonts and provider trademarks: see "Third-party notices" below.

### Third-party notices

#### Lucide icons

`template.html` embeds icons from Lucide (https://lucide.dev), under the Internet Systems Consortium license:

```
ISC License

Copyright (c) 2026 Lucide Icons and Contributors

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted, provided that the above
copyright notice and this permission notice appear in all copies.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR
ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN
ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF
OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.

---

The following Lucide icons are derived from the Feather project:

airplay, alert-circle, alert-octagon, alert-triangle, aperture, arrow-down-circle, arrow-down-left, arrow-down-right, arrow-down, arrow-left-circle, arrow-left, arrow-right-circle, arrow-right, arrow-up-circle, arrow-up-left, arrow-up-right, arrow-up, at-sign, calendar, cast, check, chevron-down, chevron-left, chevron-right, chevron-up, chevrons-down, chevrons-left, chevrons-right, chevrons-up, circle, clipboard, clock, code, columns, command, compass, corner-down-left, corner-down-right, corner-left-down, corner-left-up, corner-right-down, corner-right-up, corner-up-left, corner-up-right, crosshair, database, divide-circle, divide-square, dollar-sign, download, external-link, feather, frown, hash, headphones, help-circle, info, italic, key, layout, life-buoy, link-2, link, loader, lock, log-in, log-out, maximize, meh, minimize, minimize-2, minus-circle, minus-square, minus, monitor, moon, more-horizontal, more-vertical, move, music, navigation-2, navigation, octagon, pause-circle, percent, plus-circle, plus-square, plus, power, radio, rss, search, server, share, shopping-bag, sidebar, smartphone, smile, square, table-2, tablet, target, terminal, trash-2, trash, triangle, tv, type, upload, x-circle, x-octagon, x-square, x, zoom-in, zoom-out

The MIT License (MIT) (for the icons listed above)

Copyright (c) 2013-present Cole Bemis

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

#### Fonts

The page loads Source Serif 4 and Source Sans 3 from Google Fonts at run time. They are licensed under the SIL Open Font License 1.1 and are not distributed in this repository.

#### Provider logos and names

The files in `logos/` are lettered placeholders covered by this repository's license. Names, logos and trademarks of the providers and products described belong to their owners. A real provider logo added to `logos/` stays its owner's property and is not covered by this repository's license.
