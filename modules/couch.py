"""CouchDB backend for camdb.

The project originally used MongoDB (pymongo). Data now lives on the
self-hosted CouchDB instance (db.example.com / 127.0.0.1:5984), where
each former `database.collection` pair became a hyphenated database
(`camdb.third_party` -> `camdb-third_party`).

This module provides a pymongo-flavored shim over the CouchDB REST API so
the command modules keep working with minimal changes. Documents are small
(a few hundred per database), so reads are served from an in-memory cache
loaded once via _all_docs, and matching (including case-insensitive $regex,
which CouchDB's Mango queries do not support) is done client-side. Writes
go straight to the server and update the cache.

Differences from MongoDB worth remembering:
- Updates are full-document replaces (GET-modify-PUT with _rev), so
  update_one() re-PUTs the whole doc after applying $set/$unset/$addToSet.
- _id values are plain strings (migrated docs keep their old ObjectId hex).
- _rev is stripped from returned docs to preserve the old Mongo doc shape.
"""

import copy
import os
import re
import uuid
from pathlib import Path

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
COUCH_DB = _CFG.get("database", "camdb")
COUCH_COLL = _CFG.get("collection", "third_party")
VERKADA_COLL = _CFG.get("verkada_collection", "verkada")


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


def _match_field(value, cond):
    if isinstance(cond, dict) and any(k.startswith("$") for k in cond):
        for op, arg in cond.items():
            if op == "$options":
                continue
            if op == "$eq":
                if value != arg:
                    return False
            elif op == "$ne":
                if value == arg:
                    return False
            elif op == "$in":
                if value not in arg:
                    return False
            elif op == "$nin":
                if value in arg:
                    return False
            elif op == "$regex":
                flags = re.IGNORECASE if "i" in str(cond.get("$options", "")) else 0
                if value is None or not re.search(arg, str(value), flags):
                    return False
            elif op == "$exists":
                if (value is not None) != bool(arg):
                    return False
            else:
                raise ValueError(f"Unsupported query operator: {op}")
        return True
    return value == cond


def _match(doc, query):
    for key, cond in query.items():
        if key == "$and":
            if not all(_match(doc, sub) for sub in cond):
                return False
        elif key == "$or":
            if not any(_match(doc, sub) for sub in cond):
                return False
        elif not _match_field(doc.get(key), cond):
            return False
    return True


class CouchCollection:
    """pymongo-like collection backed by one CouchDB database."""

    def __init__(self, database, name):
        self.database = database
        self._session = database.client._session
        self._name = name
        self._docs = None  # list of docs without _rev
        self._revs = {}  # _id -> _rev

    @property
    def name(self):
        return self._name

    def _url(self, path=""):
        return f"{COUCH_URL}/{self._name}/{path}".rstrip("/")

    def _ensure_db(self):
        """Create the database if it does not exist yet (PUT /{db})."""
        resp = self._session.get(self._url())
        if resp.status_code == 404:
            resp = self._session.put(self._url())
            resp.raise_for_status()

    def _load(self):
        if self._docs is None:
            resp = self._session.get(
                self._url("_all_docs"),
                params={"include_docs": "true", "limit": 100000},
            )
            if resp.status_code == 404:
                # Database does not exist yet — treat as empty.
                self._docs = []
                return self._docs
            resp.raise_for_status()
            docs = []
            for row in resp.json().get("rows", []):
                doc = row.get("doc")
                if doc is None:
                    continue
                rev = doc.pop("_rev", None)
                if rev:
                    self._revs[doc["_id"]] = rev
                docs.append(doc)
            self._docs = docs
        return self._docs

    def _put_doc(self, doc):
        self._ensure_db()
        put_doc = dict(doc)
        rev = self._revs.get(doc["_id"])
        if rev:
            put_doc["_rev"] = rev
        resp = self._session.put(
            self._url(doc["_id"]), json=put_doc
        )
        resp.raise_for_status()
        result = resp.json()
        self._revs[doc["_id"]] = result["rev"]
        return doc

    # --- reads ---

    def find(self, query=None):
        return [copy.deepcopy(d) for d in self._load() if _match(d, query or {})]

    def find_one(self, query=None):
        for d in self._load():
            if _match(d, query or {}):
                return copy.deepcopy(d)
        return None

    def count_documents(self, query=None):
        return sum(1 for d in self._load() if _match(d, query or {}))

    def estimated_document_count(self):
        return len(self._load())

    # --- writes ---

    def insert_one(self, doc):
        doc = copy.deepcopy(doc)
        if "_id" not in doc or not doc["_id"]:
            doc["_id"] = uuid.uuid4().hex
        self._put_doc(doc)
        docs = self._load()
        if not any(d["_id"] == doc["_id"] for d in docs):
            docs.append(doc)
        return doc

    def insert_many(self, docs):
        return [self.insert_one(d) for d in docs]

    def update_one(self, query, update):
        for i, d in enumerate(self._load()):
            if _match(d, query):
                updated = copy.deepcopy(d)
                for op, fields in update.items():
                    if op == "$set":
                        updated.update(fields)
                    elif op == "$unset":
                        for k in fields:
                            updated.pop(k, None)
                    elif op == "$addToSet":
                        for k, val in fields.items():
                            values = val["$each"] if isinstance(val, dict) and "$each" in val else [val]
                            target = updated.setdefault(k, [])
                            for v in values:
                                if v not in target:
                                    target.append(v)
                    else:
                        raise ValueError(f"Unsupported update operator: {op}")
                self._put_doc(updated)
                self._docs[i] = updated
                return updated
        return None

    def delete_one(self, query):
        for i, d in enumerate(self._load()):
            if _match(d, query):
                rev = self._revs.get(d["_id"])
                resp = self._session.delete(
                    self._url(d["_id"]), params={"rev": rev}
                )
                resp.raise_for_status()
                del self._docs[i]
                self._revs.pop(d["_id"], None)
                return True
        return False

    def drop(self):
        resp = self._session.delete(self._url())
        resp.raise_for_status()
        self._docs = None
        self._revs = {}


class CouchDatabase:
    """Maps a logical database name to hyphenated CouchDB databases.

    client["camdb"]["third_party"] -> CouchDB database "camdb-third_party".
    """

    def __init__(self, client, name):
        self.client = client
        self._name = name
        self._collections = {}

    @property
    def name(self):
        return self._name

    def __getitem__(self, collection_name):
        if collection_name not in self._collections:
            db_name = f"{self._name}-{collection_name}" if self._name else collection_name
            self._collections[collection_name] = CouchCollection(self, db_name)
        return self._collections[collection_name]


class CouchClient:
    def __init__(self, url=None, user=None, password=None):
        self._session = requests.Session()
        self._session.auth = (user or COUCH_USER, password or _couch_password())
        self._databases = {}

    def __getitem__(self, name):
        if name not in self._databases:
            self._databases[name] = CouchDatabase(self, name)
        return self._databases[name]

    def _all_dbs(self):
        resp = self._session.get(f"{COUCH_URL}/_all_dbs")
        resp.raise_for_status()
        return resp.json()

    def drop_database(self, name):
        """Delete every CouchDB database belonging to a logical database."""
        for db in self._all_dbs():
            if db == name or db.startswith(f"{name}-"):
                resp = self._session.delete(f"{COUCH_URL}/{db}")
                resp.raise_for_status()
        self._databases.pop(name, None)

    def close(self):
        self._session.close()


def get_client():
    return CouchClient()


def get_third_party_coll():
    """Convenience: collection for the production third-party camera data."""
    return get_client()[COUCH_DB][COUCH_COLL]
