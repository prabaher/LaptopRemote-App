"""Generate Android adaptive launcher icons, legacy mipmaps, and splash screens."""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
RES_DIR = ROOT / "android" / "app" / "src" / "main" / "res"
ICON_SRC = ROOT / "logo.jpeg"
BANNER_SRC = ROOT / "s.jpeg"

MIPMAP_ICON_SIZES = {
    "mdpi": 48,
    "hdpi": 72,
    "xhdpi": 96,
    "xxhdpi": 144,
    "xxxhdpi": 192,
}

MIPMAP_FOREGROUND_SIZES = {
    "mdpi": 108,
    "hdpi": 162,
    "xhdpi": 216,
    "xxhdpi": 324,
    "xxxhdpi": 432,
}

SPLASH_SIZES = {
    "drawable": (1080, 1920),
    "drawable-port-mdpi": (320, 480),
    "drawable-port-hdpi": (480, 800),
    "drawable-port-xhdpi": (720, 1280),
    "drawable-port-xxhdpi": (960, 1600),
    "drawable-port-xxxhdpi": (1280, 1920),
    "drawable-land-mdpi": (480, 320),
    "drawable-land-hdpi": (800, 480),
    "drawable-land-xhdpi": (1280, 720),
    "drawable-land-xxhdpi": (1600, 960),
    "drawable-land-xxxhdpi": (1920, 1280),
}


def _edge_color(img: Image.Image) -> tuple[int, int, int]:
    rgb = img.convert("RGB")
    px = rgb.getpixel((4, 4))
    return (int(px[0]), int(px[1]), int(px[2]))


def _hex_color(rgb: tuple[int, int, int]) -> str:
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


def generate_icons() -> str:
    icon = Image.open(ICON_SRC).convert("RGBA")
    bg_rgb = (0, 0, 0)
    bg_hex = "#000000"

    bg_xml = RES_DIR / "values" / "ic_launcher_background.xml"
    bg_xml.write_text(
        f'<?xml version="1.0" encoding="utf-8"?>\n<resources>\n    <color name="ic_launcher_background">{bg_hex}</color>\n</resources>\n',
        encoding="utf-8",
    )

    for density, size in MIPMAP_FOREGROUND_SIZES.items():
        canvas = Image.new("RGBA", (size, size), (*bg_rgb, 0))
        safe_size = int(round(size * 0.66))
        resized = icon.resize((safe_size, safe_size), Image.Resampling.LANCZOS)
        offset = (size - safe_size) // 2
        canvas.paste(resized, (offset, offset), resized)
        out_path = RES_DIR / f"mipmap-{density}" / "ic_launcher_foreground.png"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(out_path, format="PNG")

    for density, size in MIPMAP_ICON_SIZES.items():
        square = Image.new("RGBA", (size, size), (*bg_rgb, 255))
        pad_size = int(round(size * 0.84))
        fg = icon.resize((pad_size, pad_size), Image.Resampling.LANCZOS)
        offset = (size - pad_size) // 2
        square.paste(fg, (offset, offset), fg)
        square.save(RES_DIR / f"mipmap-{density}" / "ic_launcher.png", format="PNG")

        mask = Image.new("L", (size, size), 0)
        draw = ImageDraw.Draw(mask)
        draw.ellipse((0, 0, size - 1, size - 1), fill=255)
        round_icon = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        round_icon.paste(square, (0, 0), mask)
        round_icon.save(RES_DIR / f"mipmap-{density}" / "ic_launcher_round.png", format="PNG")

    return bg_hex


def generate_splashes() -> None:
    raw_banner = Image.open(BANNER_SRC).convert("RGBA")
    mask = raw_banner.convert("RGB").point(lambda v: 255 if v > 15 else 0).convert("L")
    bbox = mask.getbbox()
    banner = raw_banner.crop(bbox) if bbox else raw_banner
    src_w, src_h = banner.size
    bg_rgb = (0, 0, 0)

    # Android 12+ SplashScreen animated icon (centered inside circular safe zone, maximized & aspect preserved)
    icon_canvas = Image.new("RGBA", (512, 512), (0, 0, 0, 0))
    safe_limit = int(round(512 * 0.72))
    icon_scale = min(safe_limit / src_w, safe_limit / src_h)
    icon_w = max(1, int(round(src_w * icon_scale)))
    icon_h = max(1, int(round(src_h * icon_scale)))
    safe_icon = banner.resize((icon_w, icon_h), Image.Resampling.LANCZOS)
    icon_canvas.paste(safe_icon, ((512 - icon_w) // 2, (512 - icon_h) // 2), safe_icon)
    splash_icon_path = RES_DIR / "drawable-nodpi" / "splash_icon.png"
    splash_icon_path.parent.mkdir(parents=True, exist_ok=True)
    icon_canvas.save(splash_icon_path, format="PNG")

    for folder, (w, h) in SPLASH_SIZES.items():
        canvas = Image.new("RGB", (w, h), bg_rgb)
        max_w = int(round(w * (0.88 if w < h else 0.72)))
        max_h = int(round(h * (0.72 if w < h else 0.85)))
        scale = min(max_w / src_w, max_h / src_h)
        target_w = max(1, int(round(src_w * scale)))
        target_h = max(1, int(round(src_h * scale)))
        resized = banner.resize((target_w, target_h), Image.Resampling.LANCZOS)
        x = (w - target_w) // 2
        y = (h - target_h) // 2
        canvas.paste(resized, (x, y), resized)
        out_path = RES_DIR / folder / "splash.png"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(out_path, format="PNG")


if __name__ == "__main__":
    hex_col = generate_icons()
    generate_splashes()
    print(f"Generated adaptive icons (bg={hex_col}) and splash screens.")
