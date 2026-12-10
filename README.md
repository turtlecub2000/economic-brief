# Economic Brief

A personal bilingual (English / Vietnamese) digest of the most important economic news.

- `pipeline.py` reads RSS feeds from trusted economic sources, then asks Claude Opus 5.5 to pick the top stories and summarize each in both languages.
- `site/` is the web page, published with GitHub Pages.
- The page's **Refresh** button starts the `Refresh news` workflow. Nothing refreshes on a schedule.

Secrets: `ANTHROPIC_API_KEY` in the repository's Actions secrets.
