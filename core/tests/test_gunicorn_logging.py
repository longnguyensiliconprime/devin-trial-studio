from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import unquote

import pytest
from gunicorn.config import Config

from config.gunicorn_logging import AccessLogger


@pytest.mark.parametrize(
    "path, expected_path, expected_referer",
    [
        ("/cal/example-token.ics", "/cal/<redacted>.ics", "/cal/<redacted>.ics"),
        ("/%63al/example-token%2Eics", "/cal/<redacted>.ics", "/cal/<redacted>.ics"),
        ("/classes", "/classes", "https://studio.example/classes"),
    ],
)
def test_access_log_hides_calendar_token_and_query_strings(path, expected_path, expected_referer):
    environ = {
        "REQUEST_METHOD": "GET",
        "RAW_URI": f"{path}?query=hidden",
        "SERVER_PROTOCOL": "HTTP/1.1",
        "PATH_INFO": unquote(path),
        "QUERY_STRING": "query=hidden",
        "HTTP_REFERER": f"https://studio.example{path}?query=hidden",
    }
    resp = SimpleNamespace(status="200 OK", headers=[])
    atoms = AccessLogger(Config()).atoms(resp, [], environ, timedelta())
    assert atoms["r"] == f"GET {expected_path} HTTP/1.1"
    assert atoms["U"] == expected_path
    assert atoms["f"] == expected_referer
    assert atoms["q"] == "-"
