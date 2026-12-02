"""Create Windows icon and preserve installed dependency license texts."""
from __future__ import annotations

from importlib import metadata
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]


def icon():
    from PIL import Image, ImageDraw
    target = ROOT / "assets"
    target.mkdir(exist_ok=True)
    image = Image.new("RGBA", (256, 256), (15, 31, 52, 255))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((4, 4, 251, 251), radius=50, fill="#102f4f")
    for radius, width in ((90, 3), (71, 2), (48, 2)):
        draw.ellipse((128-radius,128-radius,128+radius,128+radius), outline="#496886", width=width)
    draw.line((128,30,128,226), fill="#2fa8c9", width=2)
    draw.line((30,128,226,128), fill="#2fa8c9", width=2)
    for x in (106, 150):
        draw.ellipse((x-7,53,x+7,67),fill="#ffca63")
        draw.line((128,128,x,60),fill="#ffca63",width=3)
    draw.arc((94,94,162,162),251,289,fill="#ffca63",width=4)
    image.save(target / "app.ico", sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])
    image.save(target / "app.png")


def notices():
    release = ROOT / "dist" / "PowerSpectrumAnalyzer"
    if not release.is_dir():
        raise SystemExit("Build the executable before collecting notices.")
    target = release / "third_party_licenses"
    target.mkdir(exist_ok=True)
    rows = ["# Included runtime dependencies", "", "License files are copied from the installed distributions.", ""]
    for name in ("numpy", "scipy", "mrcfile", "PySide6-Essentials", "shiboken6", "pyqtgraph", "matplotlib", "Pillow", "contourpy", "cycler", "fonttools", "kiwisolver", "packaging", "pyparsing", "python-dateutil", "tzdata", "six", "colorama", "pyinstaller", "pyinstaller-hooks-contrib"):
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        copied = []
        for entry in dist.files or []:
            parts = entry.parts
            base = entry.name.lower()
            if (base.startswith(("license", "licence", "copying", "copyright", "notice")) or ".dist-info/licenses/" in str(entry).replace("\\", "/")):
                source = Path(dist.locate_file(entry))
                if source.is_file():
                    dest = target / name / Path(*parts)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, dest)
                    copied.append(str(dest.relative_to(release)).replace("\\", "/"))
        declared = dist.metadata.get("License-Expression") or dist.metadata.get("License") or "see bundled files"
        rows.append(f"- {name} {dist.version}: {len(copied)} license/notice files; {declared.splitlines()[0]}")
    for source in Path(sys.base_prefix).glob("*LICENSE*"):
        if source.is_file():
            shutil.copy2(source, target / ("Python_" + source.name))
    for source in (ROOT / "assets" / "licenses").glob("*"):
        if source.is_file():
            shutil.copy2(source, target / source.name)
    rows.extend(["", "Qt libraries are dynamically linked in _internal/PySide6. This application uses PySide6 Essentials (LGPLv3/GPL/commercial options); the included license texts govern each component.",
                 "", "PyInstaller creates the executable using its bootloader exception. Python runtime licensing is in the Python distribution and accompanying runtime notices.", ""])
    (release / "THIRD_PARTY_NOTICES.md").write_text("\n".join(rows), encoding="utf-8")


if __name__ == "__main__":
    notices() if "--notices" in sys.argv else icon()
