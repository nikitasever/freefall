"""Opt-in local Edge rendering check, with no user profile or network."""
import os

import pytest

from freefall.server.scroll_check import moved
from freefall.types import Frame


@pytest.mark.skipif(os.getenv("FREEFALL_TEST_EDGE") != "1", reason="requires installed Edge")
def test_edge_scroll_direction():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        for scale in (1, 1.5):
            page = browser.new_page(viewport={"width":960,"height":720}, device_scale_factor=scale, offline=True)
            for layout in ("cards", "text"):
                cards = "".join(f'<div style="background:hsl({i*67%360},45%,70%);height:{120+i%7*9}px;margin:9px">{i} Test</div>' for i in range(60))
                article = "".join(f'<p>Row {i} {"Page scroll test. " * (1+i%9)}</p>' for i in range(90))
                page.set_content('<style>body{font:20px Arial}main{display:grid;grid-template-columns:repeat(3,1fr)}</style>' + ('<main>'+cards+'</main>' if layout=="cards" else article))
                page.evaluate("window.scrollTo(0,0)")
                def snap():
                    return Frame(page.screenshot(type="jpeg",quality=80),int(960*scale),int(720*scale),0.1)
                for delta in [120,360,-120]:
                    before=snap()
                    y=page.evaluate("window.scrollY")
                    page.mouse.wheel(0,delta)
                    page.wait_for_timeout(350)
                    actual=page.evaluate("window.scrollY")-y
                    after=snap()
                    x, y = int(480 * scale), int(360 * scale)
                    assert actual == delta, (scale, layout, actual, delta)
                    assert moved(before, after, x, y, 0, delta), (scale, layout, delta)
                    assert not moved(before, after, x, y, 0, -delta), (scale, layout, delta)
            page.close()
        browser.close()
