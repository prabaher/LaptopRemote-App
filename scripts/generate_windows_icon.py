"""Generate a multi-resolution Windows .ico file from the approved logo."""

from __future__ import annotations

from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SRC_LOGO = ROOT / "logo.jpeg"
OUT_ICO = ROOT / "laptop_remote.ico"
ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def generate_ico() -> Path:
    img = Image.open(SRC_LOGO).convert("RGBA")
    img.save(OUT_ICO, format="ICO", sizes=ICO_SIZES)
    print(f"Generated multi-resolution ICO: {OUT_ICO.name} ({len(ICO_SIZES)} sizes)")
    return OUT_ICO


if __name__ == "__main__":
    generate_ico()
