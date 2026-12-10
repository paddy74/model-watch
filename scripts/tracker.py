#!/usr/bin/env python3
"""Model tracker: one data file in, one static page out. Standard library only.

Code lives on the main branch. The data file and the built page live on the site branch,
checked out in the site/ folder (or wherever MODEL_WATCH_SITE points).

  tracker.py check            refresh prices and context sizes from the public OpenRouter
                              catalog and list unseen models in pending.json
  tracker.py apply PATCH      merge a small patch (new or changed models and providers)
  tracker.py validate         check the data file
  tracker.py preview          copy the page next to the data so site/ can be served locally
"""
import copy
import datetime
import json
import os
import pathlib
import shutil
import sys
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
SITE = pathlib.Path(os.environ.get("MODEL_WATCH_SITE", ROOT / "site"))
DATA = SITE / "models.json"
PENDING = ROOT / "pending.json"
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


def apply_patch(data, patch, date=None):
    """Upsert models and providers. Dates and changelog entries are stamped here, not by the caller."""
    date = date or today()
    models = {m["id"]: m for m in data["models"]}
    for new in patch.get("models", []):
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
            pending.append({"openrouter_id": c["id"], "provider": prefixes[prefix], "name": c["name"],
                            "released": datetime.date.fromtimestamp(c["created"]).isoformat(),
                            "description": (c.get("description") or "")[:300],
                            "open_weights": bool(c.get("is_open_weight")), **catalog_row(c)})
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
    if command == "check":
        catalog = json.loads(pathlib.Path(argv[2]).read_text())["data"] if len(argv) > 2 else fetch_catalog()
        pending = check(data, catalog)
        save(data)
        save(pending, PENDING)
        print(f"PENDING {len(pending)}")
    elif command == "apply":
        save(apply_patch(data, load(argv[2])))
        PENDING.unlink(missing_ok=True)  # safe to repeat: the same patch applied twice changes nothing
        print("applied")
    elif command == "validate":
        require_valid(data)
        print("valid")
    elif command == "preview":
        print(f"{preview(data)}\nServe it with: python3 -m http.server --directory {SITE}")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
