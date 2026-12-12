"""Where a lane's Y axis puts its minor ticks and its value-table texts (numpy only, no Qt)."""

from __future__ import annotations

import math

import numpy as np


def minor_ticks(low: float, high: float, major_step: float) -> np.ndarray:
    """Minor tick values strictly inside low..high, between the majors (multiples of major_step), majors left out.

    A major step whose leading digit is 2 splits into four intervals (0.5, 1 and 5 split into five), as CANoe's
    ruler does; any other step also splits into five.
    """
    if not (major_step > 0 and math.isfinite(major_step) and math.isfinite(low) and math.isfinite(high)):
        return np.zeros(0)
    if high < low:
        low, high = high, low
    mantissa = major_step / 10 ** math.floor(math.log10(major_step))
    parts = 4 if abs(mantissa - 2.0) < 1e-6 else 5
    step = major_step / parts
    first = math.ceil(low / step - 1e-9)
    last = math.floor(high / step + 1e-9)
    if last < first or last - first > 100_000:
        return np.zeros(0)
    index = np.arange(first, last + 1)
    values = index * step
    # A multiple of the major step is a major tick, not a minor one.
    keep = (index % parts) != 0
    values = values[keep]
    return values[(values > low) & (values < high)]


def enum_ticks(
    choices: dict[int, str],
    scale: float,
    offset: float,
    low: float,
    high: float,
    pixels_per_unit: float,
    min_spacing_px: float,
) -> list[tuple[float, str]]:
    """(physical value, text) of the value-table entries inside low..high, ascending, thinned so neighbours are
    at least min_spacing_px apart; deterministic for equal input."""
    if high < low:
        low, high = high, low
    entries = sorted(
        ((raw * scale + offset, str(text)) for raw, text in choices.items()),
        key=lambda item: (item[0], item[1]),
    )
    shown: list[tuple[float, str]] = []
    last: float | None = None
    for value, text in entries:
        if not low <= value <= high:
            continue
        if last is not None and (value - last) * pixels_per_unit < min_spacing_px:
            continue
        shown.append((value, text))
        last = value
    return shown


# Label strides tried in turn: the labelled step stays a round number (1, 2 or 5 times a power of ten of it).
_STRIDES = (1, 2, 5)


def label_stride(step_px: float, text_px: float) -> int:
    """How many major steps one label spans so neighbouring labels are at least ``text_px`` apart: 1, 2, 5, 10,
    20, ...; 1 when the step is not positive."""
    if not step_px > 0:
        return 1
    decade = 1
    while True:
        for stride in _STRIDES:
            if stride * decade * step_px >= text_px:
                return stride * decade
        decade *= 10


def number_ticks(values, step: float, low: float, high: float, size_px: float, text_px: float) -> list[float]:
    """The numeric major ticks of a lane ``size_px`` tall showing low..high that keep a label: multiples of
    ``label_stride`` steps (so panning keeps the same labels), each label at least half ``text_px`` inside the
    lane's ends. A lane lower than one line of text keeps none; an empty range is left alone."""
    values = [float(value) for value in values]
    if not high > low or not step > 0 or size_px <= 0:
        return values
    if size_px < text_px:
        return []
    per_unit = size_px / (high - low)
    stride = label_stride(step * per_unit, text_px)
    half = text_px / 2
    kept = []
    for value in values:
        pixel = (value - low) * per_unit
        if round(value / step) % stride == 0 and half <= pixel <= size_px - half:
            kept.append(value)
    return kept
