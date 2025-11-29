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

## Research Workload
- manufacturer name should be the same as the name in the HCL
