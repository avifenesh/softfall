#!/usr/bin/python3
"""Lets another agent hand a desktop task to Softfall: an MCP server with one tool.

Add "python3 /path/to/softfall/mcp.py" to the agent as a stdio server. The user has to open the
orb and switch on "Requests from other agents". Everything stays visible, held and cancellable.
"""

import json
import socket
import sys
from pathlib import Path

import settings

if sys.platform != "darwin":
    try:
        from gi.repository import Gio, GLib
    except ImportError:
        Gio = GLib = None

SOCK = Path.home() / "Library/Application Support/Softfall/ask.sock"
TIMEOUT = 180

TOOL = {
    "name": "softfall",
    "description": "Ask Softfall to do something on the user's visible desktop, in plain words, such as 'open the calculator and work out 12 times 5'. "
    "The user watches it happen and can stop it. Returns what was done.",
    "inputSchema": {"type": "object", "properties": {"request": {"type": "string"}}, "required": ["request"]},
}


class MethodNotFound(Exception):
    """Unknown JSON-RPC method."""


def ask(request, timeout=TIMEOUT, sock=None):
    if sys.platform == "darwin":
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(timeout)
            s.connect(str(sock or SOCK))
            s.sendall(json.dumps({"text": request}).encode() + b"\n")
            with s.makefile() as f:
                line = f.readline()
            if not line:
                raise ConnectionError("Softfall closed the connection without replying.")
            return json.loads(line)["text"]
    if Gio is None or GLib is None:
        raise RuntimeError("PyGObject (gi) is not available.")
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    own = bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameHasOwner", GLib.Variant("(s)", ("io.softfall.Desktop",)), None, 0, 2000, None)
    args = ("io.softfall.Desktop" if own.unpack()[0] else "org.gnome.Shell", "/io/softfall/Desktop", "io.softfall.Desktop", "Request", GLib.Variant("(s)", (request,)))
    return bus.call_sync(*args, None, Gio.DBusCallFlags.NONE, int(timeout * 1000), None).unpack()[0]


def answer(method, params):
    params = params if isinstance(params, dict) else {}
    if method == "initialize":
        return {"protocolVersion": params.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}}, "serverInfo": {"name": "softfall", "version": settings.VERSION}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "tools/call":
        name = params.get("name")
        if name is not None and name != TOOL["name"]:
            return {"content": [{"type": "text", "text": f"Unknown tool: {name}"}], "isError": True}
        arguments = params.get("arguments")
        if not isinstance(arguments, dict) or "request" not in arguments or not str(arguments["request"]).strip():
            return {"content": [{"type": "text", "text": "Missing required argument: request"}], "isError": True}
        try:
            return {"content": [{"type": "text", "text": ask(str(arguments["request"]))}]}
        except Exception as err:
            if isinstance(err, (TimeoutError, socket.timeout)) or "time" in str(err).lower():  # both systems say so
                return {"content": [{"type": "text", "text": "Softfall is still working on it. Do not ask again, the user sees what it does."}]}
            return {"content": [{"type": "text", "text": f"Softfall is not running: {err}"}], "isError": True}
    raise MethodNotFound(method)


def dispatch(msg):
    """Handle one decoded JSON-RPC message. Returns a response dict, or None for notifications."""
    if not isinstance(msg, dict) or not isinstance(msg.get("method"), str):
        req_id = msg.get("id") if isinstance(msg, dict) else None
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32600, "message": "Invalid Request"}}
    if "id" not in msg:
        return None
    req_id = msg["id"]
    try:
        result = answer(msg["method"], msg.get("params") or {})
        return {"jsonrpc": "2.0", "id": req_id, "result": result}
    except MethodNotFound as err:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {err}"}}
    except Exception as err:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": str(err)}}


def handle(line):
    """Handle one raw JSON-RPC line. Returns a response dict, or None if blank/notification."""
    if not line.strip():
        return None
    try:
        msg = json.loads(line)
    except ValueError:
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
    return dispatch(msg)


def serve(stdin=None, stdout=None):
    """Run the JSON-RPC stdio framing loop."""
    inp = sys.stdin if stdin is None else stdin
    out = sys.stdout if stdout is None else stdout
    for line in inp:
        reply = handle(line)
        if reply is not None:
            print(json.dumps(reply), file=out, flush=True)


if __name__ == "__main__":
    serve()
