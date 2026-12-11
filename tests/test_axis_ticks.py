"""Minor ticks and value-table ticks of a lane's Y axis."""

from __future__ import annotations

import subprocess
import sys

import numpy as np
import pytest

from can_toolbox.ui.axis_ticks import enum_ticks, label_stride, minor_ticks, number_ticks


@pytest.mark.parametrize(
    ("low", "high", "step", "expected"),
    [
        (0, 3, 1, [0.2, 0.4, 0.6, 0.8, 1.2, 1.4, 1.6, 1.8, 2.2, 2.4, 2.6, 2.8]),
        (0, 4, 2, [0.5, 1.0, 1.5, 2.5, 3.0, 3.5]),
        (0, 10, 5, [1, 2, 3, 4, 6, 7, 8, 9]),
        (0, 1, 0.25, [0.05, 0.1, 0.15, 0.2, 0.3, 0.35, 0.4, 0.45, 0.55, 0.6, 0.65, 0.7, 0.8, 0.85, 0.9, 0.95]),
        (-2, 0, 1, [-1.8, -1.6, -1.4, -1.2, -0.8, -0.6, -0.4, -0.2]),
    ],
)
def test_minor_ticks_sit_between_the_majors(low, high, step, expected):
    got = minor_ticks(low, high, step)
    assert np.allclose(got, expected)
    majors = np.arange(np.floor(low / step), np.ceil(high / step) + 1) * step
    assert not np.isclose(got[:, None], majors[None, :]).any()  # a major is never repeated as a minor
    assert ((got > low) & (got < high)).all()


def test_minor_ticks_of_a_small_step_and_degenerate_input():
    assert np.allclose(minor_ticks(0.0, 0.002, 1e-3), [0.0002, 0.0004, 0.0006, 0.0008, 0.0012, 0.0014, 0.0016,
                                                         0.0018])
    assert len(minor_ticks(5, 5, 1)) == 0
    assert len(minor_ticks(0, 1, 0)) == 0
    assert len(minor_ticks(0, float("inf"), 1)) == 0
    assert np.allclose(minor_ticks(3, 0, 1), minor_ticks(0, 3, 1))  # a reversed range reads the same


def test_enum_ticks_use_the_physical_value_and_leave_out_what_is_outside():
    choices = {0: "Park", 1: "Reverse", 2: "Neutral", 3: "Drive"}
    shown = enum_ticks(choices, 2.0, 1.0, 0.0, 6.0, pixels_per_unit=50, min_spacing_px=10)
    assert shown == [(1.0, "Park"), (3.0, "Reverse"), (5.0, "Neutral")]  # 7.0 (Drive) is above the range


def test_enum_ticks_are_thinned_when_crowded_and_deterministic():
    choices = {value: f"V{value}" for value in range(10)}
    crowded = enum_ticks(choices, 1.0, 0.0, 0.0, 9.0, pixels_per_unit=5, min_spacing_px=12)
    assert [text for _value, text in crowded] == ["V0", "V3", "V6", "V9"]
    assert crowded == enum_ticks(dict(reversed(list(choices.items()))), 1.0, 0.0, 0.0, 9.0, 5, 12)
    roomy = enum_ticks(choices, 1.0, 0.0, 0.0, 9.0, pixels_per_unit=40, min_spacing_px=12)
    assert len(roomy) == 10


def test_enum_ticks_outside_the_view_give_nothing():
    assert enum_ticks({0: "A"}, 1.0, 0.0, 5.0, 9.0, 10, 5) == []
    assert enum_ticks({}, 1.0, 0.0, 0.0, 9.0, 10, 5) == []


def test_number_ticks_keep_every_label_when_there_is_room():
    assert number_ticks([0.0, 10.0, 20.0, 30.0], 10.0, -5.0, 35.0, 400.0, 16.0) == [0.0, 10.0, 20.0, 30.0]


def test_number_ticks_thin_to_the_text_height_on_multiples_of_a_wider_step():
    values = [float(value) for value in range(0, 101, 10)]
    kept = number_ticks(values, 10.0, -10.0, 110.0, 120.0, 16.0)  # 10 px per step, labels 16 px tall
    assert kept == [0.0, 20.0, 40.0, 60.0, 80.0, 100.0]
    assert label_stride(10.0, 16.0) == 2 and label_stride(3.0, 16.0) == 10 and label_stride(40.0, 16.0) == 1
    # Panning keeps the same labels (multiples of the wider step), so nothing flickers.
    assert number_ticks(values[1:], 10.0, 5.0, 125.0, 120.0, 16.0)[:2] == [20.0, 40.0]


def test_number_ticks_leave_out_labels_that_would_stick_out_of_the_lane():
    # 0 sits on the bottom edge: half of its label would hang into the lane below.
    assert number_ticks([0.0, 5.0, 10.0], 5.0, 0.0, 10.0, 40.0, 16.0) == [5.0]


def test_number_ticks_of_a_lane_lower_than_a_line_of_text_give_nothing():
    assert number_ticks([0.0, 1.0], 1.0, -0.5, 1.5, 10.0, 16.0) == []
    assert number_ticks([0.0], 1.0, 0.0, 0.0, 100.0, 16.0) == [0.0]  # an empty range is left alone


def test_the_module_loads_neither_qt_nor_pyqtgraph():
    code = ("import sys, can_toolbox.ui.axis_ticks; "
            "assert not any(name in sys.modules for name in ('PySide6', 'pyqtgraph'))")
    subprocess.run([sys.executable, "-c", code], check=True)
