"""A lane's Y axis in CANoe's style: the signal name running up the left edge, ticks and numbers in the signal's colour,
value-table texts in place of numbers, and short minor ticks between the labelled ones."""

from __future__ import annotations

from collections.abc import Sequence

import pyqtgraph as pg
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPen
from PySide6.QtWidgets import QApplication

from can_toolbox.ui.axis_ticks import enum_ticks, label_stride, minor_ticks, number_ticks

# Width of the strip the vertical name runs in (text height plus a margin) and the room the tick marks and the
# gap before the labels take; the numbers or texts get the rest of the axis.
NAME_PAD_PX = 6
TICK_ROOM_PX = 14
MINOR_LENGTH_PX = 3
# A lane whose vertical name would be cut and has less than this much room for it writes it level, beside the axis.
LOW_ROOM_PX = 96
LABEL_MARGIN_PX = 4


class SignalAxis(pg.AxisItem):
    """The left axis of one lane (see the module docstring); ``configure`` says what it names and how it looks."""

    def __init__(self) -> None:
        super().__init__("left")
        self._parts: tuple[tuple[str, QColor], ...] = ()
        self._text_color = QColor()
        self._line_color = QColor()
        self._enum: tuple[dict[int, str], float, float] | None = None
        self._texts: dict[float, str] = {}
        self._minor: list[float] = []
        self._numbers: tuple[str, ...] = ()
        self._unit = ""
        self._major_step = 0.0
        self._numbers_at: list[QRectF] = []  # where the last layout put its numbers
        # Lanes are stacked edge to edge: a label never hangs into the lane above or below.
        self.setStyle(tickTextOffset=4, hideOverlappingLabels=True)

    # -- what the axis shows ----------------------------------------------------------

    def configure(self, parts: Sequence[tuple[str, str]], text_color: str, line_color: str,
                  enum: tuple[dict[int, str], float, float] | None, grid_color: str | None = None,
                  extremes: Sequence[float] = (), unit: str = "") -> None:
        """``parts``: (name, colour) of every signal of the lane; the numbers use ``text_color``, the axis line and
        the minor ticks ``line_color``; ``enum`` = (value table, scale, offset) when texts replace the numbers.
        ``grid_color`` colours the horizontal grid lines (else they follow the axis line); ``extremes`` are values
        the lane's numbers can reach, so the axis is wide enough for them."""
        self._unit = f"[{unit}]" if unit else ""
        self._numbers = tuple(f"{value:g}" for value in extremes)
        self._parts = tuple((text, QColor(color)) for text, color in parts)
        self._text_color, self._line_color = QColor(text_color), QColor(line_color)
        self._enum = enum if enum and enum[0] else None
        self._texts = {}
        if self._enum is not None:
            choices, scale, offset = self._enum
            self._texts = {round(raw * scale + offset, 9): str(text) for raw, text in choices.items()}
        self.setTextPen(self._text_color)
        self.setPen(QPen(self._line_color))
        if grid_color:
            self.setTickPen(QPen(QColor(grid_color)))
        else:
            self.setTickPen()
        self.update()

    @property
    def name_text(self) -> str:
        """The whole name strip: the names of the lane's signals joined by commas."""
        return ", ".join(text for text, _color in self._parts)

    @property
    def is_low(self) -> bool:
        """The vertical name would be cut and there is little room for it: it is written level instead."""
        room = self._room()
        return bool(self._parts) and room < LOW_ROOM_PX and self._elided(self.name_text) != self.name_text

    @property
    def name_shown(self) -> str:
        """The vertical name line elided to the lane's height; empty when the name is written level."""
        return "" if self.is_low else self._elided(self.name_text)

    @property
    def unit_shown(self) -> str:
        """The second line, ``[unit]``, of a one-signal lane; empty without a unit."""
        return "" if self.is_low else self._elided(self._unit)

    @property
    def horizontal_name(self) -> str:
        """What a low lane writes level beside its axis; empty otherwise."""
        return "".join(text for text, _color in self._level_runs())

    @property
    def name_rect(self) -> QRectF | None:
        """Where the level name is drawn, in the axis's coordinates; ``None`` when there is none."""
        runs = self._level_runs()
        if not runs:
            return None
        metrics = QFontMetrics(self._font())
        width = sum(metrics.horizontalAdvance(text) for text, _color in runs)
        bounds = self.mapRectFromParent(self.geometry())
        return QRectF(self._name_edge() - width, bounds.center().y() - metrics.height() / 2.0, width,
                      metrics.height())

    @property
    def number_rects(self) -> list[QRectF]:
        """Where the numbers (or value texts) of the last layout are."""
        return list(self._numbers_at)

    def _name_edge(self) -> float:
        """The right end of the level name: left of the numbers, or of the tick marks when there are none."""
        bounds = self.mapRectFromParent(self.geometry())
        left = min((rect.left() for rect in self._numbers_at), default=bounds.right() - TICK_ROOM_PX)
        return left - LABEL_MARGIN_PX

    def _level_runs(self) -> list[tuple[str, QColor]]:
        """The (text, colour) pieces of a low lane's name, elided to the room left of the numbers."""
        if not self.is_low:
            return []
        metrics = QFontMetrics(self._font())
        room = int(self._name_edge() - self.mapRectFromParent(self.geometry()).left()) - LABEL_MARGIN_PX
        runs = [(text if not number else ", " + text, color) for number, (text, color) in enumerate(self._parts)]
        if self._unit:
            runs.append((" " + self._unit, self._parts[0][1]))
        fitted: list[tuple[str, QColor]] = []
        for text, color in runs:
            if metrics.horizontalAdvance(text) > room:
                # Too little even for the ellipsis: leave it to the tooltip.
                if room >= metrics.horizontalAdvance("\u2026"):
                    fitted.append((metrics.elidedText(text, Qt.TextElideMode.ElideRight, room), color))
                break
            fitted.append((text, color))
            room -= metrics.horizontalAdvance(text)
        return fitted

    def _elided(self, text: str) -> str:
        return QFontMetrics(self._font()).elidedText(text, Qt.TextElideMode.ElideRight, self._room())

    @property
    def name_parts(self) -> tuple[tuple[str, QColor], ...]:
        return self._parts

    @property
    def text_color(self) -> QColor:
        return self._text_color

    @property
    def line_color(self) -> QColor:
        return self._line_color

    @property
    def is_enum(self) -> bool:
        return self._enum is not None

    @property
    def minor_values(self) -> list[float]:
        """The minor ticks of the last layout (empty for a value-table lane)."""
        return list(self._minor)

    def required_width(self) -> int:
        """The width this axis wants: the name strip, the tick marks and the widest value-table text or number."""
        metrics = QFontMetrics(self._font())
        texts = [*self._texts.values(), *self._numbers]
        widest = max((metrics.horizontalAdvance(text) for text in texts), default=0)
        return self._strip() + TICK_ROOM_PX + widest

    # -- layout ---------------------------------------------------------------------------

    def _font(self):
        font = self.style.get("tickFont")
        return font if font is not None else QApplication.font()

    def _strip(self) -> int:
        lines = 2 if self._unit else 1
        return lines * QFontMetrics(self._font()).height() + NAME_PAD_PX

    def _room(self) -> int:
        return max(int(self.geometry().height()) - 2 * NAME_PAD_PX, 0)

    def tickValues(self, minVal, maxVal, size):
        """Only the labelled (major) levels; the minor ticks are drawn by ``generateDrawSpecs``.

        A value-table lane puts its ticks on the table's values that are in view (thinned to the text height);
        with none in view the lane falls back to numbers. Numbers are thinned to the text height too, and a label
        that would stick out of the lane is left out: a low lane keeps few numbers, or none.
        """
        levels = super().tickValues(minVal, maxVal, size)[:1]
        self._major_step = float(levels[0][0] or 0.0) if levels else 0.0
        height = QFontMetrics(self._font()).height()
        if self._enum is not None and maxVal > minVal and size > 0:
            choices, scale, offset = self._enum
            shown = enum_ticks(choices, scale, offset, minVal, maxVal, size / (maxVal - minVal), height + 2)
            if shown:
                self._major_step = 0.0
                return [(1.0, [value for value, _text in shown])]
        if not levels or self._major_step <= 0 or maxVal <= minVal or size <= 0:
            return levels
        step, values = levels[0]
        stride = label_stride(step * size / (maxVal - minVal), height + 2)
        # The minor ticks split the labelled step, so they never land where a number was left out.
        self._major_step = step * stride
        return [(step * stride, number_ticks(values, step, minVal, maxVal, size, height + 2))]

    def tickStrings(self, values, scale, spacing):
        if self._texts:
            texts = [self._texts.get(round(float(value), 9)) for value in values]
            if values and all(text is not None for text in texts):
                room = max(int(self.width()) - self._strip() - TICK_ROOM_PX, 0)
                metrics = QFontMetrics(self._font())
                return [metrics.elidedText(text, Qt.TextElideMode.ElideRight, room) if room else text
                        for text in texts]
        return super().tickStrings(values, scale, spacing)

    def generateDrawSpecs(self, painter):
        specs = super().generateDrawSpecs(painter)
        self._minor = []
        self._numbers_at = []
        if specs is None:
            return specs
        axis_spec, ticks, texts = specs
        self._numbers_at = [QRectF(rect) for rect, _flags, _text in texts]
        if self._enum is not None or self.range[1] <= self.range[0]:
            return specs
        step = self._major_step  # the spacing the numbers of this very layout used
        if step <= 0:
            return specs
        self._minor = [float(value) for value in minor_ticks(self.range[0], self.range[1], step)]
        bounds = self.mapRectFromParent(self.geometry())
        scale = -bounds.height() / (self.range[1] - self.range[0])
        offset = self.range[0] * scale - bounds.height()
        pen = QPen(self._line_color)
        right = bounds.right()
        extra = [(pen, QPointF(right, value * scale - offset), QPointF(right - MINOR_LENGTH_PX, value * scale - offset))
                 for value in self._minor]
        return axis_spec, [*ticks, *extra], texts

    # -- drawing --------------------------------------------------------------------------

    def paint(self, painter, option, widget=None) -> None:
        super().paint(painter, option, widget)
        text = self.name_shown  # empty for a low lane, which writes its name level
        if not text:
            self._paint_level_name(painter)
            return
        painter.save()
        font = self._font()
        painter.setFont(font)
        metrics = QFontMetrics(font)
        rect = self.mapRectFromParent(self.geometry())
        # Run the text up the left edge: rotate −90° about the strip's bottom-left, so it reads from the bottom.
        painter.translate(rect.left(), rect.bottom() - NAME_PAD_PX)
        painter.rotate(-90)
        x = max((self._room() - metrics.horizontalAdvance(text)) / 2.0, 0.0)
        baseline = metrics.ascent() + 1
        colors = self._char_colors()
        start = 0
        while start < len(text):
            color = colors[min(start, len(colors) - 1)]
            stop = start + 1
            while stop < len(text) and colors[min(stop, len(colors) - 1)] == color:
                stop += 1
            run = text[start:stop]
            painter.setPen(color)
            painter.drawText(QPointF(x, baseline), run)
            x += metrics.horizontalAdvance(run)
            start = stop
        unit = self.unit_shown
        if unit:
            painter.setPen(colors[0])
            x = max((self._room() - metrics.horizontalAdvance(unit)) / 2.0, 0.0)
            painter.drawText(QPointF(x, baseline + metrics.height()), unit)
        painter.restore()

    def _paint_level_name(self, painter) -> None:
        rect = self.name_rect
        if rect is None:
            return
        painter.save()
        painter.setFont(self._font())
        metrics = QFontMetrics(self._font())
        x = rect.left()
        for text, color in self._level_runs():
            painter.setPen(color)
            painter.drawText(QPointF(x, rect.top() + metrics.ascent()), text)
            x += metrics.horizontalAdvance(text)
        painter.restore()

    def _char_colors(self) -> list[QColor]:
        """The colour of every character of the full name (a separator takes the colour before it)."""
        colors: list[QColor] = []
        for number, (text, color) in enumerate(self._parts):
            colors.extend([color] * len(text))
            if number < len(self._parts) - 1:
                colors.extend([color] * 2)
        return colors
