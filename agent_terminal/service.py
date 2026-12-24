"""The background process: checks watches, and answers other programs on this computer.

It only listens on this computer. Web pages can't use it: requests that carry a web
page's Origin, or name any host but this one, are refused.
"""

import contextlib
import json
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BufferedReader
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlsplit

from . import watch
from .commands import COMMANDS
from .errors import TerminalError

if TYPE_CHECKING:
    from .terminal import Terminal

PORT = 8125
KEEP_DAYS = 90


class Handler(BaseHTTPRequestHandler):
    terminal: "Terminal"
    server: ThreadingHTTPServer
    rfile: BufferedReader
    timeout = 15

    def do_GET(self) -> None:
        self._respond(dict(parse_qsl(urlsplit(self.path).query)), writing=False)

    def do_POST(self) -> None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if self.headers.get_content_type() != "application/json" or not 0 <= length <= 65536:
                raise ValueError
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self._send(400, {"error": "bad_request", "message": "Send a small JSON object"})
        self._respond(body, writing=True)

    def _respond(self, given: dict, writing: bool) -> None:
        port = self.server.server_address[1]
        if self.headers.get("Host") not in (f"127.0.0.1:{port}", f"localhost:{port}") or self.headers.get("Origin"):
            return self._send(403, {"error": "refused", "message": "Only programs on this computer can use this"})
        name = urlsplit(self.path).path.removeprefix("/v1/")
        command = COMMANDS.get(name)
        if not command:
            offered = ", ".join(name for name, command in COMMANDS.items() if not command.private)
            return self._send(404, {"error": "not_found", "message": f"Try /v1/ and one of: {offered}"})
        if command.private:
            return self._send(403, {"error": "private", "message": (
                f"{name} shows a person's own account, and any program on this computer could ask here. "
                f"Run it as a command instead: agent-terminal {name}")})
        if command.changes and not writing:
            return self._send(405, {"error": "use_post", "message": f"{name} needs a POST"})
        try:
            self._send(200, command(self.terminal, given))
        except TerminalError as error:
            self._send(400, error.as_dict())
        except Exception as error:
            self._send(500, {"error": "bug", "message": f"Something broke: {type(error).__name__}: {error}"})

    def _send(self, code: int, body: dict) -> None:
        """An alert that can't be handed over, because whoever asked has gone, is kept for whoever waits next."""
        raw = json.dumps(body).encode()
        with contextlib.suppress(OSError):
            if watch.worker.taken and self._hung_up():
                return
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            watch.passed_on(self.terminal)

    def _hung_up(self) -> bool:
        """Sending to a program that has closed its end looks like it worked, so this has to be asked first."""
        self.connection.settimeout(0)
        try:
            return self.rfile.raw.read(1) == b""
        finally:
            self.connection.settimeout(self.timeout)

    def log_message(self, *args: Any) -> None:
        pass


def _look_after(terminal: "Terminal", stop: threading.Event) -> None:
    """Keep checking watches, whatever goes wrong."""
    looks = watch.Looks(terminal)
    while not stop.is_set():
        try:
            watch.checked(terminal, watch.check(terminal, looks))
            terminal.store.forget_events_before(terminal.now() - KEEP_DAYS * 86400)
        except Exception as error:
            with contextlib.suppress(sqlite3.Error):
                watch.couldnt_check(terminal, error)
            with contextlib.suppress(OSError):
                print(f"Problem while checking watches: {type(error).__name__}: {error}", flush=True)
        stop.wait(watch.CHECK_EVERY_SECONDS)


def serve(terminal: "Terminal", port: int = PORT) -> None:
    handler = type("Handler", (Handler,), {"terminal": terminal})
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    except OSError:
        raise TerminalError("port_in_use", f"Something is already using port {port}. It may already be running.") from None
    stop = threading.Event()
    threading.Thread(target=_look_after, args=(terminal, stop), daemon=True).start()
    print(f"Running at http://127.0.0.1:{port}/v1/status. Press Ctrl-C to stop.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
