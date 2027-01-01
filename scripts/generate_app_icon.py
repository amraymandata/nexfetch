"""Generate branded multi-resolution NexFetch icons for desktop, in-app UI, and Web."""

import shutil
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
SOURCE_LOGO = Path(
    r"C:/Users/amray/.gemini/antigravity/brain/fb3cd36d-ef07-40c5-b844-546e2610f36d/"
    r".user_uploaded/media_1798812860082_213c551e.png"
)
BRANDING_DIR = REPO_ROOT / "frontend" / "assets" / "branding"
MASTER_LOGO_PATH = BRANDING_DIR / "nexfetch_logo_master.png"
APP_LOGO_PATH = BRANDING_DIR / "nexfetch_logo.png"
WIN_ICON_PATH = REPO_ROOT / "frontend" / "windows" / "runner" / "resources" / "app_icon.ico"
WEB_FAVICON_PATH = REPO_ROOT / "frontend" / "web" / "favicon.png"
WEB_ICONS_DIR = REPO_ROOT / "frontend" / "web" / "icons"

DARK_BG = (13, 14, 18, 255)  # #0D0E12


def crop_to_content_square(img: Image.Image, alpha_threshold: int = 16, pad_ratio: float = 0.015) -> Image.Image:
    """Crop transparent outer margin around the icon into a centered square RGBA image."""
    rgba = img.convert("RGBA")
    alpha = rgba.getchannel("A")
    mask = alpha.point(lambda p: 255 if p > alpha_threshold else 0)
    bbox = mask.getbbox()
    if bbox is None:
        return rgba

    left, top, right, bottom = bbox
    content_w = right - left
    content_h = bottom - top
    side = max(content_w, content_h)
    pad = max(2, int(round(side * pad_ratio)))
    canvas_side = side + pad * 2

    canvas = Image.new("RGBA", (canvas_side, canvas_side), (0, 0, 0, 0))
    crop = rgba.crop(bbox)
    paste_x = (canvas_side - content_w) // 2
    paste_y = (canvas_side - content_h) // 2
    canvas.alpha_composite(crop, (paste_x, paste_y))
    return canvas


def main() -> None:
    BRANDING_DIR.mkdir(parents=True, exist_ok=True)
    if SOURCE_LOGO.is_file():
        shutil.copy2(SOURCE_LOGO, MASTER_LOGO_PATH)
        print(f"Copied master logo to {MASTER_LOGO_PATH}")
    elif not MASTER_LOGO_PATH.is_file():
        raise FileNotFoundError(f"Missing master logo source at {SOURCE_LOGO}")

    master_raw = Image.open(MASTER_LOGO_PATH)
    master = crop_to_content_square(master_raw)

    master.resize((256, 256), Image.Resampling.LANCZOS).save(APP_LOGO_PATH, format="PNG")
    print(f"Wrote {APP_LOGO_PATH}")

    WIN_ICON_PATH.parent.mkdir(parents=True, exist_ok=True)
    ico_sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    master.save(WIN_ICON_PATH, format="ICO", sizes=ico_sizes)
    print(f"Wrote {WIN_ICON_PATH}")

    WEB_FAVICON_PATH.parent.mkdir(parents=True, exist_ok=True)
    master.resize((64, 64), Image.Resampling.LANCZOS).save(WEB_FAVICON_PATH, format="PNG")
    print(f"Wrote {WEB_FAVICON_PATH}")

    WEB_ICONS_DIR.mkdir(parents=True, exist_ok=True)
    for px in (192, 512):
        out = WEB_ICONS_DIR / f"Icon-{px}.png"
        master.resize((px, px), Image.Resampling.LANCZOS).save(out, format="PNG")
        print(f"Wrote {out}")
        maskable = WEB_ICONS_DIR / f"Icon-maskable-{px}.png"
        bg = Image.new("RGBA", (px, px), DARK_BG)
        fg = master.resize((int(px * 0.80), int(px * 0.80)), Image.Resampling.LANCZOS)
        offset = ((px - fg.width) // 2, (px - fg.height) // 2)
        bg.alpha_composite(fg, offset)
        bg.save(maskable, format="PNG")
        print(f"Wrote {maskable}")


if __name__ == "__main__":
    main()
