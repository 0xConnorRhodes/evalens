from camdb import CamDBClient
from pathlib import Path

client = CamDBClient()

client.generate_research_sheet("/Users/user/code/camdb/working_files/district_cams.csv")
