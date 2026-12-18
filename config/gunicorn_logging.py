import re
from urllib.parse import unquote

from gunicorn.glogging import Logger


def _safe_target(url: str) -> str:
    path = url.split("?", 1)[0]
    if re.search(r"/cal/[^/]+\.ics$", unquote(path)):
        return "/cal/<redacted>.ics"
    return path


class AccessLogger(Logger):
    """Access log without query strings or private calendar tokens.

    Uses the raw (still percent-encoded) request target, which cannot contain line breaks.
    """

    def atoms(self, resp, req, environ, request_time):
        atoms = super().atoms(resp, req, environ, request_time)
        path = _safe_target(environ.get("RAW_URI", ""))
        atoms["r"] = f"{environ['REQUEST_METHOD']} {path} {environ['SERVER_PROTOCOL']}"
        if path == "/cal/<redacted>.ics":
            atoms["U"] = path
        atoms["q"] = "-"
        atoms["f"] = _safe_target(atoms["f"])
        return atoms
