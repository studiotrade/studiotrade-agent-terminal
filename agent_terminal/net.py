"""One place for every web request: HTTPS only, no redirects, with a time and size limit."""

import json
import time
import urllib.error
import urllib.request
import zlib
from typing import Any

from .errors import TerminalError

MAX_BYTES = 20_000_000
WAITS_WHEN_BUSY = (1, 2)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect, so a key can't be passed on to another host."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def fetch_text(url: str, **request: Any) -> str:
    """A venue that's too busy is asked again, twice at most. Anything else that goes wrong is reported straight away."""
    for wait in WAITS_WHEN_BUSY:
        try:
            return _fetch_once(url, **request)
        except TerminalError as error:
            if error.code != "too_many_requests":
                raise
        time.sleep(wait)
    return _fetch_once(url, **request)


def _fetch_once(url: str, *, body: dict | None = None, headers: dict | None = None, timeout: float = 12) -> str:
    if not url.startswith("https://"):
        raise TerminalError("bad_url", "Only https addresses are allowed")
    host = url.split("/")[2]
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"User-Agent": "studiotrade-agent-terminal", "Content-Type": "application/json", "Accept-Encoding": "gzip",
                 **(headers or {})},
    )
    try:
        with _opener.open(request, timeout=timeout) as response:
            raw = response.read(MAX_BYTES + 1)
            whole = not response.length
            if response.headers.get("Content-Encoding") == "gzip":
                unpacking = zlib.decompressobj(31)
                raw = unpacking.decompress(raw, MAX_BYTES + 1)
                whole = unpacking.eof
            if not whole and len(raw) <= MAX_BYTES:
                raise EOFError
    except urllib.error.HTTPError as error:
        code = {401: "bad_key", 403: "refused", 404: "not_found", 429: "too_many_requests",
                451: "refused"}.get(error.code, "source_error")
        hint = {"refused": " It may not be available where you are.",
                "bad_key": " That means the key or secret in ~/.agent-terminal/config.json is wrong."}.get(code, "")
        raise TerminalError(code, f"{host} answered {error.code}.{hint}") from None
    except OSError as error:
        raise TerminalError("unreachable", f"Couldn't reach {host}: {getattr(error, 'reason', error)}") from None
    except zlib.error:
        raise TerminalError("source_error", f"{host} sent something that can't be unpacked") from None
    except EOFError:
        raise TerminalError("source_error", f"{host} stopped partway through its answer") from None
    except Exception as error:
        raise TerminalError("source_error", f"Couldn't read an answer from {host}: {type(error).__name__}") from None
    if len(raw) > MAX_BYTES:
        raise TerminalError("source_error", f"{host} sent too much data")
    return raw.decode("utf-8", "replace")


def fetch_json(url: str, **request: Any) -> Any:
    text = fetch_text(url, **request)
    try:
        return json.loads(text)
    except ValueError:
        raise TerminalError("source_error", f"{url.split('/')[2]} sent something that isn't JSON") from None
