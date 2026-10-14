import os
import shlex
import subprocess
import tempfile

import yaml

from modules import couch


def _editor_command(path: str) -> list[str]:
    """Build the command that edits `path`.

    When spawned from eshell (or any Emacs subprocess), Emacs sets
    INSIDE_EMACS/EMACS in the environment. Use emacsclient so the file
    opens in a buffer of the already-running Emacs; without --no-wait it
    blocks until the buffer is finished with C-x # (server-edit).
    """
    if os.environ.get("INSIDE_EMACS") or os.environ.get("EMACS"):
        return ["emacsclient", path]
    return shlex.split(os.environ.get("EDITOR", "vi")) + [path]


def _kill_emacsclient_buffer(path: str):
    """Clean up the buffer emacsclient left behind for a temp file."""
    buf = os.path.basename(path)
    subprocess.run(
        [
            "emacsclient",
            "-e",
            f'(when (get-buffer "{buf}") '
            f'(with-current-buffer "{buf}" '
            "(set-buffer-modified-p nil) (kill-buffer)))",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _open_editor_yaml(doc: dict) -> dict | None:
    editable = {k: v for k, v in doc.items() if not k.startswith("_")}
    yaml_text = yaml.dump(editable, default_flow_style=False, allow_unicode=True)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        f.write(yaml_text)
        path = f.name
    in_emacs = bool(os.environ.get("INSIDE_EMACS") or os.environ.get("EMACS"))
    try:
        subprocess.run(_editor_command(path))
        with open(path) as f:
            content = yaml.safe_load(f.read())
        if in_emacs:
            _kill_emacsclient_buffer(path)
        return content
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


def cmd_review(args, db=None):
    if db is None:
        db = couch.verkada() if getattr(args, "v", False) else couch.third_party()

    cameras = db.find(status="review")
    total = len(cameras)

    if total == 0:
        print("No cameras pending review.")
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
                changed_specs = cam.pop("changed", [])
                cam["status"] = "audited"
                cam["to_research"] = []
                if changed_specs:
                    audited_specs = cam.setdefault("audited", [])
                    if not isinstance(audited_specs, list):
                        raise ValueError(
                            f"audited: field 'audited' on doc {cam.get('_id')} is "
                            f"{type(audited_specs).__name__}, expected list"
                        )
                    for spec in changed_specs:
                        if spec not in audited_specs:
                            audited_specs.append(spec)
                db.save(cam)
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
                    if not k.startswith("_") and cam.get(k) != v
                }
                if updates:
                    changed_fields = list(
                        set(cam.get("changed", []) + list(updates.keys()))
                    )
                    updates["changed"] = changed_fields
                    cam.update(updates)
                    db.save(cam)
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
