"""Offline EN / es-MX raster parity check. Requires PyMuPDF in the test environment."""
from io import BytesIO
from pathlib import Path
import os

import pymupdf
from PIL import Image, ImageChops, ImageStat

from autonomous_betting_agent import magazine_book_export as magazine
from autonomous_betting_agent.magazine_sale_ready_patch import apply_magazine_sale_ready_patch


def run():
    renderer = apply_magazine_sale_ready_patch(magazine)
    for lang in ("en", "es"):
        legs = [dict(event=f"Atlético del Valle de México {n} vs Deportivo Metropolitano {n}",
                     sport="Soccer", market_type="moneyline", selection=f"Atlético del Valle de México {n}",
                     sportsbook="Fixture", model_probability=.62, decimal_odds=2, source_mode="manual_verified",
                     manual_event_id=f"fixture-{n}", manual_attestation=True, verification_method="manual",
                     captured_at_utc="now") for n in range(3)]
        row = dict(legs[0], demonstration_mode=True, advanced_market_rows=legs[1:], report_language=lang)
        opts = dict(report_name="ABA Signal Pro", language=lang)
        pages = renderer.render_full_magazine_book_pages([row], **opts)
        pdf = renderer.render_full_magazine_book_pdf([row], **opts)
        if output := os.environ.get("ABA_TEST_OUTPUT"):
            Path(output, f"long-names-{lang}.pdf").write_bytes(pdf)
        with pymupdf.open(stream=BytesIO(pdf), filetype="pdf") as doc:
            assert len(doc) == len(pages) >= 2
            for i, (page, preview) in enumerate(zip(doc, pages)):
                pix = page.get_pixmap(matrix=pymupdf.Matrix(preview.width / page.rect.width,
                                                           preview.height / page.rect.height))
                actual = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                assert abs(actual.width - preview.width) <= 1 and abs(actual.height - preview.height) <= 1
                actual = actual.crop((0, 0, *preview.size))
                assert min(ImageStat.Stat(actual.convert("L")).stddev) > 25
                # Compare each horizontal strip so a missing header, body panel
                # or footer cannot disappear into the full-page average.
                diff = ImageChops.difference(actual, preview.convert("RGB"))
                errors = [max(ImageStat.Stat(diff.crop((0, top, diff.width, min(top+150, diff.height)))).mean)
                          for top in range(0, diff.height, 150)]
                print(lang, i+1, "max strip MAE", round(max(errors), 2))
                assert max(errors) < 18


if __name__ == "__main__":
    run()
