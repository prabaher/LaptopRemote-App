"""Generate a multi-resolution Windows .ico file from the approved logo."""

from __future__ import annotations

from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SRC_CANDIDATES = [
    ROOT / "brand_logo.png",
    ROOT / "logo.jpeg",
    ROOT / "static" / "logo.png",
]
OUT_ICO = ROOT / "laptop_remote.ico"
ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def generate_ico() -> Path:
    src = next((p for p in SRC_CANDIDATES if p.exists()), None)
    if src is None:
        raise FileNotFoundError("No logo source found for ICO generation")
    img = Image.open(src).convert("RGBA")
    if img.width < 256 or img.height < 256:
        img = img.resize((256, 256), Image.Resampling.LANCZOS)
    img.save(OUT_ICO, format="ICO", sizes=ICO_SIZES)
    print(f"Generated multi-resolution ICO from {src.name}: {OUT_ICO.name} ({len(ICO_SIZES)} sizes)")
    return OUT_ICO


if __name__ == "__main__":
    generate_ico()
