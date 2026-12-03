#!/usr/bin/env python3
"""Build the macOS shortcut that opens this checkout's local Daily Research page."""

import argparse
from pathlib import Path
import plistlib
import shlex
import subprocess
import tempfile


SHORTCUT_NAME = "Daily Research - Open Page"
ROOT = Path(__file__).resolve().parent.parent


def build_shortcut(root=ROOT):
    launcher = root.resolve() / "scripts" / "launch.py"
    script = f"exec /usr/bin/python3 {shlex.quote(str(launcher))} --page-only"
    return {
        "WFWorkflowName": SHORTCUT_NAME,
        "WFWorkflowClientVersion": "4018.0.4",
        "WFWorkflowMinimumClientVersion": 900,
        "WFWorkflowMinimumClientVersionString": "900",
        "WFWorkflowIcon": {"WFWorkflowIconStartColor": -431817985, "WFWorkflowIconGlyphNumber": 59590},
        "WFWorkflowTypes": [],
        "WFWorkflowInputContentItemClasses": [],
        "WFWorkflowOutputContentItemClasses": [],
        "WFWorkflowActions": [{
            "WFWorkflowActionIdentifier": "is.workflow.actions.runshellscript",
            "WFWorkflowActionParameters": {"Shell": "/bin/zsh", "Script": script},
        }],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="destination .shortcut file")
    parser.add_argument("--unsigned", action="store_true", help="write inspectable XML without signing")
    args = parser.parse_args()
    shortcut = build_shortcut()
    if args.unsigned:
        args.output.write_bytes(plistlib.dumps(shortcut, sort_keys=False))
        return
    with tempfile.TemporaryDirectory() as folder:
        unsigned = Path(folder) / f"{SHORTCUT_NAME}.shortcut"
        unsigned.write_bytes(plistlib.dumps(shortcut, fmt=plistlib.FMT_BINARY, sort_keys=False))
        subprocess.run(["/usr/bin/shortcuts", "sign", "--mode", "anyone", "--input", str(unsigned),
                        "--output", str(args.output.resolve())], check=True)


if __name__ == "__main__":
    main()
