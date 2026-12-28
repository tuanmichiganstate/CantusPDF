"""Render the shared Cantus SVG and package the macOS Dock icon."""
from pathlib import Path
import subprocess
import tempfile

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer


ASSETS = Path(__file__).resolve().parents[1] / 'assets'


def render_icons(sizes):
    """Rasterize once at 2×, preserving SVG gradients, shadows and transparent corners."""
    svg = QSvgRenderer(str(ASSETS / 'icon.svg'))
    if not svg.isValid():
        raise ValueError('Invalid Cantus PDF icon')
    master = QImage(2048, 2048, QImage.Format.Format_ARGB32_Premultiplied)
    master.fill(0)
    with QPainter(master) as painter:
        svg.render(painter)

    images = {}
    for size in sizes:
        icon = master.scaled(size, size, Qt.AspectRatioMode.IgnoreAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
        buffer = QBuffer()
        if not buffer.open(QIODevice.OpenModeFlag.WriteOnly) or not icon.save(buffer, 'PNG'):
            raise OSError(f'Could not encode {size}px icon')
        images[size] = bytes(buffer.data())
    return images


def build_icon():
    sizes = (16, 32, 128, 256, 512)
    images = render_icons({size * scale for size in sizes for scale in (1, 2)})
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / 'CantusPDF.iconset'
        iconset.mkdir()
        for size in sizes:
            for scale, suffix in ((1, ''), (2, '@2x')):
                name = f'icon_{size}x{size}{suffix}.png'
                (iconset / name).write_bytes(images[size * scale])
        subprocess.run(['iconutil', '-c', 'icns', str(iconset), '-o',
                        str(ASSETS / 'CantusPDF.icns')], check=True)
    (ASSETS / 'icon.png').write_bytes(images[1024])


if __name__ == '__main__':
    build_icon()
