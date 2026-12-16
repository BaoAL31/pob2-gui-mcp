#!/usr/bin/env python3
"""(Re)install the agent bridge into the deployed Rusty PoB2 tree.

Idempotent. Copies AgentBridge.lua / AgentBridgeServer.lua from the PoE2 fork
source and inserts the POB_AGENT_BRIDGE init hook into Modules/Main.lua if it
is missing (e.g. after PoB's self-updater was applied and replaced Main.lua).

Deployed tree:  $RUSTY_POB2_DIR or ~/.local/share/RustyPathOfBuilding2
Fork modules:   $POB2_FORK_MODULES or ../../PathOfBuilding-PoE2/src/Modules
                (relative to this repo, i.e. a sibling checkout)

Does NOT edit manifest.xml: UpdateCheck compares file contents against the
remote manifest, so a patched Main.lua always re-stages that one file on
launch. That is expected and harmless (~78 KB); never click the resulting
"Update Available" apply prompt, or re-run this script afterwards.
"""

import os
import pathlib
import shutil
import sys

HOME = pathlib.Path.home()
DEPLOYED = pathlib.Path(
    os.environ.get("RUSTY_POB2_DIR", HOME / ".local/share/RustyPathOfBuilding2")
)
REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
FORK_MODULES = pathlib.Path(
    os.environ.get(
        "POB2_FORK_MODULES", REPO_ROOT.parent / "PathOfBuilding-PoE2/src/Modules"
    )
)

HOOK_ANCHOR = b'self.modes["BUILD"] = LoadModule("Modules/Build")'


def patch_main_lua(path: pathlib.Path) -> str:
    data = path.read_bytes()
    if b"POB_AGENT_BRIDGE" in data:
        return "already patched"
    nl = b"\r\n" if b"\r\n" in data else b"\n"
    anchor = HOOK_ANCHOR + nl + nl
    if data.count(anchor) != 1:
        raise SystemExit(
            f"anchor not found exactly once in {path}; patch manually"
        )
    hook = anchor + nl.join(
        [
            b'\tif os.getenv("POB_AGENT_BRIDGE") and os.getenv("POB_AGENT_BRIDGE") ~= "0" then',
            b'\t\tself.agentBridge = LoadModule("Modules/AgentBridge")',
            b"\t\tself.agentBridge:Init(self)",
            b"\tend",
        ]
    ) + nl
    path.write_bytes(data.replace(anchor, hook))
    return "hook inserted"


def main() -> int:
    if not (DEPLOYED / "Modules").is_dir():
        print(f"deployed tree not found: {DEPLOYED}", file=sys.stderr)
        return 1
    for name in ("AgentBridge.lua", "AgentBridgeServer.lua"):
        src = FORK_MODULES / name
        if not src.is_file():
            print(f"bridge source not found: {src}", file=sys.stderr)
            return 1
        text = src.read_text(errors="ignore")
        if "agentbridge-debug" in text or "dprint" in text:
            print(f"WARNING: {src} contains debug instrumentation", file=sys.stderr)
        dst = DEPLOYED / "Modules" / name
        shutil.copy2(src, dst)
        print(f"deployed {name} ({dst.stat().st_size} bytes)")
    print(f"Modules/Main.lua: {patch_main_lua(DEPLOYED / 'Modules/Main.lua')}")
    print("Restart the GUI (with POB_AGENT_BRIDGE=1) to pick up the bridge.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
