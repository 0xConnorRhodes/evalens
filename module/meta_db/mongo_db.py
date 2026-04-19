from pathlib import Path

from pymongo import MongoClient

MONGO_URI = "***REMOVED***"

_client = None


def _get_collection():
    global _client
    if _client is None:
        _client = MongoClient(MONGO_URI)
    return _client["camdb"]["cameras"]


def _resolve_manufacturer(manufacturer_or_path) -> str:
    if isinstance(manufacturer_or_path, Path):
        return manufacturer_or_path.stem
    return str(manufacturer_or_path)


def load_model_set(manufacturer_or_path) -> set[str]:
    manufacturer = _resolve_manufacturer(manufacturer_or_path)
    coll = _get_collection()
    models = set()
    for doc in coll.find(
        {"manufacturer": manufacturer}, {"model": 1, "also_matches": 1}
    ):
        if doc.get("model"):
            models.add(doc["model"])
            for alias in doc.get("also_matches", []):
                models.add(alias)
    return models


def load_entries(manufacturer_or_path) -> list[dict]:
    manufacturer = _resolve_manufacturer(manufacturer_or_path)
    coll = _get_collection()
    return list(coll.find({"manufacturer": manufacturer}, {"_id": False}))


def save_entries(manufacturer_or_path, entries: list[dict]) -> None:
    manufacturer = _resolve_manufacturer(manufacturer_or_path)
    coll = _get_collection()
    coll.delete_many({"manufacturer": manufacturer})
    if entries:
        docs = [{k: v for k, v in e.items() if k != "_id"} for e in entries]
        coll.insert_many(docs)


def load_as_lookup(manufacturer_or_path) -> dict[str, dict]:
    entries = load_entries(manufacturer_or_path)
    lookup = {}
    for entry in entries:
        model = entry.get("model")
        if model:
            lookup[model] = entry
            for alias in entry.get("also_matches", []):
                lookup[alias] = entry
    return lookup


def get_all_manufacturers() -> list[str]:
    coll = _get_collection()
    return sorted(coll.distinct("manufacturer"))


def update_one_entry(manufacturer: str, model: str, updates: dict) -> None:
    coll = _get_collection()
    coll.update_one(
        {"manufacturer": manufacturer, "model": model},
        {"$set": updates},
    )


def insert_entry(entry: dict) -> None:
    coll = _get_collection()
    doc = {k: v for k, v in entry.items() if k != "_id"}
    coll.insert_one(doc)
