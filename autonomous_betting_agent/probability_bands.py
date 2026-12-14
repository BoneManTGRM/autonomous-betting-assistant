"""Decimal intervals shared by saved forecasts and offline calibration."""
from __future__ import annotations

from decimal import Decimal
from math import isfinite


def band_bounds(probability: float, width: float) -> tuple[Decimal, Decimal]:
    """Half-open bands, with a closed upper edge for the final band only."""
    if not isfinite(width) or not 0 < width <= 1:
        raise ValueError("bucket_size must be finite and greater than zero, up to one")
    if not 0 <= probability <= 1:
        raise ValueError("probability must be in [0, 1]")
    step = Decimal(str(width))
    p = Decimal(str(probability))
    # Decimal representations preserve exact boundaries such as 0.7 / 0.1.
    # Use integer ratios for the index, including very narrow valid widths.
    pn, pd = p.as_integer_ratio()
    wn, wd = step.as_integer_ratio()
    index = min(pn * wd // (pd * wn), (wd - 1) // wn)
    return index * step, min(Decimal(1), (index + 1) * step)


def decimal_label(value: Decimal, minimum: int = 0) -> str:
    whole, _, digits = format(value, 'f').partition('.')
    fraction = digits.rstrip('0').ljust(minimum, '0')
    return f"{whole}.{fraction}" if fraction else whole
