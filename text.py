# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "openai==2.14.0",
#     "pyaml==25.7.0",
# ]
# ///

import marimo

__generated_with = "0.18.4"
app = marimo.App(width="medium")


@app.cell
def _():
    import pyaml
    import csv


    return (csv,)


@app.cell
def _(csv):
    # Read cams.csv using DictReader and filter for Bosch manufacturer
    with open('cams.csv', 'r') as file:
        reader = csv.DictReader(file)
        bosch_cams = [row for row in reader if row.get('Manufacturer') == 'Bosch']

    return (bosch_cams,)


@app.cell
def _(bosch_cams):
    bosch_cams
    return


@app.cell
def _(bosch_cams):
    unique_models = list({cam.get('Product type') for cam in bosch_cams if cam.get('Product type')})
    unique_models.sort()
    unique_models
    return


if __name__ == "__main__":
    app.run()
