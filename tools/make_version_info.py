"""Generate a PyInstaller Windows version-resource file from ``VERSION``.

Usage::

    .\\.venv-build\\Scripts\\python.exe tools\\make_version_info.py build\\version_info.txt
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPANY = "QuickRemind contributors"
COPYRIGHT = "Copyright (c) 2026 QuickRemind contributors"


def version_parts(version: str) -> tuple[int, int, int, int]:
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version.strip())
    if not match:
        raise ValueError(f"VERSION must look like MAJOR.MINOR.PATCH, got {version!r}")
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)), 0)


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def build_version_info(version: str) -> str:
    parts = version_parts(version)
    file_version = ", ".join(str(p) for p in parts)
    label = version.strip()
    strings = [
        ("CompanyName", COMPANY),
        ("FileDescription", "QuickRemind"),
        ("FileVersion", label),
        ("InternalName", "QuickRemind"),
        ("LegalCopyright", COPYRIGHT),
        ("OriginalFilename", "QuickRemind.exe"),
        ("ProductName", "QuickRemind"),
        ("ProductVersion", label),
    ]
    string_lines = ",\n".join(
        f"          StringStruct('{key}', '{_escape(value)}')" for key, value in strings
    )
    return (
        "# UTF-8\n"
        "VSVersionInfo(\n"
        f"  ffi=FixedFileInfo(filevers=({file_version}), prodvers=({file_version}), "
        "mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),\n"
        "  kids=[\n"
        "    StringFileInfo([\n"
        "      StringTable('040904B0', [\n"
        f"{string_lines}\n"
        "      ])\n"
        "    ]),\n"
        "    VarFileInfo([VarStruct('Translation', [1033, 1200])])\n"
        "  ]\n"
        ")\n"
    )


def main() -> int:
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "build" / "version_info.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(build_version_info(version), encoding="utf-8")
    print(f"Wrote {target} for QuickRemind {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
