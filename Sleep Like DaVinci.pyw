"""Local launcher. Prefer the verified GUI release, otherwise run from source."""
import os
from pathlib import Path

from sld import VERSION

if __name__ == "__main__":
    executable = Path(__file__).parent / "dist" / f"SleepLikeDaVinci-{VERSION}.exe"
    if executable.is_file():
        os.startfile(executable)
    else:
        from desktop import main
        main()
