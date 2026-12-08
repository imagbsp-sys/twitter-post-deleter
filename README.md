# Twitter (X) Post Deleter

An autonomous Python + Playwright tool to clean up your X (Twitter) posts and replies without needing X API keys. It uses your own authenticated Chromium session to scan your profile and replies, filter by profanity/negativity and engagement thresholds, and safely delete matching posts with built-in rate-limit cooldowns.

## Features

- **No X API Keys Required:** Runs directly through Playwright using a persistent local browser profile.
- **Posts & Replies:** Scans both your main timeline (`/<username>`) and replies (`/<username>/with_replies`).
- **Flexible Filtering Rules:**
  - English & Hindi (Devanagari + Hinglish) profanity/demeaning keyword filter (with word-boundary matching to reduce false positives).
  - Delete posts/replies with fewer than `100` views (configurable with `--min-views`).
  - Delete posts/replies with `0` likes and fewer than `1,000` views (configurable with `--zero-like-max-views`).
- **Safe Preview (`--dry-run`):** Inspect everything that matches before deleting a single post.
- **Rate-Limit Auto-Recovery:** Detects rate limits or repeated timeouts, pauses for a cooldown period (default 15 minutes), and restarts cleanly.

## Installation

```bash
git clone https://github.com/imagbsp-sys/twitter-post-deleter.git
cd twitter-post-deleter

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

## Usage

### 1. Preview Matches First (Dry Run)

```bash
python3 twitter_post_deleter.py --username YOUR_HANDLE --dry-run
```

On the first run, a Chromium window opens. Log into your X account, then press **Enter** in the terminal to continue. Your login session is saved locally in `~/.twitter_post_deleter_profile` for future runs.

### 2. Run Once (Single Pass)

```bash
python3 twitter_post_deleter.py --username YOUR_HANDLE --once
```

### 3. Run Continuously (With Auto Cooldown & Restart)

```bash
python3 twitter_post_deleter.py --username YOUR_HANDLE
```

### Options

| Flag | Default | Description |
|---|---|---|
| `-u`, `--username` | Prompt / `X_USERNAME` | X handle without `@` |
| `--min-views` | `100` | Delete posts with fewer than N views |
| `--zero-like-max-views` | `1000` | Delete posts with 0 likes and fewer than N views |
| `--no-profanity-filter` | Off | Disable profanity/negativity keyword filtering |
| `--no-replies` | Off | Skip the replies tab |
| `--dry-run` | Off | Print matches without deleting |
| `--once` | Off | Exit after one pass |
| `--cooldown` | `900` | Seconds to wait after hitting a rate limit |

## Disclaimer

Deletions on X are permanent. Always test with `--dry-run` first and review your keyword list before running live deletions. Use responsibly and in accordance with X's Terms of Service.
