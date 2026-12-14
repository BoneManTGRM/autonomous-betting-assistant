from __future__ import annotations

from typing import Any, Iterable

from autonomous_betting_agent.multi_leg_report import attach_multi_leg_review, format_items

_FLAG = "_ABA_MAGAZINE_COMBO_SECTION_PATCHED_V6"


def _row(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return dict(value)
    if hasattr(value, "to_dict"):
        data = value.to_dict()
        return dict(data) if isinstance(data, dict) else {}
    return dict(getattr(value, "__dict__", {}) or {})


def _lang(row: dict[str, Any], explicit: str | None = None) -> str:
    text = str(explicit or row.get("report_language") or row.get("language") or row.get("lang") or "").lower()
    return "es" if text.startswith("es") or "español" in text or "espanol" in text else "en"


def _split_items(value: Any) -> list[str]:
    text = str(value or "").strip()
    if not text or text.lower() in {"nan", "none", "null", "n/a", "na", "--"}:
        return []
    for sep in ("|", ";", "\n", "•"):
        text = text.replace(sep, "\n")
    return [part.strip(" -•") for part in text.splitlines() if part.strip(" -•")]


def combo_section_items(row_value: Any) -> list[str]:
    row = _row(row_value)
    for key in ("combo_magazine_items", "parlay_magazine_items"):
        explicit = _split_items(row.get(key))
        if explicit:
            return explicit
    return format_items([row], _lang(row), 3)


def _attach(rows: Iterable[Any], language: str | None = None) -> list[dict[str, Any]]:
    data = [_row(item) for item in rows]
    if not data:
        return []
    enriched = attach_multi_leg_review(data, _lang(data[0], language))
    return enriched


def _paint_combo_box(module: Any, image: Any, row: dict[str, Any], language: str) -> Any:
    try:
        draw = module.ImageDraw.Draw(image, "RGBA")
        x, y, width, height = 712, 1178, 348, 175
        module._section(draw, x, y, width, height, "ANÁLISIS DE PARLAY" if language == "es" else "PARLAY REVIEW", module.BLUE, language)
        draw.rectangle((x + 10, y + 56, x + width - 10, y + height - 8), fill=module.CREAM)
        module._bullets_auto(draw, x + 24, y + 70, combo_section_items(row), width - 48, height - 88, module.BLUE, 14, 7, 3, language)
    except Exception:
        return image
    return image


def install(module: Any) -> Any:
    if getattr(module, _FLAG, False):
        return module
    module.chain_items = combo_section_items
    module._chain_items = combo_section_items
    for name in ("render_full_magazine_book_pdf", "render_full_magazine_book_png", "render_full_magazine_zip"):
        original = getattr(module, name, None)
        if callable(original):
            def wrapper(picks: Iterable[Any], *args: Any, _original=original, **kwargs: Any):
                return _original(_attach(picks, kwargs.get("language")), *args, **kwargs)
            setattr(module, name, wrapper)
    original_page = getattr(module, "render_full_pick_magazine_page", None)
    if callable(original_page):
        def page_wrapper(pick: Any, *args: Any, _original=original_page, **kwargs: Any):
            row = _row(pick)
            rendered = _original(row, *args, **kwargs)
            explicit = kwargs.get("language") if "language" in kwargs else (args[10] if len(args) > 10 else None)
            return _paint_combo_box(module, rendered, row, _lang(row, explicit))
        setattr(module, "render_full_pick_magazine_page", page_wrapper)
    original_png = getattr(module, "render_full_pick_magazine_page_png", None)
    if callable(original_png):
        def png_wrapper(pick: Any, *args: Any, _original=original_png, **kwargs: Any):
            return _original(_row(pick), *args, **kwargs)
        setattr(module, "render_full_pick_magazine_page_png", png_wrapper)
    setattr(module, _FLAG, True)
    return module
