#!/usr/bin/env python3
"""Upload all manufacturer YAML camera data to MongoDB camdb.cameras."""

import sys
from pathlib import Path

import yaml
from pymongo import MongoClient

DATA_DIR = Path(__file__).parent.parent / "data"


def load_cameras():
    cameras = []
    for yml_file in sorted(DATA_DIR.glob("*.yml")):
        manufacturer = yml_file.stem
        with open(yml_file) as f:
            entries = yaml.safe_load(f)
        if not isinstance(entries, list):
            print(f"Skipping {yml_file.name}: not a list")
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            entry["manufacturer"] = manufacturer
            cameras.append(entry)
        print(f"  {yml_file.name}: {len(entries)} cameras")
    return cameras


def main(mongo_uri: str):
    print("Loading YAML files...")
    cameras = load_cameras()
    print(f"Total cameras: {len(cameras)}")

    print("Connecting to MongoDB...")
    client = MongoClient(mongo_uri)
    db = client["camdb"]
    collection = db["cameras"]

    print("Dropping existing collection (if any)...")
    collection.drop()

    print("Inserting documents...")
    result = collection.insert_many(cameras)
    print(f"Inserted {len(result.inserted_ids)} documents")

    count = collection.count_documents({})
    manufacturers = sorted(collection.distinct("manufacturer"))
    print(f"Verified count: {count}")
    print(f"Manufacturers ({len(manufacturers)}): {manufacturers}")

    client.close()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: upload_to_mongo.py <mongo_uri>")
        sys.exit(1)
    main(sys.argv[1])
