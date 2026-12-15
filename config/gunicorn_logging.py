from gunicorn.glogging import Logger


def _strip_query(url: str) -> str:
    return url.split("?", 1)[0]


class AccessLogger(Logger):
    """Access log without query strings, so one-time tokens in links never reach the logs.

    Uses the raw (still percent-encoded) request target, which cannot contain line breaks.
    """

    def atoms(self, resp, req, environ, request_time):
        atoms = super().atoms(resp, req, environ, request_time)
        path = _strip_query(environ.get("RAW_URI", ""))
        atoms["r"] = f"{environ['REQUEST_METHOD']} {path} {environ['SERVER_PROTOCOL']}"
        atoms["q"] = "-"
        atoms["f"] = _strip_query(atoms["f"])
        return atoms
