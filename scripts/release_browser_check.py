"""Run with Playwright against a local Streamlit server. No scan or account actions."""
import os
from pathlib import Path

from playwright.sync_api import sync_playwright


def main():
    base = 'http://localhost:' + os.environ.get("ABA_TEST_PORT", "8517")
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.getenv("ABA_BROWSER") or None)
        for width, height in [(390, 844), (1440, 1000)]:
            page = browser.new_page(viewport=dict(width=width, height=height),
                                    is_mobile=width < 500, has_touch=width < 500)
            for route in ("", "dashboard", "report_studio", "local_calibration_dashboard",
                          "subscriber_export_center", "market_optimizer", "forward_test_tracker"):
                page.goto(f"{base}/{route}")
                main_area = page.locator('[data-testid="stMain"]')
                page.wait_for_function("""() => {
                    const main = document.querySelector('[data-testid="stMain"]')
                    return main && main.innerText.trim().length > 15
                }""", timeout=45000)
                page.wait_for_timeout(800)
                assert not page.locator('[data-testid="stException"]').count(), route
                assert main_area.evaluate('e => e.scrollWidth <= e.clientWidth + 1'), route
                if not route:
                    assert "Build ·" in page.locator('[data-testid="stSidebar"]').text_content()
                    assert "ABA Signal Pro" in main_area.inner_text()
                    if width > 500:
                        page.get_by_text("Español", exact=True).first.click()
                        page.get_by_text("Abrir Predictor Pro").first.wait_for()
                        page.locator('[data-testid="stSidebar"]').get_by_text("Versión ·").first.wait_for()
                print(width, route or "home", main_area.inner_text().splitlines()[0][:45], flush=True)
                if folder := os.getenv("ABA_TEST_OUTPUT"):
                    page.screenshot(path=str(Path(folder) / f"{route or 'home'}-{width}.png"))
            page.close()
        browser.close()


if __name__ == "__main__":
    main()
