"""Smoke-test both translations on local Streamlit with in-memory synthetic files."""
from __future__ import annotations

import json
import os

from playwright.sync_api import sync_playwright


def compare(page, width, es):
    page.goto("http://127.0.0.1:" + os.getenv("ABA_TEST_PORT", "8517") + "/forward_test_tracker")
    area = page.locator('[data-testid="stMain"]')
    area.get_by_text("Soccer comparison", exact=True).first.wait_for()
    if es:
        page.locator('[data-testid="stSidebar"]').get_by_text("Español", exact=True).first.click()
    area.get_by_text("Comparación de fútbol" if es else "Soccer comparison", exact=True).first.click()
    area.get_by_text("Comparación histórica" if es else "Historical comparison", exact=True).click()
    compare_button = area.get_by_text("Comparar temporadas" if es else "Compare seasons", exact=True)
    compare_button.wait_for()
    page.set_viewport_size({"width": width, "height": 844 if width < 500 else 1000})
    if width < 500:
        sidebar = page.locator('[data-testid="stSidebar"]')
        if sidebar.get_attribute("aria-expanded") == "true":
            area.click(position={"x": width-5, "y": 300}, force=True)
    header = "Div,Date,HomeTeam,AwayTeam,FTHG,FTAG,FTR,B365H,B365D,B365A\n"
    earlier = "".join(f"T,01/09/2024,A{i},B{i},1,1,D,,,\n" for i in range(50))
    for index, games in enumerate((earlier, "T,01/10/2024,A0,B1,0,1,A,2,3,4\n")):
        name = f"synthetic-{index}.csv"
        area.locator('input[type="file"]').nth(index).set_input_files(
            dict(name=name, buffer=(header + games).encode(), mimeType="text/csv"))
        area.get_by_text(name, exact=True).wait_for()
    compare_button.click()
    table = area.locator('[data-testid="stTable"]').first
    table.wait_for()
    assert not page.locator('[data-testid="stException"]').count()
    assert "ECE" in table.inner_text() and "Brier" in table.inner_text()
    assert table.evaluate("el => el.querySelector('table').getBoundingClientRect().width <= el.clientWidth+1")
    assert area.evaluate("el => el.scrollWidth <= el.clientWidth+1")
    for button in area.locator('[data-testid="stFileChipDeleteBtn"], [data-testid="stFileChipDeleteBtn"] button').all():
        assert button.evaluate("el => getComputedStyle(el, '::after').content") in ("none", "normal")
    area.get_by_text("Aciertos, cobertura y rendimiento simulado" if es
                     else "Win rate, coverage and paper returns", exact=True).click()
    tables = area.locator(".aba-target table")
    tables.nth(2).wait_for()
    assert tables.count() == 3
    for grid in tables.all():
        assert "≥90%" in grid.inner_text()
        assert grid.evaluate("el => el.scrollWidth <= el.parentElement.clientWidth + 1")
    assert area.evaluate("el => el.scrollWidth <= el.clientWidth+1")
    with page.expect_download() as download:
        area.get_by_text("Descargar JSON privado" if es else "Download private JSON", exact=True).click()
    result = json.loads(download.value.path().read_bytes())
    assert result["historical_only"] and not result["promotion_allowed"]
    assert result["summary"]["scored"] == 1 and result["summary"]["market"]["hits"] == 0
    assert result["target_audits"]["market"]["rows"][0]["losses"] == 1
    assert result["target_audits"]["model"]["rows"][1]["selected"] == 0
    return result


if __name__ == "__main__":
    with sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=os.getenv("ABA_BROWSER") or None)
        first = None
        for width in (390, 1440):
            for es in (False, True):
                page = browser.new_page(viewport={"width": 1440, "height": 1000},
                                        is_mobile=width < 500, has_touch=width < 500)
                result = compare(page, width, es)
                if first is None:
                    first = result
                assert first == result
                print(width, "es-MX" if es else "en", "passed", flush=True)
                page.close()
        browser.close()
