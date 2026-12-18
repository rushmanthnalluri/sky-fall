"""Render Skyfall's vector mark and brand exports. Requires the desktop extra and Segoe UI."""

import shutil
import struct
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "src/skyfall/desktop"
SITE = ROOT / "docs"


def canvas(width, height):
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    return image


def word(painter, text, color, x, y, size):
    font = QFont("Segoe UI")
    font.setWeight(QFont.Weight.Bold)
    font.setPixelSize(size)
    font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, -size * 0.035)
    painter.setFont(font)
    painter.setPen(QColor(color))
    painter.drawText(x, y, text)


def export():
    mark = QSvgRenderer(str(UI / "mark.svg"))
    landscape = QSvgRenderer(str(UI / "horizon.svg"))
    for target in [SITE / "favicon.svg", ROOT / "clients/linux/packaging/skyfall.svg"]:
        shutil.copyfile(UI / "mark.svg", target)
    # The site stretches just the ridges. Stars have a separate,
    # undistorted viewBox so they remain round on a tall mobile hero.
    art = (UI / "horizon.svg").read_text()
    start = art.index('<g fill="white">')
    end = art.index('<path fill="#7694e2"')
    (SITE / "assets/horizon.svg").write_text(art[:start] + art[end:], newline="\n")
    stars = art[: art.index('<rect width="900"')] + art[start:end] + "</svg>\n"
    stars = stars.replace('preserveAspectRatio="none"', 'preserveAspectRatio="xMidYMid meet"')
    (SITE / "assets/stars.svg").write_text(stars, newline="\n")
    for mode, color in [("light", "#142448"), ("dark", "#f3f7ff")]:
        logo = canvas(740, 196)
        painter = QPainter(logo)
        mark.render(painter, QRectF(0, 8, 180, 180))
        word(painter, "Skyfall", color, 213, 147, 158)
        painter.end()
        name = f"skyfall-logo-{mode}.png"
        if not logo.save(str(ROOT / "assets" / name)):
            raise OSError(name)
        shutil.copyfile(ROOT / "assets" / name, SITE / "assets" / name)

    image = canvas(1200, 630)
    painter = QPainter(image)
    painter.fillRect(image.rect(), QColor("#102555"))
    landscape.render(painter, QRectF(0, 0, 1200, 630))
    mark.render(painter, QRectF(78, 78, 88, 88))
    word(painter, "Skyfall", "white", 186, 146, 74)
    word(painter, "Speak a task.", "white", 75, 302, 84)
    word(painter, "See the plan.", "white", 75, 396, 84)
    painter.end()
    if not image.save(str(SITE / "og.png")):
        raise OSError("og.png")

    # The modern icns chunks contain complete PNGs with a big-endian chunk length.
    data = bytearray()
    for tag, size in [
        (b"icp4", 16),
        (b"icp5", 32),
        (b"icp6", 64),
        (b"ic07", 128),
        (b"ic08", 256),
        (b"ic09", 512),
        (b"ic10", 1024),
    ]:
        image = canvas(size, size)
        painter = QPainter(image)
        margin = size * 0.09375
        mark.render(painter, QRectF(margin, margin, size - 2 * margin, size - 2 * margin))
        painter.end()
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        if not image.save(buf, "PNG"):
            raise OSError("icon")
        data += tag + struct.pack(">I", 8 + buf.size()) + bytes(buf.data())
    (ROOT / "app/Resources/AppIcon.icns").write_bytes(b"icns" + struct.pack(">I", 8 + len(data)) + data)


def main() -> None:
    app = QGuiApplication([])
    export()
    app.processEvents()


if __name__ == "__main__":
    main()
