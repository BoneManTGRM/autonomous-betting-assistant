"""Build public-source ABA research magazines in static/ at deployment build time.

The renderer is offline; each game is rendered once, then its unchanged pages
are reused in single-game, date and league books. No account/ledger writes.
"""
from collections import defaultdict
from pathlib import Path


from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from autonomous_betting_agent.frozen_prediction_magazine import magazine_pages
from autonomous_betting_agent.prediction_report_archive import read_predictions

ROOT = Path(__file__).resolve().parents[1] / "static" / "prediction-magazines"


def build(output=ROOT):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    groups = defaultdict(list)
    for game in read_predictions():
        groups[game["league"]].append(game)
    def new_pdf(filename):
        c = Canvas(str(output / filename), pagesize=(777.6, 1166.4), pageCompression=1)
        c.setTitle("ABA Signal Pro | Report Studio")
        return c
    for league, games in groups.items():
        all_book = new_pdf(f"ABA-{league}-Magazine.pdf")
        for day in sorted({g["day"] for g in games}):
            day_book = new_pdf(f"ABA-{league}-{day}-Magazine.pdf")
            for game in (g for g in games if g["day"] == day):
                stem = f"ABA-{league}-{game['id']}"
                individual = new_pdf(stem + ".pdf")
                pages = magazine_pages(game)
                assert len(pages) >= 2, "Paired-page report missing"
                for i, page in enumerate(pages, 1):
                    path = output / f"{stem}-{i}.jpg"
                    page.convert("RGB").save(path, "JPEG", quality=76, optimize=True)
                    for c in (individual, day_book, all_book):
                        c.drawImage(ImageReader(str(path)), 0, 0, width=777.6, height=1166.4)
                        c.showPage()
                    page.close()
                individual.save()
                print(f"Built {stem}: {len(pages)} pages", flush=True)
            day_book.save()
        all_book.save()
    print("Frozen magazines generated successfully", flush=True)


if __name__ == "__main__":
    build()
