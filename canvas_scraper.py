#!/usr/bin/env python3
"""Scrape a Canvas assignment and export it to Markdown."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup
from dotenv import load_dotenv
from markdownify import markdownify


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Scrape a Canvas assignment page and write Markdown output."
    )
    parser.add_argument(
        "--assignment-url",
        help="Full assignment URL (for live Canvas scraping).",
    )
    parser.add_argument(
        "--input-html",
        help="Local HTML file path (offline mode, useful for testing).",
    )
    parser.add_argument(
        "--output",
        required=True,
        help="Output Markdown file path.",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run browser in headless mode (default is visible for easier 2FA).",
    )
    parser.add_argument(
        "--poll-interval-seconds",
        type=float,
        default=1.0,
        help="How often to check whether the assignment page is reachable.",
    )
    parser.add_argument(
        "--session-dir",
        default=".canvas-scraper-session",
        help="Directory used to persist browser session data/cookies.",
    )
    parser.add_argument(
        "--browser-channel",
        choices=("chromium", "chrome", "msedge"),
        default="chromium",
        help="Browser channel to use. 'chrome'/'msedge' require local installation.",
    )
    parser.add_argument(
        "--auth-mode",
        choices=("auto", "token", "browser"),
        default="auto",
        help="Authentication mode: auto (prefer token), token (API only), or browser.",
    )
    args = parser.parse_args()

    if not args.assignment_url and not args.input_html:
        parser.error("Provide either --assignment-url or --input-html.")
    if args.assignment_url and args.input_html:
        parser.error("Use only one of --assignment-url or --input-html.")

    return args


def get_configured_domain() -> str:
    load_dotenv()
    domain = (os.getenv("domain") or "").strip().strip('"').strip("'")
    if not domain:
        raise RuntimeError("Missing 'domain' in .env.")
    return domain


def get_credentials() -> tuple[str, str]:
    username = (os.getenv("username") or "").strip()
    password = (os.getenv("password") or "").strip()
    if not username or not password:
        raise RuntimeError("Missing 'username' or 'password' in .env.")
    return username, password


def get_access_token() -> str:
    return (os.getenv("CANVAS_ACCESS_TOKEN") or "").strip()


def normalize_assignment_url(url: str, domain: str) -> str:
    parsed = urlparse(url)
    if not parsed.scheme:
        raise RuntimeError("assignment URL must include scheme (https://...).")
    if parsed.netloc and parsed.netloc != domain:
        raise RuntimeError(
            f"assignment URL domain '{parsed.netloc}' does not match .env domain '{domain}'."
        )
    return url


def is_assignment_page(page, assignment_url: str) -> bool:
    parsed_target = urlparse(assignment_url)
    target_path = parsed_target.path.rstrip("/")
    parsed_current = urlparse(page.url or "")
    current_path = parsed_current.path.rstrip("/")

    if current_path and target_path and current_path == target_path:
        return True
    if re.match(r"^/courses/\d+/assignments/\d+$", current_path):
        return True

    assignment_selectors = (
        "[data-testid='assignments-2-student-view']",
        "[data-testid='assignment-student-header']",
        "[data-testid='assignments-2-assignment-description']",
        "#assignment_show",
        ".user_content",
    )
    return any(page.locator(selector).count() > 0 for selector in assignment_selectors)


def wait_until_assignment_page(context, assignment_url: str, poll_interval_seconds: float):
    print(
        "Waiting until assignment page is accessible. Complete any SSO/2FA in the browser "
        "(press Ctrl+C to cancel).",
        file=sys.stderr,
    )

    while True:
        for page in context.pages:
            try:
                if is_assignment_page(page, assignment_url):
                    return page
            except Exception:
                continue
        time.sleep(max(0.1, poll_interval_seconds))


def launch_browser_context(playwright, headless: bool, session_dir: str, browser_channel: str):
    user_data_dir = str(Path(session_dir).expanduser().resolve())
    Path(user_data_dir).mkdir(parents=True, exist_ok=True)
    channel: Optional[str] = None if browser_channel == "chromium" else browser_channel
    return playwright.chromium.launch_persistent_context(
        user_data_dir=user_data_dir,
        headless=headless,
        channel=channel,
    )


def do_canvas_login(page, domain: str, username: str, password: str) -> None:
    # Try common Canvas login inputs. If not visible, user may already be authenticated.
    user_input = page.locator(
        "#pseudonym_session_unique_id, input[name='pseudonym_session[unique_id]']"
    ).first
    pass_input = page.locator(
        "#pseudonym_session_password, input[name='pseudonym_session[password]']"
    ).first

    if user_input.count() == 0 or pass_input.count() == 0:
        return

    user_input.fill(username)
    pass_input.fill(password)

    submit = page.locator(
        "button[type='submit'], input[type='submit'], button:has-text('Log In')"
    ).first
    if submit.count() == 0:
        raise RuntimeError("Could not find login submit control on Canvas login page.")

    submit.click()
    page.wait_for_load_state("domcontentloaded")
    if f"https://{domain}/login" in page.url:
        raise RuntimeError("Canvas login appears unsuccessful (still on login page).")


def extract_title_and_html(html: str) -> tuple[str, str]:
    soup = BeautifulSoup(html, "html.parser")

    title = None
    for selector in (
        "[data-testid='title']",
        "#breadcrumbs li[aria-current='page'] .ellipsible",
        "h1.title",
        "[data-testid='assignment-title']",
        "h1",
        "title",
    ):
        node = soup.select_one(selector)
        text = node.get_text(strip=True) if node else ""
        if text and "javascript enabled" not in text.lower():
            title = text
            break
    if not title:
        raise RuntimeError("Could not locate assignment title.")

    description_node = None
    for selector in (
        ".user_content[data-testid*='description']",
        "[data-testid='assignments-2-assignment-description'] .markdown",
        ".user_content",
        "#assignment_show .description",
    ):
        node = soup.select_one(selector)
        if node:
            description_node = node
            break
    if description_node is None:
        raise RuntimeError("Could not locate assignment description content.")

    for noisy in description_node.select("script, style, noscript, button"):
        noisy.decompose()

    return title, str(description_node)


def html_to_markdown(title: str, html_fragment: str) -> str:
    body_md = markdownify(
        html_fragment,
        heading_style="ATX",
        bullets="*",
        strip_document=None,
    ).strip()
    return f"# {title}\n\n{body_md}\n"


def scrape_live_assignment(
    assignment_url: str,
    domain: str,
    username: str,
    password: str,
    headless: bool,
    poll_interval_seconds: float,
    session_dir: str,
    browser_channel: str,
) -> tuple[str, str]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is required for live scraping. Install dependencies from requirements.txt."
        ) from exc

    with sync_playwright() as p:
        context = launch_browser_context(p, headless, session_dir, browser_channel)
        page = context.pages[0] if context.pages else context.new_page()

        page.goto(assignment_url, wait_until="domcontentloaded")
        do_canvas_login(page, domain, username, password)
        assignment_page = wait_until_assignment_page(context, assignment_url, poll_interval_seconds)

        try:
            assignment_page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            assignment_page.wait_for_load_state("domcontentloaded", timeout=15000)
        html = assignment_page.content()
        context.close()

    return extract_title_and_html(html)


def parse_assignment_identifiers(assignment_url: str) -> tuple[str, str]:
    match = re.search(r"/courses/(\d+)/assignments/(\d+)", urlparse(assignment_url).path)
    if not match:
        raise RuntimeError(
            "assignment URL must include /courses/<course_id>/assignments/<assignment_id> for token mode."
        )
    return match.group(1), match.group(2)


def scrape_assignment_via_api(assignment_url: str, domain: str, access_token: str) -> tuple[str, str]:
    course_id, assignment_id = parse_assignment_identifiers(assignment_url)
    endpoint = (
        f"https://{domain}/api/v1/courses/{course_id}/assignments/{assignment_id}"
        "?include[]=description"
    )
    request = Request(
        endpoint,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/json",
        },
    )
    try:
        with urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise RuntimeError(
            "Failed to fetch assignment via Canvas API. Verify CANVAS_ACCESS_TOKEN scope and permissions."
        ) from exc

    title = (payload.get("name") or "").strip()
    description_html = payload.get("description")
    if not title or not description_html:
        raise RuntimeError("Canvas API response did not include assignment name/description.")
    return title, description_html


def scrape_from_local_html(input_html: str) -> tuple[str, str]:
    html_path = Path(input_html)
    if not html_path.exists():
        raise RuntimeError(f"Input HTML file not found: {input_html}")
    return extract_title_and_html(html_path.read_text(encoding="utf-8"))


def main() -> int:
    args = parse_args()

    try:
        load_dotenv()
        if args.input_html:
            title, html_fragment = scrape_from_local_html(args.input_html)
        else:
            domain = get_configured_domain()
            assignment_url = normalize_assignment_url(args.assignment_url, domain)
            access_token = get_access_token()

            use_token_mode = args.auth_mode == "token" or (
                args.auth_mode == "auto" and bool(access_token)
            )

            if use_token_mode:
                if not access_token:
                    raise RuntimeError(
                        "auth-mode is token, but CANVAS_ACCESS_TOKEN is missing in .env."
                    )
                title, html_fragment = scrape_assignment_via_api(
                    assignment_url, domain, access_token
                )
            else:
                username, password = get_credentials()
                title, html_fragment = scrape_live_assignment(
                    assignment_url,
                    domain,
                    username,
                    password,
                    args.headless,
                    args.poll_interval_seconds,
                    args.session_dir,
                    args.browser_channel,
                )

        markdown = html_to_markdown(title, html_fragment)
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(markdown, encoding="utf-8")
        print(f"Wrote Markdown to: {output_path}")
        return 0
    except KeyboardInterrupt:
        print("Cancelled by user.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
