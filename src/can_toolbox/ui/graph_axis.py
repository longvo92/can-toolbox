"""A lane's Y axis in CANoe's style: the signal name running up the left edge, ticks and numbers in the signal's colour,
value-table texts in place of numbers, and short minor ticks between the labelled ones."""

from __future__ import annotations

from collections.abc import Sequence

import pyqtgraph as pg
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPen
from PySide6.QtWidgets import QApplication, QGraphicsItem

from can_toolbox.ui.axis_ticks import enum_ticks, label_stride, minor_ticks, number_ticks

# Width of the strip the vertical name runs in (text height plus a margin) and the room the tick marks and the
# gap before the labels take; the numbers or texts get the rest of the axis.
NAME_PAD_PX = 6
TICK_ROOM_PX = 14
MINOR_LENGTH_PX = 3
# A lane whose vertical name would be cut and has less than this much room for it names itself across the top.
LOW_ROOM_PX = 96
LABEL_MARGIN_PX = 4


class LaneName(QGraphicsItem):
    """The name of a low lane, written across the top left of its plot, never over the axis or another lane."""

    def __init__(self, parent: QGraphicsItem) -> None:
        super().__init__(parent)
        self._runs: list[tuple[str, QColor]] = []
        self._font = None
        self._backdrop = QColor()
        self._size = (0.0, 0.0)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setZValue(1e6)
        self.setPos(LABEL_MARGIN_PX, 0)

    @property
    def text(self) -> str:
        return "".join(text for text, _color in self._runs)

    def show_runs(self, runs: list[tuple[str, QColor]], font, backdrop: QColor) -> None:
        self.prepareGeometryChange()
        self._runs, self._font, self._backdrop = runs, font, backdrop
        metrics = QFontMetrics(font)
        self._size = (sum(metrics.horizontalAdvance(text) for text, _color in runs), float(metrics.height()))
        self.update()

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, *self._size)

    def paint(self, painter, option, widget=None) -> None:
        if not self._runs:
            return
        painter.fillRect(self.boundingRect(), self._backdrop)
        painter.setFont(self._font)
        metrics = QFontMetrics(self._font)
        x = 0.0
        for text, color in self._runs:
            painter.setPen(color)
            painter.drawText(QPointF(x, metrics.ascent()), text)
            x += metrics.horizontalAdvance(text)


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
        self._backdrop = QColor()
        self.name_item: LaneName | None = None
        # Lanes are stacked edge to edge: a label never hangs into the lane above or below.
        self.setStyle(tickTextOffset=4, hideOverlappingLabels=True)

    # -- what the axis shows ----------------------------------------------------------

    def configure(self, parts: Sequence[tuple[str, str]], text_color: str, line_color: str,
                  enum: tuple[dict[int, str], float, float] | None, grid_color: str | None = None,
                  extremes: Sequence[float] = (), unit: str = "", backdrop: str | None = None) -> None:
        """``parts``: (name, colour) of every signal of the lane; the numbers use ``text_color``, the axis line and
        the minor ticks ``line_color``; ``enum`` = (value table, scale, offset) when texts replace the numbers.
        ``grid_color`` colours the horizontal grid lines (else they follow the axis line); ``extremes`` are values
        the lane's numbers can reach, so the axis is wide enough for them; ``backdrop`` is the plot's background,
        painted behind the name of a low lane."""
        self._backdrop = QColor(backdrop) if backdrop else QColor()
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
        self._place_name()
        self.update()

    @property
    def name_text(self) -> str:
        """The whole name strip: the names of the lane's signals joined by commas."""
        return ", ".join(text for text, _color in self._parts)

    @property
    def is_low(self) -> bool:
        """The vertical name would be cut and there is little room for it: it goes across the top instead."""
        room = self._room()
        return bool(self._parts) and room < LOW_ROOM_PX and self._elided(self.name_text) != self.name_text

    @property
    def name_shown(self) -> str:
        """The vertical name line elided to the lane's height; empty when the name goes across the top."""
        return "" if self.is_low else self._elided(self.name_text)

    @property
    def unit_shown(self) -> str:
        """The second line, ``[unit]``, of a one-signal lane; empty without a unit."""
        return "" if self.is_low else self._elided(self._unit)

    @property
    def horizontal_name(self) -> str:
        """What a low lane writes across the top left of its plot; empty otherwise."""
        item = self.name_item
        return item.text if item is not None and item.isVisible() else ""

    def linkToView(self, view) -> None:
        super().linkToView(view)
        view.sigResized.connect(self._place_name)

    def resizeEvent(self, ev=None) -> None:
        super().resizeEvent(ev)
        self._place_name()

    def _place_name(self, *_args) -> None:
        # The base class resizes itself while it is still being built.
        view = self.linkedView() if hasattr(self, "name_item") and hasattr(self, "_linkedView") else None
        if view is None:
            return
        if not self.is_low:
            if self.name_item is not None:
                self.name_item.hide()
            return
        if self.name_item is None:
            self.name_item = LaneName(view)
        font = self._font()
        metrics = QFontMetrics(font)
        room = max(int(view.width()) - 2 * LABEL_MARGIN_PX, 0)
        runs: list[tuple[str, QColor]] = []
        for number, (text, color) in enumerate(self._parts):
            runs.append((text if not number else ", " + text, color))
        if self._unit:
            runs.append((" " + self._unit, self._parts[0][1]))
        fitted: list[tuple[str, QColor]] = []
        for text, color in runs:
            if metrics.horizontalAdvance(text) > room:
                text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, room)
                fitted.append((text, color))
                break
            fitted.append((text, color))
            room -= metrics.horizontalAdvance(text)
        self.name_item.show_runs(fitted, font, self._backdrop)
        self.name_item.show()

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
        if specs is None:
            return specs
        axis_spec, ticks, texts = specs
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
        text = self.name_shown  # empty for a low lane: LaneName draws it
        if not text:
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

    def _char_colors(self) -> list[QColor]:
        """The colour of every character of the full name (a separator takes the colour before it)."""
        colors: list[QColor] = []
        for number, (text, color) in enumerate(self._parts):
            colors.extend([color] * len(text))
            if number < len(self._parts) - 1:
                colors.extend([color] * 2)
        return colors
