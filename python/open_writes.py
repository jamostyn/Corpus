"""How many requests are changing something right now, so closing for an update can wait for them.

A plain WSGI wrapper around the app (launcher.py puts it on): a save that has reached the server is
counted until its file is written. The updater's own requests are left out, or closing would wait for
the request that asked for it.
"""
from __future__ import annotations

import threading


class OpenWrites:
    def __init__(self) -> None:
        self._count = 0
        self._changed = threading.Condition()

    def counted(self, wsgi_app):
        def app(environ, start_response):
            if (environ.get("REQUEST_METHOD") in ("GET", "HEAD", "OPTIONS")
                    or environ.get("PATH_INFO", "").startswith("/api/update")):
                return wsgi_app(environ, start_response)
            with self._changed:
                self._count += 1
            try:
                return wsgi_app(environ, start_response)
            finally:
                with self._changed:
                    self._count -= 1
                    self._changed.notify_all()
        return app

    def wait_until_none(self, timeout_s: float) -> bool:
        with self._changed:
            return self._changed.wait_for(lambda: self._count == 0, timeout_s)


WRITES = OpenWrites()
