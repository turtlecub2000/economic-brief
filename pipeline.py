"""Economic news pipeline: fetch feeds -> pick top stories -> bilingual AI summaries.

Usage:
  python pipeline.py --dry-run     # fetch feeds only, no AI, writes candidates.json
  python pipeline.py               # full run, needs ANTHROPIC_API_KEY, writes stories.json
"""
import argparse, json, re, sys, time, html
from datetime import datetime, timezone, timedelta
from pathlib import Path

import feedparser

SOURCES = [
    # (name, language, feed url)
    ("BBC Business", "en", "https://feeds.bbci.co.uk/news/business/rss.xml"),
    ("MarketWatch", "en", "https://feeds.content.dowjones.io/public/rss/mw_topstories"),
    ("New York Times Economy", "en", "https://rss.nytimes.com/services/xml/rss/nyt/Economy.xml"),
    ("New York Times Business", "en", "https://rss.nytimes.com/services/xml/rss/nyt/Business.xml"),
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
MODEL = "claude-opus-5-5"

UA = "Mozilla/5.0 (personal news reader)"


def clean(text, limit=300):
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def fetch_all():
    cutoff = datetime.now(timezone.utc) - timedelta(hours=MAX_AGE_HOURS)
    items, report = [], []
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
            if not title or not link:
                continue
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


PROMPT = """You are the editor of a personal economic news digest for a reader in Vietnam.
Below are recent headlines from trusted English and Vietnamese sources, one per line as
[id] (source, language) title :: snippet

Task:
1. Group headlines that cover the same event (across languages too).
2. Keep only economic, financial, business, trade and market news. Drop lifestyle, sport,
   advertorials, sponsored posts and minor company PR.
3. Pick the {n} most important events in the world economy right now. Rank by global and
   Vietnamese significance, using how many sources cover an event as a strong signal.
   Include a few Vietnam-specific stories if they are significant.
4. For each event write a neutral factual summary of 2 to 3 sentences, once in English and
   once in Vietnamese, based only on the headlines and snippets given. Do not invent figures.
5. List the ids of every headline you grouped into each event.

Headlines:
{headlines}
"""


def summarize(items):
    import anthropic
    from typing import Literal
    from pydantic import BaseModel

    class Story(BaseModel):
        rank: int
        category: Literal["Macro", "Markets", "Trade", "Energy", "Banking", "Companies", "Tech", "Vietnam"]
        title_en: str
        title_vi: str
        summary_en: str
        summary_vi: str
        source_ids: list[int]

    class Digest(BaseModel):
        stories: list[Story]

    lines = "\n".join(
        f"[{i['id']}] ({i['source']}, {i['lang']}) {i['title']} :: {i['summary'][:200]}" for i in items
    )
    client = anthropic.Anthropic()
    resp = client.messages.parse(
        model=MODEL,
        max_tokens=16000,
        output_config={"effort": "low"},
        messages=[{"role": "user", "content": PROMPT.format(n=TOP_N, headlines=lines)}],
        output_format=Digest,
    )
    if resp.stop_reason == "refusal":
        sys.exit("Model declined the request; try again later.")
    by_id = {i["id"]: i for i in items}
    out = []
    for s in sorted(resp.parsed_output.stories, key=lambda s: s.rank):
        d = s.model_dump()
        d["sources"] = [
            {"name": by_id[x]["source"], "link": by_id[x]["link"], "lang": by_id[x]["lang"]}
            for x in s.source_ids if x in by_id
        ]
        del d["source_ids"]
        out.append(d)
    u = resp.usage
    print(f"Tokens: {u.input_tokens} in, {u.output_tokens} out")
    return out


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
    stories = summarize(items)
    (out / "stories.json").write_text(json.dumps(
        {"updated": stamp, "stories": stories}, ensure_ascii=False, indent=1))
    print(f"Wrote {len(stories)} stories")


if __name__ == "__main__":
    main()
