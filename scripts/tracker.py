#!/usr/bin/env python3
"""Model tracker: one data file in, one static page out. Standard library only.

Code lives on the main branch. The data file and the built page live on the site branch,
checked out in the site/ folder (or wherever MODEL_WATCH_SITE points).

  tracker.py weekly           check + review in one go; prints one line saying what needs a model
  tracker.py check            refresh prices and context sizes from the public OpenRouter
                              catalog, mark retirements, and list unseen models in pending.json
  tracker.py review           re-read the watched pages of providers and tools and list in
                              review.json only the entries whose pages changed or went stale
  tracker.py reviewed [ID..]  record that the listed entries (default: all in review.json) were reviewed
  tracker.py apply PATCH      merge a small patch (new or changed models, providers and tools)
  tracker.py finish NAME EMAIL  run the tests, validate, then commit and push the site branch if needed
  tracker.py validate         check the data file
  tracker.py preview          copy the page next to the data so site/ can be served locally
"""
import copy
import datetime
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
SITE = pathlib.Path(os.environ.get("MODEL_WATCH_SITE", ROOT / "site"))
DATA = SITE / "models.json"
PENDING = ROOT / "pending.json"
FINGERPRINTS = SITE / "fingerprints.json"   # what each watched page looked like at its last review
REVIEW = ROOT / "review.json"               # entries that need a model's attention (read by the helper)
REVIEW_NEXT = ROOT / "review-state.json"    # their new fingerprints, held back until "reviewed" is run
STALE_DAYS = 90                             # even an unchanged entry is re-read this often
CATALOG_URL = "https://openrouter.ai/api/v1/models"

STATUSES = {"current", "preview", "deprecated", "restricted"}
TIERS = {"flagship", "balanced", "fast", "specialized"}
MODEL_REQUIRED = ["id", "provider", "name", "status", "tier", "best_for", "sources"]
CATALOG_FIELDS = ["context_tokens", "max_output_tokens", "price_in", "price_out"]


def today():
    return datetime.date.today().isoformat()


def load(path=DATA):
    return json.loads(pathlib.Path(path).read_text())


def save(data, path=DATA):
    pathlib.Path(path).write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")


def validate(data):
    """Return a list of problems; an empty list means the data is good."""
    problems = []
    providers = {p["id"] for p in data["providers"]}
    seen = set()
    for m in data["models"]:
        mid = m.get("id", "?")
        for field in MODEL_REQUIRED:
            if not m.get(field):
                problems.append(f"{mid}: missing {field}")
        if mid in seen:
            problems.append(f"{mid}: duplicate id")
        seen.add(mid)
        if m.get("provider") not in providers:
            problems.append(f"{mid}: unknown provider {m.get('provider')}")
        if m.get("status") not in STATUSES:
            problems.append(f"{mid}: bad status {m.get('status')}")
        if m.get("tier") not in TIERS:
            problems.append(f"{mid}: bad tier {m.get('tier')}")
    for t in data.get("tools", []):
        for field in ("id", "name", "about", "sources"):
            if not t.get(field):
                problems.append(f"tool {t.get('id', '?')}: missing {field}")
    return problems


def log(data, kind, text, model=None, provider=None, date=None):
    entry = {"date": date or today(), "kind": kind, "model": model, "provider": provider, "text": text}
    entries = data.setdefault("changelog", [])
    if not any((e["date"], e.get("model"), e["text"]) == (entry["date"], model, text) for e in entries):
        entries.insert(0, entry)
        entries.sort(key=lambda e: e["date"], reverse=True)  # newest first; same-day entries keep their order


def apply_patch(data, patch, date=None, pending=None):
    """Upsert models and providers. Dates and changelog entries are stamped here, not by the caller."""
    date = date or today()
    models = {m["id"]: m for m in data["models"]}
    drafts = {row["openrouter_id"]: row for row in pending or []}
    for new in patch.get("models", []):
        draft = drafts.get(new.get("openrouter_id"))
        if draft and "id" not in new:  # a new card: the patch supplies the text, the catalog the rest
            slug = re.sub(r"[^a-z0-9]+", "-", draft["openrouter_id"].split("/", 1)[1].lower()).strip("-")
            new.update({k: v for k, v in draft.items() if k != "description" and k not in new})
            new.setdefault("id", f"{draft['provider']}-{slug}")
            new.setdefault("status", "current")
        old = models.get(new["id"])
        if old is None:
            new.setdefault("first_seen", date)
            new["updated"] = date
            data["models"].append(new)
            log(data, "added", f"{new['name']} added", new["id"], new["provider"], date)
            continue
        changed = {k: v for k, v in new.items() if old.get(k) != v}
        if not changed:
            continue
        if "status" in changed:
            log(data, "status", f"{old['name']} is now {new['status']}", old["id"], old["provider"], date)
        old.update(changed)
        old["updated"] = date
    providers = {p["id"]: p for p in data["providers"]}
    for new in patch.get("providers", []):
        if new["id"] in providers:
            providers[new["id"]].update(new)
        else:
            data["providers"].append(new)
    tools = {t["id"]: t for t in data.setdefault("tools", [])}
    for new in patch.get("tools", []):
        if new["id"] in tools:
            tools[new["id"]].update(new)
        else:
            data["tools"].append(new)
    for entry in patch.get("changelog", []):
        log(data, entry.get("kind", "note"), entry["text"], entry.get("model"), entry.get("provider"),
            entry.get("date", date))
    if "catalog_cursor_next" in data:
        data["catalog_cursor"] = data.pop("catalog_cursor_next")
    data["updated"] = date
    return data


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
        if c is None:
            if m["status"] != "deprecated" and not m.get("catalog_missing"):
                m["catalog_missing"] = date
                log(data, "note", f"{m['name']} left the public catalog; check whether it was retired",
                    m["id"], m["provider"], date)
            continue
        retires = c.get("expiration_date")
        if retires and m["status"] in ("current", "preview"):
            m.update(status="deprecated", retires=retires, updated=date)
            log(data, "status", f"{m['name']} is being retired; it leaves the catalog on {retires}",
                m["id"], m["provider"], date)
        for field, value in catalog_row(c).items():
            if field == "max_output_tokens" and m.get(field):
                continue  # catalog hosts cap replies differently; keep the provider's own figure
            if value is not None and m.get(field) != value:
                if field.startswith("price") and m.get(field) is not None:
                    log(data, "price", f"{m['name']} {field.replace('price_', 'price ')}: "
                        f"${m[field]} to ${value} per million tokens", m["id"], m["provider"], date)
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
            efforts = (c.get("reasoning") or {}).get("supported_efforts") or []
            pending.append({"openrouter_id": c["id"], "provider": prefixes[prefix], "name": c["name"],
                            "released": datetime.date.fromtimestamp(c["created"]).isoformat(),
                            "description": (c.get("description") or "")[:300],
                            "open_weights": bool(c.get("is_open_weight")),
                            "modalities": (c.get("architecture") or {}).get("input_modalities") or ["text"],
                            "reasoning": ", ".join("extra high" if e == "xhigh" else e for e in efforts).capitalize() or None,
                            **catalog_row(c)})
    newest = max([cursor] + [c.get("created", 0) for c in catalog])
    if pending:
        data["catalog_cursor_next"] = newest  # apply moves the marker, so a repeated check finds these again
    else:
        data["catalog_cursor"] = newest
    if data != before:
        data["updated"] = date  # 3. the page's date follows changes found by the check
    data["checked"] = date
    return pending


def fetch_catalog():
    with urllib.request.urlopen(urllib.request.Request(CATALOG_URL, headers={"User-Agent": "model-tracker"}),
                                timeout=30) as response:
        return json.load(response)["data"]


MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec"


def fingerprint(html, final_url, names):
    """Boil a page down to the few things whose change means the entry may be out of date."""
    title = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    title = re.sub(rf"\b({MONTHS})\b|\d+", "", title.group(1).lower() if title else "")  # ignore dates in titles
    plain = re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S | re.I))
    prices = sorted({re.sub(r"[\s,]", "", x) for x in re.findall(r"\$\s?\d[\d,]*(?:\.\d+)?", plain)})[:400]
    host = urllib.parse.urlparse(final_url).netloc
    return {"host": host[4:] if host.startswith("www.") else host, "title": re.sub(r"\W+", " ", title).strip(),
            "prices": prices, "named": any(n.lower() in (title + " " + plain).lower() for n in names)}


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
            return response.geturl(), response.read(6_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return "gone" if error.code in (404, 410) else None
    except Exception:
        return None


def review_targets(data):
    """The entries a model would otherwise have to re-read: the main providers and every tool."""
    for p in data["providers"]:
        if p.get("primary"):
            urls = p.get("watch") or [h["source"] for h in p.get("harnesses", []) if h.get("source")]
            yield {"id": p["id"], "group": "providers", "names": [p.get("watch_name") or p["name"]], "urls": urls}
    for t in data.get("tools", []):
        yield {"id": t["id"], "group": "tools", "names": [t.get("watch_name") or t["name"].split(" (")[0]],
               "urls": t.get("watch") or t.get("sources", [])}


def review(data, state, fetch=fetch_page, date=None):
    """Return (entries that need a model, fingerprints as they are now). An entry is due when a watched
    page changed or vanished, or when it has not been reviewed for STALE_DAYS. First sight sets a baseline."""
    date = date or today()
    due, now = [], {}
    for target in review_targets(data):
        saved = state.get(target["id"])
        pages, reasons = dict((saved or {}).get("pages", {})), []
        for url in target["urls"]:
            got, old = fetch(url), (saved or {}).get("pages", {}).get(url)
            if got is None:
                continue  # unreadable right now is not evidence of change; keep what we had
            if got == "gone":
                if saved and old != "gone":
                    reasons.append(f"{url} no longer exists")
                pages[url] = "gone"
                continue
            pages[url] = fingerprint(got[1], got[0], target["names"])
            if isinstance(old, dict):
                reasons += [f"{reason} ({url})" for reason in page_changes(old, pages[url])]
        last = (saved or {}).get("reviewed", date)
        if (datetime.date.fromisoformat(date) - datetime.date.fromisoformat(last)).days > STALE_DAYS:
            reasons.append(f"not reviewed since {last}")
        now[target["id"]] = {"reviewed": last, "pages": pages}
        if reasons:
            due.append({"id": target["id"], "group": target["group"], "reasons": reasons, "urls": target["urls"]})
    return due, now


def run_review(data):
    """Fingerprints of quiet entries are saved at once; those of due entries wait for "reviewed"."""
    state = load(FINGERPRINTS) if FINGERPRINTS.exists() else {}
    due, now = review(data, state)
    waiting = {d["id"] for d in due}
    state.update({k: v for k, v in now.items() if k not in waiting})
    save(state, FINGERPRINTS)
    entries = {e["id"]: e for e in data["providers"] + data.get("tools", [])}
    save([{**d, "current": {k: v for k, v in entries[d["id"]].items() if k != "catalog_prefixes"}} for d in due], REVIEW)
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
    """Everything after the model's part: tests, validation, then commit and push the site branch."""
    def run(*command, cwd=ROOT):
        return subprocess.run(command, cwd=cwd, capture_output=True, text=True)
    tests = run(sys.executable, "-m", "unittest", "discover", "tests")
    if tests.returncode:
        sys.exit("RESULT tests failed; nothing committed\n" + tests.stderr[-1500:])
    require_valid(load())
    data_changed = run("git", "diff", "--quiet", "-I", '"checked":', "--", "models.json", cwd=SITE).returncode != 0
    if not data_changed:
        run("git", "checkout", "--", "models.json", cwd=SITE)  # drop the date-only change
    state_changed = bool(run("git", "status", "--porcelain", "--", "fingerprints.json", cwd=SITE).stdout.strip())
    if not (data_changed or state_changed):
        return "RESULT nothing changed; publish nothing"
    run("git", "config", "user.name", name, cwd=SITE)
    run("git", "config", "user.email", email, cwd=SITE)
    run("git", "add", "models.json", *(["fingerprints.json"] if FINGERPRINTS.exists() else []), cwd=SITE)
    message = f"Update model data {today()}" if data_changed else f"Update review fingerprints {today()}"
    commit = run("git", "commit", "-m", message, cwd=SITE)
    push = run("git", "push", "origin", "HEAD:site", cwd=SITE)
    if commit.returncode or push.returncode:
        sys.exit("RESULT commit or push failed; publish nothing\n" + (commit.stderr + push.stderr)[-1200:])
    head = run("git", "rev-parse", "--short", "HEAD", cwd=SITE).stdout.strip()
    return f"RESULT pushed {head} to site; " + ("now publish site/models.json to the artifact as models.json"
                                                 if data_changed else "data unchanged, publish nothing")


def require_valid(data):
    problems = validate(data)
    if problems:
        sys.exit("Data problems:\n  " + "\n  ".join(problems))


def preview(data):
    """The page loads models.json at run time, so a local preview is just the page beside the data."""
    require_valid(data)
    out = SITE / "index.html"
    shutil.copyfile(ROOT / "template.html", out)
    return out


def main(argv):
    command = argv[1] if len(argv) > 1 else ""
    data = load()
    if command in ("check", "weekly"):
        catalog = json.loads(pathlib.Path(argv[2]).read_text())["data"] if len(argv) > 2 else fetch_catalog()
        pending = check(data, catalog)
        save(data)
        save(pending, PENDING)
        if command == "check":
            print(f"PENDING {len(pending)}")
        else:
            due = run_review(data)
            print(json.dumps({"pending_models": len(pending), "entries_to_review": len(due),
                              "review_ids": [d["id"] for d in due]}))
    elif command == "review":
        print(f"REVIEW {len(run_review(data))}")
    elif command == "reviewed":
        mark_reviewed(argv[2:])
        print("recorded")
    elif command == "apply":
        pending = load(PENDING) if PENDING.exists() else []
        save(apply_patch(data, load(argv[2]), pending=pending))
        PENDING.unlink(missing_ok=True)  # safe to repeat: the same patch applied twice changes nothing
        print("applied")
    elif command == "finish":
        print(finish(argv[2], argv[3]))
    elif command == "validate":
        require_valid(data)
        print("valid")
    elif command == "preview":
        print(f"{preview(data)}\nServe it with: python3 -m http.server --directory {SITE}")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
