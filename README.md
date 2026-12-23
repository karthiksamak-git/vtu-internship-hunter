# VTU Internship Hunter v2.0

Autonomous internship monitoring, smart ranking, and safe application assistant for the official **VTU InternYet** platform (`https://vtu.internyet.in/internships`).

## What's New in v2.0
- **Hybrid VTU v2 REST API + Fixed DOM Fallback:** Queries `https://vtuapi.internyet.in/api/v2/internships` directly with server-side `Stipend` / `Free` filtering, smart candidate detail enrichment (`skills`, `categories`, full JD, `apply_locations`), and a fixed infinite-scroll `<article>` DOM fallback.
- **Accurate Live Portal Auth (`/sign-in`):** Dedicated `--login` workflow opens a visible browser window for manual login (including Cloudflare Turnstile) and persists the authenticated session cleanly.
- **Stricter Eligibility & Safety Checks:** Rejects `Paid & Stipend`, excludes `Bangalore Rural` / `Bengaluru Rural`, skips expired deadlines, closed listings, disabled applications, and companies under VTU scrutiny, and uses word-boundary domain/skill matching.
- **Smart Fair Ranking:** Interleaves Cybersecurity & Software Engineering equally while prioritizing `Remote > Hybrid > Offline`, then `Stipend + PPO + Resume Match Score`.
- **Resilient Modal Application + Safety Cap:** Scopes form checks and submission strictly inside the application modal, detects `/sign-in` expiry redirects, and enforces `--max-apply` per cycle.
- **Dashboard, CSV Export & Multi-Channel Alerts:** Built-in `--stats`, `--export`, `--sync-applied`, plus Telegram, Discord, Gmail, Windows toast, and Linux `notify-send` notifications.

---

## Quick Start

### 1. Install Dependencies
**Windows (PowerShell):**
```powershell
.\scripts\install_windows.ps1
```
**Linux / macOS:**
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/playwright install chromium
```

### 2. Configure Profile & Notifications
1. Copy `.env.example` to `.env` and `config/settings.example.yaml` to `config/settings.yaml`.
2. Edit `config/eligibility.yaml` with your friend's exact education, skills, projects, certifications, excluded companies, and city preferences.
3. Optional alerts: set `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`, `DISCORD_WEBHOOK_URL`, or Gmail OAuth2 in `.env`.

### 3. Fast Preview Scan (No Login Required)
Test eligibility rules and inspect live matched internships + generated messages in seconds:
```bash
.venv/bin/python -m app.main --api-only --max-pages 5 --stats --export data/matches.csv
```

### 4. First-Time Login (Handles Cloudflare Turnstile Manually)
```bash
.venv/bin/python -m app.main --login
```
Sign in inside the opened browser window. Once logged in, the persistent session is saved in `data/browser_profile`.

### 5. Sync Already-Applied Internships (Recommended Once)
```bash
.venv/bin/python -m app.main --sync-applied
```

### 6. Supervised First Live Run
Set `SUPERVISED_FIRST_APPLY=true` in `.env` and run:
```bash
.venv/bin/python -m app.main --once --max-apply 5
```

### 7. Continuous 24/7 Monitoring
```bash
.venv/bin/python -m app.main
```

---

## Useful CLI Flags
| Flag | Purpose |
|------|---------|
| `--login` | Open visible browser at `/sign-in` to log in manually and persist profile |
| `--api-only` | Fast headless scan via VTU v2 REST API (implies `--once --dry-run`) |
| `--once` | Run a single scan/apply cycle and exit |
| `--dry-run` | Evaluate, rank, generate messages, and save to DB without submitting |
| `--max-pages N` | Cap API pages scanned per payment type |
| `--max-apply N` | Safety cap on live applications per cycle (default: 10) |
| `--sync-applied` | Import already-applied listings from `/applied-internships` into SQLite |
| `--stats` | Print local SQLite dashboard and top matched internships |
| `--export PATH` | Export tracked internships + generated messages to CSV |

---

## Running Tests
```bash
.venv/bin/pytest -v
```
