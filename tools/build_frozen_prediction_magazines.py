"""Build public-source ABA research magazines in both supported languages.

The renderer is offline; each game is rendered once per language and pages
are reused in single-game, date and league books. No account/ledger writes.
"""
from collections import defaultdict
from pathlib import Path
import argparse

from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from autonomous_betting_agent.frozen_prediction_magazine import (
    magazine_pages, historical_audit_pages, MLB_HISTORICAL_AUDIT,
)
from autonomous_betting_agent.prediction_report_archive import read_predictions

ROOT = Path(__file__).resolve().parents[1] / "static" / "prediction-magazines"


def build(output=ROOT, languages=("en", "es")):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    groups = defaultdict(list)
    for game in read_predictions():
        groups[game["league"]].append(game)

    for lang in languages:
        dest = output if lang == "en" else output / "es"
        dest.mkdir(parents=True, exist_ok=True)
        def new_pdf(filename):
            c = Canvas(str(dest / filename), pagesize=(777.6, 1166.4), pageCompression=1)
            c.setTitle("ABA Signal Pro | Report Studio" if lang == "en" else "ABA Signal Pro | Análisis deportivo diario")
            return c
        def write_report(stem, pages, books):
            try:
                if len(pages) != 2:
                    raise ValueError(f"{lang} {stem}: expected two pages, got {len(pages)}")
                individual = new_pdf(stem + ".pdf")
                for i, page in enumerate(pages, 1):
                    path = dest / f"{stem}-{i}.jpg"
                    page.convert("RGB").save(path, "JPEG", quality=76, optimize=True)
                    for c in (individual, *books):
                        c.drawImage(ImageReader(str(path)), 0, 0, width=777.6, height=1166.4)
                        c.showPage()
                individual.save()
                print(f"Built {lang} {stem}: {len(pages)} pages", flush=True)
            finally:
                for page in pages:
                    page.close()

        for league, games in groups.items():
            all_book = new_pdf(f"ABA-{league}-Magazine.pdf")
            for day in sorted({g["day"] for g in games}):
                day_book = new_pdf(f"ABA-{league}-{day}-Magazine.pdf")
                for game in (g for g in games if g["day"] == day):
                    stem = f"ABA-{league}-{game['id']}"
                    write_report(stem, magazine_pages(game, lang), (day_book, all_book))
                day_book.save()
            all_book.save()

        # Preserve the supplied English audit PDF if already present. Generate
        # the Mexican Spanish edition and matched individual audit pages from
        # the five source records exactly as shown in that archive.
        historic = dest / "ABA-MLB-Historical-Audit.pdf"
        historic_book = None if lang == "en" and historic.is_file() else new_pdf(historic.name)
        for i, item in enumerate(MLB_HISTORICAL_AUDIT, 1):
            write_report(f"ABA-MLB-Historical-{i}", historical_audit_pages(item, lang),
                         (historic_book,) if historic_book else ())
        if historic_book:
            historic_book.save()
    print("Bilingual frozen magazines generated successfully", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--language", choices=("en", "es"))
    args = parser.parse_args()
    build(languages=(args.language,) if args.language else ("en", "es"))
