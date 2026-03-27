# Canvas Assignment Scraper

A minimal Python CLI tool that scrapes a Canvas assignment page and exports it to Markdown while preserving core formatting (headings, bold/italics, lists, links, and code blocks). Written using GitHub Copilot.

## Requirements

- Python 3.10+
- `pip`
- For live scraping: Playwright Chromium browser binaries

## Setup

1. Install Python dependencies:

```bash
python3 -m pip install -r requirements.txt
```

2. Install Playwright browser binaries (needed for live Canvas scraping):

```bash
python3 -m playwright install chromium
```

3. Create your `.env` file from the example:

```bash
cp .env.example .env
```

4. Edit `.env`:

```env
domain="canvas.uchicago.edu"
username=YOUR_CANVAS_USERNAME
password=YOUR_CANVAS_PASSWORD
CANVAS_ACCESS_TOKEN=YOUR_CANVAS_API_TOKEN_OPTIONAL
```

## Usage

The script supports two modes:

- Live Canvas mode (`--assignment-url`)
- Local HTML mode (`--input-html`) for testing/offline conversion

### 1) Live Canvas scraping

```bash
python3 canvas_scraper.py \
  --assignment-url "https://canvas.uchicago.edu/courses/71767/assignments/870346" \
  --output assignment.md
```

Optional flags:

- `--headless` (default is visible browser, useful for 2FA flows)
- `--poll-interval-seconds 1.0` (default: `1.0`)
- `--session-dir .canvas-scraper-session` (persist cookies/login between runs)
- `--browser-channel chromium|chrome|msedge` (default: `chromium`)
- `--auth-mode auto|token|browser` (default: `auto`)

Example:

```bash
python3 canvas_scraper.py \
  --assignment-url "https://canvas.uchicago.edu/courses/71767/assignments/870346" \
  --output assignment.md \
  --poll-interval-seconds 1.5 \
  --session-dir .canvas-scraper-session \
  --browser-channel chrome
```

### 2) Local HTML conversion

```bash
python3 canvas_scraper.py \
  --input-html example_assignment.html \
  --output assignment.md
```

### 3) Token mode (no interactive login)

If `CANVAS_ACCESS_TOKEN` is present in `.env`, `--auth-mode auto` will prefer API token auth automatically.

Force token mode explicitly:

```bash
python3 canvas_scraper.py \
  --assignment-url "https://canvas.uchicago.edu/courses/71767/assignments/870346" \
  --output assignment.md \
  --auth-mode token
```

## 2FA Behavior

The script repeatedly retries navigation until the assignment page is actually reachable. If your auth flow is stuck or the page is inaccessible, cancel manually with `Ctrl+C`.

## Reusing Login Session (No Login Every Run)

By default, browser mode uses a persistent session directory (`.canvas-scraper-session`). This stores browser profile data (cookies/session), so you usually only need to log in once.

- Keep using the same `--session-dir` value across runs.
- To start fresh, delete that directory.

If you want behavior closer to your installed browser, try:

```bash
python3 canvas_scraper.py \
  --assignment-url "https://canvas.uchicago.edu/courses/71767/assignments/870346" \
  --output assignment.md \
  --browser-channel chrome
```

Note: this is still an automation profile, not your exact everyday browser profile.

## Output

The output is a Markdown file at the path provided by `--output`.

## Notes / Limitations

- Canvas login/SSO pages vary by institution; this tool handles common Canvas login selectors and manual 2FA completion.
- Token mode requires a valid Canvas API access token with permission to read the target assignment.
- Assignment extraction relies on common Canvas description containers (`.user_content` and assignments-2 selectors). If your institution heavily customizes markup, selector updates may be required.
