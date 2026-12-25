"""Inspect the installed CAD MCP entry. Only explicit registration writes a file."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile


NAME = "cad-plan-automation"


def server_entry(root, python):
    server = root / "tools" / "cad_plan_mcp_server.py"
    if not server.is_file() or not python.is_file():
        raise ValueError("Missing CAD plan MCP launcher or Python executable")
    return {"env": {"PLAN_SKILL_ROOT": str(root)}, "command": str(python),
            "args": ["-B", "-X", "utf8", str(server)]}


def _same_path(value, expected):
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        actual = Path(value)
        return actual.is_absolute() and actual.resolve(strict=True) == expected.resolve(strict=True)
    except (ValueError, OSError, RuntimeError):
        return False


def _read(path):
    raw = path.read_text(encoding="utf-8-sig") if path.is_file() else ""
    data = json.loads(raw) if raw.strip() else {}
    if not isinstance(data, dict) or not isinstance(data.get("mcpServers", {}), dict):
        raise ValueError("Invalid MCP configuration or mcpServers object")
    return data


def inspect_binding(path, root, python):
    # Do not log any unrelated service, environment variable or credential.
    result = {"path": str(path), "registered": False, "present": False,
              "status": "absent", "differences": []}
    try:
        servers = _read(path).get("mcpServers", {})
    except (OSError, ValueError):
        return dict(result, status="unreadable", present=None)
    if NAME not in servers:
        return result
    item = servers[NAME]
    result["present"] = True
    if not isinstance(item, dict):
        return dict(result, status="invalid")
    diff = result["differences"]
    if not _same_path(item.get("command"), python):
        diff.append("python")
    args = item.get("args")
    # Match the actual stdio launch, not a path occurring in another argument.
    if (not isinstance(args, list) or not args
            or args[:-1] not in ([], ["-B"], ["-X", "utf8"], ["-B", "-X", "utf8"])
            or not _same_path(args[-1], root / "tools" / "cad_plan_mcp_server.py")):
        diff.append("launcher")
    env = item.get("env", {})
    if not isinstance(env, dict) or not _same_path(env.get("PLAN_SKILL_ROOT"), root):
        diff.append("PLAN_SKILL_ROOT")
    if item.get("disabled") is True or item.get("enabled") is False:
        diff.append("disabled")
    result.update(status="mismatch" if diff else "matched", registered=not diff)
    return result


def register(path, root, python):
    data = _read(path)
    data.setdefault("mcpServers", {})[NAME] = server_entry(root, python)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".mcp-config-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
    result = inspect_binding(path, root, python)
    if not result["registered"]:
        raise ValueError("Installed CAD plan MCP entry did not match this package")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--register", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    python = Path(sys.executable)
    operation = register if args.register else inspect_binding
    print(json.dumps(operation(args.config, root, python), ensure_ascii=True))


if __name__ == "__main__":
    main()
