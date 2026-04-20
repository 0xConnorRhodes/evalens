import os
import subprocess
import tempfile

import yaml
from pymongo import MongoClient

from modules.config import load_config


def _open_editor_yaml(doc: dict) -> dict | None:
    editable = {k: v for k, v in doc.items() if k != "_id"}
    yaml_text = yaml.dump(editable, default_flow_style=False, allow_unicode=True)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        f.write(yaml_text)
        path = f.name
    try:
        editor = os.environ.get("EDITOR", "vi")
        subprocess.run([editor, path])
        with open(path) as f:
            return yaml.safe_load(f.read())
    finally:
        os.unlink(path)


def cmd_review(args, coll=None):
    owns_client = coll is None
    if owns_client:
        cfg = load_config()["mongodb"]
        client = MongoClient(cfg["uri"])
        coll = client[cfg["database"]][cfg["collection"]]

    cameras = list(coll.find({"status": "review"}))
    total = len(cameras)

    if total == 0:
        print("No cameras pending review.")
        if owns_client:
            client.close()
        return

    audited = skipped = 0

    for i, cam in enumerate(cameras, 1):
        changed = cam.get("changed", [])

        print(f"\n[{i}/{total}] {cam['manufacturer']} {cam['model']}")
        if changed:
            print("Changed fields to verify:")
            for field in changed:
                val = cam.get(field, '(not set)')
                if field == "resolution":
                    val = f"**{val}**"
                print(f"  {field}: {val}")
        else:
            print("  (no changed fields recorded)")

        datasheet = cam.get("datasheet")
        if datasheet:
            print(f"\nDatasheet: {datasheet}")
            subprocess.run(["open", datasheet])
            print("Opening in browser...")
        else:
            print("\n(No datasheet on file — verify manually)")

        subprocess.run(["pbcopy"], input=cam["model"].encode())
        print(f"Copied '{cam['model']}' to clipboard.")

        quit_session = False
        while True:
            resp = input("\nMark as audited? [Y=yes / n=skip / e=edit / q=quit]: ").strip().lower()
            if resp in ("y", ""):
                resp = "y"
            if resp == "q":
                print("Quitting.")
                quit_session = True
                break
            elif resp == "y":
                coll.update_one(
                    {"_id": cam["_id"]},
                    {"$set": {"status": "audited"}, "$unset": {"changed": ""}},
                )
                print("✓ Audited.")
                audited += 1
                break
            elif resp == "n":
                print("Skipped.")
                skipped += 1
                break
            elif resp == "e":
                updated = _open_editor_yaml(cam)
                if updated is None:
                    print("No changes (empty file). Skipping edit.")
                    continue
                updates = {
                    k: v
                    for k, v in updated.items()
                    if k != "_id" and cam.get(k) != v
                }
                if updates:
                    coll.update_one({"_id": cam["_id"]}, {"$set": updates})
                    cam.update(updates)
                    print(f"Updated: {', '.join(updates.keys())}")
                else:
                    print("No changes detected.")
            else:
                print("Enter y, n, e, or q.")
        if quit_session:
            break

    remaining = total - audited - skipped
    print(f"\nReview session complete!")
    print(f"  Audited:   {audited}")
    print(f"  Skipped:   {skipped}")
    print(f"  Remaining: {remaining}")

    if owns_client:
        client.close()
