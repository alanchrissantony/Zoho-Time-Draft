# Setup Guide

Three parts: install, connect Codemonk One, test. Works on macOS, Windows and Linux.

You need: [Claude Code](https://docs.claude.com/en/docs/claude-code) installed and logged in with your claude.ai
account, and `git`.

---

## Part 1 — Install

### Step 1 — Install uv and the tool

```bash
# macOS / Linux
curl -LsSf https://astral.sh/uv/install.sh | sh
# Windows (PowerShell)
powershell -c "irm https://astral.sh/uv/install.ps1 | iex"

uv tool install git+https://github.com/alanchrissantony/Zoho-Time-Draft.git
```

From a checkout of this repo, `uv tool install -e .` does the same, and your edits apply right away.

### Step 2 — Connect Outlook (for meetings)

Meetings are read through the **Microsoft 365** connector of your claude.ai account. In
claude.ai → Settings → Connectors, connect Microsoft 365 and sign in with your work account.
Claude Code must be logged in with that same claude.ai account (`claude` → `/login`).

The draft job only lets that call use the read-only `outlook_calendar_search` tool. If the
connector isn't connected, drafts are still made from Claude Code activity, with a note saying
meetings weren't read. To turn meetings off, set `TIMELOG_MEETINGS=0` in `~/.timelog/config.env`.

### Step 3 — Install the hook and the background jobs

```bash
timelog install
```

It can be run again safely (do that after every `uv tool upgrade zoho-timelog`). It:
- registers `timelog hook` as a `UserPromptSubmit` hook in `~/.claude/settings.json`, keeping your other
  settings (backed up to `settings.json.bak`). An old `~/.claude/hooks/timelog.sh` from earlier installs
  becomes a forwarder to it, so sessions that were already open keep being recorded
- seeds `~/.timelog/projects.json` (repo → project mapping), `~/.timelog/config.env` (optional settings)
  and `~/.timelog/days.json` (missed days are checked from 14 days before install)
- schedules two jobs for your user: launchd on macOS, Task Scheduler on Windows, systemd on Linux
  (without systemd, e.g. WSL, it prints the crontab lines to add instead)
  - the **draft job**: at login, 10:00 and 15:00 (catching up after sleep), it makes drafts for finished days
    and notifies you about missed weekdays
  - the **review app** at http://127.0.0.1:8765, started at login and restarted if it stops
- opens the review app, to connect Codemonk One (Part 2)

`timelog doctor` checks the whole setup and says what to fix. `timelog uninstall` removes the hook and
the jobs (your data in `~/.timelog` stays).

On macOS, `brew install terminal-notifier` makes clicking a notification open the review app.

---

## Part 2 — Connect Codemonk One

Time is logged as you, with your own Codemonk One sign-in. Codemonk One has no API keys, so the tool
uses your browser session: the `session_token` cookie. It stays on your computer
(`~/.timelog/one_session.json`, readable only by you).

The review app shows a **Connect Codemonk One** form the first time (or run `timelog login` in a terminal):

1. Open [one.codemonk.io](https://one.codemonk.io) and sign in with Microsoft.
2. Open the browser's developer tools (**⌥⌘I** on a Mac, **F12** on Windows or Linux), then
   **Application** (Firefox and Safari: **Storage**) → **Cookies** → `https://one.codemonk.io`.
3. Copy the value of **`session_token`**, paste it into the form and press **Connect**.

The app checks it with Codemonk One; the header then shows "Codemonk One: your name". **Disconnect**
there forgets it. Treat the cookie like a password: it signs in as you until it expires.

If it goes wrong:
- *"Codemonk One didn't accept that cookie"*: copy the value again (the whole value, nothing else), or
  sign out and in again at one.codemonk.io and copy the new one. Pasting `session_token=…` also works.
- *"Your Codemonk One session has expired"* (later on): sessions end after a while, or when you sign out
  of One. Sign in again and paste the new cookie; your drafts are kept.
- *"This day has closed in Codemonk One"*: One only takes today and yesterday. For older days use the
  **Request a change** link on that day (HR approves it).

---

## Part 3 — Test it

```bash
timelog doctor               # every line should say OK
timelog status               # today's capture, drafts to review, missed weekdays
timelog draft 2026-11-04     # a preview of one day's drafts (use today's date)
```

Then open http://127.0.0.1:8765. Nothing is logged to Codemonk One until you press **Accept** there.

---

## For developers: the session in `.env`

`CODEMONK_ONE_SESSION` (the `session_token` value) in the environment, `~/.timelog/config.env` or a
checkout's `.env` takes precedence over Connect Codemonk One. `CODEMONK_ONE_URL` points the tool at
another Codemonk One server. To check a cookie by hand:

```bash
curl -b "session_token=YOUR_VALUE" https://one.codemonk.io/api/me/time-logs/summary
```
