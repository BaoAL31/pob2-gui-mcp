# pob2-gui-mcp

MCP server that lets an agent drive the **Path of Building 2 GUI**: open builds,
switch tabs, allocate passive nodes, select skills/specs/config options, equip
items, and click arbitrary controls while the user watches the window update.

It wraps the **AgentBridge** HTTP control channel that is patched into the PoB2
GUI (`POB_AGENT_BRIDGE=1`). The bridge listens on `127.0.0.1:49090` only.

Related repositories:

- GUI bridge: [BaoAL31/PathOfBuilding-PoE2](https://github.com/BaoAL31/PathOfBuilding-PoE2)
  (PR: PathOfBuildingCommunity/PathOfBuilding-PoE2#2820)
- Runtime: stock [rusty-path-of-building](https://github.com/meehl/rusty-path-of-building)
  0.3.7 works only while the GUI window is being presented (see below).
  The recommended binary is built from the `wake-subscript-event-loop`
  branch of [BaoAL31/rusty-path-of-building](https://github.com/BaoAL31/rusty-path-of-building).

### Why the wake patch is needed

PoB's Lua main thread only runs when the window receives `RedrawRequested`.
A subscript forwards calls to the main thread through a channel that is
drained once per frame. Upstream assumes `has_active_subscript` keeps the
loop alive by requesting redraws, but on Wayland (Hyprland) a window that
is unfocused, occluded or on another workspace stops receiving redraws
entirely: the main thread parks in `epoll_wait` (0% CPU, verifiable in
`/proc/<pid>/stat`) and a blocking proxy call waits forever.

Symptoms: the bridge answers for the first seconds after launch, then every
request hangs; focusing the window makes pending requests complete.

The wake patch makes a subscript's call send a `UserEvent::Wake` through the
`EventLoopProxy` and services one Lua frame on the main thread directly, so
commands work no matter what the window is doing. Upstream discussion
(closed as unreproducible on other setups): meehl/rusty-path-of-building#72.

## Quick start

1. Launch the GUI with the bridge enabled (the desktop entry from the fork does
   this automatically):

   ```bash
   POB_AGENT_BRIDGE=1 rusty-path-of-building poe2
   ```

2. Use the MCP tools:

   ```
   gui_status()
   gui_list_builds()               # absolute paths of saved builds
   gui_open_build("/path/to/BaoALL.xml")
   gui_set_view("TREE")
   gui_alloc_nodes([17655, 64299, 36602, 18465])
   gui_save_build()
   ```

## Opening a build: the actual mechanism

PoB has **no `OpenBuild` method** - if you are hunting through the Lua source for
one, stop. The real entry point is a queued mode switch:

```lua
main:SetMode("BUILD", fileName, buildName)   -- open a build file
main:SetMode("BUILD", false, name, xmlText)   -- open from raw XML
main:SetMode("LIST")                         -- back to the build list
```

Key consequences:

- **It is asynchronous.** `SetMode` only stores `newMode`; `main:OnFrame` picks
  it up on the next frame, switches `main.mode`, and calls `buildMode:Init(...)`,
  which parses the XML. The bridge call returns immediately with
  `{"queued": true}` - it does not mean the build is loaded yet.
- **Confirm the load** by polling `gui_status()` until `buildFile`/`buildName`
  match and `characterLevel`/`class` are populated.
- `BuildListClass:LoadBuild(build)` is just a wrapper around the same call - not
  a different API.
- **Do not use the file dialog.** It needs synthesized input, is unreliable, and
  is never necessary: `gui_list_builds()` gives you the paths.

Example raw HTTP:

```bash
curl -s http://127.0.0.1:49090/status
curl -s http://127.0.0.1:49090/help
```

For POST bodies the GUI's reader is line based: send one line of compact JSON
followed by a newline, and set `Content-Length` to the JSON length **without**
the newline. The Python client in `server.py` does this correctly; plain
`curl -d` does not add the newline and is unreliable - prefer GET query
parameters for scalar commands or use the MCP tools.

## HTTP API reference

All responses are `{"ok": true, "data": {...}}` or
`{"ok": false, "error": "..."}`. `GET /help` returns the machine-readable
command list.

| action | params | synchronous? | notes |
|---|---|---|---|
| `help` | - | yes | command reference |
| `status` | - | yes | mode, view, build, class, level, spec index, main skill |
| `builds` | - | yes | recursive XML listing with full paths |
| `open_build` | `file`, `name?` | **queued** | absolute path |
| `open_xml` | `xml`, `name?` | **queued** | raw PoB2 XML |
| `open_list` | - | **queued** | back to build list |
| `set_view` | `view` | yes | BUILD mode only |
| `save` | - | yes | writes the active build to its XML |
| `auto_save` | `enabled` | yes | save after every mutating command |
| `import_list` | - | started | fetch account character list (GUI token) |
| `import_state` | - | yes | import mode/status |
| `import_character` | `name` | started | import character from account and save |
| `tree_alloc` | `nodes` | yes | per-node results, paths included |
| `tree_dealloc` | `nodes` | yes | dependent nodes removed too |
| `tree_reset` | - | yes | class start nodes stay |
| `tree_search` | `query` | yes | highlights matches |
| `spec_set` | `index` | yes | 1-based |
| `skill_set_main` | `index` | yes | 1-based socket group |
| `config_set` | `key`, `value` | yes | Configuration tab option |
| `config_unset` | `key` | yes | reset to default |
| `item_equip` | `text` | yes | copied in-game item text |
| `invoke` | `path` | yes | click a control by dotted path |
| `call` | `path`, `args?` | yes | call any Lua method |
| `get` | `path` | yes | read scalar / table size |
| `popup_close` | - | yes | close open popup |

## Syncing builds with your PoE account

Character imports go through the GUI's Import tab, because the GUI owns the
OAuth token lifecycle. Do **not** refresh the token from a script: GGG refresh
tokens are single-use and rotate, so a script refresh can invalidate the GUI's
session. (The `scripts/import-character.sh` route in the poe2 workspace reads
the token from `Settings.xml` and hits 403 exactly when it is stale.)

```
gui_open_build("/path/to/BaoALL.xml")
gui_import_character_list()
# poll until ready:
gui_import_state()          # -> {"mode": "SELECTCHAR", ...}
gui_import_character("BaoALL")
# the import callback saves the XML when it finishes
```

After a successful import the build XML contains the account state, so `pob2`
can load it immediately. If `gui_import_state` reports `AUTHENTICATION` or
`GETSESSIONID`, the user must sign in again in the GUI's Import/Export tab.

## Keeping the GUI and CLI in sync

The GUI and `pob2` read the same `Builds/` directory, so the build XML is the
sync point. Enable auto-save once per GUI session and every bridge mutation
(tree, config, items) is written to disk immediately:

```
gui_set_auto_save(True)
gui_alloc_nodes([36302])
# -> Builds/BaoALL.xml is updated; pob2 can load it right away
```

Without auto-save, call `gui_save_build()` before reading the build from the
CLI. Builds that were never saved to a file are never auto-saved (no Save As
popup is opened behind the user's back).

## Pitfalls

- `set_view` fails outside BUILD mode; call `open_build` first.
- Tree nodes are addressed by **ID**, not name. PoB's tree table uses generic
  names while the GUI shows class-specific variants (Witch: "Raw Destruction"
  vs table "Raw Power"). Resolve display names with `scripts/node-name.py` in the
  poe2 workspace before quoting them.
- `tree_alloc` reports `{"node": id, "ok": false, "error": "no path to node"}`
  for disconnected nodes - allocate the connecting path first (the chain you
  pass is allocated in order).
- Attribute and multiple-choice nodes pick a default (last used attribute /
  first variant option) instead of opening a popup.
- Changes are **not saved** automatically; call `gui_save_build`.
- Prefer the dedicated tools. `gui_call` / `gui_get` / `gui_click` take dotted
  paths relative to `main`, e.g. `modes.BUILD.spec.Undo`,
  `modes.BUILD.spec.allocMode`, `modes.BUILD.controls.modeItems` - use them only
  when no dedicated tool exists.

## Troubleshooting

- `Connection refused`: the GUI isn't running with the bridge enabled. Launch
  it with `POB_AGENT_BRIDGE=1` (the fork's desktop entry does this).
- Requests hang: check whether the bridge is listening and whether the GUI's
  main thread is parked:

  ```bash
  ss -ltnp | grep 49090
  timeout 5 curl -s http://127.0.0.1:49090/status
  pid=$(ss -ltnp | grep 49090 | grep -o 'pid=[0-9]*' | cut -d= -f2)
  cat /proc/$pid/task/$pid/wchan   # do_epoll_wait + 0% CPU => stalled main loop
  ```

  If it is parked, focus/show the GUI window (pending requests then complete),
  or better, use the wake-patched runtime described above.
- Import returns 403: the in-game API token rotated; re-authorize in the GUI's
  Import/Export Build tab. Never ask for or print the token.
- Startup "unresponsive"/hangs (fixed 2026-12-16): root cause was a pending
  PoB self-update, not the bridge. Local PoB was 0.25.0 while upstream had
  0.26.0; the update downloaded into `Update/` staging but was never applied
  (applying takes a toast/button click + restart in the GUI), so **every**
  launch re-staged 508 files / 37 MB. While the update subscript runs, the
  Rust frame loop requests redraws continuously (`has_active_subscript`), so
  the main thread sat at ~100% CPU and the window felt frozen for the first
  minute. Fixed by applying the staged update manually (replaying
  `Update/opFile.txt` like `UpdateApply.lua` does, app stopped, touched files
  backed up first), then re-applying the bridge patch. Expected forever
  after: each launch logs `Downloading Modules/Main.lua... (1 of 1)` and
  shows an "Update Available" toast, because `UpdateCheck.lua` compares file
  contents against the **remote** manifest hash — any patch to a tracked file
  necessarily re-stages that one file (78 KB, <1 s, no freeze). **Do not click
  apply**: it replaces `Modules/Main.lua` and removes the bridge hook. If it
  happens anyway, quit the GUI and run `scripts/apply-agent-bridge.py`, then
  relaunch. Do not "fix" this via dev mode (a manifest `Version` without
  branch/platform): dev mode moves `userPath` into the script dir, which
  breaks build-dir sync with the pob2 CLI, and enables dev-autosave
  `~~temp~~.xml` files.

## Development

```bash
uv sync
.venv/bin/python server.py          # stdio MCP server
```

The server has no GUI dependency until a tool is called; without a running
bridge the tools return:

```json
{"ok": false, "error": "GUI bridge not reachable on 127.0.0.1:49090. ..."}
```

## Security

The bridge is opt-in (`POB_AGENT_BRIDGE=1`), binds `127.0.0.1` only, and has no
authentication - anything running as your user on the machine can control the
GUI while it is enabled.
