# Blogger Agent (Python)

A simple Python project that automatically creates **one Hinglish blog post per day** (AI tools, tech news, and student career tips for an Indian audience) and publishes it to your **Blogger** blog.

It works locally first. Later you can push it to GitHub and run it daily with GitHub Actions.

## Features

- Finds a fresh trending topic (Google Trends India RSS + Google News RSS, no API key)
- Filters topics to your niche (editable keyword list in `config.py`)
- Writes original Hinglish blog content using Groq API
- Downloads a relevant image (Pixabay, then Unsplash fallback), validates it, commits it to `images/`, and uses a permanent commit-SHA jsDelivr URL in the post
- `fix_old_posts.py` repairs broken image URLs in existing Blogger posts (supports `--dry-run`)
- Publishes to Blogger via Blogger API v3 (OAuth 2.0 Desktop flow)
- Supports:
  - `--dry-run` (generate + save HTML only, no publish)
  - `--draft` (publish as Blogger draft)
- Saves generated post HTML in `output/`
- Tracks used topics in `used_topics.json` to avoid repeats

## Project structure

```text
.
├── main.py
├── config.py
├── topic_finder.py
├── blog_writer.py
├── image_fetcher.py
├── blogger_publisher.py
├── fix_old_posts.py
├── used_topics.json            # auto-created after successful publish
├── images/                     # downloaded post images (served via jsDelivr)
├── output/                     # generated HTML + metadata
├── requirements.txt
├── .env.example
├── .gitignore
├── README.md
└── .github/workflows/daily.yml # template for later
```

## 1) Setup (local)

### Prerequisites
- Python 3.10+ installed
- A Blogger blog
- A Groq API key
- A Pixabay API key
- An Unsplash Access Key (optional fallback for images)
- A Google Cloud project with Blogger API enabled (for OAuth publishing)

### Install

```bash
python -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

## 2) Create your `.env`

Copy the example file and fill your values:

```bash
cp .env.example .env
```

Then edit `.env`:

- `GROQ_API_KEY` = your Groq API key
- `GROQ_MODEL` = model name (example: `llama-3.1-8b-instant`)
- `PIXABAY_API_KEY` = your Pixabay API key
- `UNSPLASH_ACCESS_KEY` = your Unsplash Access Key (optional fallback)
- `BLOG_ID` = your Blogger blog ID
- `NICHE` = your niche text (optional, already has a default)

### Optional (for better topic search fallback)
- `GOOGLE_API_KEY`
- `GOOGLE_CX` (Google Custom Search Engine ID)

If both are set, `topic_finder.py` can also use Google Custom Search API.

## 3) Blogger OAuth setup (one-time)

This project uses **OAuth Desktop app flow**.

1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Create/select a project
3. Enable **Blogger API v3**
4. Configure OAuth consent screen (add your Google account as test user if in testing mode)
5. Create OAuth credentials: **OAuth client ID** -> **Desktop app**
6. Download the JSON file
7. Save it in this project folder as:

```text
client_secret.json
```

On the first run, a browser window will open for login/permission.  
After that, a `token.json` file will be created and reused automatically.

## 4) Run locally

### Dry run (recommended first)
Generates the post and saves HTML in `output/`, but **does not publish**:

```bash
python main.py --dry-run
```

### Publish as draft
Publishes to Blogger as a draft:

```bash
python main.py --draft
```

### Publish live
Publishes a live post:

```bash
python main.py
```

### Fix broken images in old posts
Scan existing Blogger posts and repair images whose URL does not return HTTP 200:

```bash
python fix_old_posts.py --dry-run   # list posts that would be fixed
python fix_old_posts.py             # download new images and patch posts
```

Images are saved to `images/<date>-<slug>.jpg`, committed and pushed first, then referenced
via `https://cdn.jsdelivr.net/gh/<owner>/<repo>@<commit-sha>/images/<file>` (never `@main`).

## Output files

For each run, the app saves files in `output/`:
- `YYYYMMDD_HHMMSS_topic-slug.html` (previewable HTML)
- `YYYYMMDD_HHMMSS_topic-slug.json` (metadata like title, labels, topic source)

## Portfolio link rule (important)

This project supports adding your portfolio link automatically:

- `PORTFOLIO_URL` = your portfolio link
- `PORTFOLIO_LINK_RULE=odd` means **1st, 3rd, 5th... posts** will include the link
- `PORTFOLIO_LINK_RULE=even` means **2nd, 4th, 6th... posts** will include the link

The app tracks publish count in `post_stats.json` (created after a successful publish).  
For GitHub Actions, the workflow commits `post_stats.json` and `used_topics.json` back to the repo so the next run knows the correct post number.

## How topic selection works

`topic_finder.py` tries sources in this order:

1. Google Trends daily trending RSS for India (`geo=IN`)
2. Google News RSS (India)
3. Google News RSS search for niche fallback queries (max 2 searches/run)
4. Google Custom Search API (only if `GOOGLE_API_KEY` and `GOOGLE_CX` are set)
5. Groq fallback topic suggestion

It also:
- filters topics using `NICHE_KEYWORDS` in `config.py`
- skips topics already saved in `used_topics.json`
- saves a topic to history after a successful publish

## Customization

- Edit niche keywords in `config.py` (`NICHE_KEYWORDS`)
- Edit fallback queries in `config.py` (`FALLBACK_SEARCH_QUERIES`)
- Change writing style/length rules in `blog_writer.py`
- Change post structure in `blog_writer.py` prompt

## GitHub Actions (later)

A workflow template is included at:
- `.github/workflows/daily.yml`

When you push to GitHub, add repository secrets (Settings -> Secrets and variables -> Actions), for example:
- `GROQ_API_KEY`
- `GROQ_MODEL`
- `PIXABAY_API_KEY`
- `UNSPLASH_ACCESS_KEY` (optional image fallback)
- `BLOG_ID`
- `CLIENT_ID`, `CLIENT_SECRET`, `REFRESH_TOKEN` (Blogger OAuth via env)
- `GOOGLE_API_KEY` (optional)
- `GOOGLE_CX` (optional)
- `BLOGGER_CLIENT_SECRET_JSON` (contents of `client_secret.json`)
- `BLOGGER_TOKEN_JSON` (contents of `token.json` after first local auth)

The workflow template shows how to restore those files at runtime.

## Notes / Troubleshooting

- If Blogger auth fails, delete `token.json` and run again.
- If no image is found, the post still gets generated/published.
- If Groq returns bad JSON, the app retries automatically.
- Do **not** commit `.env`, `client_secret.json`, or `token.json`.

## Beginner tip

Start with:

```bash
python main.py --dry-run
```

Check the generated HTML in `output/`, then try `--draft`, then publish live.
