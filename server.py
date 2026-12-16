"""MCP server exposing the Path of Building 2 GUI control bridge.

The GUI side is the AgentBridge module patched into PathOfBuilding-PoE2:
it listens on 127.0.0.1 (default port 49090) while the GUI is running with
POB_AGENT_BRIDGE=1.

See README.md for the full API reference, the asynchronous build-loading
semantics (there is no "OpenBuild" method in PoB), and common pitfalls.
"""

import http.client
import json
import os

from mcp.server.mcpserver import MCPServer

BRIDGE_HOST = os.environ.get("POB_BRIDGE_HOST", "127.0.0.1")
BRIDGE_PORT = int(os.environ.get("POB_BRIDGE_PORT", "49090"))
TIMEOUT = 60

mcp = MCPServer("pob2-gui")


def _request(path: str, payload: dict | None = None) -> dict:
    """Send one request to the GUI bridge and return its JSON response."""
    conn = http.client.HTTPConnection(BRIDGE_HOST, BRIDGE_PORT, timeout=TIMEOUT)
    try:
        if payload is None:
            conn.request("GET", path)
        else:
            # The GUI's HTTP reader is line based: the JSON body is followed by a
            # newline delimiter which is not counted in Content-Length.
            body = json.dumps(payload)
            conn.request(
                "POST",
                path,
                body=body + "\n",
                headers={
                    "Content-Type": "application/json",
                    "Content-Length": str(len(body)),
                },
            )
        resp = conn.getresponse()
        raw = resp.read()
    except ConnectionRefusedError:
        return {
            "ok": False,
            "error": (
                f"GUI bridge not reachable on {BRIDGE_HOST}:{BRIDGE_PORT}. "
                "Start the Path of Building 2 GUI with POB_AGENT_BRIDGE=1."
            ),
        }
    finally:
        conn.close()

    try:
        return json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {"ok": False, "error": f"invalid response from GUI bridge: {raw[:200]!r}"}


def _post(payload: dict) -> dict:
    return _request("/api", payload)


@mcp.tool()
def gui_help() -> dict:
    """List every command supported by the GUI bridge, with parameters and
    descriptions. Use this instead of guessing PoB's internal method names."""
    return _request("/help")


@mcp.tool()
def gui_status() -> dict:
    """Get the GUI's current state: mode (BUILD/LIST), active view tab, build name,
    build file, character level, class, ascendancy, allocated node count, active
    passive spec and main skill group.

    allocatedNodes is PoB's CountAllocNodes(): passives spent, class-start
    excluded (the XML spec node list has one more entry). `modified` is true
    when the GUI holds unsaved changes and the build XML on disk lags behind
    the GUI - save (or enable auto-save) before verifying via the pob2 CLI."""
    return _request("/status")


@mcp.tool()
def gui_list_builds() -> dict:
    """List every build saved in the GUI's build directory (recursively).
    Returns entries with the full file path, display name and modified time."""
    return _request("/builds")


@mcp.tool()
def gui_open_build(file: str, name: str | None = None) -> dict:
    """Open a build file in the GUI so the user sees it.

    There is no "OpenBuild" method in PoB; this queues
    main:SetMode("BUILD", file, name), which the GUI processes on its next
    frame. The call returns {"queued": true} before the build is loaded:
    poll gui_status() until buildFile/buildName match to confirm. Never drive
    the file dialog - use paths returned by gui_list_builds.

    Args:
        file: absolute path to the build XML, as returned by gui_list_builds.
        name: optional display name; defaults to the file name.
    """
    payload = {"action": "open_build", "file": file}
    if name:
        payload["name"] = name
    return _post(payload)


@mcp.tool()
def gui_open_xml(xml: str, name: str | None = None) -> dict:
    """Open a build from raw PoB2 XML text (no file needed) in the GUI.

    Args:
        xml: full PoB2 build XML document.
        name: display name for the build.
    """
    return _post({"action": "open_xml", "xml": xml, "name": name or "Imported build"})


@mcp.tool()
def gui_open_build_list() -> dict:
    """Switch the GUI back to the build list screen."""
    return _post({"action": "open_list"})


@mcp.tool()
def gui_set_view(view: str) -> dict:
    """Switch the visible tab inside the build view.

    Args:
        view: one of TREE, SKILLS, ITEMS, CALCS, CONFIG, NOTES, IMPORT, PARTY, COMPARE.
    """
    return _post({"action": "set_view", "view": view.upper()})


@mcp.tool()
def gui_save_build() -> dict:
    """Save the currently open build in the GUI."""
    return _post({"action": "save"})


@mcp.tool()
def gui_set_auto_save(enabled: bool) -> dict:
    """Enable or disable auto-save.

    When enabled, every mutating command (tree allocation, config changes,
    item equipping) saves the build XML immediately, so the CLI and other
    tools always read the same state the GUI shows. Only builds that already
    have a file on disk are saved; unsaved builds stay in memory.
    """
    return _post({"action": "auto_save", "enabled": enabled})


@mcp.tool()
def gui_import_character_list() -> dict:
    """Fetch the character list of the logged-in PoE account.

    Uses the GUI's live OAuth token (never refresh tokens from a script - they
    rotate and can log the GUI out). Poll gui_import_state until mode is
    SELECTCHAR before importing.
    """
    return _post({"action": "import_list"})


@mcp.tool()
def gui_import_state() -> dict:
    """Import tab mode and status message.

    Modes: DOWNLOADCHARLIST / IMPORTING while working, SELECTCHAR when the
    character list is ready, AUTHENTICATION / GETSESSIONID / GETACCOUNTNAME
    when the GUI needs the user to sign in or fix the account name.
    """
    return _post({"action": "import_state"})


@mcp.tool()
def gui_import_character(name: str) -> dict:
    """Import a character from the account into the open build and save it.

    Downloads passives, jewels, items and skills through the GUI's live token,
    selects the main skill group, and writes the build XML. Call
    gui_import_character_list first and wait for mode SELECTCHAR.

    Args:
        name: character name as listed by the GUI.
    """
    return _post({"action": "import_character", "name": name})


@mcp.tool()
def gui_alloc_nodes(nodes: list[int]) -> dict:
    """Allocate passive tree nodes in the GUI (paths are allocated automatically).
    Per-node results are returned; a node fails if it is unreachable.
    `changedNodes` lists every node actually allocated, auto-pathed path nodes
    included - diff it against the request to catch silent extra spends.

    Args:
        nodes: node IDs in allocation order, e.g. [17655, 64299, 36602, 18465].
    """
    return _post({"action": "tree_alloc", "nodes": nodes})


@mcp.tool()
def gui_dealloc_nodes(nodes: list[int]) -> dict:
    """Deallocate passive tree nodes in the GUI (dependent nodes are removed too).
    `changedNodes` lists every node actually removed, dependents included.

    Args:
        nodes: node IDs to remove.
    """
    return _post({"action": "tree_dealloc", "nodes": nodes})


@mcp.tool()
def gui_reset_tree() -> dict:
    """Clear all allocated passives from the active spec (class start nodes stay)."""
    return _post({"action": "tree_reset"})


@mcp.tool()
def gui_list_alloc_nodes() -> dict:
    """List allocated passive node IDs on the active spec, sorted, class start
    included. Use to verify GUI tree state directly instead of reading the
    build XML on disk (which also lags when the GUI has unsaved changes)."""
    return _post({"action": "tree_list"})


@mcp.tool()
def gui_search_tree(query: str) -> dict:
    """Set the passive tree search string, highlighting matching nodes.

    Args:
        query: search text, e.g. "life" or "fire resistance".
    """
    return _post({"action": "tree_search", "query": query})


@mcp.tool()
def gui_set_spec(index: int) -> dict:
    """Switch the active passive tree spec.

    Args:
        index: 1-based spec index (see specCount in gui_status).
    """
    return _post({"action": "spec_set", "index": index})


@mcp.tool()
def gui_set_main_skill(index: int) -> dict:
    """Select the main skill group used for calculations.

    Args:
        index: 1-based socket group index.
    """
    return _post({"action": "skill_set_main", "index": index})


@mcp.tool()
def gui_set_config(key: str, value) -> dict:
    """Set a Configuration tab option (e.g. condition toggles or custom values).

    Args:
        key: config variable name, e.g. "conditionEnemyFireExposure".
        value: number, boolean or string value.
    """
    return _post({"action": "config_set", "key": key, "value": value})


@mcp.tool()
def gui_unset_config(key: str) -> dict:
    """Reset a Configuration tab option to its default.

    Args:
        key: config variable name.
    """
    return _post({"action": "config_unset", "key": key})


@mcp.tool()
def gui_equip_item(text: str) -> dict:
    """Create an item from PoE item text and add it to the build (auto-equipped
    into the first valid slot).

    Args:
        text: item text exactly as copied in game (Ctrl+C on the item).
    """
    return _post({"action": "item_equip", "text": text})


@mcp.tool()
def gui_click(path: str) -> dict:
    """Click a GUI control by its dotted Lua path (relative to the main object),
    e.g. "modes.BUILD.controls.modeItems". Only controls with a Click method work.
    """
    return _post({"action": "invoke", "path": path})


@mcp.tool()
def gui_call(path: str, args: list | None = None) -> dict:
    """Call a Lua method on a GUI object. This is the escape hatch for anything
    the dedicated tools do not cover.

    Args:
        path: dotted method path, e.g. "modes.BUILD.spec.Undo".
        args: positional arguments passed after the object itself.
    """
    return _post({"action": "call", "path": path, "args": args or []})


@mcp.tool()
def gui_get(path: str) -> dict:
    """Read a value from the GUI state by dotted path (scalars and table sizes
    only), e.g. "modes.BUILD.spec.allocMode".
    """
    return _post({"action": "get", "path": path})


@mcp.tool()
def gui_close_popup() -> dict:
    """Close the currently open popup, if any."""
    return _post({"action": "popup_close"})


if __name__ == "__main__":
    mcp.run()
