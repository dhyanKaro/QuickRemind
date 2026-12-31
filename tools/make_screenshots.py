"""Regenerate the README screenshots from the real UI using temporary sample data.

Run from the repository root:

    .\\.venv\\Scripts\\python.exe tools\\make_screenshots.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime
from importlib.machinery import SourceFileLoader
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import (  # noqa: E402
    QColor,
    QFontDatabase,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
)
from PySide6.QtWidgets import QApplication  # noqa: E402

import core  # noqa: E402

app = SourceFileLoader("quickremind_app", str(ROOT / "app.pyw")).load_module()

OUT_DIR = ROOT / "docs" / "screenshots"
FIXED_NOW = datetime(2026, 12, 31, 8, 15, 0)


class FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):  # noqa: ARG003 - matches datetime.now signature
        return FIXED_NOW


def _gradient_canvas(width: int, height: int) -> QImage:
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    gradient = QLinearGradient(0, 0, width, height)
    gradient.setColorAt(0.0, QColor("#E8F0FB"))
    gradient.setColorAt(0.55, QColor("#EDF3FB"))
    gradient.setColorAt(1.0, QColor("#E6EDF6"))
    painter.fillRect(image.rect(), gradient)
    painter.end()
    return image


def _save_capture(path: Path) -> None:
    qr.show_capture()
    QApplication.processEvents()
    win = qr.capture_window
    assert win is not None
    win.resize(906, win.sizeHint().height())
    win.input.setPlainText("Dentist appointment next Saturday at 3pm")
    QApplication.processEvents()
    win.resize(906, win.sizeHint().height())
    QApplication.processEvents()

    shot = win.grab().toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    pad_x, pad_y = 48, 48
    canvas = _gradient_canvas(shot.width() + pad_x * 2, shot.height() + pad_y * 2)
    painter = QPainter(canvas)
    painter.drawImage(pad_x, pad_y, shot)
    painter.end()
    canvas.save(str(path))
    qr.hide_capture()
    QApplication.processEvents()


def _rounded_mask(width: int, height: int, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, width, height), radius, radius)
    return path


def _save_list(path: Path) -> None:
    qr.show_list_window()
    QApplication.processEvents()
    win = qr.list_window
    assert win is not None
    win.resize(1204, 690)
    QApplication.processEvents()
    qr.refresh_list_window()
    QApplication.processEvents()

    shot_image = win.grab().toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    pad = 32
    width, height = shot_image.width(), shot_image.height()
    canvas = _gradient_canvas(width + pad * 2, height + pad * 2)
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    # Soft contact shadow behind the window rectangle.
    for spread in range(22, 0, -1):
        alpha = int(52 * (1.0 - spread / 23.0) ** 2)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(20, 36, 58, alpha))
        painter.drawRoundedRect(
            QRectF(pad - spread * 0.55, pad - spread * 0.2 + 8, width + spread * 1.1, height + spread * 1.0),
            14 + spread * 0.35,
            14 + spread * 0.35,
        )

    radius = 11.0
    painter.setClipPath(_rounded_mask(width, height, radius).translated(pad, pad))
    painter.drawImage(pad, pad, shot_image)
    painter.setClipping(False)
    painter.setPen(QColor(210, 220, 234, 170))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(QRectF(pad + 0.5, pad + 0.5, width - 1, height - 1), radius, radius)
    painter.end()
    canvas.save(str(path))
    win.hide()
    QApplication.processEvents()


def main() -> None:
    global qr
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="quickremind-shots-") as temp:
        temp_dir = Path(temp)
        store = core.ReminderStore(temp_dir / "screenshots.sqlite3", auto_backup=False)
        for text in (
            "Pay electricity bill",
            "Call the dentist",
            "Renew passport tomorrow at 10am",
            "Dinner with Sam",
            "Review this document every Monday at 10am",
            "Gift ideas: ceramic mug, board game",
        ):
            if text == "Pay electricity bill":
                store.add(text, due=FixedDateTime(2026, 12, 31, 0, 53, 0), now=FIXED_NOW)
            elif text == "Call the dentist":
                store.add(text, due=FixedDateTime(2026, 12, 31, 9, 0, 0), now=FIXED_NOW)
            elif text == "Dinner with Sam":
                store.add(text, due=FixedDateTime(2027, 1, 3, 18, 30, 0), now=FIXED_NOW)
            else:
                store.add_parsed(core.parse_entry(text, now=FIXED_NOW), now=FIXED_NOW)

        original_datetime = app.datetime
        app.datetime = FixedDateTime
        original_focus = app.force_foreground_hwnd
        app.force_foreground_hwnd = lambda _hwnd: None
        qapp = QApplication.instance() or QApplication(sys.argv)
        # The offscreen platform does not discover system fonts automatically.
        fonts_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        for font_name in (
            "SegUIVar.ttf",
            "segoeui.ttf",
            "segoeuib.ttf",
            "segoeuisl.ttf",
            "segoeuil.ttf",
            "segoeuiz.ttf",
            "segoeuii.ttf",
            "seguisym.ttf",
        ):
            font_path = fonts_dir / font_name
            if font_path.exists():
                QFontDatabase.addApplicationFont(str(font_path))
        qapp.setStyle("Fusion")
        app.apply_theme_to_app(qapp, "light")
        qr = app.QuickRemindApp(
            store=store,
            start_services=False,
            list_window_state_path=temp_dir / "list_window_state.json",
        )
        try:
            _save_capture(OUT_DIR / "quick-capture.png")
            _save_list(OUT_DIR / "reminder-list.png")
        finally:
            qr.shutdown()
            QApplication.processEvents()
            store.close()
            app.datetime = original_datetime
            app.force_foreground_hwnd = original_focus


if __name__ == "__main__":
    main()
