import os
import plistlib
from pathlib import Path

base = Path(__file__).parent.resolve()
label = "com.taylor.media-offload"
dst = Path.home() / "Library/LaunchAgents" / (label + ".plist")
log = str(base / "state/service.log")
spec = {
    "Label": label,
    "ProgramArguments": ["/opt/homebrew/bin/python3", str(base / "offload.py"), "run"],
    "WorkingDirectory": str(base),
    "StartInterval": 600,
    "RunAtLoad": True,
    "ProcessType": "Background",
    "LowPriorityIO": True,
    "Nice": 10,
    "StandardOutPath": log,
    "StandardErrorPath": log,
    "EnvironmentVariables": {
        "LC_ALL": "en_US.UTF-8",
        "PATH": "/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        "PYTHONUNBUFFERED": "1",
    },
}
with dst.open("xb") as out:
    plistlib.dump(spec, out)
os.chmod(dst, 0o600)
