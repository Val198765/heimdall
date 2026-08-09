"""`HEIMDALL_NORGATE_API_URL` override (app/data/norgate_feed.py).

The `norgatedata` package hardcodes its NDU base URL to `http://localhost:38889/api/v1/` in a
module global read at call time. `_apply_norgate_api_url_override()` repoints that global at
`settings.norgate_api_url` so a Linux container can reach the Windows-only NDU running on the
host (`http://host.docker.internal:38889/api/v1/` in docker-compose) -- without changing
anything on the host, where the default matches the package's own base.
"""

import norgatedata.norgatehelper as norgatehelper

from app.core.config import settings
from app.data import norgate_feed


def test_norgate_api_url_override_follows_settings(monkeypatch):
    original = norgatehelper.norgate_web_api_base_url
    try:
        monkeypatch.setattr(settings, "norgate_api_url", "http://host.example:38889/api/v1/")
        norgate_feed._apply_norgate_api_url_override()
        assert norgatehelper.norgate_web_api_base_url == "http://host.example:38889/api/v1/"
    finally:
        # Don't leak the test URL into any other test that touches norgatedata.
        norgatehelper.norgate_web_api_base_url = original


def test_norgate_api_url_override_is_idempotent(monkeypatch):
    original = norgatehelper.norgate_web_api_base_url
    try:
        monkeypatch.setattr(settings, "norgate_api_url", "http://host.example:38889/api/v1/")
        norgate_feed._apply_norgate_api_url_override()
        norgate_feed._apply_norgate_api_url_override()
        assert norgatehelper.norgate_web_api_base_url == "http://host.example:38889/api/v1/"
    finally:
        norgatehelper.norgate_web_api_base_url = original
