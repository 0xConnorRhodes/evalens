# 3pcamdb
## info
yaml schema is:

- `data/_schema.yml`: has 1 example item with all allowed keys. this file is used to check the actual data yaml files and will throw an error if any items contain any keys not present in the schema
- there will be a yaml file for each manufacturer eg. axis.yml, hanwha.yml...
- then, there should be a script which is a module that you can import as an object
- on init, prompt with fzf to select manufacturers to be put into the in RAM db object
- then perform key check on the big DB object that is created, and throw error if unauthorized keys present in the data.

### onvif
the key `onvif_profile` will have info on the profiles

either `onvif_profile: ["S"]` or other if there are other

or "unspecifed" if onvif support is listed but the profile cannot be verified

or if no onvif support, "none"

## Research Workflow
- manufacturer name should be the same as the name in the HCL

# Scripts
## merge-missing-models.py
Take a (mutli-manufacturer) csv and add any models that aren't currenly in the appropriate yaml file into 
that yaml file. (all info apart from manufacturer and model name is blank)

Then call update-camdb-from-verkada-hcl.py so that the new models can have HCL info updated

`scripts/merge-missing-models.py <filename>.csv`

## generate-ccq-form-from-streamsheet.py
Take a VMS export from a customer and generate output that can be pasted into the [command connector qualification form](https://docs.google.com/spreadsheets/d/1XteX9j8IvMnqzXWwrV6G14UDZpQ7dHNWzU9RG-wadl8/edit?gid=319132717#gid=319132717)

1. run the script
2. open the output csv in Numbers
3. Copy all cells
4. select the "Manufacturer" cell In the relevant section of the CCQ form
5. in the sheets launch menu choose "Paste values only"

### script options
- if there is no firmware info in the vms export choose "None"

# Todo
- [ ] normalize manufacturer names in the ccq output so they're all panasonic, for instance instead of half that and half "panasonic / ipro"

# Verkada HCL
Note that the Verkada HCL csv is built using frontend js dynamically when you click the download button. Because of this, I've opted not to automate downloading it. It is recommended that you download a fresh copy and place it with the filename "Verkada Command Connector Compatibility.csv" into `working_files/` each new day you run the script to ensure up-to-date information.

---

# CamDB Module

The `module/` directory contains a unified `CamDBClient` class that consolidates all standalone script functionality into a single importable Python module.

## Importing

```python
from module import CamDBClient

# Initialize with default data directory
client = CamDBClient()

# Or specify a custom data directory
from pathlib import Path
client = CamDBClient(data_dir=Path("/path/to/data"))
```

## Methods

### update_db_from_hcl(hcl_csv_path=None)

Update YAML files with Verkada HCL information.

```python
client.update_db_from_hcl()
```

Automatically searches for the HCL CSV in `working_files/` or `testfiles/`. You can also specify a custom path:

```python
client.update_db_from_hcl(hcl_csv_path=Path("/path/to/hcl.csv"))
```

### merge_missing_models(input_csv, dry_run=False, skip_hcl_update=False)

Find models in CSV that aren't in YAML files and add them.

```python
# Add missing models (automatically calls update_db_from_hcl)
client.merge_missing_models("myfile.csv")

# Preview changes without writing
client.merge_missing_models("myfile.csv", dry_run=True)

# Skip HCL update after adding models
client.merge_missing_models("myfile.csv", skip_hcl_update=True)
```

### generate_ccq_form(input_csv, accept_duplicate_ips=False)

Generate CCQ form from a stream sheet CSV.

```python
output_path = client.generate_ccq_form("streamsheet.csv")

# Accept duplicate IPs (e.g., cameras on different networks)
client.generate_ccq_form("streamsheet.csv", accept_duplicate_ips=True)
```

### generate_research_sheet(input_csv)

Generate research sheet with deduplication.

```python
output_path = client.generate_research_sheet("streamsheet.csv")
```

### generate_research_sheet_one_manufacturer(input_csv)

Generate research sheet for one manufacturer with counts.

```python
output_path = client.generate_research_sheet_one_manufacturer("data.csv")
```

## Utility Methods

The client also provides helper methods:

```python
# Load YAML database as lookup dict
db = client.load_yaml_db(client.data_dir / "axis.yml")

# Load alternate manufacturer names
alt_names = client.load_alternate_manufacturer_names()

# Map manufacturer name to YAML filename
yaml_name = client.map_manufacturer_to_yaml("Axis")

# Read CSV headers
headers = client.read_csv_headers(Path("data.csv"))

# Auto-detect IP column
ip_col = client.auto_detect_ip_column(headers)
```

## Chained Operations

You can call multiple methods in sequence:

```python
client.update_db_from_hcl()
client.merge_missing_models("new_cameras.csv")
client.generate_ccq_form("streamsheet.csv")
```

