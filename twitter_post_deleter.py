#!/usr/bin/env python3
"""
Twitter (X) Post & Reply Deleter
--------------------------------
Autonomous Playwright-based tool to scan your X timeline and replies,
and delete posts/replies matching profanity, negativity, or low-engagement rules.

Features:
- Uses a persistent local Chromium browser session (no X API keys required).
- Filters both original posts and replies from start of timeline to today.
- Supports dry-run mode (--dry-run) to preview matches before deleting.
- Automatically cools down and restarts browser context if rate-limited.
"""

import argparse
import asyncio
import os
import pathlib
import random
import re
import time
from datetime import datetime
from playwright.async_api import async_playwright, TimeoutError as PWTimeout

# ─────────────────────────── DEFAULT KEYWORDS ─────────────────────────
ENGLISH_KEYWORDS = [
    "fuck", "fucking", "fucked", "fucker", "shit", "bitch", "bastard", "damn", "crap",
    "asshole", "dick", "pussy", "cunt", "idiot", "stupid", "moron", "dumb", "dumbass",
    "loser", "hate", "worst", "sucks", "terrible", "awful", "disgusting", "kill", "die",
    "useless", "pathetic", "trash", "garbage", "shut up", "stfu", "gtfo", "clown", "scum",
    "retard", "bullshit", "douche", "prick", "slut", "whore",
]

HINDI_KEYWORDS = [
    # Devanagari
    "बेवकूफ", "हरामखोर", "चूतिया", "चूतिये", "साले", "साला", "गंदा", "मादरचोद",
    "भड़वा", "भड़वे", "रांड", "कमीना", "कमीने", "हरामी", "लौड़ा", "लौड़े", "लौंडे",
    "झांट", "गांड", "गांडू", "भोसड़ीके", "भोसड़ी", "कुत्ता", "कुत्ते", "सूअर", "तट्टी",
    "बकवास", "बकचोदी", "मूत",
    # Hinglish
    "chutiya", "chutiye", "bhenchod", "bc", "madarchod", "mc", "bhosdike", "bhosadi",
    "bhosadike", "gandu", "gaand", "harami", "haramkhor", "kamina", "kamine", "lauda",
    "lode", "loda", "lawda", "bhadwa", "bhadwe", "saala", "saale", "kutta", "kutte",
    "suar", "tatti", "bakwaas", "bakchodi", "randi", "raand", "jhant", "bewakoof",
    "chutiyapa",
]

ALL_KEYWORDS = sorted(set(ENGLISH_KEYWORDS + HINDI_KEYWORDS))

# Precompile regex patterns: use word boundaries for ASCII terms to prevent false positives
ASCII_PATTERNS = [
    (kw, re.compile(rf"\b{re.escape(kw)}\b", re.IGNORECASE))
    for kw in ALL_KEYWORDS
    if kw.isascii()
]
UNICODE_KEYWORDS = [kw for kw in ALL_KEYWORDS if not kw.isascii()]
# ───────────────────────────────────────────────────────────────────────


def parse_count(text: str) -> int:
    text = text.strip().upper().replace(",", "")
    if not text or text in ("-", ""):
        return 0
    try:
        if text.endswith("K"):
            return int(float(text[:-1]) * 1_000)
        if text.endswith("M"):
            return int(float(text[:-1]) * 1_000_000)
        return int(float(text))
    except ValueError:
        return 0


def check_profanity(text: str) -> tuple[bool, str]:
    if not text:
        return False, ""
    for kw, pattern in ASCII_PATTERNS:
        if pattern.search(text):
            return True, f"Profanity/demeaning term: '{kw}'"
    low = text.lower()
    for kw in UNICODE_KEYWORDS:
        if kw in low:
            return True, f"Profanity/demeaning term: '{kw}'"
    return False, ""


def should_delete(
    text: str,
    views: int,
    likes: int,
    min_views: int,
    zero_like_max_views: int,
    enable_profanity: bool,
) -> tuple[bool, str]:
    if enable_profanity:
        is_profane, prof_reason = check_profanity(text)
        if is_profane:
            return True, prof_reason

    if min_views > 0 and views < min_views:
        return True, f"< {min_views} views ({views} views, {likes} likes)"

    if zero_like_max_views > 0 and views < zero_like_max_views and likes == 0:
        return True, f"< {zero_like_max_views} views with 0 likes ({views} views, 0 likes)"

    return False, ""


async def collect_target_tweets(page, args: argparse.Namespace) -> list[dict]:
    results = {}
    tabs = [f"/{args.username}"]
    if not args.no_replies:
        tabs.append(f"/{args.username}/with_replies")

    for tab_path in tabs:
        print(f"\nScanning https://x.com{tab_path} ...", flush=True)
        try:
            await page.goto(f"https://x.com{tab_path}", wait_until="domcontentloaded", timeout=45_000)
            await page.wait_for_timeout(3000)
        except Exception as e:
            print(f"Warning: Failed to load {tab_path}: {e}", flush=True)
            continue

        empty_scrolls = 0
        while empty_scrolls < args.max_empty_scrolls:
            new_data = await page.evaluate(
                r"""
                (username) => {
                    const articles = document.querySelectorAll('article[data-testid="tweet"]');
                    const found = [];
                    const lowerUser = username.toLowerCase();
                    for (const art of articles) {
                        const links = Array.from(art.querySelectorAll('a[href*="/status/"]'));
                        const statusLink = links.find(l => l.href.toLowerCase().includes('/' + lowerUser + '/status/'));
                        if (!statusLink) continue;
                        const url = statusLink.href.split('?')[0];

                        const textEl = art.querySelector('[data-testid="tweetText"]');
                        const text = textEl ? textEl.innerText : art.innerText;

                        let views = "0";
                        const analyticsLink = art.querySelector('a[href$="/analytics"]');
                        if (analyticsLink) {
                            const countEl = analyticsLink.querySelector('[data-testid="app-text-transition-container"]');
                            if (countEl) views = countEl.innerText.trim();
                        } else {
                            const viewsEl = art.querySelector('[data-testid="app-text-transition-container"]');
                            if (viewsEl) views = viewsEl.innerText.trim();
                        }

                        let likes = "0";
                        const likeBtn = art.querySelector('[data-testid="like"], [data-testid="unlike"]');
                        if (likeBtn) {
                            const likeLabel = (likeBtn.getAttribute('aria-label') || '').toLowerCase();
                            const m = likeLabel.match(/(\d[\d,.kKmM]*)\s+like/);
                            if (m) likes = m[1];
                            else {
                                const countEl = likeBtn.querySelector('[data-testid="app-text-transition-container"]');
                                if (countEl) likes = countEl.innerText.trim();
                            }
                        } else {
                            const groups = art.querySelectorAll('[role="group"]');
                            for (const g of groups) {
                                const label = (g.getAttribute('aria-label') || '').toLowerCase();
                                if (label.includes('like')) {
                                    const m = label.match(/(\d[\d,.kKmM]*)\s+like/);
                                    if (m) likes = m[1];
                                }
                            }
                        }

                        found.push({ url, text, views: String(views), likes: String(likes) });
                    }
                    return found;
                }
                """,
                args.username,
            )

            added = 0
            for item in new_data:
                url = item["url"]
                if url not in results:
                    v = parse_count(item.get("views", "0"))
                    l = parse_count(item.get("likes", "0"))
                    t = item.get("text", "")
                    del_flag, reason = should_delete(
                        t,
                        v,
                        l,
                        min_views=args.min_views,
                        zero_like_max_views=args.zero_like_max_views,
                        enable_profanity=not args.no_profanity_filter,
                    )
                    results[url] = {
                        "url": url,
                        "text_snippet": t[:60].replace("\n", " "),
                        "views": v,
                        "likes": l,
                        "to_delete": del_flag,
                        "reason": reason,
                    }
                    added += 1

            if added == 0:
                empty_scrolls += 1
            else:
                empty_scrolls = 0
                targets_count = sum(1 for t in results.values() if t["to_delete"])
                print(f"  Scanned {len(results)} posts ({targets_count} matched criteria)...", end="\r", flush=True)

            await page.evaluate("window.scrollBy(0, window.innerHeight * 2.5)")
            await asyncio.sleep(args.scroll_pause)

    targets = [t for t in results.values() if t["to_delete"]]
    print(f"\nTotal scanned: {len(results)} | Targets matched: {len(targets)}", flush=True)
    return targets


async def delete_tweet(page, url: str, tweet_id: str, stats: dict) -> str:
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=35_000)
        await page.wait_for_timeout(2500)

        content_lower = (await page.content()).lower()
        if "rate limit" in content_lower or "too many requests" in content_lower:
            return "rate_limited"

        if "doesn't exist" in content_lower or "page not found" in content_lower:
            stats["not_found"] += 1
            print(f"  Gone: {url}", flush=True)
            return "not_found"

        article = page.locator(f'article[data-testid="tweet"]:has(a[href*="/status/{tweet_id}"])').first
        try:
            await article.wait_for(state="visible", timeout=8_000)
            await article.scroll_into_view_if_needed()
            await article.hover()
            await page.wait_for_timeout(400)
        except Exception:
            first_art = page.locator('article[data-testid="tweet"]').first
            await first_art.hover()
            await page.wait_for_timeout(400)

        clicked = await page.evaluate(
            """
            (tweetId) => {
                const articles = document.querySelectorAll('article[data-testid="tweet"]');
                for (const art of articles) {
                    if (Array.from(art.querySelectorAll(`a[href*="/status/${tweetId}"]`)).length > 0) {
                        const caret = art.querySelector('[data-testid="caret"]');
                        if (caret) { caret.click(); return true; }
                    }
                }
                const first = document.querySelector('[data-testid="caret"]');
                if (first) { first.click(); return true; }
                return false;
            }
            """,
            tweet_id,
        )

        if not clicked:
            caret_loc = page.locator('[data-testid="caret"]').first
            await caret_loc.wait_for(state="visible", timeout=5_000)
            await caret_loc.click()

        await page.wait_for_timeout(500)
        delete_opt = page.get_by_text("Delete", exact=True).first
        await delete_opt.wait_for(state="visible", timeout=6_000)
        await delete_opt.click()
        await page.wait_for_timeout(400)

        confirm = page.locator('[data-testid="confirmationSheetConfirm"]')
        await confirm.wait_for(state="visible", timeout=6_000)
        await confirm.click()
        await page.wait_for_timeout(1200)

        stats["deleted"] += 1
        print(f"  Deleted [{stats['deleted']}]: {url}", flush=True)
        return "deleted"

    except PWTimeout:
        return "timeout"
    except Exception as e:
        err = str(e).split("\n")[0]
        if "rate" in err.lower() or "429" in err:
            return "rate_limited"
        print(f"  Error [{err[:60]}]: {url}", flush=True)
        return "failed"


def save_report(report_path: pathlib.Path, stats: dict, total_loops: int, args: argparse.Namespace):
    report = f"""# Twitter (X) Post Deleter Report
Last Updated : {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
Username     : @{args.username}
Mode         : {"Dry Run (Preview Only)" if args.dry_run else "Live Deletion"}
Loops Run    : {total_loops}

## Active Rules
1. Profanity / Negativity Filter: {"Enabled" if not args.no_profanity_filter else "Disabled"}
2. Always delete if views < {args.min_views}
3. Delete if views < {args.zero_like_max_views} and 0 likes

## Cumulative Results
| Metric | Count |
|--------|-------|
| Successfully Deleted | {stats['deleted']} |
| Already Gone | {stats['not_found']} |
| Failed / Skipped | {len(stats['failed'])} |
"""
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report, encoding="utf-8")


async def run_single_pass(stats: dict, args: argparse.Namespace) -> tuple[int, bool]:
    items_deleted = 0
    hit_rate_limit = False

    async with async_playwright() as pw:
        ctx = await pw.chromium.launch_persistent_context(
            str(args.profile_dir),
            headless=args.headless,
            args=["--no-sandbox", "--disable-blink-features=AutomationControlled"],
            viewport={"width": 1280, "height": 900},
        )
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()

        try:
            await page.goto("https://x.com/home", wait_until="domcontentloaded", timeout=30_000)
            await page.wait_for_timeout(2000)
            if "login" in page.url.lower() or "i/flow" in page.url.lower():
                print("Please log in to X in the opened browser window, then press ENTER here...", flush=True)
                await asyncio.get_event_loop().run_in_executor(None, input)

            targets = await collect_target_tweets(page, args)
            if not targets:
                print("No matching tweets or replies found in this pass.", flush=True)
                return 0, False

            if args.dry_run:
                print(f"\n[DRY RUN] Would delete {len(targets)} targets:", flush=True)
                for i, tw in enumerate(targets, 1):
                    print(f"  {i}. {tw['url']} | {tw['reason']} | \"{tw['text_snippet']}\"", flush=True)
                return 0, False

            print(f"\nBeginning deletion of {len(targets)} targets...", flush=True)
            consecutive_errors = 0

            for i, tw in enumerate(targets, 1):
                tweet_id = tw["url"].rstrip("/").split("/")[-1]
                print(f"[{i}/{len(targets)}] [{tw['reason']}]", end=" ", flush=True)

                res = await delete_tweet(page, tw["url"], tweet_id, stats)
                if res == "deleted":
                    items_deleted += 1
                    consecutive_errors = 0
                elif res == "rate_limited":
                    print(f"\nRate limit detected at {tw['url']}.", flush=True)
                    hit_rate_limit = True
                    break
                elif res in ("failed", "timeout"):
                    consecutive_errors += 1
                    stats["failed"].append(tw["url"])
                    if consecutive_errors >= 6:
                        print("\n6 consecutive timeouts/errors — cooling down.", flush=True)
                        hit_rate_limit = True
                        break

                await asyncio.sleep(random.uniform(args.delay_min, args.delay_max))

        finally:
            await ctx.close()

    return items_deleted, hit_rate_limit


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Delete X (Twitter) posts and replies by profanity/negativity and engagement thresholds."
    )
    parser.add_argument(
        "-u", "--username",
        default=os.environ.get("X_USERNAME", ""),
        help="Your X username without @ (or set X_USERNAME env var).",
    )
    parser.add_argument("--min-views", type=int, default=100, help="Delete posts with fewer than N views (default: 100).")
    parser.add_argument(
        "--zero-like-max-views",
        type=int,
        default=1000,
        help="Delete posts with 0 likes and fewer than N views (default: 1000).",
    )
    parser.add_argument("--no-profanity-filter", action="store_true", help="Disable profanity/negativity keyword filtering.")
    parser.add_argument("--no-replies", action="store_true", help="Only scan main profile posts, skip replies tab.")
    parser.add_argument("--dry-run", action="store_true", help="Preview matching posts without deleting anything.")
    parser.add_argument("--once", action="store_true", help="Run a single scan-and-delete pass and exit.")
    parser.add_argument("--headless", action="store_true", help="Run Chromium in headless mode (not recommended on first login).")
    parser.add_argument("--scroll-pause", type=float, default=2.2, help="Seconds to pause between scrolls (default: 2.2).")
    parser.add_argument("--max-empty-scrolls", type=int, default=12, help="Stop scrolling after N scrolls with no new posts.")
    parser.add_argument("--delay-min", type=float, default=2.5, help="Minimum delay (seconds) between deletions.")
    parser.add_argument("--delay-max", type=float, default=4.5, help="Maximum delay (seconds) between deletions.")
    parser.add_argument("--cooldown", type=int, default=900, help="Cooldown seconds after rate limit (default: 900).")
    parser.add_argument(
        "--profile-dir",
        type=pathlib.Path,
        default=pathlib.Path.home() / ".twitter_post_deleter_profile",
        help="Persistent Chromium profile directory.",
    )
    parser.add_argument(
        "--report",
        type=pathlib.Path,
        default=pathlib.Path(__file__).parent / "cleanup_report.md",
        help="Path to write markdown cleanup summary.",
    )
    return parser.parse_args()


async def async_main():
    args = parse_args()
    if not args.username:
        args.username = input("Enter your X (Twitter) username (without @): ").strip().lstrip("@")
    if not args.username:
        raise SystemExit("Error: X username is required.")

    stats = {"deleted": 0, "not_found": 0, "failed": []}
    loop_count = 0
    print(f"Starting Twitter Post Deleter for @{args.username}...", flush=True)

    while True:
        loop_count += 1
        print(f"\n=== Pass #{loop_count} ({datetime.now().strftime('%Y-%m-%d %H:%M:%S')}) ===", flush=True)

        deleted_in_pass, rate_limited = await run_single_pass(stats, args)
        save_report(args.report, stats, loop_count, args)

        if args.once or args.dry_run:
            break

        if rate_limited:
            print(f"\nRate limit reached. Sleeping {args.cooldown // 60} minutes before restart...", flush=True)
            await asyncio.sleep(args.cooldown)
            continue

        if deleted_in_pass == 0:
            print("\nTimeline clear for active criteria. Rechecking in 10 minutes...", flush=True)
            await asyncio.sleep(600)
        else:
            print(f"\nPass #{loop_count} complete ({deleted_in_pass} deleted). Next pass in 5s...", flush=True)
            await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(async_main())
