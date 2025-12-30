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

