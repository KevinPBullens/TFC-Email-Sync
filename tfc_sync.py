"""
tfc_sync.py - keep two Constant Contact lists in sync with Club Automation.

  CA SYNC: Everyone   everyone in Club Automation with an email address and one of the
                      Everyone statuses (Active, On-Hold, Staff, Canceled, Expired,
                      Non-Member, No Membership Assigned, Online Review), plus every
                      email in the keep list (always_include.csv)
  CA SYNC: Members    everyone with one of the Members statuses (Active, On-Hold, Staff)

The statuses and list names are in settings.ini. Syncs first name, last name and
email address. Nobody downloads, cleans or uploads anything.

    python tfc_sync.py --list everyone   Update CA SYNC: Everyone
    python tfc_sync.py --list members    Update CA SYNC: Members
    python tfc_sync.py                   Update both lists from one pull
    add --preview to any of these        Pull from Club Automation and save preview_contacts.csv.
                                         Sends nothing to Constant Contact.
    (--list all and --list active still work and mean everyone and members.)

How it works:
  1. Logs in to Club Automation (Daxko API) with the credentials in settings.ini.
  2. Runs the User Details report for everyone (every System ID), about 1 call per 5,000 people.
  3. Keeps people with a valid email address and an Everyone status, one contact per email.
  4. Everyone list: adds/updates them, plus everyone in the keep list. Nobody is ever
     removed from Everyone, so the keep list's people always stay on it.
  5. Members list: adds/updates members, and removes anyone who is no longer a member
     (they stay on Everyone). If the pull looks wrong (far fewer members than the list
     has), it skips the removals and writes a warning instead.

It never deletes contacts from Constant Contact and never re-subscribes anyone
who unsubscribed there. Every run is recorded in sync_log.txt (counts only,
no email addresses).

Phone alerts: if settings.ini has an [ntfy] section with a topic, every run (except
a preview) ends with one ntfy alert: "done" with the counts, or "FAILED" with the
reason. An alert that can't be sent is written to the log; the sync result is unchanged.

Requires Python 3.8+ and no extra packages. cc_connect.py must be in the same
folder and must have been run once to log in to Constant Contact.
"""

import argparse
import configparser
import csv
import json
import re
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime
from pathlib import Path

import cc_connect

HERE = Path(__file__).resolve().parent
SETTINGS_FILE = HERE / "settings.ini"
LOG_FILE = HERE / "sync_log.txt"
PREVIEW_FILE = HERE / "preview_contacts.csv"
IMPORT_RESULTS_FILE = HERE / "cc_last_import.json"   # Constant Contact's full replies (private: may name emails)

DAXKO_AUTH_URL = "https://api.partners.daxko.com/auth/token"
DAXKO_API_URL = "https://api.partners.daxko.com/api/v1"
PAGE_SIZE = 5000            # Daxko's maximum rows per report call
CC_BATCH = 5000             # contacts per Constant Contact import call
MIN_ACTIVE_SHARE = 0.5      # skip removals if members drop below half of the Members list
DEFAULT_KEEP_LIST = "always_include.csv"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


NTFY_SERVER = "https://ntfy.sh"
SUMMARY = []                # short results for the phone alert, filled in by run()


class SyncError(Exception):
    pass


# --------------------------------------------------------------------- helpers
def log(message):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S}  {message}"
    print(line, flush=True)
    try:
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def short(value, limit=300):
    text = value if isinstance(value, str) else json.dumps(value)
    return text if len(text) <= limit else text[:limit] + "..."


RETRY_WAITS = [15, 45, 120]   # seconds to wait before each retry when a server is busy or slow
RETRY_STATUSES = {429, 500, 502, 503, 504}


def http_json(method, url, body=None, headers=None, timeout=120):
    """One HTTP call with a JSON body. Returns (status, parsed JSON or text).
    If the server is busy or slow (timeouts, 429, 5xx), waits and tries again a few times.
    Every call here is safe to repeat: reads, and imports/removals that give the same result twice."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    host = url.split("/")[2]
    for attempt in range(len(RETRY_WAITS) + 1):
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Accept", "application/json")
        req.add_header("User-Agent", cc_connect.USER_AGENT)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        problem = None
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status, raw = resp.status, resp.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
            if status in RETRY_STATUSES:
                problem = f"HTTP {status}"
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            status, raw = None, b""
            problem = str(getattr(e, "reason", e))
        if problem is None:
            break
        if attempt == len(RETRY_WAITS):
            if status is None:
                raise SyncError(f"could not reach {host} ({problem}), even after "
                                f"{len(RETRY_WAITS)} retries. Check the internet connection.")
            break                                   # give up and report the last error
        wait = RETRY_WAITS[attempt]
        log(f"{host} is busy or slow ({problem}). Trying again in {wait} seconds...")
        time.sleep(wait)
    try:
        payload = json.loads(raw) if raw else {}
    except ValueError:
        payload = raw.decode(errors="replace")
    return status, payload


def squash(text):
    return "".join(c for c in str(text).lower() if c.isalnum())


# -------------------------------------------------------------------- settings
def status_key(text):
    """'On-Hold', 'on hold' and 'OnHold' all match; so do 'Cancelled' and 'Canceled'."""
    key = re.sub(r"[^a-z0-9]", "", str(text).lower())
    return key.replace("cancelled", "canceled")


def load_settings():
    if not SETTINGS_FILE.exists():
        sys.exit(f"{SETTINGS_FILE.name} is missing. It should be in the same folder as this script.")
    cfg = configparser.ConfigParser()
    cfg.read(SETTINGS_FILE, encoding="utf-8")
    statuses = lambda key: [x.strip() for x in cfg.get("constant_contact", key, fallback="").split(",") if x.strip()]
    try:
        settings = {
            "client_id": cfg.get("daxko", "client_id").strip(),
            "client_secret": cfg.get("daxko", "client_secret").strip(),
            "scope": cfg.get("daxko", "scope").strip(),
            "report_id": cfg.get("daxko", "report_id", fallback="1").strip(),
            "everyone_list": cfg.get("constant_contact", "everyone_list", fallback="").strip(),
            "members_list": cfg.get("constant_contact", "members_list", fallback="").strip(),
            "everyone_statuses_raw": statuses("everyone_statuses"),
            "members_statuses_raw": statuses("members_statuses"),
            "keep_list": cfg.get("constant_contact", "keep_list", fallback=DEFAULT_KEEP_LIST).strip(),
        }
    except (configparser.Error, ValueError) as e:
        sys.exit(f"Problem reading {SETTINGS_FILE.name}: {e}")
    missing = [k for k in ("client_id", "client_secret", "scope") if not settings[k]]
    if missing:
        sys.exit(f"Fill in {', '.join(missing)} under [daxko] in {SETTINGS_FILE.name}.")
    if cfg.has_option("constant_contact", "all_list") and not settings["everyone_list"]:
        sys.exit(f"{SETTINGS_FILE.name} still has the old [constant_contact] section (all_list, active_list). "
                 f"Replace that section with the new one from the Read Me (everyone_list, members_list, ...).")
    for key in ("everyone_statuses", "members_statuses"):
        if not settings[key + "_raw"]:
            sys.exit(f"List at least one status under [constant_contact] {key} in {SETTINGS_FILE.name}.")
    settings["everyone_statuses"] = {status_key(x) for x in settings["everyone_statuses_raw"]}
    settings["members_statuses"] = {status_key(x) for x in settings["members_statuses_raw"]}
    outside = [x for x in settings["members_statuses_raw"] if status_key(x) not in settings["everyone_statuses"]]
    if outside:
        sys.exit(f"members_statuses has {', '.join(outside)}, which isn't in everyone_statuses. "
                 f"Every member must also be on Everyone; add it there too.")
    keep = Path(settings["keep_list"])
    settings["keep_path"] = keep if keep.is_absolute() else HERE / keep
    return settings


# ------------------------------------------------------------ Club Automation
def daxko_ok(status, payload):
    return (status is not None and status < 400 and isinstance(payload, dict)
            and payload.get("success") is not False)


def daxko_login(settings):
    status, payload = http_json("POST", DAXKO_AUTH_URL, {
        "client_id": settings["client_id"],
        "client_secret": settings["client_secret"],
        "scope": settings["scope"],
        "grant_type": "client_credentials",
    })
    token = payload.get("access_token") if isinstance(payload, dict) else None
    if not token:
        raise SyncError(f"Club Automation login failed (HTTP {status}): {short(payload)}")
    return {"Authorization": f"Bearer {token}"}


def find_columns(auth, report_id):
    """Ask the report which columns it has, and pick first name, last name, email and member status."""
    status, payload = http_json("GET", f"{DAXKO_API_URL}/available-reports/{report_id}", headers=auth)
    if not daxko_ok(status, payload):
        raise SyncError(f"could not read report {report_id}'s columns (HTTP {status}): {short(payload)}")
    info = payload.get("data", payload)
    if isinstance(info, list):
        info = info[0] if info else {}

    fields = {}                      # column key -> label

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if isinstance(value, str):
                    fields[key] = value
                else:
                    walk(value)

    walk(info.get("outputFields", {}) if isinstance(info, dict) else {})
    if not fields:
        raise SyncError(f"report {report_id} listed no columns: {short(info)}")

    def pick(patterns, avoid=None):
        for pattern in patterns:
            for key, label in fields.items():
                if not (re.search(pattern, key, re.I) or re.search(pattern, label, re.I)):
                    continue
                if avoid and (re.search(avoid, key, re.I) or re.search(avoid, label, re.I)):
                    continue
                return key
        return None

    columns = {
        "first": pick([r"^first\s*name$", r"first\s*name"]),
        "last": pick([r"^last\s*name$", r"last\s*name"]),
        "email": pick([r"^(primary\s*)?e-?mail(\s*address)?$", r"e-?mail"],
                      avoid=r"secondary|alternate|\balt|opt|bounce|unsub|valid|consent|receive|allow|pref|status"),
        # "Member Status" (the person's status), not "Membership Status" (a user group's status)
        "status": pick([r"^member\s*status$", r"^status$"]),
    }
    missing = [role for role, key in columns.items() if not key]
    if missing:
        listing = "; ".join(f"{k} = {v}" for k, v in fields.items())
        raise SyncError(f"report {report_id} has no column for {', '.join(missing)}. Columns: {listing}")
    labels = {role: fields[key] for role, key in columns.items()}
    prefs = [f"{k} ({v})" for k, v in fields.items()
             if re.search(r"opt|unsub|do\s*not|marketing|newsletter|consent|subscri", f"{k} {v}", re.I)]
    return columns, labels, prefs


# Daxko requires a filter on every report. This one matches every System ID, i.e. everyone.
EVERYONE = {"user": {"systemid": {"from": 0, "to": 2147483647}}}


def fetch_report(auth, report_id, columns, criteria):
    """Run the User Details report with the given filter, all pages."""
    rows = []
    for page in range(1, 41):                       # Daxko's pages start at 1
        body = {"id": int(report_id), "outputFields": list(columns.values()),
                "criteriaFields": criteria, "pageSize": PAGE_SIZE, "pageNumber": page}
        status, payload = http_json("POST", f"{DAXKO_API_URL}/reports/{report_id}", body, auth, timeout=300)
        if not daxko_ok(status, payload):
            detail = payload.get("error") if isinstance(payload, dict) else payload
            raise SyncError(f"member report failed on page {page} (HTTP {status}): {short(detail)}")
        batch = payload.get("data")
        if not isinstance(batch, list):
            raise SyncError(f"member report came back in an unexpected format: {short(payload)}")
        rows.extend(batch)
        if len(batch) < PAGE_SIZE:
            return rows, page
    raise SyncError("member report has more than 200,000 rows; this needs a code change")


def build_contacts(rows, columns, labels, everyone_statuses, members_statuses):
    """One contact per email address, for people with an Everyone status. A contact is a member if
    anyone using that email is a member. Returns (contacts, counts, status_counts)."""
    counts = {"no email": 0, "invalid email": 0, "status not on Everyone": 0, "duplicate email": 0}
    status_counts = Counter()
    if not rows:
        return [], counts, status_counts
    # Rows may be keyed by column key or by label, so match either.
    row_keys = {squash(k): k for k in rows[0].keys()}
    where = {role: row_keys.get(squash(columns[role])) or row_keys.get(squash(labels[role]))
             for role in columns}
    for role in ("email", "status"):
        if not where[role]:
            raise SyncError(f"member report rows have no {role} column (got: {', '.join(rows[0].keys())})")

    def value(row, role):
        key = where[role]
        return "" if not key or row.get(key) is None else str(row.get(key)).strip()

    contacts = {}
    for row in rows:
        member_status = value(row, "status") or "(blank)"
        status_counts[member_status] += 1
        if status_key(member_status) not in everyone_statuses:
            counts["status not on Everyone"] += 1
            continue
        member = status_key(member_status) in members_statuses
        email = value(row, "email").lower()
        if not email:
            counts["no email"] += 1
            continue
        if not EMAIL_RE.match(email):
            counts["invalid email"] += 1
            continue
        person = {"email": email, "first_name": value(row, "first")[:50], "last_name": value(row, "last")[:50],
                  "status": member_status, "member": member, "source": "Club Automation"}
        existing = contacts.get(email)
        if existing is None:
            contacts[email] = person
            continue
        # Families sharing an email, or one person on several rows: one contact.
        # If anyone using the email is a member, the contact is a member, under that person's name.
        counts["duplicate email"] += 1
        if member and not existing["member"]:
            contacts[email] = person
    return list(contacts.values()), counts, status_counts


def load_keep_list(path):
    """Emails that always go on Everyone (e.g. old website mailing-list signups that aren't in
    Club Automation). Columns: an email column, and optionally first name and last name.
    Returns (contacts, skipped)."""
    if not path.exists():
        log(f"Keep list: {path.name} not found, so no extra emails were added.")
        return [], 0
    try:
        with path.open(newline="", encoding="utf-8-sig") as f:
            rows = list(csv.reader(f))
    except (OSError, UnicodeDecodeError) as e:
        raise SyncError(f"could not read the keep list {path.name}: {e}. Save it as CSV UTF-8 from Excel.")
    if not rows:
        return [], 0
    header = [squash(h) for h in rows[0]]
    find = lambda *names: next((i for i, h in enumerate(header) if any(n in h for n in names)), None)
    col_email, col_first, col_last = find("email"), find("first"), find("last")
    if col_email is None:
        raise SyncError(f"the keep list {path.name} has no Email column in its first row")
    cell = lambda row, i: row[i].strip() if i is not None and i < len(row) else ""
    contacts, skipped = {}, 0
    for row in rows[1:]:
        email = cell(row, col_email).lower()
        if not email:
            continue
        if not EMAIL_RE.match(email):
            skipped += 1
            continue
        contacts.setdefault(email, {"email": email, "first_name": cell(row, col_first)[:50],
                                    "last_name": cell(row, col_last)[:50], "status": "",
                                    "member": False, "source": "Keep list"})
    return list(contacts.values()), skipped


# ------------------------------------------------------------ Constant Contact
def cc_ok(status, payload):
    return status is not None and status < 300 and isinstance(payload, dict)


def cc_lists(headers):
    status, payload = http_json("GET", f"{cc_connect.API_BASE}/contact_lists?limit=1000", headers=headers)
    if not cc_ok(status, payload):
        raise SyncError(f"could not read Constant Contact lists (HTTP {status}): {short(payload)}")
    return payload.get("lists", [])


def cc_list_id(lists, list_name):
    for lst in lists:
        if str(lst.get("name", "")).strip().lower() == list_name.lower():
            return lst["list_id"]
    names = ", ".join(f'"{lst.get("name")}"' for lst in lists) or "(none)"
    raise SyncError(f'no Constant Contact list named "{list_name}". Lists: {names}')


def cc_wait(headers, activity_id, what, timeout=900):
    deadline = time.time() + timeout
    while time.time() < deadline:
        status, payload = http_json("GET", f"{cc_connect.API_BASE}/activities/{activity_id}", headers=headers)
        if cc_ok(status, payload):
            state = payload.get("state")
            if state == "completed":
                return payload
            if state in ("failed", "cancelled", "timed_out"):
                raise SyncError(f"Constant Contact {what} {state}: {short(payload.get('activity_errors', payload))}")
        time.sleep(5)
    raise SyncError(f"Constant Contact {what} ({activity_id}) didn't finish within {timeout // 60} minutes")


def cc_import(headers, list_id, list_name, contacts):
    """Add or update contacts and put them on the list. Never removes anything.
    Logs what Constant Contact reports for each batch, and saves its full replies."""
    total_errors, error_samples, replies = 0, [], []
    batches = range(0, len(contacts), CC_BATCH)
    for n, start in enumerate(batches, 1):
        batch = [{"email": c["email"], "first_name": c["first_name"], "last_name": c["last_name"]}
                 for c in contacts[start:start + CC_BATCH]]
        status, payload = http_json("POST", f"{cc_connect.API_BASE}/activities/contacts_json_import",
                                    {"import_data": batch, "list_ids": [list_id]}, headers)
        if not cc_ok(status, payload) or "activity_id" not in payload:
            raise SyncError(f"Constant Contact rejected the import (HTTP {status}): {short(payload)}")
        result = cc_wait(headers, payload["activity_id"], "import")
        replies.append({"list": list_name, "batch": n, "sent": len(batch), "reply": result})
        errors = result.get("activity_errors") or []
        total_errors += len(errors)
        error_samples.extend(str(e.get("message", e) if isinstance(e, dict) else e) for e in errors[:3])
        counts = result.get("status") if isinstance(result.get("status"), dict) else {}
        detail = ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in counts.items()) or "no counts given"
        log(f"{list_name}: batch {n} of {len(batches)}: sent {len(batch)}; Constant Contact says: "
            f"{detail}; {len(errors)} error(s).")
    try:
        old = json.loads(IMPORT_RESULTS_FILE.read_text(encoding="utf-8")) if IMPORT_RESULTS_FILE.exists() else []
        old = [r for r in old if r.get("list") != list_name] if isinstance(old, list) else []
        IMPORT_RESULTS_FILE.write_text(json.dumps(old + replies, indent=2), encoding="utf-8")
    except (OSError, ValueError):
        pass
    return total_errors, error_samples[:5]


def cc_list_count(headers, list_id):
    """How many contacts Constant Contact says are on the list now, as text for the log."""
    status, payload = http_json("GET", f"{cc_connect.API_BASE}/contact_lists/{list_id}"
                                       f"?include_membership_count=all", headers=headers)
    if cc_ok(status, payload) and payload.get("membership_count") is not None:
        return f'{payload["membership_count"]} contacts'
    return "(couldn't read the count)"


def cc_list_members(headers, list_id):
    """Every contact currently on a list, as {email: contact_id}."""
    host = cc_connect.API_BASE.rsplit("/v3", 1)[0]
    url = f"{cc_connect.API_BASE}/contacts?lists={list_id}&status=all&limit=500"
    members = {}
    for _ in range(1000):
        status, payload = http_json("GET", url, headers=headers)
        if not cc_ok(status, payload):
            raise SyncError(f"could not read the list's members (HTTP {status}): {short(payload)}")
        for contact in payload.get("contacts", []):
            address = ((contact.get("email_address") or {}).get("address") or "").strip().lower()
            if address and contact.get("contact_id"):
                members[address] = contact["contact_id"]
        nxt = ((payload.get("_links") or {}).get("next") or {}).get("href")
        if not nxt:
            return members
        url = nxt if nxt.startswith("http") else host + nxt
    raise SyncError("the list has too many pages of members; this needs a code change")


def cc_remove_from_list(headers, list_id, contact_ids):
    for start in range(0, len(contact_ids), 500):
        body = {"source": {"contact_ids": contact_ids[start:start + 500]}, "list_ids": [list_id]}
        status, payload = http_json("POST", f"{cc_connect.API_BASE}/activities/remove_list_memberships",
                                    body, headers)
        if not cc_ok(status, payload) or "activity_id" not in payload:
            raise SyncError(f"Constant Contact refused to remove contacts from the list (HTTP {status}): "
                            f"{short(payload)}")
        cc_wait(headers, payload["activity_id"], "list removal")


# ------------------------------------------------------------------------ main
def run(preview, which):
    settings = load_settings()
    do_everyone, do_members = which in ("everyone", "both"), which in ("members", "both")
    label = {"everyone": settings["everyone_list"] or "Everyone",
             "members": settings["members_list"] or "Members", "both": "both lists"}[which]
    log(f"Sync started for {label}" + (" (preview: nothing will be sent)" if preview else ""))

    auth = daxko_login(settings)
    columns, labels, prefs = find_columns(auth, settings["report_id"])
    # Both lists pull everyone and pick statuses here, so "On-Hold" matches however Club
    # Automation spells it.
    rows, calls = fetch_report(auth, settings["report_id"], columns, EVERYONE)
    contacts, counts, status_counts = build_contacts(rows, columns, labels, settings["everyone_statuses"],
                                                     settings["members_statuses"])
    members = [c for c in contacts if c["member"]]
    skipped = ", ".join(f"{n} {why}" for why, n in counts.items() if n) or "none"
    log(f"Club Automation: {len(rows)} people ({calls} report call{'s' if calls != 1 else ''}) -> "
        f"{len(contacts)} contacts with an Everyone status, {len(members)} of them members. Skipped: {skipped}.")
    log("Member statuses pulled: " + ", ".join(f"{name} {n}" for name, n in status_counts.most_common()))
    pulled = {status_key(name) for name in status_counts}
    unused = [x for x in settings["everyone_statuses_raw"] if status_key(x) not in pulled]
    if unused:
        log(f"Note: nobody in Club Automation has status {', '.join(unused)}. Check the spelling in "
            f"{SETTINGS_FILE.name} against the statuses above.")

    everyone = contacts
    if do_everyone:
        keep, keep_skipped = load_keep_list(settings["keep_path"])
        known = {c["email"] for c in contacts}
        extra = [c for c in keep if c["email"] not in known]
        everyone = contacts + extra
        if keep or keep_skipped:
            log(f"Keep list ({settings['keep_path'].name}): {len(keep)} emails, {len(keep) - len(extra)} already "
                f"in Club Automation, {len(extra)} added from the keep list"
                + (f", {keep_skipped} skipped (not a valid email)" if keep_skipped else "") + ".")

    if preview:
        log(f"Columns used: first = {labels['first']}, last = {labels['last']}, "
            f"email = {labels['email']}, status = {labels['status']}")
        log(f"Everyone statuses: {', '.join(settings['everyone_statuses_raw'])}")
        log(f"Members statuses: {', '.join(settings['members_statuses_raw'])}")
        if prefs:
            log("Email preference columns this report also has: " + "; ".join(prefs))
        with PREVIEW_FILE.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=["email", "first_name", "last_name", "status", "member", "source"])
            writer.writeheader()
            writer.writerows(everyone if do_everyone else members)
        log(f"Preview saved to {PREVIEW_FILE.name}. Nothing was sent to Constant Contact.")
        return

    needed = (["everyone_list"] if do_everyone else []) + (["members_list"] if do_members else [])
    for key in needed:
        if not settings[key]:
            raise SyncError(f"fill in {key} under [constant_contact] in {SETTINGS_FILE.name}")
    if not contacts:
        raise SyncError("no contacts with an email address came back from Club Automation, so nothing was sent")

    client_id, client_secret = cc_connect.load_credentials()
    if not cc_connect.TOKEN_FILE.exists():
        raise SyncError("not logged in to Constant Contact yet. Run cc_connect.py once first.")
    headers = {"Authorization": f"Bearer {cc_connect.get_access_token(client_id, client_secret)}"}
    lists = cc_lists(headers)

    if do_everyone:
        # Club Automation + keep list -> Everyone (add and update only, never remove)
        name = settings["everyone_list"]
        list_id = cc_list_id(lists, name)
        errors, samples = cc_import(headers, list_id, name, everyone)
        if errors:
            log(f"{name}: Constant Contact rejected {errors} contact(s). Examples: {' | '.join(samples)}")
        total = cc_list_count(headers, list_id)
        log(f"{name}: sent {len(everyone)} contacts. Constant Contact now shows {total} on the list.")
        SUMMARY.append(f"{name}: sent {len(everyone)} contacts, list shows {total}.")
        if errors:
            SUMMARY.append(f"{errors} contact(s) rejected. See sync_log.txt.")

    if do_members:
        name = settings["members_list"]
        list_id = cc_list_id(lists, name)
        errors, samples = cc_import(headers, list_id, name, members)
        if errors:
            log(f"{name}: Constant Contact rejected {errors} contact(s). Examples: {' | '.join(samples)}")
        log(f"{name}: sent {len(members)} members.")

        # Take people who are no longer members off the Members list (they stay on Everyone).
        on_list = cc_list_members(headers, list_id)
        member_emails = {c["email"] for c in members}
        leaving = [cid for email, cid in on_list.items() if email not in member_emails]
        removed, warning = 0, None
        if leaving and len(member_emails) < MIN_ACTIVE_SHARE * len(on_list):
            log(f"WARNING: only {len(member_emails)} members came back, but {name} has "
                f"{len(on_list)}. That looks like a bad pull, so nobody was removed this time.")
            warning = (f"WARNING: only {len(member_emails)} members came back, but the list has "
                       f"{len(on_list)}. Nobody was removed. See sync_log.txt.")
        elif leaving:
            cc_remove_from_list(headers, list_id, leaving)
            removed = len(leaving)
            log(f"{name}: removed {removed} contact(s) who are no longer members.")
        else:
            log(f"{name}: nobody to remove.")
        total = cc_list_count(headers, list_id)
        log(f"{name}: Constant Contact now shows {total} on the list.")
        SUMMARY.append(f"{name}: sent {len(members)} members, removed {removed}, list shows {total}.")
        if warning:
            SUMMARY.append(warning)
        if errors:
            SUMMARY.append(f"{errors} member(s) rejected. See sync_log.txt.")
    log("Done.")


# ------------------------------------------------------------- phone alerts
def ntfy_settings():
    """Reads [ntfy] from settings.ini on its own, so a broken [daxko] section still gets an alert.
    Returns (server, topic), or None when no topic is set."""
    cfg = configparser.ConfigParser()
    try:
        cfg.read(SETTINGS_FILE, encoding="utf-8")
        topic = cfg.get("ntfy", "topic", fallback="").strip()
        server = cfg.get("ntfy", "server", fallback="").strip() or NTFY_SERVER
    except (configparser.Error, OSError, UnicodeError):
        return None
    return (server.rstrip("/"), topic) if topic else None


def send_alert(title, message, failed):
    """Sends one ntfy alert. Never raises: a failed alert is logged and the sync result stands."""
    target = ntfy_settings()
    if not target:
        log("No phone alert sent: settings.ini has no [ntfy] topic.")
        return
    server, topic = target
    req = urllib.request.Request(f"{server}/{topic}", data=message.encode("utf-8"), method="POST")
    req.add_header("Title", title.encode("ascii", "replace").decode("ascii"))
    req.add_header("Priority", "high" if failed else "default")
    req.add_header("Tags", "x" if failed else "white_check_mark")
    req.add_header("User-Agent", cc_connect.USER_AGENT)
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=20):
                pass
            log(f"Phone alert sent: {title}")
            return
        except Exception as e:             # any network problem: try once more, then log it
            problem = str(getattr(e, "reason", e))
            if attempt == 0:
                time.sleep(10)
    log(f"Phone alert could not be sent ({problem}). The sync result above still stands.")


def main():
    parser = argparse.ArgumentParser(description="Copy Club Automation members into Constant Contact.")
    parser.add_argument("--list", choices=["everyone", "members", "both", "all", "active"], default="both",
                        help="which Constant Contact list to update (default: both). "
                             "'all' and 'active' are the old names for everyone and members.")
    parser.add_argument("--preview", action="store_true",
                        help="pull from Club Automation and save a CSV, but send nothing")
    args = parser.parse_args()
    which = {"all": "everyone", "active": "members"}.get(args.list, args.list)
    name = {"everyone": "Everyone", "members": "Members", "both": "Everyone + Members"}[which]
    started = time.time()
    reason = None
    try:
        run(args.preview, which)
    except SyncError as e:
        reason = str(e)
    except SystemExit as e:                # settings and token problems from load/cc_connect
        if e.code not in (0, None):
            reason = str(e.code)
    except Exception as e:                 # anything unexpected still lands in the log
        reason = f"(unexpected error) {type(e).__name__}: {e}"
    if reason is not None:
        log(f"FAILED: {reason}")
    if not args.preview:
        minutes = max(1, round((time.time() - started) / 60))
        if reason is None:
            send_alert(f"Email Sync done: {name}",
                       "\n".join(SUMMARY + [f"Took about {minutes} min."]), failed=False)
        else:
            send_alert(f"Email Sync FAILED: {name}",
                       f"{reason}\nDetails are in sync_log.txt.", failed=True)
    return 0 if reason is None else 1


if __name__ == "__main__":
    sys.exit(main())
