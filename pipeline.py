"""Economic news pipeline: fetch feeds -> group headlines about the same event ->
rank by how many sources cover it. No AI and no API key needed.

Usage:
  python pipeline.py --dry-run     # fetch feeds only, writes candidates.json
  python pipeline.py               # writes stories.json for the site
"""
import argparse, json, re, sys, time, html
from datetime import datetime, timezone, timedelta
from pathlib import Path

import feedparser

SOURCES = [
    # (name, language, feed url)
    ("BBC Business", "en", "https://feeds.bbci.co.uk/news/business/rss.xml"),
    ("MarketWatch", "en", "https://feeds.content.dowjones.io/public/rss/mw_topstories"),
    ("New York Times", "en", "https://rss.nytimes.com/services/xml/rss/nyt/Economy.xml"),
    ("New York Times", "en", "https://rss.nytimes.com/services/xml/rss/nyt/Business.xml"),
    ("The Economist", "en", "https://www.economist.com/finance-and-economics/rss.xml"),
    ("Financial Times", "en", "https://www.ft.com/world?format=rss"),
    ("DW Business", "en", "https://rss.dw.com/rdf/rss-en-bus"),
    ("VnExpress International", "en", "https://e.vnexpress.net/rss/business.rss"),
    ("VnExpress Kinh doanh", "vi", "https://vnexpress.net/rss/kinh-doanh.rss"),
    ("CafeF Vĩ mô", "vi", "https://cafef.vn/vi-mo-dau-tu.rss"),
    ("VnEconomy Thế giới", "vi", "https://vneconomy.vn/kinh-te-the-gioi.rss"),
    ("Tuổi Trẻ Kinh doanh", "vi", "https://tuoitre.vn/rss/kinh-doanh.rss"),
    ("Thanh Niên Kinh tế", "vi", "https://thanhnien.vn/rss/kinh-te.rss"),
    ("VietNamNet Kinh doanh", "vi", "https://vietnamnet.vn/rss/kinh-doanh.rss"),
]

MAX_AGE_HOURS = 36
MAX_PER_SOURCE = 30
TOP_N = 15

UA = "Mozilla/5.0 (personal news reader)"


def clean(text, limit=300):
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def fetch_all():
    cutoff = datetime.now(timezone.utc) - timedelta(hours=MAX_AGE_HOURS)
    items, report, seen_links = [], [], set()
    for name, lang, url in SOURCES:
        feed = feedparser.parse(url, agent=UA)
        kept = 0
        for e in feed.entries:
            t = e.get("published_parsed") or e.get("updated_parsed")
            when = datetime.fromtimestamp(time.mktime(t), timezone.utc) if t else None
            if when and when < cutoff:
                continue
            title = clean(e.get("title"), 200)
            link = e.get("link")
            if not title or not link or link in seen_links:
                continue
            seen_links.add(link)
            items.append({
                "id": len(items), "source": name, "lang": lang, "title": title,
                "summary": clean(e.get("summary")), "link": link,
                "published": when.isoformat() if when else None,
            })
            kept += 1
            if kept >= MAX_PER_SOURCE:
                break
        report.append((name, len(feed.entries), kept))
    return items, report


EN_STOP = set("""a an the and or of to in on for with at by from as is are was were be been has have had
it its this that these those after before over under into amid about than more most new says say said
will would could can may might not no up down out off his her their our your you we they he she
how what why who when where which while just still also amid us u s""".split())
VI_STOP = set("""và của là có cho với các những được trong khi đã sẽ này đó một không để tại từ theo về
người như thì lại ra vào trên dưới năm ngày hơn nhiều bị do nên vẫn đang""".split())


def tokens(item):
    text = re.sub(r"[^\w\s]", " ", item["title"].lower())
    words = text.split()
    if item["lang"] == "en":
        out = set()
        for w in words:
            if w in EN_STOP or len(w) < 3:
                continue
            out.add(w[:-1] if w.endswith("s") and len(w) > 4 else w)
        return out
    # Vietnamese: compare pairs of syllables, since most words have two syllables
    words = [w for w in words if w not in VI_STOP]
    return {a + " " + b for a, b in zip(words, words[1:])}


def similar(a, b):
    if not a or not b:
        return False
    shared = len(a & b)
    return shared >= 2 and shared / min(len(a), len(b)) >= 0.5


def rank(items, lang):
    """Group headlines about the same event and rank groups by how many sources cover them."""
    pool = [i for i in items if i["lang"] == lang]
    for i in pool:
        i["_tok"] = tokens(i)
    groups = []
    for i in sorted(pool, key=lambda x: x["published"] or "", reverse=True):
        for g in groups:
            if any(similar(i["_tok"], j["_tok"]) for j in g):
                g.append(i)
                break
        else:
            groups.append([i])

    def score(g):
        newest = max((x["published"] or "") for x in g)
        return (len({x["source"] for x in g}), len(g), newest)

    stories = []
    for rank_no, g in enumerate(sorted(groups, key=score, reverse=True)[:TOP_N], 1):
        lead = next((x for x in g if x["summary"]), g[0])
        seen, sources = set(), []
        for x in g:
            if x["source"] not in seen:
                seen.add(x["source"])
                sources.append({"name": x["source"], "link": x["link"]})
        stories.append({
            "rank": rank_no,
            "title": lead["title"],
            "summary": lead["summary"],
            "published": max((x["published"] or "") for x in g) or None,
            "source_count": len(seen),
            "sources": sources,
        })
    return stories


EN_GENERIC = set("""year years week month day today first last report reports big top could amid trump
global market markets price prices people make take time back news live best worst plan rise signal""".split())


def trending(items, lang, n=12):
    """Most repeated terms across headlines from different outlets."""
    from collections import defaultdict
    by_term = defaultdict(set)
    for i in items:
        if i["lang"] != lang:
            continue
        for t in tokens(i):
            if lang == "en" and (t in EN_GENERIC or t.isdigit()):
                continue
            by_term[t].add(i["source"])
    ranked = sorted(by_term.items(), key=lambda kv: len(kv[1]), reverse=True)
    return [{"term": t, "sources": len(s)} for t, s in ranked if len(s) >= 2][:n]


def latest(items, lang, n=40):
    pool = [i for i in items if i["lang"] == lang and i["published"]]
    pool.sort(key=lambda i: i["published"], reverse=True)
    return [{"title": i["title"], "source": i["source"], "link": i["link"],
             "published": i["published"]} for i in pool[:n]]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--out", default="site/data")
    a = ap.parse_args()
    items, report = fetch_all()
    for name, total, kept in report:
        print(f"{name:28} {total:4} in feed, {kept:3} recent")
    print(f"{len(items)} candidate headlines")
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).isoformat(timespec="minutes")
    if a.dry_run:
        (out / "candidates.json").write_text(json.dumps(items, ensure_ascii=False, indent=1))
        return
    result = {"updated": stamp, "en": rank(items, "en"), "vi": rank(items, "vi")}
    result["latest"] = {"en": latest(items, "en"), "vi": latest(items, "vi")}
    result["trending"] = {"en": trending(items, "en"), "vi": trending(items, "vi")}
    result["source_count"] = {"en": len({i["source"] for i in items if i["lang"] == "en"}),
                              "vi": len({i["source"] for i in items if i["lang"] == "vi"}),
                              "headlines": len(items)}
    (out / "stories.json").write_text(json.dumps(result, ensure_ascii=False, indent=1))
    print(f"Wrote {len(result['en'])} English and {len(result['vi'])} Vietnamese stories")


if __name__ == "__main__":
    main()
