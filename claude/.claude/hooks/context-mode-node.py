#!/usr/bin/env python3
"""Start the context-mode plugin with a Node that meets its minimum version.

context-mode 2.x needs Node 24.15 or newer, but its hooks and its MCP server
start with plain `node`. Under Volta (or nvm, asdf, mise) that is the Node
that the current project pins, so in a project pinned to Node 22 every hook
fails open and the MCP server serves only ctx_doctor (upstream issue
mksglu/context-mode#1414). This script writes the absolute path of the newest
installed Node that meets the plugin's `engines.node` into the plugin's hook
file and MCP server command. A plugin update installs fresh files, so the
SessionStart hook runs this again; the change applies from the next session.

usage: context-mode-node.py           patch, and report what changed
       context-mode-node.py --hook    as a SessionStart hook: silent when nothing changed
       context-mode-node.py --selftest
shortcut: finds Node in Volta and nvm folders and on PATH only. Add fnm or
asdf folders when one of them holds the only Node 24.
"""
import glob, json, os, re, shutil, subprocess, sys, tempfile

PLUGIN = "context-mode@context-mode"
LAUNCH = re.compile(r'^(?:node|"[^"]*node") (?="\$\{CLAUDE_PLUGIN_ROOT\})')


def version(text):
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", text or "")
    return tuple(int(x) for x in m.groups()) if m else None


def candidates():
    home = os.path.expanduser("~")
    found = {}
    for path in glob.glob(os.path.join(home, ".volta/tools/image/node/*/bin/node")) + glob.glob(
            os.path.join(home, ".nvm/versions/node/*/bin/node")):
        v = version(path.split("/node/")[-1].split("/bin")[0])
        if v:
            found[path] = v
    for path in ("/opt/homebrew/bin/node", "/usr/local/bin/node", shutil.which("node") or ""):
        if path and os.path.isfile(path) and path not in found and "/.volta/bin/" not in path:
            try:
                out = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=5).stdout
            except (OSError, subprocess.SubprocessError):
                continue
            if version(out):
                found[path] = version(out)
    return found


def best_node(minimum, found):
    ok = [(v, p) for p, v in found.items() if v >= minimum]
    return max(ok)[1] if ok else None


def patch(root, node):
    """Point the launch commands under `root` at `node`. Returns the changed files."""
    changed = []
    manifest_path = os.path.join(root, ".claude-plugin", "plugin.json")
    with open(manifest_path, encoding="utf-8") as fh:
        manifest = json.load(fh)
    for server in (manifest.get("mcpServers") or {}).values():
        if server.get("command") != node and os.path.basename(server.get("command", "")) == "node":
            server["command"] = node
            changed.append(manifest_path)
    if manifest_path in changed:
        write_json(manifest_path, manifest)
    hooks_rel = manifest.get("hooks")
    if isinstance(hooks_rel, str):
        hooks_path = os.path.normpath(os.path.join(root, hooks_rel))
        with open(hooks_path, encoding="utf-8") as fh:
            hooks = json.load(fh)
        edited = False
        for groups in (hooks.get("hooks", hooks)).values():
            for group in groups:
                for h in group.get("hooks", []):
                    cmd = h.get("command", "")
                    new = LAUNCH.sub(f'"{node}" ', cmd)
                    if new != cmd:
                        h["command"], edited = new, True
        if edited:
            write_json(hooks_path, hooks)
            changed.append(hooks_path)
    return changed


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")


def main(argv):
    if "--selftest" in argv:
        return selftest()
    hook = "--hook" in argv
    config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    try:
        with open(os.path.join(config, "plugins", "installed_plugins.json"), encoding="utf-8") as fh:
            entries = json.load(fh).get("plugins", {}).get(PLUGIN, [])
    except (OSError, ValueError):
        return 0
    found, notes = None, []
    for entry in entries:
        root = entry.get("installPath", "")
        try:
            with open(os.path.join(root, "package.json"), encoding="utf-8") as fh:
                minimum = version((json.load(fh).get("engines") or {}).get("node", ""))
        except (OSError, ValueError):
            continue
        if not minimum:
            continue
        found = candidates() if found is None else found
        node = best_node(minimum, found)
        if not node:
            notes.append(f"context-mode needs Node {'.'.join(map(str, minimum))} or newer, and none is installed. "
                         "Install one, for example: volta install node@24 (that also changes the default).")
            continue
        try:
            changed = patch(root, node)
        except (OSError, ValueError) as error:
            notes.append(f"context-mode-node: could not patch {root}: {error}")
            continue
        if changed:
            notes.append(f"context-mode now starts with {node}. It applies from the next Claude Code session.")
    if notes and hook:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                 "additionalContext": " ".join(notes)}}))
    elif notes or not hook:
        print("\n".join(notes) or "context-mode already starts with a Node that meets its minimum version.")
    return 0


def selftest():
    with tempfile.TemporaryDirectory() as root:
        os.makedirs(os.path.join(root, ".claude-plugin"))
        os.makedirs(os.path.join(root, "hooks"))
        write_json(os.path.join(root, ".claude-plugin", "plugin.json"),
                   {"hooks": "./hooks/claude-code.json", "mcpServers": {"cm": {"command": "node", "args": []}}})
        cmd = 'node "${CLAUDE_PLUGIN_ROOT}/hook.mjs" --agent claude-code'
        write_json(os.path.join(root, "hooks", "claude-code.json"),
                   {"hooks": {"PreToolUse": [{"hooks": [{"command": cmd}]}],
                              "Stop": [{"hooks": [{"command": "bash other.sh"}]}]}})
        assert len(patch(root, "/n24/bin/node")) == 2
        hooks = json.load(open(os.path.join(root, "hooks", "claude-code.json")))["hooks"]
        assert hooks["PreToolUse"][0]["hooks"][0]["command"].startswith('"/n24/bin/node" "${CLAUDE_PLUGIN_ROOT}'), hooks
        assert hooks["Stop"][0]["hooks"][0]["command"] == "bash other.sh"
        assert patch(root, "/n24/bin/node") == [], "a second run changes nothing"
        assert len(patch(root, "/n26/bin/node")) == 2, "a newer Node replaces an earlier path"
    assert best_node((24, 15, 0), {"/a": (22, 22, 3), "/b": (24, 15, 0), "/c": (24, 22, 3)}) == "/c"
    assert best_node((24, 15, 0), {"/a": (22, 22, 3)}) is None
    print("selftest OK")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
