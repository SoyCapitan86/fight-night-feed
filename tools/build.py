#!/usr/bin/env python3
"""Builds feed.json from data/events.json and data/fighters.json.

    python3 tools/build.py              fetch anything stale from Wikipedia, then build
    python3 tools/build.py --all        refetch every fighter, for example after changing the parser
    python3 tools/build.py --offline    build from the saved Wikipedia data only
    python3 tools/build.py --check      as --offline, but only report problems

Standard library only.
"""
import datetime as dt
import html
import json
import pathlib
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).resolve().parent.parent
UK = ZoneInfo("Europe/London")
CHANNELS = {"bbc", "c5", "dazn", "itv", "netflix", "prime", "youtube", "sky", "tnt"}
STATUSES = {"scheduled", "postponed", "cancelled"}
NEAR = {"England", "Scotland", "Wales", "Northern Ireland", "Ireland", "Denmark", "Germany", "France", "Spain", "Poland"}
FLAGS = {
    "England": "🏴󠁧󠁢󠁥󠁮󠁧󠁿", "Scotland": "🏴󠁧󠁢󠁳󠁣󠁴󠁿", "Wales": "🏴󠁧󠁢󠁷󠁬󠁳󠁿", "Northern Ireland": "🇬🇧", "Great Britain": "🇬🇧",
    "Ireland": "🇮🇪", "United States": "🇺🇸", "Puerto Rico": "🇵🇷", "Mexico": "🇲🇽", "Japan": "🇯🇵", "Australia": "🇦🇺",
    "Philippines": "🇵🇭", "Kazakhstan": "🇰🇿", "Denmark": "🇩🇰", "Russia": "🇷🇺", "Canada": "🇨🇦", "Ukraine": "🇺🇦",
    "New Zealand": "🇳🇿", "Albania": "🇦🇱", "Sweden": "🇸🇪", "Romania": "🇷🇴", "Thailand": "🇹🇭", "France": "🇫🇷",
    "DR Congo": "🇨🇩", "Argentina": "🇦🇷", "Spain": "🇪🇸", "Germany": "🇩🇪", "South Africa": "🇿🇦", "Ghana": "🇬🇭", "Italy": "🇮🇹",
    "Venezuela": "🇻🇪", "Colombia": "🇨🇴", "Cuba": "🇨🇺", "Poland": "🇵🇱", "Netherlands": "🇳🇱", "Nigeria": "🇳🇬",
    "Dominican Republic": "🇩🇴", "Brazil": "🇧🇷", "China": "🇨🇳", "India": "🇮🇳", "Uzbekistan": "🇺🇿", "Cuba": "🇨🇺",
    "Armenia": "🇦🇲", "Belarus": "🇧🇾",
}


def slug(name):
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


# ---------------------------------------------------------------- ring walks

def gap_after(bout):
    """Usual minutes from one ring walk to the next: the bout itself, plus walks, anthems and results."""
    rounds, women = bout.get("rounds") or 10, bout.get("women", False)
    per_round = 3 if women else 4            # two-minute rounds, plus the minute's rest
    return round(rounds * per_round * 0.72) + 16


def estimate(event):
    """Returns (start, start_basis, [(walk, basis)...]) with the main event first, all in UK time."""
    def parse(v):
        return dt.datetime.fromisoformat(v).replace(tzinfo=UK) if v else None

    day = dt.date.fromisoformat(event["date"])
    start, start_basis = parse(event.get("start")), "listed"
    main = parse(event.get("mainWalk"))
    main_basis = event.get("mainWalkBasis", "estimate")
    near = event.get("country") in NEAR
    if main is None:
        main_basis = "typical"
        if near:
            main = dt.datetime.combine(day, dt.time(22, 15), UK)
        elif event.get("country") in ("United States", "Canada", "Mexico", "Puerto Rico"):
            main = dt.datetime.combine(day + dt.timedelta(1), dt.time(4, 0), UK)
        elif start:
            main = start + dt.timedelta(hours=3, minutes=30)
        else:
            return None, "typical", [(None, "typical")] * len(event["bouts"])
    if start is None:
        start_basis = "typical"
        start = (dt.datetime.combine(day, dt.time(19, 0), UK) if near and main.hour >= 20
                 else main - dt.timedelta(hours=4))

    # Work in UTC so a clock change overnight cannot bend the gaps.
    u = dt.timezone.utc
    walks = [main.astimezone(u)]
    for bout in event["bouts"][1:]:
        walks.append(walks[-1] - dt.timedelta(minutes=gap_after(bout)))
    first_possible = start.astimezone(u) + dt.timedelta(minutes=10)
    if len(walks) > 1 and walks[-1] < first_possible < walks[0]:
        squeeze = (walks[0] - first_possible) / (walks[0] - walks[-1])
        walks = [walks[0] - (walks[0] - w) * squeeze for w in walks]

    def to5(t):
        return dt.datetime.fromtimestamp(round(t.timestamp() / 300) * 300, u)

    rows = [(walks[0], main_basis)] + [(to5(w), "typical" if main_basis == "typical" else "estimate") for w in walks[1:]]
    for i, bout in enumerate(event["bouts"]):
        if bout.get("walk"):
            rows[i] = (parse(bout["walk"]), "listed")
    return start, start_basis, rows


# ---------------------------------------------------------------- Wikipedia

def api(**params):
    url = "https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(dict(params, format="json", formatversion=2))
    for _ in range(8):
        time.sleep(1)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "FightNightFeed/1.0 (small personal boxing listings feed)"})
            return json.load(urllib.request.urlopen(req, timeout=30))
        except urllib.error.HTTPError as e:
            if e.code != 429:
                raise
            time.sleep(min(int(e.headers.get("Retry-After") or 10), 60))
    raise SystemExit("Wikipedia is still rate limiting us. Try again later, or build with --offline.")


def plain(s):
    s = re.sub(r"<ref[^>/]*/>", "", s)
    s = re.sub(r"<ref.*?</ref>", "", s, flags=re.S)
    s = re.sub(r"<br\s*/?>", ", ", s)
    s = re.sub(r"</?[a-z][^>]*>", "", s)
    s = re.sub(r"\[\[(?:[^\[\]]*\|)?([^\[\]]*)\]\]", r"\1", s)
    s = re.sub(r"\{\{(?:refn|sfn|efn|cite)[^{}]*(?:\{\{[^{}]*\}\}[^{}]*)*\}\}", "", s, flags=re.I)
    s = re.sub(r"\{\{(?:yes2?|no2?|draw|okay|n/a|sort|dts|nowrap|small|smaller|abbr|center)\|([^{}|]*)[^{}]*\}\}", r"\1", s, flags=re.I)
    s = re.sub(r"\{\{(?:small|nowrap)\|(.*)\}\}", r"\1", s, flags=re.I)
    s = re.sub(r"\{\{(?:plainlist|ubl|unbulleted list|hlist)\s*\|", "", s, flags=re.I)
    s = re.sub(r"\{\{[^{}]*\}\}", "", s)
    s = s.replace("'''", "").replace("''", "")
    return re.sub(r"\s+", " ", html.unescape(s)).strip(" |,")


def cell(raw):
    raw = re.sub(r'^\s*(?:(?:style|align|rowspan|colspan|class|data-sort-value|width|bgcolor)\s*=\s*(?:"[^"]*"|[^\s|]+)\s*;?\s*)+\|', "", raw)
    return plain(raw)


def history(text):
    m = re.search(r"^==+\s*Professional (?:boxing )?record.*?==+\s*$", text, re.M | re.I)
    at = m.end() if m else text.find("{{BoxingRecordSummary")
    if at < 0:
        return []
    body = text[at:]
    end = re.search(r"^==[^=]", body, re.M)
    body = body[:end.start()] if end else body
    table = re.search(r"\{\|.*?^\|\}", body, re.M | re.S)
    if not table:
        return []
    rows = []
    for chunk in re.split(r"^\|-.*$", table.group(0), flags=re.M):
        cells = []
        for line in chunk.split("\n"):
            if line.startswith("|") and not line.startswith(("|}", "{|")):
                cells += re.split(r"\|\|", line[1:])
            elif cells and line and not line.startswith(("!", "|}")):
                cells[-1] += " " + line
        outcome = next((k for k in ("Win", "Loss", "Draw", "NC") if len(cells) > 1 and re.search(rf"\b{k}\b", cells[1])), None)
        if not outcome or len(cells) < 7:
            continue
        c = [cell(x) for x in cells] + [""] * 3
        rows.append(dict(result=outcome, opponent=c[3], method=c[4], round=c[5], date=c[6].replace(",", "") if re.match(r"\d", c[6]) else c[6],
                         place=c[7], note=re.sub(r"\s*;\s*,?\s*|,\s*;\s*", "; ", c[8]).strip("; ")))
    return rows


def field(box, *names):
    for n in names:
        m = re.search(r"\|[ \t]*" + n + r"[ \t]*=[ \t]*([^\n]*)", box)
        if m and m.group(1).strip():
            return m.group(1).strip()
    return ""


def number(s):
    m = re.match(r"\s*(\d+)", s)
    return int(m.group(1)) if m else None


def to_cm(raw):
    s = plain(raw)
    m = re.search(r"\{\{convert\|(\d+(?:\.\d+)?)\|in", raw)
    if m:
        return round(float(m.group(1)) * 2.54)
    frac = re.compile(r"(\d+(?:\.\d+)?)(?:\s*\+?\s*(\d)/(\d))?")
    m = re.search(r"(\d)\s*(?:ft|')\s*(?:" + frac.pattern + r"\s*(?:in|\"))?", s)
    if m:
        inches = int(m.group(1)) * 12 + float(m.group(2) or 0) + (int(m.group(3)) / int(m.group(4)) if m.group(3) else 0)
        return round(inches * 2.54)
    m = re.search(r"(\d(?:\.\d+))\s*m\b", s)
    if m:
        return round(float(m.group(1)) * 100)
    m = re.search(r"(\d{3})\s*cm", s)
    if m:
        return int(m.group(1))
    m = re.search(frac.pattern + r"\s*in", s)
    if m:
        return round((float(m.group(1)) + (int(m.group(2)) / int(m.group(3)) if m.group(2) else 0)) * 2.54)
    return None


def read_page(title, text):
    start = re.search(r"\{\{\s*Infobox (?:boxer|martial artist)", text, re.I)
    box = text[start.start():start.start() + 6000] if start else ""
    born = re.search(r"birth[ _]date[^|{}]*\|(?:[a-z]+=[a-z]+\|)*(\d{4})\|(\d{1,2})\|(\d{1,2})", box, re.I)
    rows = history(text)
    nick = field(box, "nickname", "nicknames")
    if re.match(r"\{\{(plainlist|ubl|unbulleted list|hlist)\s*\|?$", nick, re.I):  # a list that starts on the next line
        m = re.search(re.escape(nick) + r"\s*\n[\s*|]*([^\n]+)", box)
        nick = m.group(1) if m else ""
    out = dict(
        wiki="https://en.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_")),
        nickname=re.sub(r'^["“]|["”]$', "", plain(nick).split(",")[0].split(" (")[0].strip(" *{}")),
        stance=next((s for s in ("Orthodox", "Southpaw") if s.lower() in field(box, "style", "stance").lower()), ""),
        heightCm=to_cm(field(box, "height")), reachCm=to_cm(field(box, "reach")),
        born="%s-%02d-%02d" % (born[1], int(born[2]), int(born[3])) if born else None,
        history=rows,
    )
    if rows:  # the fight-by-fight table is the most reliable count
        count = lambda k: sum(r["result"] == k for r in rows)
        out.update(wins=count("Win"), losses=count("Loss"), draws=count("Draw"),
                   kos=sum(r["result"] == "Win" and bool(re.search(r"KO|RTD|stoppage", r["method"])) for r in rows))
    else:
        w = number(field(box, "wins"))
        if w is not None:
            out.update(wins=w, losses=number(field(box, "losses")) or 0, draws=number(field(box, "draws")) or 0, kos=number(field(box, "KO")))
    return {k: v for k, v in out.items() if v not in (None, "", [])}


def fetch(titles):
    pages, files = {}, {}
    for i in range(0, len(titles), 10):
        batch = titles[i:i + 10]
        q = api(action="query", redirects=1, prop="pageimages|revisions", piprop="thumbnail|name", pithumbsize=500,
                pilicense="free", rvprop="content", rvslots="main", titles="|".join(batch))["query"]
        moved = {x["from"]: x["to"] for k in ("normalized", "redirects") for x in q.get(k, [])}
        found = {p["title"]: p for p in q["pages"] if not p.get("missing")}
        for t in batch:
            final = t
            while final in moved:
                final = moved[final]
            p = found.get(final)
            if not p:
                print(f"! no Wikipedia page called {t}")
                continue
            data = read_page(final, p["revisions"][0]["slots"]["main"]["content"])
            if "wins" not in data:
                print(f"! {t} on Wikipedia has no boxing record, so it may be the wrong person")
                continue
            if p.get("pageimage"):
                files.setdefault("File:" + p["pageimage"].replace("_", " "), []).append((t, p["thumbnail"]["source"]))
            pages[t] = data
    names = list(files)
    for i in range(0, len(names), 20):
        q = api(action="query", prop="imageinfo", iiprop="extmetadata|url", titles="|".join(names[i:i + 20]))["query"]
        for p in q["pages"]:
            info = (p.get("imageinfo") or [{}])[0]
            meta = info.get("extmetadata", {})
            for t, url in files.get(p["title"], []):
                pages[t]["photo"] = dict(url=url, credit=plain(meta.get("Artist", {}).get("value", "")) or "Wikimedia Commons",
                                         licence=meta.get("LicenseShortName", {}).get("value", ""), page=info.get("descriptionurl", ""))
    return pages


# ---------------------------------------------------------------- build

def main():
    offline = "--offline" in sys.argv or "--check" in sys.argv
    full = "--all" in sys.argv
    events = json.loads((ROOT / "data/events.json").read_text())
    known = json.loads((ROOT / "data/fighters.json").read_text())
    faces = json.loads((ROOT / "data/faces.json").read_text())
    cache_file = ROOT / "data/wikipedia.json"
    cache = json.loads(cache_file.read_text()) if cache_file.exists() else {}
    today = dt.datetime.now(UK).date()
    problems = []

    used = {}
    for e in events:
        for b in e["bouts"]:
            for side in ("red", "blue"):
                if b[side].upper() not in ("TBA", "TBC"):
                    used[slug(b[side])] = b[side]
    for fid, name in used.items():
        if fid not in known:
            problems.append(f"{name} ({fid}) is not in data/fighters.json")
    titles = {known[f]["wiki"] for f in used if known.get(f, {}).get("wiki")}
    if not offline:
        stale = [t for t in sorted(titles) if full or (today - dt.date.fromisoformat(cache.get(t, {}).get("checked", "2000-01-01"))).days >= 2]
        for t, data in fetch(stale).items():
            cache[t] = dict(data, checked=today.isoformat())
        cache = {t: v for t, v in cache.items() if t in titles}

    fighters, unplaced = {}, []
    for fid, name in used.items():
        k = known.get(fid, {})
        f = {x: v for x, v in cache.get(k.get("wiki"), {}).items() if x != "checked"}
        f.update({x: v for x, v in k.items() if x != "wiki"})
        f["name"] = k.get("name", name)
        if f.get("country"):
            f["flag"] = FLAGS.get(f["country"], "")
            if not f["flag"]:
                problems.append(f"no flag for {f['country']} ({name})")
        if f.get("photo"):
            face = faces.get(f["photo"]["page"].split("File:")[-1])
            f["photo"] = dict(f["photo"], **({"face": face} if face else {}))
            if not face:
                unplaced.append(name)
        fighters[fid] = f

    out, seen = [], set()
    for e in sorted(events, key=lambda e: (e["date"], e.get("mainWalk") or "")):
        where = f"{e['date']} {e['bouts'][0]['red']} v {e['bouts'][0]['blue']}"
        eid = e.get("id") or f"{e['date']}-{slug(e['bouts'][0]['red'])}-{slug(e['bouts'][0]['blue'])}"
        if eid in seen:
            problems.append(f"{where}: listed twice")
        seen.add(eid)
        for c in e.get("channels", []):
            if c["id"] not in CHANNELS:
                problems.append(f"{where}: unknown channel {c['id']}")
        if e.get("status", "scheduled") not in STATUSES:
            problems.append(f"{where}: unknown status {e['status']}")
        if not e.get("sources"):
            problems.append(f"{where}: no source given")
        start, start_basis, walks = estimate(e)
        if walks[0][0] and start:
            hours = (walks[0][0] - start).total_seconds() / 3600
            if not 0 < hours < 10:
                problems.append(f"{where}: main event is {hours:.1f} hours after the start")
        iso = lambda t: t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if t else None
        bouts = []
        for b, (walk, basis) in zip(e["bouts"], walks):
            row = dict(id=f"{slug(b['red'])}-{slug(b['blue'])}", weight=b.get("weight", ""), rounds=b.get("rounds", 0),
                       title=b.get("title", ""), walk=iso(walk), walkBasis=basis)
            for side in ("red", "blue"):
                fid = slug(b[side])
                row[side] = dict(name=b[side], fighter=fid) if fid in fighters else dict(name=b[side])
            if b.get("result"):
                winner = b["result"].get("winner", "")
                if winner and winner not in (b["red"], b["blue"]):
                    problems.append(f"{where}: winner {winner} is not in the bout")
                row["result"] = b["result"]
            bouts.append(row)
        out.append(dict(id=eid, date=e["date"], start=iso(start), startBasis=start_basis, venue=e.get("venue", ""), city=e.get("city", ""),
                        country=e.get("country", ""), promotion=e.get("promotion", ""), channels=e.get("channels", []),
                        status=e.get("status", "scheduled"), note=e.get("note", ""), sources=e.get("sources", []), bouts=bouts))

    for p in problems:
        print("PROBLEM", p)
    if problems:
        sys.exit(1)
    print(f"{len(out)} events, {len(fighters)} fighters, {sum('photo' in f for f in fighters.values())} photos, "
          f"{sum('wins' in f for f in fighters.values())} records")
    if unplaced:
        print("No face position in data/faces.json:", ", ".join(unplaced))
    if "--check" in sys.argv:
        return
    cache_file.write_text(json.dumps(cache, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    feed_file = ROOT / "feed.json"
    body = dict(events=out, fighters=fighters)
    old = json.loads(feed_file.read_text()) if feed_file.exists() else {}
    if {k: old.get(k) for k in body} == json.loads(json.dumps(body)):
        print("Nothing changed, so feed.json was left alone")
        return
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    feed_file.write_text(json.dumps(dict(generatedAt=stamp, **body), ensure_ascii=False, separators=(",", ":")) + "\n")
    print("Wrote feed.json")


if __name__ == "__main__":
    main()
