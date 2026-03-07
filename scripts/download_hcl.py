#!/usr/bin/env python3
import re, json, csv, sys, os
import urllib.request

URL = "https://www.verkada.com/security-cameras/command-connector/hcl/?page=1"
OUTPUT = "/Users/user/code/camdb/working_files/verkada_hcl.csv"

headers = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

# Fetch page
req = urllib.request.Request(URL, headers=headers)
with urllib.request.urlopen(req) as resp:
    html = resp.read().decode("utf-8")

# Extract all __next_f.push([1, "..."]) payloads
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
        # Parse the RSC data string as a JSON fragment to extract compatibilityList
        idx = data_str.find('"compatibilityList"')
        # Extract the array value
        arr_start = data_str.index('[', idx)
        # Use a simple JSON decoder on just the array
        decoder = json.JSONDecoder()
        compat_list, _ = decoder.raw_decode(data_str, arr_start)
        break
    except Exception:
        continue

if not compat_list:
    print("ERROR: Could not find compatibility list in page", file=sys.stderr)
    sys.exit(1)

# Write CSV
os.makedirs(os.path.dirname(OUTPUT), exist_ok=True)
with open(OUTPUT, "w", newline="", encoding="utf-8") as f:
    writer = csv.writer(f)
    writer.writerow(["Manufacturer", "Model Name", "Minimum Firmware Supported", "Notes"])
    for item in compat_list:
        notes = item.get("notes", "")
        if notes == "$undefined":
            notes = ""
        writer.writerow([item["manufacturer"], item["modelName"], item["firmware"], notes])

print(f"Wrote {len(compat_list)} entries to {OUTPUT}")
