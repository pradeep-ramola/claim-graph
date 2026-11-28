"""Browser smoke test: the real UI against a real API, using the offline sample story.

    CLAIMGRAPH_E2E=1 python -m pytest -q tests/e2e

Needs the frontend's node_modules and Playwright's Chromium
(``python -m pip install -e '.[e2e]'`` then ``python -m playwright install chromium``).
"""
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

pytestmark = pytest.mark.skipif(os.environ.get("CLAIMGRAPH_E2E") != "1",
                                reason="set CLAIMGRAPH_E2E=1 to run the browser smoke test")
ROOT = Path(__file__).resolve().parents[2]


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def wait_until_up(url: str, timeout: float = 90) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if httpx.get(url, timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    raise RuntimeError(f"{url} did not start")


def stop(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
    else:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()


@pytest.fixture(scope="module")
def ui_url(tmp_path_factory):
    api_port, ui_port = free_port(), free_port()
    database = tmp_path_factory.mktemp("e2e") / "e2e.sqlite3"
    api_env = {**os.environ, "CLAIMGRAPH_DB": str(database), "CLAIMGRAPH_TOKEN": "",
               "CLAIMGRAPH_CORS_ORIGINS": f"http://127.0.0.1:{ui_port}", "CLAIMGRAPH_CACHE": "0",
               "CLAIMGRAPH_FETCH_DATES": "0", "CLAIMGRAPH_ARCHIVE_DATES": "0"}
    api = subprocess.Popen([sys.executable, "-m", "uvicorn", "claimgraph.api:app", "--host", "127.0.0.1",
                            "--port", str(api_port)], cwd=ROOT, env=api_env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    npm = "npm.cmd" if os.name == "nt" else "npm"
    ui = subprocess.Popen([npm, "run", "dev", "--", "--port", str(ui_port), "--strictPort"], cwd=ROOT / "frontend",
                          env={**os.environ, "VITE_CLAIMGRAPH_API_URL": f"http://127.0.0.1:{api_port}"},
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_until_up(f"http://127.0.0.1:{api_port}/health")
        wait_until_up(f"http://127.0.0.1:{ui_port}/")
        yield f"http://127.0.0.1:{ui_port}/"
    finally:
        stop(ui)
        stop(api)


def test_sample_story_end_to_end(ui_url):
    from playwright.sync_api import expect, sync_playwright
    errors = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport={"width": 1400, "height": 900})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(ui_url, wait_until="networkidle")
        page.get_by_role("button", name="Run the sample story").click()
        page.wait_for_selector(".report", timeout=30000)
        expect(page.locator(".brief h2")).to_contain_text("evidence trail")
        label = page.locator(".link-tag", has_text="six → eight months")
        expect(label).to_have_count(1)
        label.click()
        inspector = page.locator(".inspector")
        expect(inspector).to_contain_text("Figures differ")
        inspector.get_by_role("button", name="Looks right").click()
        expect(inspector).to_contain_text("1 review")
        page.get_by_role("tab", name=re.compile("Claims")).click()
        expect(page.locator(".claim-row")).to_have_count(7)
        browser.close()
    assert not errors
