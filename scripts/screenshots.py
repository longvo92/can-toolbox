"""Regenerate the README screenshots of the log viewer from a synthetic drive.

    python scripts/screenshots.py [--out docs]
    python scripts/screenshots.py --sample examples/sample

Needs a real display (the default Qt platform plugin): the offscreen plugin has no fonts, so the text would be
boxes. The script uses its own settings file and a generated log and DBC, so the result does not depend on the
user's settings, recent files or logs, and a rerun gives the same pictures.
"""

from __future__ import annotations

import argparse
import math
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

IMAGE = (2160, 1640)  # pixels of the pictures in docs/
DURATION_S = 60.0
CYCLE_S = 12.0  # one pull-away-and-stop, repeated over the log
START = 1_700_000_000.0

DBC = """VERSION ""
NS_ :
BS_:
BU_: ECU Dash
BO_ 256 Engine: 8 ECU
 SG_ EngSpeed : 0|16@1+ (0.25,0) [0|8000] "rpm" Dash
 SG_ EngTemp : 16|8@1+ (1,-40) [-40|215] "degC" Dash
 SG_ Throttle : 24|8@1+ (0.4,0) [0|100] "%" Dash
BO_ 512 Vehicle: 8 ECU
 SG_ VehSpeed : 0|16@1+ (0.01,0) [0|250] "km/h" Dash
BO_ 768 Brake: 8 ECU
 SG_ BrakePressure : 0|8@1+ (0.5,0) [0|100] "bar" Dash
 SG_ BrakePedal : 8|1@1+ (1,0) [0|1] "" Dash
BO_ 1024 Gearbox: 8 ECU
 SG_ Gear : 0|4@1+ (1,0) [0|8] "" Dash
BO_ 1280 Body: 8 Dash
 SG_ DoorOpen : 0|1@1+ (1,0) [0|1] "" ECU
 SG_ Lights : 1|2@1+ (1,0) [0|3] "" ECU
BO_ 1536 Climate: 8 Dash
 SG_ CabinTemp : 0|8@1+ (0.5,-40) [-40|87] "degC" ECU
 SG_ FanSpeed : 8|8@1+ (1,0) [0|100] "%" ECU
VAL_ 1024 Gear 0 "N" 1 "1" 2 "2" 3 "3" 4 "4" 5 "5" 6 "6";
VAL_ 1280 DoorOpen 0 "Closed" 1 "Open";
VAL_ 1280 Lights 0 "Off" 1 "Parking" 2 "LowBeam" 3 "HighBeam";
"""


def drive(t: float) -> dict[str, float]:
    """A city drive: pull away, shift up, brake, stand still; repeated every ``CYCLE_S``."""
    elapsed, t = t, t % CYCLE_S
    speed = max(0.0, 60 * math.sin(min(t, 9.0) / 9.0 * math.pi / 1.15)) if t < 9 else max(0.0, 25 - (t - 9) * 8)
    gear = 0 if speed < 1 else min(6, 1 + int(speed // 12))
    braking = t > 8.2
    return {
        "EngSpeed": 900 + speed * 38 + 250 * math.sin(t * 5) * (speed > 1),
        "EngTemp": 82 + 6 * (1 - math.exp(-elapsed / 20)),
        "Throttle": 0.0 if braking else min(100.0, 8 + speed * 0.9),
        "VehSpeed": speed,
        "BrakePressure": 38.0 if braking else 0.0,
        "BrakePedal": 1.0 if braking else 0.0,
        "Gear": float(gear),
        "DoorOpen": float(elapsed < 0.5 or elapsed > DURATION_S - 1),
        "Lights": 2.0 if elapsed > 30 else 0.0,
        "CabinTemp": 22 + 9 * math.exp(-elapsed / 25),
        "FanSpeed": max(30.0, 80 - elapsed),
    }


def write_inputs(folder: Path) -> tuple[Path, Path]:
    import can
    import cantools

    dbc_path = folder / "vehicle.dbc"
    dbc_path.write_text(DBC, encoding="ascii")
    database = cantools.database.load_file(dbc_path)
    periods = {"Engine": 0.01, "Vehicle": 0.02, "Brake": 0.05, "Gearbox": 0.1, "Body": 0.1, "Climate": 0.5}
    channels = {"Body": 1, "Climate": 1}  # python-can counts from 0: the second CAN channel
    log_path = folder / "city_drive.blf"
    with can.BLFWriter(log_path) as writer:
        frames = []
        for name, period in periods.items():
            message = database.get_message_by_name(name)
            for i in range(int(DURATION_S / period)):
                t = i * period
                values = {s.name: drive(t)[s.name] for s in message.signals}
                data = message.encode(values, scaling=True, strict=False)
                frames.append((START + t, message.frame_id, data, channels.get(name, 0)))
        for stamp, frame_id, data, channel in sorted(frames):
            writer.on_message_received(can.Message(timestamp=stamp, arbitration_id=frame_id, data=data,
                                                   channel=channel, is_extended_id=False, is_rx=True))
    return log_path, dbc_path


def settle(app, window, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    quiet = 0
    while time.monotonic() < deadline and quiet < 5:
        app.processEvents()
        time.sleep(0.02)
        quiet = quiet + 1 if not window.is_busy() and not window.is_decoding() else 0


def fit_trace(app, window, height: int) -> None:
    """Give the Trace dock ``height`` (logical pixels); a dock keeps its size until the layout has settled."""
    from PySide6.QtCore import Qt

    for _ in range(6):
        window.resizeDocks([window.trace_dock], [height], Qt.Orientation.Vertical)
        settle(app, window)
        if abs(window.trace_dock.height() - height) <= 6:
            return


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "docs", help="folder for the PNG files")
    parser.add_argument("--size", help="window size WxH in logical pixels (default: the docs picture size)")
    parser.add_argument("--empty", action="store_true", help="open no log or DBC")
    parser.add_argument("--sample", type=Path, help="only write the sample log and DBC into this folder")
    args = parser.parse_args()
    if args.sample:
        args.sample.mkdir(parents=True, exist_ok=True)
        for path in write_inputs(args.sample):
            print("wrote", path)
        return 0
    size = tuple(int(part) for part in args.size.lower().split("x")) if args.size else None
    # Docs pictures: sharp text, the window sized to IMAGE in pixels. --size: exactly that many pixels.
    os.environ.setdefault("QT_SCALE_FACTOR", "1" if size else "2")
    suffix = f"_{args.size.lower()}" if size else ""
    if args.empty:
        suffix = "_empty" + suffix
    os.environ.setdefault("CAN_TOOLBOX_SAVE_PROMPT", "0")  # closing the window must not ask about the workspace
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        print("The offscreen platform has no fonts; unset QT_QPA_PLATFORM.", file=sys.stderr)
        return 2

    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtWidgets import QApplication

    from can_toolbox.canlog.refs import SignalRef
    from can_toolbox.ui.main_window import MainWindow
    from can_toolbox.ui.settings_dialog import THEME_KEY

    app = QApplication([])
    args.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as scratch:
        folder = Path(scratch)
        log_path, dbc_path = write_inputs(folder)
        for theme, name in (("light", "screenshot_logview.png"), ("dark", "screenshot_logview_dark.png")):
            settings = QSettings(str(folder / f"{theme}.ini"), QSettings.Format.IniFormat)
            settings.setValue(THEME_KEY, theme)
            window = MainWindow(settings, legacy=QSettings(str(folder / f"{theme}_legacy.ini"),
                                                           QSettings.Format.IniFormat))
            window.show()
            ratio = window.devicePixelRatioF()
            width, height = size or (round(IMAGE[0] / ratio), round(IMAGE[1] / ratio))
            window.resize(width, height)
            viewer = window
            if not args.empty:
                viewer.dbc_assignments = [(str(dbc_path), 0)]
                viewer.open_log(str(log_path))
            settle(app, viewer)
            for signal, message, key in (("EngSpeed", "Engine", 256), ("VehSpeed", "Vehicle", 512),
                                         ("BrakePressure", "Brake", 768)):
                if args.empty:
                    break
                viewer.plot_signal(SignalRef(1, key, message, signal), quiet=True)
                settle(app, viewer)
            fit_trace(app, window, round(height * 0.31))
            splitter = viewer.pages.current.splitter
            panel_width = round(splitter.width() * 0.34)  # wide enough for values with units
            splitter.setSizes([panel_width, splitter.width() - panel_width])
            settle(app, viewer)
            picture = window.grab()
            if size is None and (picture.width(), picture.height()) != IMAGE:
                picture = picture.scaled(*IMAGE, Qt.AspectRatioMode.IgnoreAspectRatio,
                                         Qt.TransformationMode.SmoothTransformation)
            target = args.out / name.replace(".png", f"{suffix}.png")
            picture.save(str(target))
            print("wrote", target)
            window.close()
            window.deleteLater()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
