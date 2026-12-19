"""Check the resources shipped in a Windows onedir build or in the source tree."""

import sys
from pathlib import Path

from core.server.worker import sample
from core.settings import LANGUAGES

if __name__ == "__main__":
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    for language in LANGUAGES:
        data = sample(language, root)
        print(language, len(data), "samples OK")
