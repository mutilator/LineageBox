"""A real browser for the tests that need one (test_browser.py, test_browser_forms.py): Playwright's Chromium, and the app
at an address it can open."""
import os
import threading
import time
from contextlib import contextmanager

import pytest
import uvicorn

CI = bool(os.environ.get("CI"))  # there, a missing browser is a failure: nothing else would say so


@pytest.fixture(scope="module")
def chromium():
    if not CI:
        pytest.importorskip("playwright.sync_api", reason="Playwright isn't installed")
    from playwright import sync_api
    with sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except sync_api.Error:
            if CI:
                raise
            pytest.skip("Playwright has no browser: python -m playwright install chromium")
        yield browser
        browser.close()


@contextmanager
def answering(app):
    """The app at an address of this machine, as uvicorn serves it."""
    web = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning"))
    running = threading.Thread(target=web.run, daemon=True)
    running.start()
    while not web.started and running.is_alive():
        time.sleep(0.01)
    try:
        yield f"http://127.0.0.1:{web.servers[0].sockets[0].getsockname()[1]}"
    finally:
        web.should_exit = True
        running.join(10)
