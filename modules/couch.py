"""Thin CouchDB client for camdb.

Data lives on the self-hosted CouchDB instance (db.example.com /
127.0.0.1:5984), one flat database per dataset (third_party / verkada).
Docs are small (hundreds per database), so reads are served from an
in-memory cache loaded once via _all_docs; writes go straight to the server
and update the cache. Documents keep their CouchDB metadata (_id/_rev).

Usage: callers fetch docs via all()/find(), change a doc in place, and
save() it back (save mutates the doc with the fresh _rev). all() returns
the cached doc objects themselves, so callers should only change a doc
when they intend to save it. mango() runs a server-side Mango selector
and is used for the user-facing `filter --match` feature.
"""

import os
from pathlib import Path
from urllib.parse import quote

import requests

from modules.config import load_config

_CFG = load_config().get("couchdb", {})
COUCH_LOCAL_URL = _CFG.get("url", "http://127.0.0.1:5984").rstrip("/")
COUCH_REMOTE_URL = _CFG.get("remote_url", "").rstrip("/")


def _resolve_url():
    """Pick the CouchDB URL.

    Priority: COUCH_URL env, then the local URL if a CouchDB answers
    there (mainframe), else the remote URL (e.g. traveller hitting
    db.example.com through Caddy).
    """
    url = os.environ.get("COUCH_URL", "").rstrip("/")
    if url:
        return url
    try:
        # Any HTTP response (including 401 from require_valid_user) means
        # a local CouchDB is listening.
        requests.head(COUCH_LOCAL_URL, timeout=1)
        return COUCH_LOCAL_URL
    except requests.RequestException:
        return COUCH_REMOTE_URL or COUCH_LOCAL_URL


COUCH_URL = _resolve_url()
COUCH_USER = os.environ.get("COUCH_USER", _CFG.get("user", "connor"))
THIRD_PARTY_DB = _CFG.get("third_party_db", "camdb-third_party")
VERKADA_DB = _CFG.get("verkada_db", "camdb-verkada")


def _couch_password():
    pw = os.environ.get("COUCH_PASSWORD", "").strip()
    if pw:
        return pw
    
    pw = str(_CFG.get("password", "")).strip()
    if pw:
        return pw
    # Traveller: forge hosts/traveller setup renders sops secrets to
    # ~/.local/.secrets/couchdb.env (COUCH_URL/COUCH_USER/COUCH_PASSWORD).
    env_file = Path.home() / ".local" / ".secrets" / "couchdb.env"
    try:
        for line in env_file.read_text().splitlines():
            key, _, val = line.partition("=")
            if key.strip() == "COUCH_PASSWORD" and val.strip():
                return val.strip()
    except OSError:
        pass
    # Mainframe: sops-nix renders the secret to /run/secrets.
    try:
        with open("/run/secrets/couchdb/adminPassword") as f:
            return f.read().strip()
    except (FileNotFoundError, PermissionError):
        raise RuntimeError(
            "No CouchDB password: set COUCH_PASSWORD, add a password to "
            "config.toml [couchdb], or make "
            "/run/secrets/couchdb/adminPassword readable"
        )


_session = None


def _get_session():
    """Shared requests session, created on first use so importing this module
    never requires a password (tests mock the db entirely)."""
    global _session
    if _session is None:
        _session = requests.Session()
        _session.auth = (COUCH_USER, _couch_password())
    return _session


# _find's default limit is 25; always request everything in one call.
MANGO_LIMIT = 1_000_000


class Database:
    """One CouchDB database. Docs are small (hundreds), so reads are served
    from an in-memory cache loaded once via _all_docs; writes go straight to
    the server and update the cache. Docs keep their _id/_rev."""

    def __init__(self, name):
        self.name = name
        self._docs = None  # _id -> doc

    def _url(self, path=""):
        url = f"{COUCH_URL}/{self.name}"
        if path:
            url += "/" + quote(path, safe="")
        return url

    def all(self):
        """All docs as a list (cached; same doc objects, no copies)."""
        if self._docs is None:
            resp = _get_session().get(
                self._url("_all_docs"), params={"include_docs": "true"}
            )
            if resp.status_code == 404:
                # Database does not exist yet — treat as empty.
                self._docs = {}
            else:
                resp.raise_for_status()
                self._docs = {
                    row["doc"]["_id"]: row["doc"]
                    for row in resp.json().get("rows", [])
                    if row.get("doc")
                }
        return list(self._docs.values())

    def find(self, **fields):
        """Docs where every given field equals the given value."""
        return [
            d for d in self.all() if all(d.get(k) == v for k, v in fields.items())
        ]

    def mango(self, selector):
        """Server-side Mango _find query. Does not touch the cache."""
        resp = _get_session().post(
            self._url("_find"), json={"selector": selector, "limit": MANGO_LIMIT}
        )
        if resp.status_code == 404:
            return []
        resp.raise_for_status()
        return resp.json()["docs"]

    def save(self, doc):
        """Insert or update a doc (PUT with its _rev when present).

        Mutates `doc` with the assigned _id/_rev: a doc saved twice must
        carry the fresh _rev. Returns the doc.
        """

        def write():
            if doc.get("_id"):
                return _get_session().put(self._url(doc["_id"]), json=doc)
            return _get_session().post(self._url(), json=doc)

        resp = write()
        if resp.status_code == 404:
            # Database missing: create it, then retry the write once.
            created = _get_session().put(self._url())
            if created.status_code not in (201, 202, 412):
                created.raise_for_status()
            resp = write()
        resp.raise_for_status()
        result = resp.json()
        doc["_id"] = result["id"]
        doc["_rev"] = result["rev"]
        if self._docs is not None:
            self._docs[doc["_id"]] = doc
        return doc

    def delete(self, doc):
        resp = _get_session().delete(
            self._url(doc["_id"]), params={"rev": doc["_rev"]}
        )
        resp.raise_for_status()
        if self._docs is not None:
            self._docs.pop(doc["_id"], None)

    def drop(self):
        resp = _get_session().delete(self._url())
        if resp.status_code != 404:
            resp.raise_for_status()
        self._docs = None


def third_party():
    """The production third-party camera database."""
    return Database(THIRD_PARTY_DB)


def verkada():
    """The production Verkada camera database."""
    return Database(VERKADA_DB)
