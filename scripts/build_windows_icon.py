"""Create a multi-resolution Windows icon from the maintained SVG, without Pillow."""
from pathlib import Path
import struct

if __package__:
    from .build_icon import render_icons
else:
    from build_icon import render_icons


def build_icon():
    root = Path(__file__).resolve().parents[1]
    sizes = (16, 32, 48, 64, 128, 256)
    images = render_icons(sizes)
    header = bytearray(struct.pack('<HHH', 0, 1, len(sizes)))
    offset = 6 + 16 * len(sizes)
    for size in sizes:
        data = images[size]
        header.extend(struct.pack('<BBBBHHII', size % 256, size % 256, 0, 0,
                                  1, 32, len(data), offset))
        offset += len(data)
    output = root / 'build/windows/CantusPDF.ico'
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(bytes(header) + b''.join(images[size] for size in sizes))


if __name__ == '__main__':
    build_icon()
