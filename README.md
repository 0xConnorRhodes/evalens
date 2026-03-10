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

# Cli
Run `camdb` to run the cli that lets you interact with this yaml database.

Install the cli with : `uv tool install --editable /Users/user/code/camdb`

## streamsheet
`camdb streamsheet <options>`

generates an output sheet with one stream per line, with info like compatibility, resolution, and stream units

## generate output
### stream sheet
this is a csv where each stream is on one line
- specify `--cc-bom-from-streamsheet`
- this can be used


## researcher
this is a capability of the cli. for example, adding `--research resolution` will use  haiku and the agent sdk to find the datasheet and parse it for resolution info

allowed domains for the datasheets are configured in module/meta_db/researcher.py
