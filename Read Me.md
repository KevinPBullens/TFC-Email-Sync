# Club Automation → Constant Contact sync

Keeps two Constant Contact lists in sync with Club Automation, using each person's first name,
last name, email address and member status:

- **CA SYNC: Everyone**: everyone in Club Automation with an email address and one of these
  statuses: Active, On-Hold, Staff, Canceled, Expired, Non-Member, No Membership Assigned, Online
  Review. **Plus** everyone in the keep list (`always_include.csv`): the old website mailing-list
  signups that aren't in Club Automation. Nobody is ever removed from Everyone.
- **CA SYNC: Members**: everyone whose status is Active, On-Hold or Staff. People who stop being
  members are taken off this list automatically (they stay on Everyone).

Both status lists are in `settings.ini`. It replaces the old routine of exporting a CSV, cleaning
it in Excel and uploading it, and the old Non-Member list in Constant Contact.

## Files

| File | What it is |
|---|---|
| `tfc_sync.py` | The sync. Run it by hand or on a schedule. |
| `cc_connect.py` | Logs in to Constant Contact once and tests the connection. |
| `settings.ini` | Club Automation credentials, the two list names, which statuses go on each list, and the ntfy alert topic. **Private.** |
| `always_include.csv` | The keep list: emails that always go on Everyone (137 old website signups to start). **Private.** |
| `cc_credentials.json` | Constant Contact API key and client secret. **Private.** |
| `cc_tokens.json` | Constant Contact login saved by `cc_connect.py`. **Private.** |
| `Run Everyone sync.bat` | Updates CA SYNC: Everyone. Double-click or schedule it. |
| `Run Members sync.bat` | Updates CA SYNC: Members. Double-click or schedule it. |
| `sync_log.txt` | One line per step of every run: counts and errors, no email addresses. |
| `preview_contacts.csv` | Created by a preview run. Contains member emails; delete it when done. |

## Updating from the ALL / Active members version

1. Put the new `tfc_sync.py`, `always_include.csv`, `Run Everyone sync.bat`, `Run Members sync.bat`
   and this Read Me in the sync folder. Delete `Run ALL sync.bat` and `Run Active members sync.bat`.
2. Open your `settings.ini` (keep it: it has the Club Automation secret). Replace everything from
   `[constant_contact]` down with:
   ```
   [constant_contact]
   everyone_list = CA SYNC: Everyone
   members_list = CA SYNC: Members
   everyone_statuses = Active, On-Hold, Staff, Canceled, Expired, Non-Member, No Membership Assigned, Online Review
   members_statuses = Active, On-Hold, Staff
   keep_list = always_include.csv
   ```
3. In Constant Contact, create two new lists named **CA SYNC: Everyone** and **CA SYNC: Members**.
   (New lists rather than renaming the old ones, so Everyone starts with exactly the right people.)
4. Run a preview: open a command prompt in this folder and run
   `python tfc_sync.py --list everyone --preview`. Check the "Member statuses pulled" line in
   `sync_log.txt`: if it says "Note: nobody in Club Automation has status ...", that status is
   spelled differently in Club Automation; fix it in `settings.ini`.
5. Double-click `Run Everyone sync.bat`, let it finish, then `Run Members sync.bat`.
6. If you scheduled the old .bat files in Task Scheduler, point those tasks at the new ones.
7. Once Laurie has checked the new lists, the old lists (CA Sync: ALL, CA Sync: Active members,
   Non-Member) can be deleted in Constant Contact. Deleting a list doesn't delete the contacts.

## First-time setup (new PC)

1. Install Python from python.org (tick "Add to PATH").
2. In Constant Contact, create two lists named `CA SYNC: Everyone` and `CA SYNC: Members`.
3. Open a command prompt in this folder (click the File Explorer address bar, type `cmd`,
   press Enter). Run `python cc_connect.py` and log in to Constant Contact when the browser
   opens. It should print "Tokens saved" and your lists. Don't double-click the .py files;
   the window closes before you can read anything.
4. Open `settings.ini` and fill in the Club Automation `client_id` and `client_secret`. Save.
5. Run `python tfc_sync.py --list everyone --preview`. This pulls from Club Automation and writes
   `preview_contacts.csv`, without sending anything. The log lists every member status Club
   Automation uses.
6. Double-click `Run Everyone sync.bat`, let it finish, then double-click `Run Members sync.bat`.
   Each window says "Done." when it's finished.
7. Schedule both (below).

## The keep list (`always_include.csv`)

Emails that should always be on Everyone even though they aren't in Club Automation. It started
with the 137 old website mailing-list signups that had no member status.

- To add someone, open it in Excel, add a row (email, first name, last name), and **Save As → CSV
  UTF-8**. The next Everyone run adds them.
- If an email is also in Club Automation with an Everyone status, Club Automation's name is used.
- Rows that aren't a valid email address are skipped and counted in the log.
- Keep-list people only go on Everyone, never Members.
- Taking someone out of the file doesn't take them off the list in Constant Contact (Everyone never
  removes anyone); remove them there by hand, or let them unsubscribe.

## Scheduling

The sync runs twice a day, at **1:30 AM and 1:30 PM**. Each time, `Run scheduled sync.bat`
updates Everyone and then Members. It closes by itself when it's done.

**To set it up**, sign in to this PC as **Check In** and double-click `Install schedule.bat`. It
removes the old CC sync tasks and creates two new ones, "CC sync - 1:30 AM" and "CC sync - 1:30 PM".
It needs no password.

- The tasks run only while Check In is signed in. A locked screen is fine. Signed out or
  restarted without signing in means no run.
- A black window titled "Constant Contact sync - scheduled" opens for a few minutes at each run.
  Don't close it.
- No phone alert at about 1:35 means the run didn't happen. Check that the PC is on and signed in.
- To test right away, open a command prompt and run `schtasks /run /tn "CC sync - 1:30 PM"`.

**Why not "Run whether user is logged on or not":** Check In has no password, and Windows refuses
that option for accounts without one. Running the task as another account, such as IT, fails too:
that account can't reach this folder or this account's Python.

You can still double-click `Run Everyone sync.bat` or `Run Members sync.bat` to update one list by
hand. Those windows stay open until you press a key.

## How it behaves

- **Everyone only grows.** People are added and updated, never removed from Everyone. Someone
  whose status isn't one of the Everyone statuses (e.g. Prospect) isn't added.
- **Members is kept exact.** Anyone on that list who is no longer Active, On-Hold or Staff is
  removed from it (not deleted from Constant Contact). As a safety check, if a run gets back
  fewer than half as many members as the list has, it removes nobody and writes a WARNING in the
  log. That usually means a bad pull; if it's real, remove them by hand.
- **Statuses match loosely.** Capitals, spaces and hyphens don't matter ("On-Hold" = "On Hold"),
  and "Cancelled" = "Canceled". If a status in `settings.ini` matches nobody, the log says so.
- **Respects unsubscribes.** Anyone who unsubscribed in Constant Contact stays unsubscribed.
- **One contact per email.** Family members sharing an email become one contact. If any of them
  is a member, the contact is a member and uses that person's name. People with no email or an
  invalid email are skipped and counted in the log.
- **API usage:** each run uses about 1 Club Automation call per 5,000 people plus 2 (login, read
  columns), about 8 in all. The club has 1,000 calls per day, shared with the turnstile (about
  310 a day) and the guest kiosk.
- **Retries:** if Club Automation or Constant Contact is slow or busy, each call waits and retries
  three times (15 s, 45 s, 2 min) before the run fails. Retries are noted in the log.

## Phone alerts (ntfy)

Every sync run sends one alert to the **ntfy** phone app when it ends. It uses the same topic as
the TFC watchdog, so a phone that gets watchdog alerts also gets these.

- **"Email Sync done: Everyone"** or **"Email Sync done: Members"**: the run worked. The alert shows how
  many contacts were sent, how many were removed (Members only), and how many are on the list now.
- **"Email Sync FAILED: ..."**: the run stopped. The alert shows the reason. `sync_log.txt` has the details.
- A **WARNING** line in a "done" alert means the Members run skipped removals (see "How it behaves").
- Preview runs (`--preview`) send no alert.
- If an alert can't be sent, the sync still finishes. The log says "Phone alert could not be sent".

The topic is in the `[ntfy]` section at the end of `settings.ini`:

```
[ntfy]
server = https://ntfy.sh
topic = (the same topic as watchdog_settings.ini)
```

To turn the alerts off, delete the `topic` line or leave it blank. No alert also means the task
didn't run at all (for example, the PC was off). The watchdog doesn't check the sync.

## When something goes wrong

Open `sync_log.txt`; the last lines say what failed. (Notepad doesn't refresh an open file;
close and reopen it to see new lines.)

- **"... is busy or slow (HTTP 504)" then FAILED**: Club Automation was down or overloaded for
  several minutes. Nothing to fix; the next scheduled run will catch up.

- **"settings.ini still has the old [constant_contact] section"**: do step 2 of "Updating from the
  ALL / Active members version" above.
- **"Note: nobody in Club Automation has status ..."**: that status is spelled differently in Club
  Automation, or nobody has it right now. Compare with the "Member statuses pulled" line.
- **"Club Automation login failed"**: the Daxko credentials in `settings.ini` are wrong or were
  replaced. Copy the current ones from the turnstile PC's `settings.ini`.
- **"no Constant Contact list named ..."**: a list was renamed. The log shows the current names;
  update `everyone_list` or `members_list`.
- **"Token request failed" / "refresh token is invalid"**: delete `cc_tokens.json` and run
  `python cc_connect.py` to log in again.

## Where the credentials come from

- **Club Automation API:** issued by Daxko API Support. Client ID (in settings.ini), scope `CA_tfc`.
- **Constant Contact API:** an application registered at developer.constantcontact.com
  ("My Applications"), using Authorization Code Flow, long-lived refresh tokens, and redirect
  URI `http://localhost:8888`.
