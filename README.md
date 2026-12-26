# TFC Email Sync Program

This program keeps two Constant Contact email lists up to date from Club Automation, for The Tennis and Fitness Centre.
It runs on the Check In PC and sends a phone alert through the ntfy app after every run.

- **CA SYNC: Everyone**: everyone in Club Automation with an email, plus the keep list. Nobody is removed.
- **CA SYNC: Members**: Active, On-Hold and Staff. People who stop being members are removed.

The code was written with Claude, an AI model from Anthropic.

## Versions

| Version | How it runs | Status |
|---|---|---|
| [v1](https://github.com/KevinPBullens/TFC-Email-Sync/tree/e2965a1) | Two .bat files, scheduled in Task Scheduler by hand. Alerts say "CC sync". | Live |
| [v2](https://github.com/KevinPBullens/TFC-Email-Sync/tree/main) (this one) | One task runs both lists at 1:30 AM and 1:30 PM, set up by `Install schedule.bat`. Alerts say "Email Sync". | Built, not installed yet |

Click a version to see its code. Setup steps and details are in [Read Me.md](Read%20Me.md).

## Update the Check In PC from v1 to v2

1. On this page, click **Code**, then **Download ZIP**. Unzip it.
2. Copy `tfc_sync.py`, `Run scheduled sync.bat`, `Install schedule.bat` and `Read Me.md` into the sync folder. Replace the old files.
   Do not touch `settings.ini`, `cc_credentials.json`, `cc_tokens.json` or `always_include.csv`.
3. Sign in to the PC as **Check In**. Double-click `Install schedule.bat`.
4. Run `schtasks /run /tn "CC sync - 1:30 PM"` in a command prompt. Check for the "Email Sync done" alerts.

## Private files

These stay on the Check In PC only. `.gitignore` keeps them out of GitHub.

| File | Why it is private |
|---|---|
| `settings.ini` | Club Automation secret and the ntfy topic. Start from `settings.example.ini`. |
| `cc_credentials.json`, `cc_tokens.json` | Constant Contact login. |
| `always_include.csv` | The keep list's email addresses. Start from `always_include.example.csv`. |
| `sync_log.txt`, `cc_last_import.json`, `preview_contacts.csv` | Run history and member data. |
