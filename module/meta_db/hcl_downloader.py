import csv
import json
import re
import urllib.request
from pathlib import Path

_URL = "https://www.verkada.com/security-cameras/command-connector/hcl/?page=1"
_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def download_hcl(output_path: Path) -> Path:
    """
    Download the Verkada HCL page, extract compatibilityList from embedded RSC JSON,
    and write as CSV with columns: Manufacturer, Model Name, Minimum Firmware Supported, Notes.
    Returns path to written file.
    """
    req = urllib.request.Request(_URL, headers=_HEADERS)
    with urllib.request.urlopen(req) as resp:
        html = resp.read().decode("utf-8")

    pushes = re.findall(r'self\.__next_f\.push\((\[.+?\])\)</script>', html, re.DOTALL)

    compat_list = None
    for push in pushes:
        try:
            arr = json.loads(push)
            if not (isinstance(arr, list) and len(arr) >= 2 and arr[0] == 1):
                continue
            data_str = arr[1]
            if '"compatibilityList"' not in data_str:
                continue
            idx = data_str.find('"compatibilityList"')
            arr_start = data_str.index("[", idx)
            decoder = json.JSONDecoder()
            compat_list, _ = decoder.raw_decode(data_str, arr_start)
            break
        except Exception:
            continue

    if not compat_list:
        raise RuntimeError("Could not find compatibility list in HCL page")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["Manufacturer", "Model Name", "Minimum Firmware Supported", "Notes"])
        for item in compat_list:
            notes = item.get("notes", "")
            if notes == "$undefined":
                notes = ""
            writer.writerow([item["manufacturer"], item["modelName"], item["firmware"], notes])

    print(f"Wrote {len(compat_list)} entries to {output_path}")
    return output_path
