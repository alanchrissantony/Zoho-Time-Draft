"""Codemonk One timesheet API (one.codemonk.io): the one place that talks to Codemonk One.

Auth is your browser session: sign in to One with Microsoft, copy the `session_token` cookie and
paste it into Connect Codemonk One (or `timelog login`). One has no API tokens, and the session
isn't renewed by using it, so a 401 means "paste a new cookie" (NotConnected).

Same shapes as zoho_api, so the draft job and the review app can switch over: the job catalog
(One's eligible jobs for a day), time logs normalised to the keys drafts.py reads, full days off,
and adding a time log. Only days that are still open (today and yesterday) can be written; an older
day needs a request to HR in One (request_url).
"""

import datetime
import json
import os
import re
import sys
import time

import requests

from . import oscompat
from .constants import (CATALOG_TTL, ERROR_CHARS, NOTE_CHARS, ONE_COOKIE, ONE_DAYS_TTL, ONE_SESSION_FILE, ONE_STEP_MIN,
                        ONE_TIMEOUT, ONE_URL, ZOHO_LOG_FILE)

API = f"{ONE_URL}/api/me"


class OneAPIError(RuntimeError):
    """Raised by strict reads when Codemonk One returns an error."""


class NotConnected(RuntimeError):
    """No session, or it has expired: Connect Codemonk One (or `timelog login`) with a fresh cookie."""


NOT_CONNECTED = ("Codemonk One isn't connected: open the review app and click Connect Codemonk One "
                 "(or run `timelog login`)")
EXPIRED = ("Your Codemonk One session has expired: sign in at one.codemonk.io again and paste the new "
           f"{ONE_COOKIE} cookie in the review app (or run `timelog login`)")


# ── Auth ───────────────────────────────────────────────────────────────────────
#
# Connect Codemonk One checks the pasted cookie and saves it in ~/.timelog/one_session.json (0600).
# CODEMONK_ONE_SESSION in the environment, config.env or a checkout's .env takes precedence.

_COOKIE_RE = re.compile(rf"({re.escape(ONE_COOKIE)}=)[^;\s'\"]+")


def parse_cookie(text: str) -> str:
    """The session value from what you pasted: the bare value, `session_token=…`, or a whole Cookie header."""
    text = (text or "").strip().strip("'\"")
    if text.lower().startswith("cookie:"):
        text = text[len("cookie:"):].strip()
    if "=" not in text:
        return text
    pairs = dict(p.strip().split("=", 1) for p in text.split(";") if "=" in p)
    if ONE_COOKIE in pairs:
        return pairs[ONE_COOKIE].strip().strip("'\"")
    if len(pairs) == 1:   # one name=value pair, under another name: take the value
        return next(iter(pairs.values())).strip().strip("'\"")
    raise ValueError(f"That has several cookies but no {ONE_COOKIE}: copy the {ONE_COOKIE} value")


def credentials() -> dict:
    """{cookie, user, employee_id, source: "env"|"file"}. Read on every call, so a new cookie applies
    at once. Raises NotConnected."""
    if os.getenv("CODEMONK_ONE_SESSION"):
        return {"cookie": parse_cookie(os.environ["CODEMONK_ONE_SESSION"]), "user": None, "employee_id": None,
                "source": "env"}
    try:
        saved = json.loads(ONE_SESSION_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise NotConnected(NOT_CONNECTED) from None
    if not saved.get("cookie"):
        raise NotConnected(NOT_CONNECTED)
    return {"user": None, "employee_id": None, **saved, "source": "file"}


def user() -> str | None:
    """Your name in Codemonk One (saved when you connect)."""
    return credentials().get("user")


def auth_status() -> dict:
    try:
        creds = credentials()
    except NotConnected:
        return {"connected": False}
    return {"connected": True, "user": creds.get("user"), "source": creds["source"]}


def _redact(text) -> str:
    """Mask the session cookie in anything we print."""
    text = _COOKIE_RE.sub(r"\1***", str(text))
    try:
        cookie = credentials()["cookie"]
    except (NotConnected, ValueError):
        return text
    return text.replace(cookie, "***") if cookie else text


def token() -> str:
    """The session cookie to send. Raises NotConnected without one (an expired one shows up as a 401)."""
    return credentials()["cookie"]


def _error_text(res: requests.Response) -> str:
    """One's error reply ({"detail": str | {message, field, row} | [validation errors]}) as a sentence."""
    try:
        detail = res.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    if isinstance(detail, dict):
        detail = detail.get("message")
    elif isinstance(detail, list):
        first = detail[0] if detail and isinstance(detail[0], dict) else {}
        where = ".".join(str(x) for x in first.get("loc", [])[1:])
        detail = f"Some values are invalid ({where}: {first.get('msg')})" if first else "Some values are invalid"
    return str(detail or f"HTTP {res.status_code}")[:ERROR_CHARS]


def _call(method: str, path: str, tok: str, **kwargs) -> requests.Response:
    """One request with the session cookie. NotConnected on 401: the session has expired."""
    res = requests.request(method, f"{API}{path}", cookies={ONE_COOKIE: tok}, timeout=ONE_TIMEOUT,
                           allow_redirects=False, **kwargs)
    if res.status_code == 401:
        raise NotConnected(EXPIRED)
    return res


def _get(path: str, tok: str, params: dict | None = None) -> dict:
    """GET JSON. OneAPIError on a network error or an error reply, NotConnected on 401."""
    try:
        res = _call("GET", path, tok, params=params)
    except requests.RequestException as e:
        raise OneAPIError(f"Codemonk One unreachable: {type(e).__name__}: {_redact(e)}"[:ERROR_CHARS]) from e
    if not res.ok:
        raise OneAPIError(f"{path.lstrip('/') or 'request'}: {_error_text(res)}")
    try:
        return res.json()
    except ValueError as e:
        raise OneAPIError(f"{path.lstrip('/')}: not JSON (HTTP {res.status_code})") from e


def connect(cookie_text: str) -> str:
    """Check the pasted cookie with One and save it. Returns your name in One.
    ValueError (with what to do) for anything you can fix."""
    cookie = parse_cookie(cookie_text)
    if not cookie:
        raise ValueError(f"Paste the {ONE_COOKIE} cookie from one.codemonk.io")
    try:
        today = _get("/time-logs/today", cookie)
    except NotConnected:
        raise ValueError(f"Codemonk One didn't accept that cookie. Sign in at one.codemonk.io again and copy "
                         f"the {ONE_COOKIE} value") from None
    except OneAPIError as e:
        raise ValueError(f"Couldn't check the cookie with Codemonk One ({_redact(e)[:NOTE_CHARS]})") from None
    employee = today.get("employee") or {}
    saved = {"cookie": cookie, "user": employee.get("name"), "employee_id": employee.get("employee_id"),
             "saved_at": datetime.datetime.now().isoformat(timespec="seconds")}
    ONE_SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = ONE_SESSION_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(saved, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)   # only you can read it (Windows: your profile folder is already private)
    oscompat.replace(tmp, ONE_SESSION_FILE)
    _range_cache.clear()
    _catalog_cache.clear()
    return saved["user"] or "connected"


def disconnect() -> bool:
    """Forget the saved session. False if there was none (or it comes from CODEMONK_ONE_SESSION)."""
    _range_cache.clear()
    _catalog_cache.clear()
    if ONE_SESSION_FILE.exists():
        ONE_SESSION_FILE.unlink()
        return True
    return False


# ── Days and time logs ─────────────────────────────────────────────────────────

_range_cache: dict = {}   # (from, to) → (fetched at, reply)


def _range(from_date: datetime.date, to_date: datetime.date, tok: str) -> dict:
    """One's timesheet for a date range: {days: [...], logs: [...], today, cutover, open_start, ...}.
    Reused for ONE_DAYS_TTL so the logs, days off and day status of one page load cost one call."""
    key = (from_date, to_date, tok)
    hit = _range_cache.get(key)
    if hit and time.time() - hit[0] < ONE_DAYS_TTL:
        return hit[1]
    reply = _get("/time-logs", tok, {"start": from_date.isoformat(), "end": to_date.isoformat()})
    if not isinstance(reply.get("days"), list) or not isinstance(reply.get("logs"), list):
        raise OneAPIError("time-logs: unexpected reply")
    _range_cache[key] = (time.time(), reply)
    return reply


def log_minutes(log: dict) -> int:
    """Minutes a time log covers."""
    try:
        return int(log.get("hoursInMins") if log.get("hoursInMins") is not None else round(float(log["hours"]) * 60))
    except (KeyError, TypeError, ValueError):
        return 0


def _normalize_log(log: dict) -> dict:
    """One's log with the keys drafts.py reads from Zoho logs added (jobId, taskName, workDate, ...)."""
    return {**log, "jobId": str(log.get("job_id") or ""), "jobName": log.get("job_name") or "",
            "projectId": str(log.get("project_id") or ""), "projectName": log.get("project_name") or "",
            "taskName": log.get("notes_display") if log.get("notes_display") is not None else (log.get("notes") or ""),
            "workDate": str(log.get("work_date") or "")[:10],
            "hoursInMins": round(float(log.get("hours") or 0) * 60)}


def fetch_logs_range(from_date: datetime.date, to_date: datetime.date, tok: str, strict: bool = False) -> list:
    """Your time logs from from_date to to_date inclusive, including the Zoho history One imported.

    With strict=True an error raises OneAPIError instead of returning [], so callers that dedup
    against these logs never mistake an error for "no logs". An expired session always raises NotConnected.
    """
    try:
        return [_normalize_log(log) for log in _range(from_date, to_date, tok)["logs"]]
    except OneAPIError as e:
        if strict:
            raise
        print(f"  time-logs failed: {_redact(e)}", file=sys.stderr)
        return []


def fetch_existing_logs(work_date: datetime.date, tok: str, strict: bool = False) -> list:
    """One day's time logs."""
    return fetch_logs_range(work_date, work_date, tok, strict)


def days_off(from_date: datetime.date, to_date: datetime.date, tok: str) -> tuple[dict[str, str], str | None]:
    """Your full days off, {"YYYY-MM-DD": "leave" | "holiday"}, plus a note if they couldn't be read.

    Approved full-day leave only (a half day still leaves time to log). Holidays: a weekday One marks
    as "holiday" or "off". Never raises for One errors (the missed-day check works without them);
    an expired session raises NotConnected.
    """
    try:
        days = _range(from_date, to_date, tok)["days"]
    except OneAPIError as e:
        return {}, f"Leave and holidays not read from Codemonk One ({_redact(e)[:NOTE_CHARS]})."
    off: dict[str, str] = {}
    for day in days:
        try:
            date = datetime.date.fromisoformat(str(day.get("date"))[:10])
        except ValueError:
            continue
        leave = day.get("leave") or {}
        if leave and not leave.get("half_day") and str(leave.get("status", "approved")).lower() == "approved":
            off[date.isoformat()] = "leave"
        elif day.get("kind") == "holiday" or (day.get("kind") == "off" and date.weekday() < 5):
            off[date.isoformat()] = "holiday"
    return off, None


def day_status(day: datetime.date, tok: str) -> dict:
    """{"loggable", "requestable", "closes", "kind"} for one day: only loggable days can be written."""
    for d in _range(day, day, tok)["days"]:
        if str(d.get("date"))[:10] == day.isoformat():
            return {"loggable": bool(d.get("loggable")), "requestable": bool(d.get("requestable")),
                    "closes": d.get("closes"), "kind": d.get("kind")}
    raise OneAPIError(f"time-logs: no entry for {day.isoformat()}")


def cutover(from_date: datetime.date, to_date: datetime.date, tok: str) -> str | None:
    """The first day logged in One (YYYY-MM-DD); earlier days were logged in Zoho and can't be changed here."""
    value = _range(from_date, to_date, tok).get("cutover")
    return str(value)[:10] if value else None


def request_url(day: datetime.date) -> str:
    """One's page for asking HR to add or change time on a day that has closed."""
    return f"{ONE_URL}/timesheet?request={day.isoformat()}"


# ── Catalog: the projects and jobs you can log to on a day ─────────────────────

_catalog_cache: dict = {}   # date → (fetched at, projects)


def catalog(day: datetime.date | None = None, fresh: bool = False) -> list[dict]:
    """Projects with the jobs One lets you log on `day` (default today), cached CATALOG_TTL:
    [{"id", "name", "client", "code", "status", "jobs": [{"id", "name", "status", "active", "from", "to",
    "personal"}]}], your own (allocated) projects first, as One orders them."""
    day = day or datetime.date.today()
    hit = _catalog_cache.get(day)
    if not fresh and hit and time.time() - hit[0] < CATALOG_TTL:
        return hit[1]
    jobs = _get("/time-logs/eligible-jobs", token(), {"work_date": day.isoformat()}).get("jobs")
    if not isinstance(jobs, list):
        raise OneAPIError("eligible-jobs: unexpected reply")
    projects: dict[str, dict] = {}
    for j in jobs:
        pid = str(j.get("project_id") or "")
        p = projects.setdefault(pid, {"id": pid, "name": (j.get("project_name") or "Project").strip(),
                                      "client": j.get("client_name") or "", "code": j.get("project_code") or "",
                                      "status": "", "jobs": []})
        p["jobs"].append({"id": str(j.get("job_id") or ""), "name": (j.get("job_name") or "").strip(),
                          "status": "closed" if j.get("job_closed") else "", "active": not j.get("job_closed"),
                          "from": None, "to": None, "personal": bool(j.get("personal"))})
    data = list(projects.values())
    if not data:
        raise RuntimeError(f"Codemonk One has no jobs you can log on {day.isoformat()}")
    _catalog_cache[day] = (time.time(), data)
    return data


def job_open(job: dict, day: datetime.date) -> bool:
    """A job you can log to: One lists only jobs open to you on the day, but flags closed ones."""
    return job.get("active", True) and job.get("status") != "closed"


def open_catalog(projects: list[dict], day: datetime.date) -> list[dict]:
    """Only the open jobs; projects left without jobs are dropped."""
    out = []
    for p in projects:
        jobs = [j for j in p["jobs"] if job_open(j, day)]
        if jobs:
            out.append({**p, "jobs": jobs})
    return out


_TAG_RE = re.compile(r"^\s*\[[^\]]*\]\s*")


def _bare(name: str) -> str:
    """A project name without a leading tag: Zoho's "[Project] Radyus - …" is "Radyus - …" in One."""
    return _TAG_RE.sub("", name or "").strip().lower()


def find_project(projects: list[dict], name: str = "", pid: str = "") -> dict | None:
    """By id, else by name: exactly (any case), else ignoring a leading [tag] (mappings written for Zoho)."""
    for p in projects:
        if (pid and p["id"] == str(pid)) or (name and p["name"].strip().lower() == name.strip().lower()):
            return p
    if name and _bare(name):
        return next((p for p in projects if _bare(p["name"]) == _bare(name)), None)
    return None


def find_job(project: dict | None, name: str = "", jid: str = "") -> dict | None:
    for j in (project or {}).get("jobs", []):
        if (jid and j["id"] == str(jid)) or (name and j["name"].strip().lower() == name.strip().lower()):
            return j
    return None


# ── Writes ─────────────────────────────────────────────────────────────────────

def _log_locally(work_date: datetime.date, what: str, minutes: int, description: str) -> None:
    try:
        ZOHO_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(ZOHO_LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"{work_date.isoformat()} | {what} | {minutes // 60:02d}:{minutes % 60:02d} | {description}\n")
    except OSError:
        pass


def add_timelog(job_id: str, work_date: datetime.date, description: str, tok: str, *, minutes: int,
                label: str = "") -> dict:
    """Add a time log on a day that is still open → {"success", "log_id", "error", "code"}.
    `code` is the HTTP status of a refused request (403: the day has closed). NotConnected on 401."""
    if minutes < ONE_STEP_MIN or minutes % ONE_STEP_MIN:
        return {"success": False, "log_id": None, "code": None,
                "error": f"Codemonk One takes time in {ONE_STEP_MIN}-minute steps"}
    body = {"entries": [{"job_id": str(job_id), "hours": minutes / 60, "notes": description.strip()}],
            # One's own app sends null for today, the date otherwise
            "work_date": None if work_date == datetime.date.today() else work_date.isoformat()}
    try:
        res = _call("POST", "/time-logs", tok, json=body)
    except requests.RequestException as e:
        return {"success": False, "log_id": None, "error": f"network error: {type(e).__name__}", "code": None}
    if not res.ok:
        return {"success": False, "log_id": None, "error": _error_text(res), "code": res.status_code}
    try:
        saved = res.json().get("saved") or []
    except (ValueError, AttributeError):
        saved = []
    _range_cache.clear()
    _log_locally(work_date, label or str(job_id), minutes, description)
    return {"success": True, "log_id": (saved[0] if saved and isinstance(saved[0], dict) else {}).get("id"),
            "error": None, "code": None}
