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
    from gi.repository import Gio, GLib

TOOL = {
    "name": "softfall",
    "description": "Ask Softfall to do something on the user's visible desktop, in plain words, such as 'open the calculator and work out 12 times 5'. "
    "The user watches it happen and can stop it. Returns what was done.",
    "inputSchema": {"type": "object", "properties": {"request": {"type": "string"}}, "required": ["request"]},
}


def ask(request):
    if sys.platform == "darwin":
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(180)
            s.connect(str(Path.home() / "Library/Application Support/Softfall/ask.sock"))
            s.sendall(json.dumps({"text": request}).encode() + b"\n")
            return json.loads(s.makefile().readline())["text"]
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    own = bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameHasOwner", GLib.Variant("(s)", ("io.softfall.Desktop",)), None, 0, 2000, None)
    args = ("io.softfall.Desktop" if own.unpack()[0] else "org.gnome.Shell", "/io/softfall/Desktop", "io.softfall.Desktop", "Request", GLib.Variant("(s)", (request,)))
    return bus.call_sync(*args, None, Gio.DBusCallFlags.NONE, 180000, None).unpack()[0]


def answer(method, params):
    if method == "initialize":
        return {"protocolVersion": params.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}}, "serverInfo": {"name": "softfall", "version": settings.VERSION}}
    if method == "tools/list":
        return {"tools": [TOOL]}
    if method == "tools/call":
        try:
            return {"content": [{"type": "text", "text": ask(str(params["arguments"]["request"]))}]}
        except Exception as err:
            if "time" in str(err).lower():  # both systems say so
                return {"content": [{"type": "text", "text": "Softfall is still working on it. Do not ask again, the user sees what it does."}]}
            return {"content": [{"type": "text", "text": f"Softfall is not running: {err}"}], "isError": True}
    return {}


for line in sys.stdin:
    msg = json.loads(line)
    if "id" in msg:
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": answer(msg["method"], msg.get("params") or {})}), flush=True)
