# Scripts

## update-camdb-from-verkada-hcl.py

This script updates the camera database YAML files with Verkada Hardware Compatibility List (HCL) information. It reads the Verkada Command Connector Compatibility CSV file and adds `verkada_hcl` entries to each camera model.

### Usage

```bash
uv run python scripts/update-camdb-from-verkada-hcl.py
```

### What it does

1. Parses the Verkada HCL CSV file (`testfiles/Verkada Command Connector Compatibility.csv`)
2. For each manufacturer YAML file in `data/`:
   - Attempts to match camera models between the YAML and CSV
   - Adds `verkada_hcl` information to each camera:
     - `listed: true` if the camera is in the HCL
     - `listed: false` if the camera is not in the HCL
     - `notes` field if there are notes in the CSV
     - `minimum_firmware_version` field if there's firmware info in the CSV

### Example output

```yaml
- manufacturer: Axis Communications
  model: P3707-PE
  verkada_hcl:
    listed: true
    minimum_firmware_version: 6.50.1.2

- manufacturer: Axis Communications
  model: P1204
  verkada_hcl:
    listed: false
```

The script is idempotent - it can be run multiple times safely.

## generate-researchs-sheet-one-manufacturer-with-counts
This script takes a CSV where each model is unique and the counts are specified in their own column. It assumes that every model is from the same manufacturer.

```csv
Model,Resolution,Cameras
WV-S8574L,3840 x 2160,13
WV-S2536LN,1920 x 1080,3
WV-S25700-V2LN,3840 x 2160,7
WV-S2236L,1920 x 1080,33
WV-S22700-V2L,3840 x 2160,7
WV-S8544,1920 x 1080,6
```
