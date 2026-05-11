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


def _print_camera_info(cam, index, total):
    print(f"\n[{index}/{total}] {cam['manufacturer']} {cam['model']}")
    datasheet = cam.get("datasheet")
    if datasheet:
        print(f"Datasheet: {datasheet}")
    else:
        print("(No datasheet on file — verify manually)")


def _print_spec_summary(cam):
    displayed = set()
    changed = cam.get("changed", [])
    to_research = cam.get("to_research", [])

    if changed:
        print("\nChanged fields to verify:")
        for field in changed:
            val = cam.get(field, "(not set)")
            print(f"  {field}: \033[32m{val}\033[0m")
            displayed.add(field)

    research_only = [f for f in to_research if f not in displayed]
    if research_only:
        print("\nResearched fields:")
        for field in research_only:
            val = cam.get(field, "(not set)")
            print(f"  {field}: \033[32m{val}\033[0m")
            displayed.add(field)

    if not changed and not research_only:
        print("\n  (no changed fields recorded)")


def cmd_review(args, coll=None):
    owns_client = coll is None
    if owns_client:
        cfg = load_config()["mongodb"]
        client = MongoClient(cfg["uri"])
        collection_name = "verkada" if getattr(args, "v", False) else cfg["collection"]
        coll = client[cfg["database"]][collection_name]

    cameras = list(coll.find({"status": "review"}))
    total = len(cameras)

    if total == 0:
        print("No cameras pending review.")
        if owns_client:
            client.close()
        return

    audited = skipped = 0

    for i, cam in enumerate(cameras, 1):
        _print_camera_info(cam, i, total)

        datasheet = cam.get("datasheet")
        if datasheet:
            subprocess.run(["open", datasheet])
            print("Opening in browser...")

        subprocess.run(["pbcopy"], input=cam["model"].encode())
        print(f"Copied '{cam['model']}' to clipboard.")

        _print_spec_summary(cam)

        quit_session = False
        while True:
            resp = (
                input("\nMark as audited? [Y=yes / n=skip / e=edit / q=quit]: ")
                .strip()
                .lower()
            )
            if resp in ("y", ""):
                resp = "y"
            if resp == "q":
                print("Quitting.")
                quit_session = True
                break
            elif resp == "y":
                changed_specs = cam.get("changed", [])
                update: dict = {
                    "$set": {"status": "audited", "to_research": []},
                    "$unset": {"changed": ""},
                }
                if changed_specs:
                    update["$addToSet"] = {"audited": {"$each": changed_specs}}
                coll.update_one({"_id": cam["_id"]}, update)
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
                    k: v for k, v in updated.items() if k != "_id" and cam.get(k) != v
                }
                if updates:
                    changed_fields = list(
                        set(cam.get("changed", []) + list(updates.keys()))
                    )
                    updates["changed"] = changed_fields
                    coll.update_one({"_id": cam["_id"]}, {"$set": updates})
                    cam.update(updates)
                    _print_camera_info(cam, i, total)
                    _print_spec_summary(cam)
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
