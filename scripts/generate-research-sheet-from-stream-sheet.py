import subprocess
import sys
from pathlib import Path

from camdb import CamDBClient

scripts_dir = Path(__file__).parent
subprocess.run([sys.executable, scripts_dir / "download_hcl.py"], check=True)

client = CamDBClient()
client.generate_research_sheet("/Users/user/code/camdb/working_files/district_cams.csv")
