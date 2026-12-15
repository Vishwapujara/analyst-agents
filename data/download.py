"""Step 1.2a: download Online Retail II from the UCI repository and unzip it.

Run: uv run python -m data.download
"""

import urllib.request
import zipfile

from data.paths import RAW_DIR, XLSX_PATH, ZIP_PATH

URL = "https://archive.ics.uci.edu/static/public/502/online+retail+ii.zip"


def main() -> None:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    if XLSX_PATH.exists():
        print(f"already downloaded: {XLSX_PATH}")
        return
    print(f"downloading {URL} ...")
    urllib.request.urlretrieve(URL, ZIP_PATH)
    with zipfile.ZipFile(ZIP_PATH) as z:
        z.extractall(RAW_DIR)
    print(f"saved {XLSX_PATH} ({XLSX_PATH.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
