#!/usr/bin/env python3
"""Model tracker: keeps one data file current for one static page. Standard library only.

Code lives on the main branch. The data file lives on the site branch, checked out in the site/ folder.

  tracker.py weekly             refresh prices and context sizes from the public OpenRouter catalog, mark
                                retirements, list unseen models in pending.json, re-read the watched pages and
                                list in review.json the entries whose pages changed; prints what needs a model
  tracker.py apply PATCH [--new-models]  merge a small patch (models, providers, tools, change notes, Feed
                                summary); --new-models marks the patch that answers pending.json
  tracker.py reviewed [ID..]    record that the listed entries (default: all in review.json) were reviewed
  tracker.py news               list the changes the Feed summary does not cover yet
  tracker.py finish NAME EMAIL  run the tests, validate, then commit and push the site branch if needed
  tracker.py bundle [FOLDER]    build the site for GitHub Pages (page, data, logos); no folder means a local preview
  tracker.py validate           check the data file
"""
import copy
import datetime
import html as html_lib
import json
import math
import pathlib
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
DATA = SITE / "models.json"
PENDING = ROOT / "pending.json"
FINGERPRINTS = SITE / "fingerprints.json"   # what each watched page looked like at its last review
REVIEW = ROOT / "review.json"               # entries that need a model's attention (read by the helper)
REVIEW_NEXT = ROOT / "review-state.json"    # their new fingerprints, held back until "reviewed" is run
SUMMARY_LIMIT = 240  # characters in the Feed summary
STALE_DAYS = 90  # even an unchanged entry is re-read this often
PAGE_LIMIT = 30_000_000  # bytes read from one page; Google's cloud price page is about 16.5 million
CATALOG_URL = "https://openrouter.ai/api/v1/models"

STATUSES = {"current", "preview", "deprecated", "restricted"}
TIERS = {"flagship", "balanced", "fast", "specialized"}
# The data contract between models.json and the page. A breaking change to the data layout bumps SCHEMA here,
# in template.html and in the data (through an apply patch) in the same change; the tests check all three.
SCHEMA = 1
FIELDS = {  # every field each kind of entry may hold
    "data": {"schema", "updated", "catalog_cursor", "catalog_cursor_next", "providers", "models", "changelog", "tools", "summary"},
    "models": {"id", "provider", "name", "status", "tier", "best_for", "sources", "api_id", "openrouter_id", "released",
               "notes", "context_tokens", "max_output_tokens", "price_in", "price_out", "price_cached_in", "modalities",
               "reasoning", "open_weights", "access", "first_seen", "updated", "line", "twin_of", "twin_note", "based_on",
               "relation", "replaces", "based_on_name", "retires", "catalog_missing"},
    "providers": {"id", "name", "primary", "catalog_prefixes", "summary", "strengths", "watch_outs", "harnesses", "about",
                  "family", "based_in", "founded", "app", "coding_tool", "watch", "watch_name"},
    "tools": {"id", "name", "kind", "maker", "maker_id", "about", "runs_short", "paid_service", "price_short", "runs",
              "pricing", "strengths", "watch_outs", "sources", "watch", "watch_name", "also"},
    "harnesses": {"name", "kind", "source", "note"},
    "changelog": {"date", "kind", "model", "provider", "text"},
    "summary": {"text", "date", "covers"},
}
REQUIRED = {"models": ["id", "provider", "name", "status", "tier", "best_for", "sources"], "providers": ["id", "name"],
            "tools": ["id", "name", "about", "sources"], "harnesses": [], "changelog": ["date", "kind", "text"],
            "summary": ["text", "date"]}
NUMBERS = ("context_tokens", "max_output_tokens", "price_in", "price_out", "price_cached_in")  # the page does sums with these
CATALOG_MIN = 100  # the public catalog lists several hundred models; far fewer means its format changed


def today():
    return datetime.date.today().isoformat()


def load(path=DATA):
    return json.loads(pathlib.Path(path).read_text())


def save(data, path=DATA):
    pathlib.Path(path).write_text(json.dumps(data, indent=1, ensure_ascii=False, allow_nan=False) + "\n")


def validate(data):
    """Return a list of problems; an empty list means the data is good."""
    problems = []
    if data.get("schema") != SCHEMA:
        problems.append(f"schema: the data is version {data.get('schema')}, the scripts and page expect {SCHEMA}")
    problems += [f"unknown top-level field {k}" for k in sorted(set(data) - FIELDS["data"])]
    entries = [(g, e.get("id", "?"), e) for g in ("models", "providers", "tools") for e in data.get(g, [])]
    entries += [("harnesses", p.get("id", "?"), h) for p in data["providers"] for h in p.get("harnesses") or []]
    entries += [("changelog", e.get("date", "?"), e) for e in data.get("changelog", [])]
    entries += [("summary", "", data["summary"])] if "summary" in data else []
    labels = {"models": "", "providers": "provider ", "tools": "tool ", "harnesses": "a harness of ",
              "changelog": "the change note of ", "summary": "the summary"}
    for group, eid, e in entries:
        problems += [f"{labels[group]}{eid}: missing {k}" for k in REQUIRED[group] if not e.get(k)]
        problems += [f"{labels[group]}{eid}: unknown field {k}" for k in sorted(set(e) - FIELDS[group])]
    providers = {p["id"] for p in data["providers"]}
    seen = set()
    for m in data["models"]:
        mid = m.get("id", "?")
        if mid in seen:
            problems.append(f"{mid}: duplicate id")
        seen.add(mid)
        if m.get("provider") not in providers:
            problems.append(f"{mid}: unknown provider {m.get('provider')}")
        if m.get("status") not in STATUSES:
            problems.append(f"{mid}: bad status {m.get('status')}")
        if m.get("tier") not in TIERS:
            problems.append(f"{mid}: bad tier {m.get('tier')}")
        problems += [f"{mid}: {k} must be a number of at least 0, not {m[k]!r}" for k in NUMBERS
                     if m.get(k) is not None and (type(m[k]) not in (int, float) or not math.isfinite(m[k]) or m[k] < 0)]
    for m in data["models"]:  # family links must point at a tracked model, and a model cannot descend from itself
        for field in ("based_on", "replaces", "twin_of"):
            if m.get(field) and (m[field] not in seen or m[field] == m.get("id")):
                problems.append(f"{m.get('id', '?')}: {field} must be the id of another tracked model, not {m[field]}")
        parent, hops = m.get("based_on"), 0
        while parent and hops <= len(seen):
            parent, hops = next((x.get("based_on") for x in data["models"] if x.get("id") == parent), None), hops + 1
        if hops > len(seen):
            problems.append(f"{m.get('id', '?')}: based_on links form a loop")
    for e in data["providers"] + data.get("tools", []) + data["models"]:  # the page turns these into links
        urls = (e.get("sources") or []) + (e.get("watch") or []) + [h.get("source") for h in e.get("harnesses") or []]
        problems += [f"{e.get('id', '?')}: not a plain https address: {u}" for u in urls if u and not plain_address(u)]
    if len(data.get("summary", {}).get("text", "")) > SUMMARY_LIMIT:
        problems.append(f"summary: longer than {SUMMARY_LIMIT} characters")
    return problems


def plain_address(url):
    """An https address with a plain host name. Browsers read "\\" as "/" where Python does not, so an address
    like https://evil.example\\@good.example/ would show one site to the checks and open another."""
    url = str(url)
    if not url.startswith("https://") or re.search(r"[\\\s]", url):
        return False
    return bool(re.fullmatch(r"[a-z0-9.-]+(:\d+)?", urllib.parse.urlsplit(url).netloc.lower()))


def log(data, kind, text, model=None, provider=None, date=None):
    entry = {"date": date or today(), "kind": kind, "model": model, "provider": provider, "text": text}
    entries = data.setdefault("changelog", [])
    if not any((e["date"], e.get("model"), e["text"]) == (entry["date"], model, text) for e in entries):
        entries.insert(0, entry)
        entries.sort(key=lambda e: e["date"], reverse=True)  # newest first; same-day entries keep their order


PRICE_WORDS = {"price_in": "input", "price_out": "output", "price_cached_in": "cached input"}


def money(value):
    """$8, $0.50, $0.025: whole dollars bare, otherwise at least two decimal places."""
    text = f"{value:.4f}".rstrip("0")
    return "$" + (text.rstrip(".") if text.endswith(".") else text if len(text.partition(".")[2]) >= 2 else text + "0")


def log_price(data, m, field, value, date):
    """A Feed note for a price change; a first price is not a change."""
    if field in PRICE_WORDS and all(type(x) in (int, float) for x in (m.get(field), value)) and m[field] != value:
        log(data, "price", f"{m['name']} {PRICE_WORDS[field]} price changed from {money(m[field])} to "
            f"{money(value)} per million tokens", m["id"], m["provider"], date)


STATUS_WORDS = {"deprecated": "is being retired", "restricted": "is now restricted", "current": "is now generally available",
                "preview": "is in preview"}


def apply_patch(data, patch, date=None, pending=None):
    """Upsert models, providers and tools. Dates and change notes are stamped here, not by the caller.
    Pass the pending list only with the new-models patch: that is what moves the catalog marker on."""
    date = date or today()
    def content():
        return json.dumps([data["models"], data["providers"], data.get("tools") or [], data.get("changelog") or [], data.get("summary")])
    before = content()
    models = {m["id"]: m for m in data["models"]}
    drafts = {row["openrouter_id"]: row for row in pending or []}
    for new in patch.get("models", []):
        draft = drafts.get(new.get("openrouter_id"))
        if draft and "id" not in new:  # a new card: the patch supplies the text, the catalog the rest
            slug = re.sub(r"[^a-z0-9]+", "-", draft["openrouter_id"].split("/", 1)[1].lower()).strip("-")
            if f"{draft['provider']}-{slug}" in models:  # never overwrite a card already there
                print(f"skipped {draft['openrouter_id']}: the id {draft['provider']}-{slug} is taken", file=sys.stderr)
                continue
            new.update({k: v for k, v in draft.items() if k not in ("description", "context", "siblings") and k not in new})
            new["name"] = new["name"].split(": ")[-1]  # the catalog writes "Provider: Model"
            new.setdefault("id", f"{draft['provider']}-{slug}")
            new.setdefault("status", "current")
        if "id" not in new:
            raise ValueError(f"a model in the patch has no id and no pending openrouter_id: {str(new)[:120]}")
        old = models.get(new["id"])
        if old is None:
            new.setdefault("first_seen", date)
            new["updated"] = date
            data["models"].append(new)
            models[new["id"]] = new  # a second card with the same id in this patch is then skipped as taken
            log(data, "added", f"{new.get('name', new['id'])} added", new["id"], new.get("provider"), date)
            continue
        changed = {k: v for k, v in new.items() if old.get(k) != v}
        if not changed:
            continue
        if "status" in changed:
            log(data, "status", f"{old['name']} {STATUS_WORDS.get(new['status'], 'is now ' + str(new['status']))}", old["id"], old["provider"], date)
        for field, value in changed.items():
            log_price(data, old, field, value, date)
        old.update(changed)
        old["updated"] = date
    for group in ("providers", "tools"):
        known = {e["id"]: e for e in data.setdefault(group, [])}
        for new in patch.get(group, []):
            if new.get("id") in known:
                known[new["id"]].update(new)
            else:
                data[group].append(new)
    for entry in patch.get("changelog", []):
        log(data, entry.get("kind", "note"), entry["text"], entry.get("model"), entry.get("provider"),
            entry.get("date", date))
    if "schema" in patch:  # a data migration: see SCHEMA
        data["schema"] = patch["schema"]
    text = (patch.get("summary") or "").strip()
    if text:  # the short written summary at the top of the Feed, and how many change notes it covers
        same = text == data.get("summary", {}).get("text")
        data["summary"] = {"text": text, "date": data["summary"]["date"] if same else date, "covers": len(data.get("changelog", []))}
    if pending is not None and "catalog_cursor_next" in data:
        data["catalog_cursor"] = data.pop("catalog_cursor_next")
    if before != content():
        data["updated"] = date
    return data


def news(data):
    """The change notes the Feed summary does not cover yet. New notes go to the front of the list, so they
    are counted from there; a note added with an old date can be miscounted by one."""
    notes, summary = data.get("changelog", []), data.get("summary", {})
    names = {p["id"]: p["name"] for p in data["providers"]}
    return {"current_summary": summary.get("text", ""),
            "changes": [{"date": e["date"], "provider": names.get(e.get("provider"), ""), "text": e["text"]}
                        for e in notes[:max(0, len(notes) - summary.get("covers", 0))]]}




def catalog_row(c):
    """Reduce one catalog entry to the fields the tracker keeps. Prices become dollars per million tokens."""
    price = c.get("pricing") or {}
    top = c.get("top_provider") or {}

    def per_million(value):
        return round(float(value) * 1e6, 4) if value not in (None, "") else None

    return {"context_tokens": c.get("context_length"), "max_output_tokens": top.get("max_completion_tokens"),
            "price_in": per_million(price.get("prompt")), "price_out": per_million(price.get("completion")),
            "price_cached_in": per_million(price.get("input_cache_read"))}


def check(data, catalog, date=None):
    """Sync numeric fields for tracked models and return catalog models not seen before."""
    date = date or today()
    before = copy.deepcopy(data)
    by_id = {c["id"]: c for c in catalog}
    for m in data["models"]:
        cid = m.get("openrouter_id")
        if not cid:
            continue
        c = by_id.get(cid)
        if c is not None:
            m.pop("catalog_missing", None)  # listed again
        if c is None:
            if m["status"] != "deprecated" and not m.get("catalog_missing"):
                m["catalog_missing"] = date
                log(data, "note", f"{m['name']} is no longer listed in the public catalog and may have been retired",
                    m["id"], m["provider"], date)
            continue
        retires = c.get("expiration_date")
        if retires and m["status"] in ("current", "preview"):
            m.update(status="deprecated", retires=retires, updated=date)
            log(data, "status", f"{m['name']} is being retired on {retires}",
                m["id"], m["provider"], date)
        for field, value in catalog_row(c).items():
            if field == "max_output_tokens" and m.get(field):
                continue  # catalog hosts cap replies differently; keep the provider's own figure
            if value is not None and m.get(field) != value:
                log_price(data, m, field, value, date)
                m[field] = value
                m["updated"] = date
    prefixes = {pre: p["id"] for p in data["providers"] for pre in p.get("catalog_prefixes", [])}
    tracked = {m.get("openrouter_id") for m in data["models"]}
    cursor = data.get("catalog_cursor", 0)
    pending = []
    for c in catalog:
        prefix, _, name = c["id"].partition("/")
        outputs = (c.get("architecture") or {}).get("output_modalities") or ["text"]
        if (prefix in prefixes and ":" not in name and c["id"] not in tracked
                and c.get("created", 0) > cursor and outputs == ["text"]):
            order = ["none", "minimal", "low", "medium", "high", "xhigh", "max"]
            efforts = sorted((c.get("reasoning") or {}).get("supported_efforts") or [],
                             key=lambda e: order.index(e) if e in order else len(order))
            pending.append({"openrouter_id": c["id"], "provider": prefixes[prefix], "name": c["name"],
                            "released": datetime.date.fromtimestamp(c["created"]).isoformat(),
                            "description": (c.get("description") or "")[:300],
                            "open_weights": bool(c.get("is_open_weight")),
                            "modalities": (c.get("architecture") or {}).get("input_modalities") or ["text"],
                            "reasoning": ", ".join("extra high" if e == "xhigh" else e for e in efforts).capitalize() or None,
                            # the provider's tracked models, so the helper can name a family link by id
                            "siblings": [{"id": m["id"], "name": m["name"], "line": m.get("line")}
                                         for m in data["models"] if m["provider"] == prefixes[prefix]],
                            **catalog_row(c)})
    if pending:  # applying the new-models patch moves the marker to here; until then a repeated check finds these again
        data["catalog_cursor_next"] = max(c.get("created", 0) for c in catalog)
    if (data["models"], data.get("changelog")) != (before["models"], before.get("changelog")):
        data["updated"] = date  # the page's date follows real changes only
    return pending


def check_catalog_shape(data, catalog):
    """Stop before saving anything if the catalog no longer looks the way this script reads it."""
    if not isinstance(catalog, list) or len(catalog) < CATALOG_MIN:
        raise ValueError(f"the catalog lists {len(catalog) if isinstance(catalog, list) else 'no'} models; expected at least {CATALOG_MIN}")
    unreadable = sum(1 for c in catalog if not isinstance(c, dict) or not c.get("id") or not isinstance(c.get("pricing"), dict))
    if unreadable > len(catalog) // 10:
        raise ValueError(f"{unreadable} catalog rows have no id or pricing; its format may have changed")
    listed = {c.get("id") for c in catalog if isinstance(c, dict)}
    watched = [m["openrouter_id"] for m in data["models"]
               if m.get("openrouter_id") and m.get("status") != "deprecated" and not m.get("catalog_missing")]
    gone = [cid for cid in watched if cid not in listed]
    if len(gone) > max(2, len(watched) // 4):
        raise ValueError(f"{len(gone)} of {len(watched)} tracked models vanished from the catalog at once: {', '.join(gone[:5])}")


def fetch_catalog():
    with urllib.request.urlopen(urllib.request.Request(CATALOG_URL, headers={"User-Agent": "model-tracker"}),
                                timeout=30) as response:
        return json.load(response).get("data")


MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec"


def fingerprint(html, final_url, names):
    """Boil a page down to the few things whose change means the entry may be out of date."""
    title = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    title = re.sub(rf"\b({MONTHS})\b|\d+", "", title.group(1).lower() if title else "")  # ignore dates in titles
    plain = re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S | re.I))
    prices = {re.sub(r"[\s,]", "", x) for x in re.findall(r"\$\s?\d[\d,]*(?:\.\d+)?", plain)}
    prices = sorted(x for x in prices if len(x.partition(".")[2]) <= 3)[:400]  # skip machine-rate noise like $0.131077
    host = urllib.parse.urlparse(final_url).netloc
    return {"host": host[4:] if host.startswith("www.") else host, "title": re.sub(r"\W+", " ", title).strip(),
            "prices": prices, "named": any(n.lower() in (title + " " + plain).lower() for n in names)}


def page_lines(html):
    """The visible text of a page, one line per block or table row."""
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S | re.I)
    text = re.sub(r"</t[dh]>", " | ", text, flags=re.I)
    text = re.sub(r"<br\s*/?>|</(p|div|li|tr|h\d|section|dt|dd|summary)>", "\n", text, flags=re.I)
    text = html_lib.unescape(re.sub(r"<[^>]+>", " ", text))
    return [line for line in (re.sub(r"\s+", " ", raw).strip(" |") for raw in text.split("\n")) if len(line) > 2]


WORTH_READING = re.compile(r"\$\s?\d|per month|a month|/mo\b|\d\s+credits|free (tier|plan)|deprecat|retir|renamed|formerly|acquir", re.I)


def extract(html, focus=(), cap=4000):
    """The lines a reviewer needs: prices, plans and rename notices. Lines holding a focus string come first."""
    lines = list(dict.fromkeys(line[:300] for line in page_lines(html) if WORTH_READING.search(line)))
    lines.sort(key=lambda line: not any(f in line.replace(",", "").replace(" ", "") for f in focus))  # stable
    out, used = [], 0
    for line in lines:
        if used + len(line) > cap:
            break
        out.append(line)
        used += len(line) + 1
    return "\n".join(out)


def mentions(html, name, cap=1500):
    """Lines of a page that mention a model by name, for writing its card."""
    wanted = name.split(": ")[-1].lower()
    lines = list(dict.fromkeys(line[:300] for line in page_lines(html) if wanted in line.lower()))
    return "\n".join(lines)[:cap]


def add_context(pending, data, fetch=None):
    """Attach to each pending model what its maker's own pages say about it."""
    fetch = fetch or fetch_page
    providers = {p["id"]: p for p in data["providers"]}
    pages = {}
    for row in pending:
        found = []
        for url in providers[row["provider"]].get("watch", []):
            if url not in pages:
                pages[url] = fetch(url)
            if isinstance(pages[url], tuple) and mentions(pages[url][1], row["name"]):
                found.append(f"From {url}:\n" + mentions(pages[url][1], row["name"]))
        row["context"] = "\n\n".join(found)[:3000]
    return pending


def page_changes(old, new):
    """Reasons to think a page now says something different. Cosmetic edits give none."""
    reasons = []
    if old["host"] != new["host"]:
        reasons.append(f"address moved from {old['host']} to {new['host']}")
    if old["named"] and not new["named"]:
        reasons.append("the product name is no longer on the page")
    if old["title"] != new["title"]:
        reasons.append(f"page title changed to '{new['title'][:60]}'")
    if old["prices"] and new["prices"] and old["prices"] != new["prices"]:
        added, gone = sorted(set(new["prices"]) - set(old["prices"])), sorted(set(old["prices"]) - set(new["prices"]))
        reasons.append(f"prices changed (new: {', '.join(added[:6]) or 'none'}; gone: {', '.join(gone[:6]) or 'none'})")
    return reasons


def fetch_page(url):
    """(final address, text) for a readable page, "gone" for a missing one, None when it cannot be read right now."""
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; model-watch review)"})
        with urllib.request.urlopen(request, timeout=20) as response:
            raw = response.read(PAGE_LIMIT)
            if len(raw) == PAGE_LIMIT:  # cut off: drop the broken tail, or a price sliced in half reads as a new price
                raw = raw[:raw.rfind(b">") + 1]
            return response.geturl(), raw.decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return "gone" if error.code in (404, 410) else None
    except Exception:
        return None


def review_targets(data):
    """The entries a model would otherwise have to re-read: the main providers, any other provider that
    names pages to watch, and every tool."""
    for p in data["providers"]:
        if p.get("primary") or p.get("watch"):
            urls = p.get("watch") or [h["source"] for h in p.get("harnesses", []) if h.get("source")]
            yield {"id": p["id"], "group": "providers", "names": [p.get("watch_name") or p["name"]], "urls": urls}
    for t in data.get("tools", []):
        yield {"id": t["id"], "group": "tools", "names": [t.get("watch_name") or t["name"].split(" (")[0]],
               "urls": t.get("watch") or t.get("sources", [])}


def review(data, state, fetch=fetch_page, date=None):
    """Return (entries that need a model, fingerprints as they are now, raw pages). An entry is due when a
    watched page changed or vanished, or when it has not been reviewed for STALE_DAYS. First sight sets a baseline."""
    date = date or today()
    due, now, raw = [], {}, {}
    for target in review_targets(data):
        saved = state.get(target["id"])
        pages, reasons = dict((saved or {}).get("pages", {})), []
        for url in target["urls"]:
            got, old = fetch(url), (saved or {}).get("pages", {}).get(url)
            if got is None:
                continue  # unreadable right now is not evidence of change; keep what we had
            if got == "gone":
                if isinstance(old, dict):  # it was readable at the last review
                    reasons.append(f"{url} no longer exists")
                elif old is None:
                    print(f"warning: {target['id']} watches {url}, which cannot be found", file=sys.stderr)
                pages[url] = "gone"
                continue
            pages[url] = fingerprint(got[1], got[0], target["names"])
            raw[url] = got[1]
            if isinstance(old, dict):
                reasons += [f"{reason} ({url})" for reason in page_changes(old, pages[url])]
        last = (saved or {}).get("reviewed", date)
        if (datetime.date.fromisoformat(date) - datetime.date.fromisoformat(last)).days > STALE_DAYS:
            reasons.append(f"not reviewed since {last}")
        now[target["id"]] = {"reviewed": last, "pages": pages}
        if reasons:
            due.append({"id": target["id"], "group": target["group"], "reasons": reasons, "urls": target["urls"]})
    return due, now, raw


def run_review(data):
    """Fingerprints of quiet entries are saved at once; those of due entries wait for "reviewed"."""
    state = load(FINGERPRINTS) if FINGERPRINTS.exists() else {}
    due, now, raw = review(data, state)
    waiting = {d["id"] for d in due}
    state.update({k: v for k, v in now.items() if k not in waiting})
    save(state, FINGERPRINTS)
    entries = {e["id"]: e for e in data["providers"] + data.get("tools", [])}
    for d in due:  # hand the helper the text itself, with the changed prices first, so it needs no web access
        focus = re.findall(r"\$[\d.]+", " ".join(d["reasons"]))
        d["pages_text"] = {url: extract(raw[url], focus) for url in d["urls"] if url in raw}
        d["current"] = {k: v for k, v in entries[d["id"]].items() if k not in ("catalog_prefixes", "watch", "watch_name")}
        if d["group"] == "providers":  # prices the catalog sync cannot keep current, so a page change is the only signal
            d["uncatalogued_models"] = [{k: m.get(k) for k in ("id", "name", "price_in", "price_out", "price_cached_in")}
                                        for m in data["models"] if m["provider"] == d["id"] and not m.get("openrouter_id")]
    save(due, REVIEW)
    save({k: now[k] for k in waiting}, REVIEW_NEXT)
    return due


def mark_reviewed(ids, date=None):
    waiting = load(REVIEW_NEXT) if REVIEW_NEXT.exists() else {}
    state = load(FINGERPRINTS) if FINGERPRINTS.exists() else {}
    for key in ids or list(waiting):
        if key in waiting:
            state[key] = {**waiting.pop(key), "reviewed": date or today()}
    save(state, FINGERPRINTS)
    save(waiting, REVIEW_NEXT)


def finish(name, email):
    """Everything after the model's part: tests, validation, then commit and push the site branch.
    The last word of a successful RESULT line says what moved: "data changed", "fingerprints only" or "nothing changed"."""
    def run(*command, cwd=SITE):
        return subprocess.run(command, cwd=cwd, capture_output=True, text=True)
    tests = run(sys.executable, "-m", "unittest", "discover", "tests", cwd=ROOT)
    if tests.returncode:
        sys.exit("RESULT tests failed; nothing committed\n" + tests.stderr[-1500:])
    require_valid(load())
    changed = run("git", "status", "--porcelain", "--", "models.json", "fingerprints.json").stdout
    if not changed.strip():
        return "RESULT nothing changed"
    what = "data changed" if "models.json" in changed else "fingerprints only"
    run("git", "config", "user.name", name)
    run("git", "config", "user.email", email)
    run("git", "add", "models.json", *(["fingerprints.json"] if FINGERPRINTS.exists() else []))
    commit = run("git", "commit", "-m", f"chore(data): update model data {today()}" if what == "data changed" else f"chore(data): update review fingerprints {today()}")
    if commit.returncode:
        sys.exit("RESULT commit failed\n" + commit.stderr[-800:])
    for attempt in (1, 2):  # another writer may have pushed since this run cloned: replay our commit on top
        pull = run("git", "pull", "--rebase", "origin", "site")
        said = pull.stdout + pull.stderr
        if pull.returncode and ("CONFLICT" in said or "could not apply" in said):
            run("git", "rebase", "--abort")
            sys.exit("RESULT another update changed the same lines; nothing pushed. "
                     "The next run starts from the newer data.\n" + said[-600:])
        if pull.returncode:
            run("git", "rebase", "--abort")
            if attempt == 2:
                sys.exit("RESULT could not fetch the site branch; nothing pushed\n" + said[-600:])
            time.sleep(30)
            continue
        problems = validate(load())  # the merged file is what gets published
        if problems:
            sys.exit("RESULT the merged data is invalid; nothing pushed\n" + "\n".join(problems))
        push = run("git", "push", "origin", "HEAD:site")
        if not push.returncode:
            break
    else:
        sys.exit("RESULT push failed\n" + push.stderr[-800:])
    return f"RESULT pushed {run('git', 'rev-parse', '--short', 'HEAD').stdout.strip()} to site; {what}"


def require_valid(data):
    problems = validate(data)
    if problems:
        sys.exit("Data problems:\n  " + "\n  ".join(problems))


def bundle(data, folder=None):
    """Build the site: the page as index.html, the data and the logos. This is the one place that says what gets
    published; GitHub Pages builds it into a folder, and with no folder it is a local preview."""
    require_valid(data)
    out = (pathlib.Path(folder) if folder else ROOT / "preview").resolve()
    tracked = subprocess.run(["git", "ls-files", "--", str(out)], cwd=ROOT, capture_output=True, text=True).stdout
    if out == ROOT or out == SITE or SITE in out.parents or ROOT not in out.parents or tracked.strip():
        sys.exit(f"bundle replaces the whole folder; {out} is not a build folder inside the repository")
    shutil.rmtree(out, ignore_errors=True)
    (out / "logos").mkdir(parents=True)
    shutil.copyfile(ROOT / "template.html", out / "index.html")
    shutil.copyfile(DATA, out / "models.json")
    for logo in sorted((ROOT / "logos").glob("*.svg")):
        shutil.copyfile(logo, out / "logos" / logo.name)
    return sorted(str(f.relative_to(out)) for f in out.rglob("*") if f.is_file())


def main(argv):
    command = argv[1] if len(argv) > 1 else ""
    data = load()
    if command == "weekly":
        try:
            catalog = fetch_catalog()
            check_catalog_shape(data, catalog)
            pending = check(data, catalog)
        except ValueError as error:  # nothing has been saved yet
            sys.exit(f"Catalog problem, nothing updated: {error}")
        save(data)
        PENDING.unlink(missing_ok=True)
        if pending:
            save(add_context(pending, data), PENDING)
        due = run_review(data)
        print(json.dumps({"pending_models": len(pending), "entries_to_review": len(due),
                          "review_ids": [d["id"] for d in due]}))
    elif command == "reviewed":
        mark_reviewed(argv[2:])
        print("recorded")
    elif command == "apply":
        new_models = "--new-models" in argv[3:]  # only this patch uses pending.json and moves the catalog marker on
        try:  # nothing is saved unless the result is valid, so a bad patch can simply be corrected and applied again
            new = apply_patch(data, load(argv[2]), pending=(load(PENDING) if PENDING.exists() else []) if new_models else None)
        except Exception as error:  # a malformed patch, whatever its shape
            sys.exit(f"Data problems:\n  the patch could not be applied: {error!r}")
        require_valid(new)
        save(new)
        if new_models:
            PENDING.unlink(missing_ok=True)  # safe to repeat: the same patch applied twice changes nothing
        print("applied")
    elif command == "news":
        print(json.dumps(news(data), indent=1))
    elif command == "finish":
        print(finish(argv[2], argv[3]))
    elif command == "bundle":
        folder = argv[2] if len(argv) > 2 else None
        files = bundle(data, folder)
        print(f"BUNDLE {folder or ROOT / 'preview'}: " + ", ".join(files))
        if not folder:
            print(f"Serve it with: python3 -m http.server --directory {ROOT / 'preview'}")
    elif command == "validate":
        require_valid(data)
        print("valid")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
