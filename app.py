"""dbricks-document-to-pages app.

Lets a user pick PDF files from Unity Catalog Volumes, choose a Discover
domain, and turn each PDF into Discover knowledge (glossary) pages.
Databricks Apps requests use the forwarded user token with an app service
principal fallback. Local OAuth mode uses a Databricks CLI profile.

Pipeline per PDF:
  1. ai-parse-document reads the selected PDF pages from the Volume path.
  2. Format the parsed text and tables without summarizing.
  3. POST /api/2.0/knowledge/pages creates the page in the chosen domain.
"""

import json
import os
import posixpath
import re
import tempfile
import time
from contextlib import contextmanager
from urllib.parse import quote

import flask
import requests
from databricks.sdk.config import Config
from dotenv import load_dotenv
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from pdf_format import (
    DocumentFormatError, document_body, has_positioned_equations, has_unreadable_text,
    positioned_equations, repair_parser_text, unmatched_equations,
)
from pdf_math import has_math_candidates, math_replacements, positioned_math

if __name__ == "__main__" and not os.environ.get("DATABRICKS_APP_URL"):
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))

app = flask.Flask(__name__, static_folder="static", static_url_path="/static")
MAX_PDF_BYTES = 100_000_000
DOCUMENT_EXTENSIONS = frozenset({
    ".pdf", ".doc", ".docx", ".ppt", ".pptx", ".jpg", ".jpeg", ".png", ".tif", ".tiff",
})

LOCAL_OAUTH = os.environ.get("PDF_TO_GENIE_LOCAL_OAUTH") == "1"
if LOCAL_OAUTH and os.environ.get("DATABRICKS_APP_URL"):
    raise RuntimeError("Local OAuth mode must not be enabled in Databricks Apps")
if LOCAL_OAUTH and not os.environ.get("DATABRICKS_CONFIG_PROFILE"):
    raise RuntimeError("Set DATABRICKS_CONFIG_PROFILE to your Databricks CLI OAuth profile")
LOCAL_CONFIG = (
    Config(profile=os.environ["DATABRICKS_CONFIG_PROFILE"], auth_type="databricks-cli")
    if LOCAL_OAUTH
    else None
)


def workspace_host():
    """Workspace URL from the local OAuth profile or runtime environment."""
    host = (
        (LOCAL_CONFIG.host if LOCAL_CONFIG else None)
        or os.environ.get("DATABRICKS_HOST")
        or os.environ.get("DATABRICKS_URL")
        or ""
    ).strip().rstrip("/")
    if host and not host.startswith(("http://", "https://")):
        host = f"https://{host}"
    return host


HOST = workspace_host()
print(f"[boot] workspace host resolved to {HOST!r}", flush=True)
print(f"[boot] DATABRICKS_HOST={os.environ.get('DATABRICKS_HOST')!r}", flush=True)
print(f"[boot] DATABRICKS_APP_URL={os.environ.get('DATABRICKS_APP_URL')!r}", flush=True)
print(f"[boot] DATABRICKS_WORKSPACE_ID={os.environ.get('DATABRICKS_WORKSPACE_ID')!r}", flush=True)


class ApiError(Exception):
    def __init__(self, status, message, detail=None):
        super().__init__(message)
        self.status = status
        self.detail = detail


def call_api(method, path, token, *, timeout=60, **kwargs):
    """Call a Databricks REST API with an explicit token."""
    url = f"{HOST}{path}"
    try:
        resp = requests.request(
            method,
            url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=timeout,
            **kwargs,
        )
    except requests.RequestException as exc:
        raise ApiError(
            502,
            f"Could not reach the Databricks API at {url!r}: "
            f"{exc.__class__.__name__}: {exc}",
            str(exc),
        ) from exc
    if resp.status_code >= 400:
        detail = None
        try:
            detail = resp.json()
            message = detail.get("message") or json.dumps(detail)[:500]
        except ValueError:
            message = resp.text[:500] or resp.reason
        print(f"[api] {method} {path} -> HTTP {resp.status_code}: {message}", flush=True)
        raise ApiError(resp.status_code, message, detail)
    return resp


# --- App service principal (M2M) token -------------------------------
# The Apps platform cannot grant a user token the `unity-catalog` and
# `domains` OAuth scopes that some APIs require, so those calls fall back
# to the app's own service principal.
_SP_TOKEN = {"token": None, "exp": 0.0}


def user_token():
    """The signed-in user's OAuth token, forwarded by Databricks Apps."""
    return flask.request.headers.get("x-forwarded-access-token")


def sp_token():
    """Mint (and cache) the app service principal's client-credentials token."""
    now = time.time()
    if _SP_TOKEN["token"] and now < _SP_TOKEN["exp"] - 60:
        return _SP_TOKEN["token"]
    client_id = os.environ.get("DATABRICKS_CLIENT_ID")
    client_secret = os.environ.get("DATABRICKS_CLIENT_SECRET")
    if not client_id or not client_secret:
        return None
    try:
        resp = requests.post(
            f"{HOST}/oidc/v1/token",
            data={
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": client_secret,
                "scope": "all-apis",
            },
            timeout=30,
        )
        if resp.status_code != 200:
            print(f"[auth] SP token mint -> HTTP {resp.status_code}: {resp.text[:200]}", flush=True)
            return None
        payload = resp.json()
        token = payload.get("access_token")
        if token:
            _SP_TOKEN.update(token=token, exp=now + int(payload.get("expires_in", 3000)))
            return token
    except requests.RequestException as exc:
        print(f"[auth] SP token mint failed: {exc}", flush=True)
    return None


def call_api_any(method, path, *, timeout=60, **kwargs):
    """Use local CLI OAuth, or the forwarded user token and then the app SP.

    Falls through only on 401/403, so everything the user is allowed to do
    still runs (and is audited) under their own identity.
    """
    if LOCAL_CONFIG is not None:
        try:
            authorization = LOCAL_CONFIG.authenticate().get("Authorization", "")
        except (ValueError, RuntimeError, OSError) as exc:
            raise ApiError(
                401, "Databricks CLI OAuth authentication failed; run databricks auth login again"
            ) from exc
        if not authorization.startswith("Bearer ") or not authorization[7:].strip():
            raise ApiError(401, "Databricks CLI OAuth did not provide a bearer token")
        return call_api(method, path, authorization[7:], timeout=timeout, **kwargs)

    attempts = [t for t in (user_token(), sp_token()) if t]
    if not attempts:
        raise ApiError(401, "Sign in is required to use this app")
    for i, tok in enumerate(attempts):
        try:
            return call_api(method, path, tok, timeout=timeout, **kwargs)
        except ApiError as exc:
            if exc.status in (401, 403) and i < len(attempts) - 1:
                continue
            raise


def paginate_any(method, path, *, list_key, **kwargs):
    """Yield items from a paginated list endpoint via call_api_any."""
    params = dict(kwargs.pop("params", {}))
    while True:
        resp = call_api_any(method, path, params=params, **kwargs).json()
        yield from resp.get(list_key) or []
        token_value = resp.get("next_page_token") or resp.get("nextPageToken")
        if not token_value:
            return
        params["page_token"] = token_value


def boot_selftest():
    """Log what the SP token can reach, so auth problems are visible in logs."""
    tok = sp_token()
    if not tok:
        print("[boot] SP token: unavailable", flush=True)
        return
    print("[boot] SP token: minted OK", flush=True)
    headers = {"Authorization": f"Bearer {tok}"}
    for path in ("/api/2.0/domains", "/api/2.1/unity-catalog/catalogs"):
        try:
            r = requests.get(f"{HOST}{path}", headers=headers, timeout=30)
            print(f"[boot] SP GET {path} -> {r.status_code}: {r.text[:120]}", flush=True)
        except requests.RequestException as exc:
            print(f"[boot] SP GET {path} failed: {exc}", flush=True)
    # The decisive test: can the SP read each domain and create (and clean
    # up) pages there? Draft creation is the minimum the app needs; the
    # publish toggle additionally requires direct PUBLISHED creation.
    probe_domains = (
        ("general", "domains/system-general-domain-1975ffbd-3c79-4b98-8c8d-e8e21f0d1d38"),
        ("finance", "domains/d75ab543-5be8-4413-8eed-c3f01b733efd"),
    )
    for label, domain in probe_domains:
        try:
            r = requests.get(f"{HOST}/api/2.0/{domain}", headers=headers, timeout=30)
            print(f"[boot] SP GET {label} domain -> {r.status_code}: {r.text[:120]}", flush=True)
        except requests.RequestException as exc:
            print(f"[boot] SP GET {label} domain failed: {exc}", flush=True)
        for probe_state in ("DRAFT", "PUBLISHED"):
            try:
                r = requests.post(
                    f"{HOST}/api/2.0/knowledge/pages",
                    headers=headers,
                    timeout=60,
                    json={
                        "domain": domain,
                        "display_name": f"App self-test {label} {probe_state} probe (auto-deleted)",
                        "description": "temporary",
                        "body": "## Definition\nTemporary page created by the boot self-test.",
                        "state": probe_state,
                    },
                )
                print(
                    f"[boot] SP {label} {probe_state} create -> "
                    f"{r.status_code}: {r.text[:120]}",
                    flush=True,
                )
                if r.status_code < 400:
                    page_id = (r.json().get("name") or "").split("/", 1)[1]
                    d = requests.delete(
                        f"{HOST}/api/2.0/knowledge/pages/{page_id}", headers=headers, timeout=60
                    )
                    print(f"[boot] SP {label} {probe_state} probe delete -> {d.status_code}", flush=True)
            except requests.RequestException as exc:
                print(f"[boot] SP {label} {probe_state} probe failed: {exc}", flush=True)


@app.errorhandler(ApiError)
def handle_api_error(exc):
    body = {"error": exc.args[0]}
    if exc.detail:
        body["detail"] = exc.detail
    return flask.jsonify(body), exc.status


@app.get("/")
def index():
    return flask.send_from_directory("static", "index.html")


_VOLUME_CACHE = {"ts": 0.0, "volumes": []}


def sql_query(statement):
    """Run a SQL statement on the user's first SQL warehouse; return rows."""
    warehouses = list(
        paginate_any("GET", "/api/2.0/sql/warehouses", list_key="warehouses")
    )
    if not warehouses:
        raise ApiError(503, "No SQL warehouse is available to list volumes")
    running = [w for w in warehouses if w.get("state") in ("RUNNING", "STARTING")]
    warehouse_id = (running or warehouses)[0].get("id")

    resp = call_api_any(
        "POST",
        "/api/2.0/sql/statements",
        timeout=120,
        json={
            "warehouse_id": warehouse_id,
            "statement": statement,
            "wait_timeout": "50s",
        },
    ).json()
    # Poll briefly if the statement is still running after the wait window.
    for _ in range(12):
        state = (resp.get("status") or {}).get("state")
        if state == "SUCCEEDED":
            return (resp.get("result") or {}).get("data_array") or []
        if state in ("FAILED", "CANCELED"):
            error = (resp.get("status") or {}).get("error") or {}
            raise ApiError(502, f"Volume listing query failed: {error.get('message', state)}")
        statement_id = resp.get("statement_id")
        if not statement_id:
            break
        time.sleep(5)
        resp = call_api_any(
            "GET", f"/api/2.0/sql/statements/{statement_id}", timeout=60
        ).json()
    raise ApiError(504, "Volume listing query timed out")


@app.get("/api/volumes")
def list_volumes():
    """Volumes the user can access, as browse roots.

    Uses a SQL warehouse statement (the user's `sql` scope covers it and
    respects their Unity Catalog permissions) instead of the Unity Catalog
    REST API, whose OAuth scope user tokens cannot be granted.
    """
    if _VOLUME_CACHE["volumes"] and time.time() - _VOLUME_CACHE["ts"] < 600:
        return flask.jsonify({"volumes": _VOLUME_CACHE["volumes"]})

    try:
        rows = sql_query(
            "SELECT volume_catalog, volume_schema, volume_name, comment "
            "FROM system.information_schema.volumes"
        )
    except ApiError as exc:
        # Not fatal: the user can still type a volume path manually.
        return flask.jsonify(
            {"volumes": [], "warning": f"Volume list unavailable: {exc.args[0]}"}
        )

    volumes = []
    for row in rows:
        if not row or len(row) < 3 or not all(row[:3]):
            continue
        catalog, schema, name = row[0], row[1], row[2]
        comment = row[3] if len(row) > 3 else ""
        if catalog == "system":  # system volumes never hold user PDFs
            continue
        volumes.append(
            {
                "full_name": f"{catalog}.{schema}.{name}",
                "path": f"/Volumes/{catalog}/{schema}/{name}",
                "comment": comment or "",
            }
        )
    volumes.sort(key=lambda v: v["full_name"].lower())
    _VOLUME_CACHE.update(ts=time.time(), volumes=volumes)
    return flask.jsonify({"volumes": volumes})


@app.get("/api/browse")
def browse():
    """List folders and supported documents in a UC Volume directory."""
    path = flask.request.args.get("path", "")
    if not path.startswith("/Volumes/"):
        raise ApiError(400, "path must start with /Volumes/")
    path = "/" + posixpath.normpath(path).strip("/")
    entries = list(
        paginate_any(
            "GET",
            f"/api/2.0/fs/directories{path}",
            list_key="contents",
            timeout=60,
        )
    )
    folders = [
        {"name": e.get("name"), "path": e.get("path")}
        for e in entries
        if e.get("is_directory")
    ]
    files = [
        {
            "name": e.get("name"),
            "path": e.get("path"),
            "file_size": e.get("file_size", 0),
        }
        for e in entries
        if not e.get("is_directory")
        and posixpath.splitext(e.get("name") or "")[1].lower() in DOCUMENT_EXTENSIONS
    ]
    folders.sort(key=lambda f: f["name"].lower())
    files.sort(key=lambda f: f["name"].lower())
    pdfs = [f for f in files if f["name"].lower().endswith(".pdf")]
    return flask.jsonify({"path": path, "folders": folders, "files": files, "pdfs": pdfs})


def validate_document_path(file_path):
    if (
        not isinstance(file_path, str)
        or not file_path.startswith("/Volumes/")
        or posixpath.splitext(file_path)[1].lower() not in DOCUMENT_EXTENSIONS
        or posixpath.normpath(file_path) != file_path
        or len(file_path.split("/")) < 6
    ):
        raise ApiError(400, "file_path must be a supported document under /Volumes/<catalog>/<schema>/<volume>/")


def validate_pdf_path(file_path):
    if (
        not isinstance(file_path, str)
        or not file_path.startswith("/Volumes/")
        or not file_path.lower().endswith(".pdf")
        or posixpath.normpath(file_path) != file_path
        or len(file_path.split("/")) < 6
    ):
        raise ApiError(400, "file_path must be a .pdf path under /Volumes/<catalog>/<schema>/<volume>/")


@contextmanager
def open_volume_pdf(file_path):
    """Download a volume PDF to a bounded temporary file while it is being read."""
    response = call_api_any(
        "GET", f"/api/2.0/fs/files{quote(file_path, safe='/')}", timeout=120, stream=True
    )
    with response, tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as pdf:
        try:
            size = 0
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                size += len(chunk)
                if size > MAX_PDF_BYTES:
                    raise ApiError(413, "The PDF exceeds the 100 MB document parser limit")
                pdf.write(chunk)
            pdf.seek(0)
        except requests.RequestException as exc:
            raise ApiError(502, "Could not download the PDF") from exc
        try:
            reader = PdfReader(pdf)
            if reader.is_encrypted:
                raise ApiError(422, "Password-protected PDFs are not supported")
            if not len(reader.pages):
                raise ApiError(422, "The PDF has no pages")
        except (PyPdfError, ValueError, OSError) as exc:
            raise ApiError(422, "Could not read the PDF") from exc
        yield reader


@app.get("/api/pdf-info")
def pdf_info():
    """Read the page count of a PDF from a Unity Catalog volume."""
    file_path = flask.request.args.get("file_path", "")
    validate_pdf_path(file_path)
    with open_volume_pdf(file_path) as reader:
        page_count = len(reader.pages)
    return flask.jsonify({"file_path": file_path, "page_count": page_count})


DOMAIN_HELP = (
    "Your user token lacks the Discover scope, so page creation runs through the "
    "app's service principal — which needs the Manage Pages permission on a domain. "
    "A workspace admin can grant it in Discover > Manage Domains > Permissions to "
    "'app-5ddya8 pdf-to-genie-pages'."
)


def domain_permission_help():
    if LOCAL_CONFIG is not None:
        return (
            "The Databricks CLI OAuth user needs permission to access the domain "
            "and Manage Pages permission to create pages. Ask a workspace admin "
            "to grant access in Discover > Manage Domains > Permissions."
        )
    return DOMAIN_HELP


def page_url(page_id):
    if not page_id:
        return ""
    prefix = HOST if LOCAL_CONFIG is not None else ""
    return f"{prefix}/discover/pages/{page_id}"


def is_domain_permission_error(exc):
    detail = json.dumps(exc.detail or {})
    msg = str(exc.args[0])
    return (
        "not authorized to access domains" in msg
        or "PERMISSION_DENIED" in detail
        or "PERMISSION_DENIED" in msg
    )


def matching_page(domain, display_name):
    """Find one exact-domain, case-insensitive title match across all pages."""
    if not isinstance(domain, str) or not re.fullmatch(r"domains/[A-Za-z0-9_-]+", domain):
        raise ApiError(400, "Invalid domain for page matching")
    if not isinstance(display_name, str) or not display_name.strip() or len(display_name.strip()) > 200:
        raise ApiError(400, "display_name must be a non-empty string of at most 200 characters")
    params = {"page_size": 100, "filter": f'domain = "{domain}"'}
    tokens = set()
    matches = []
    while True:
        data = call_api_any("GET", "/api/2.0/knowledge/pages", params=params).json()
        if not isinstance(data, dict) or not isinstance(data.get("pages", []), list):
            raise ApiError(502, "Invalid response while listing knowledge pages")
        for page in data.get("pages", []):
            if not isinstance(page, dict):
                raise ApiError(502, "Invalid page in knowledge page listing")
            if not isinstance(page.get("domain"), str) or not isinstance(page.get("display_name"), str):
                raise ApiError(502, "Knowledge page listing is missing a domain or name")
            if page["domain"] == domain:
                if page["display_name"].strip().casefold() == display_name.strip().casefold():
                    matches.append(page)
        token = data.get("next_page_token")
        if not token:
            break
        if not isinstance(token, str) or token in tokens:
            raise ApiError(502, "Invalid pagination while listing knowledge pages")
        tokens.add(token)
        params["page_token"] = token
    if len(matches) > 1:
        raise ApiError(409, "Multiple pages match this name in the selected domain; resolve the duplicates before overwriting")
    if not matches:
        return None
    page = matches[0]
    if (
        not isinstance(page.get("name"), str)
        or not re.fullmatch(r"pages/[A-Za-z0-9_-]+", page["name"])
        or page.get("state") not in ("DRAFT", "PUBLISHED")
        or not isinstance(page.get("update_time"), str)
        or not page["update_time"]
    ):
        raise ApiError(502, "The matching page is missing required identity, state, or update time")
    return {key: page[key] for key in ("name", "display_name", "state", "update_time")}


@app.post("/api/page-match")
def page_match():
    payload = flask.request.get_json(force=True, silent=True) or {}
    return flask.jsonify({"match": matching_page(payload.get("domain"), payload.get("display_name"))})


def validate_overwrite(payload, domain, display_name):
    if "overwrite" not in payload:
        return None
    overwrite = payload["overwrite"]
    if not isinstance(overwrite, dict) or "match" not in overwrite:
        raise ApiError(400, "Invalid overwrite confirmation")
    if not isinstance(domain, str) or not re.fullmatch(r"domains/[A-Za-z0-9_-]+", domain):
        raise ApiError(400, "Invalid domain for page matching")
    if not isinstance(display_name, str) or not display_name.strip() or len(display_name.strip()) > 200:
        raise ApiError(400, "display_name is required for overwrite")
    match = overwrite["match"]
    if match is not None and (
        not isinstance(match, dict)
        or not isinstance(match.get("name"), str)
        or not re.fullmatch(r"pages/[A-Za-z0-9_-]+", match["name"])
        or not isinstance(match.get("display_name"), str)
        or match["display_name"].strip().casefold() != display_name.strip().casefold()
        or match.get("state") not in ("DRAFT", "PUBLISHED")
        or not isinstance(match.get("update_time"), str)
        or not match["update_time"]
    ):
        raise ApiError(400, "Invalid overwrite confirmation")
    return overwrite


def save_knowledge_page(body, overwrite):
    """Create a page, or update the previously confirmed matching page."""
    if overwrite is not None:
        current = matching_page(body["domain"], body["display_name"])
        if current != overwrite["match"]:
            raise ApiError(409, "Matching pages changed since confirmation; retry to review the current page")
        if current:
            updated = call_api_any(
                "PATCH",
                f"/api/2.0/knowledge/{current['name']}",
                timeout=60,
                params={"update_mask": "body,description,synonyms"},
                json={
                    "name": current["name"],
                    "body": body["body"],
                    "description": body["description"],
                    "synonyms": body["synonyms"],
                },
            ).json()
            return updated, "updated", current["display_name"], current["state"]
    created = call_api_any("POST", "/api/2.0/knowledge/pages", timeout=60, json=body).json()
    return created, "created", body["display_name"], body["state"]


FALLBACK_DOMAINS = [
    {
        "name": "domains/system-general-domain-1975ffbd-3c79-4b98-8c8d-e8e21f0d1d38",
        "label": "General",
        "subtitle": "The Databricks-managed default domain",
    },
    {
        "name": "domains/d75ab543-5be8-4413-8eed-c3f01b733efd",
        "label": "Finance",
        "subtitle": "Finance related pages and knowledge",
    },
]


@app.get("/api/domains")
def list_domains():
    """Discover domains the user can see."""
    domains = []
    try:
        items = paginate_any("GET", "/api/2.0/domains", list_key="domains")
        for d in items:
            name = d.get("name") or ""
            if not name.startswith("domains/"):
                continue
            label = (
                d.get("display_name")
                or d.get("subtitle")
                or d.get("tag_key")
                or name.split("/", 1)[1]
            )
            domains.append(
                {
                    "name": name,
                    "label": label,
                    "subtitle": d.get("subtitle") or "",
                }
            )
    except ApiError as exc:
        if is_domain_permission_error(exc):
            # Listing needs a scope user tokens cannot hold, but creating
            # pages in the General domain may still work under the user's
            # own token (every account user gets Manage Pages there by
            # default), so offer it as a fallback instead of failing hard.
            return flask.jsonify(
                {"domains": FALLBACK_DOMAINS, "warning": domain_permission_help()}
            )
        raise
    domains.sort(key=lambda d: d["label"].lower())
    return flask.jsonify({"domains": domains})


@app.post("/api/convert")
def convert():
    """Convert one document, or a range of PDF pages, into a Discover page."""
    payload = flask.request.get_json(force=True, silent=True) or {}
    file_path = payload.get("file_path", "")
    domain = payload.get("domain", "")
    # Chunked conversion of large PDFs: extract only, create nothing; the
    # frontend merges the chunks and creates the single page afterwards.
    defer_create = bool(payload.get("defer_create", False))
    publish = bool(payload.get("publish", False))
    page_range = str(payload.get("page_range") or "").strip()
    display_name = payload.get("display_name")

    validate_document_path(file_path)
    is_pdf = file_path.lower().endswith(".pdf")
    if not domain.startswith("domains/"):
        raise ApiError(400, "domain must be a 'domains/<id>' resource name")
    if "display_name" in payload:
        if not isinstance(display_name, str) or not display_name.strip() or len(display_name.strip()) > 200:
            raise ApiError(400, "display_name must be a non-empty string of at most 200 characters")
        display_name = display_name.strip()
    overwrite = validate_overwrite(payload, domain, display_name)
    if page_range:
        if not is_pdf:
            raise ApiError(400, "page_range is supported only for PDFs")
        match = re.fullmatch(r"([1-9][0-9]{0,8})(?:-([1-9][0-9]{0,8}))?", page_range)
        if not match or (match.group(2) and int(match.group(2)) < int(match.group(1))):
            raise ApiError(400, "page_range must be a page number or an inclusive range such as 1-10")
        start = int(match.group(1))
        end = int(match.group(2) or match.group(1))
        if end - start + 1 > 100:
            raise ApiError(400, "page_range cannot contain more than 100 pages per request")

    # 1. Parse the document straight from the Volume path. One call covers at
    # most 100 pages / 100 MB; the frontend chunks longer documents and
    # calls this endpoint once per chunk.
    options = {"version": "2.0"}
    if page_range:
        options["page_range"] = page_range
    parsed = call_api_any(
        "POST",
        "/api/2.0/ai-functions/ai-parse-document",
        timeout=600,
        json={"content": file_path, "options": options},
    ).json()
    error_status = parsed.get("error_status")
    if error_status:
        # If the document is simply too long, tell the frontend its real
        # page count so it can drive chunked conversion.
        match = re.search(r"Document has (\d+) pages", json.dumps(error_status))
        if match:
            if not is_pdf:
                raise ApiError(422, "This document exceeds the parser's page limit; non-PDF files cannot be split into ranges")
            return flask.jsonify(
                {"too_large": True, "total_pages": int(match.group(1))}
            )
        raise ApiError(
            422,
            "Some pages of this document failed to parse",
            error_status,
        )
    if page_range:
        pages = (parsed.get("document") or {}).get("pages")
        if (
            not isinstance(pages, list)
            or len(pages) != end - start + 1
            or any(not isinstance(page, dict) or type(page.get("id")) is not int for page in pages)
            or {page["id"] for page in pages} != set(range(start - 1, end))
        ):
            raise ApiError(422, "The document parser did not return exactly the selected PDF pages")

    # 2. Format the parser's elements directly, without generating new content.
    warnings = []
    try:
        equations = None
        replacements = None
        pages = (parsed.get("document") or {}).get("pages")
        needs_positions = has_positioned_equations(parsed)
        has_math = has_math_candidates(parsed)
        if is_pdf and (needs_positions or ((has_math or has_unreadable_text(parsed)) and pages)):
            if not isinstance(pages, list) or not pages or any(
                not isinstance(page, dict) or type(page.get("id")) is not int or page["id"] < 0
                for page in pages
            ):
                raise DocumentFormatError("The document parser did not return valid page positions")
            with open_volume_pdf(file_path) as reader:
                page_ids = [page["id"] for page in pages]
                if any(page_id >= len(reader.pages) for page_id in page_ids):
                    raise DocumentFormatError("The document parser returned an invalid page position")
                if needs_positions:
                    equations = positioned_equations(reader, page_ids)
                layout = positioned_math(reader, page_ids)
            repair_parser_text(parsed, layout)
            replacements = math_replacements(parsed, layout)
            if equations is not None:
                unmatched = unmatched_equations(parsed, equations)
                if unmatched:
                    warnings.append(
                        f"{unmatched} equation line(s) could not be matched to PDF text positions."
                    )
            if has_math or needs_positions:
                warnings.append(
                    "Mathematical notation may be inaccurate; compare the created page with the PDF."
                )
        elif not is_pdf and (has_math or needs_positions):
            warnings.append(
                "Mathematical notation may be inaccurate; compare the created page with the source document."
            )
        if has_unreadable_text(parsed):
            warnings.append("The parser returned unreadable characters that could not be recovered; compare the created page with the source document.")
        body = document_body(parsed, equations, replacements)
    except DocumentFormatError as exc:
        raise ApiError(422, f"Cannot reproduce this document: {exc}") from exc
    except (PyPdfError, ValueError, OSError) as exc:
        raise ApiError(422, "Could not read PDF text positions") from exc
    title = display_name or posixpath.splitext(posixpath.basename(file_path))[0]
    extracted_pages = [{"display_name": title[:200], "description": "", "synonyms": [], "body": body}]

    if defer_create:
        return flask.jsonify(
            {
                "file_path": file_path,
                "domain": domain,
                "pages": extracted_pages,
                "deferred": True,
                "warnings": warnings,
            }
        )

    # 3. Create each page as the user (DRAFT unless publish was requested).
    results = []
    for page in extracted_pages:
        page_name = display_name or (page.get("display_name") or "").strip()[:200]
        body_markdown = page.get("body") or ""
        if not page_name or not body_markdown:
            results.append(
                {
                    "status": "skipped",
                    "error": "missing display_name or body_markdown",
                    "page": page,
                }
            )
            continue
        description = (page.get("description") or "").strip()[:160]
        synonyms = [str(s)[:200] for s in (page.get("synonyms") or [])][:50]
        create_body = {
            "domain": domain,
            "display_name": page_name,
            "description": description,
            "synonyms": synonyms,
            "body": body_markdown,
            "state": "PUBLISHED" if publish else "DRAFT",
        }
        try:
            created, result_status, result_name, result_state = save_knowledge_page(create_body, overwrite)
        except ApiError as exc:
            error_text = f"{exc.args[0]} (HTTP {exc.status})"
            if is_domain_permission_error(exc):
                error_text = domain_permission_help()
            results.append(
                {
                    "status": "error",
                    "display_name": page_name,
                    "error": error_text,
                }
            )
            continue
        page_id = (created.get("name") or "").split("/", 1)[1] if created.get("name") else ""
        results.append(
            {
                "status": result_status,
                "display_name": result_name,
                "description": description,
                "synonyms": synonyms,
                "body": body_markdown,
                "state": created.get("state") or result_state,
                "page_id": page_id,
                "url": page_url(page_id),
            }
        )

    return flask.jsonify(
        {"file_path": file_path, "domain": domain, "pages": results, "warnings": warnings}
    )


@app.post("/api/create-page")
def create_page():
    """Create exactly one Discover page from merged chunk extractions."""
    payload = flask.request.get_json(force=True, silent=True) or {}
    domain = payload.get("domain", "")
    display_name = str(payload.get("display_name") or "").strip()[:200]
    description = str(payload.get("description") or "").strip()[:160]
    synonyms = [str(s)[:200] for s in (payload.get("synonyms") or [])][:50]
    body = str(payload.get("body") or "").strip()
    publish = bool(payload.get("publish", False))

    if not domain.startswith("domains/"):
        raise ApiError(400, "domain must be a 'domains/<id>' resource name")
    if not display_name or not body:
        raise ApiError(400, "display_name and body are required")
    overwrite = validate_overwrite(payload, domain, display_name)

    create_body = {
        "domain": domain,
        "display_name": display_name,
        "description": description,
        "synonyms": synonyms,
        "body": body,
        "state": "PUBLISHED" if publish else "DRAFT",
    }
    try:
        created, result_status, result_name, result_state = save_knowledge_page(create_body, overwrite)
    except ApiError as exc:
        error_text = f"{exc.args[0]} (HTTP {exc.status})"
        if is_domain_permission_error(exc):
            error_text = domain_permission_help()
        return flask.jsonify(
            {
                "pages": [
                    {
                        "status": "error",
                        "display_name": display_name,
                        "error": error_text,
                    }
                ]
            }
        )
    page_id = (created.get("name") or "").split("/", 1)[1] if created.get("name") else ""
    return flask.jsonify(
        {
            "pages": [
                {
                    "status": result_status,
                    "display_name": result_name,
                    "description": description,
                    "synonyms": synonyms,
                    "body": body,
                    "state": created.get("state") or result_state,
                    "page_id": page_id,
                    "url": page_url(page_id),
                }
            ]
        }
    )


if not LOCAL_OAUTH and os.environ.get("PDF_TO_GENIE_BOOT_SELFTEST") == "1":
    boot_selftest()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8000)