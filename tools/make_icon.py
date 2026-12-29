"""Render ``assets/quickremind.ico`` from the app's clock icon drawing (build-time helper).

Run with the project virtualenv (needs PySide6)::

    .\\.venv\\Scripts\\python.exe tools\\make_icon.py

The icon uses the same blue clock artwork as the tray icon so the executable,
shortcuts, and tray all match. No Pillow dependency is needed: PNG frames are
packed directly into a multi-resolution ICO container.
"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QBuffer, QByteArray, QIODevice  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

DEFAULT_TARGET = ROOT / "assets" / "quickremind.ico"
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def _load_app_module():
    loader = importlib.machinery.SourceFileLoader("quickremind_app", str(ROOT / "app.pyw"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def _png_bytes(pixmap) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not pixmap.save(buffer, "PNG"):
        raise RuntimeError("Could not encode icon PNG")
    buffer.close()
    return bytes(data)


def build_ico(target: Path, sizes=SIZES) -> Path:
    app = _load_app_module()
    qapp = QGuiApplication.instance() or QGuiApplication([])
    images = []
    for size in sizes:
        pixmap = app.make_clock_pixmap(size, False)
        if pixmap.isNull():
            raise RuntimeError(f"Could not render icon at {size}px")
        images.append((size, _png_bytes(pixmap)))

    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = []
    payload = bytearray()
    for size, blob in images:
        dim = 0 if size >= 256 else size
        entries.append(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(blob), offset))
        payload.extend(blob)
        offset += len(blob)
    target.write_bytes(header + b"".join(entries) + bytes(payload))
    qapp.processEvents()
    return target


def main() -> int:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_TARGET
    out = build_ico(target)
    print(f"Wrote {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
