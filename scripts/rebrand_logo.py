"""Export the supplied Laptop Remote logo asset for web and master branding."""

from __future__ import annotations

from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SRC_ICON = ROOT / "logo.jpeg"
OUT_BRAND_LOGO = ROOT / "brand_logo.png"
OUT_STATIC_LOGO = ROOT / "static" / "logo.png"


def export_logo() -> None:
    src = Image.open(SRC_ICON).convert("RGBA")
    src.save(OUT_BRAND_LOGO, format="PNG")
    web_logo = src.resize((192, 192), Image.Resampling.LANCZOS)
    web_logo.save(OUT_STATIC_LOGO, format="PNG")
    print(f"Saved logo to {OUT_BRAND_LOGO.name} and {OUT_STATIC_LOGO.relative_to(ROOT)}")


if __name__ == "__main__":
    export_logo()
