"""Site-style rounded badge PNG renderer for WarEra T4/T5/T6 drop previews."""

from functools import lru_cache
from io import BytesIO
from pathlib import Path
import re
from typing import Dict, Optional, Tuple

from PIL import Image, ImageDraw

ICONS_DIR = Path(__file__).parent / "static" / "icons"
ALLOWED_TIERS = ("t4", "t5", "t6")
SLUG_RE = re.compile(r"^[a-zA-Z0-9_-]{1,32}$")

BADGE_SIZE = 256
CORNER_RADIUS = 24
BORDER_WIDTH = 6
PADDING_RATIO = 0.16

TIER_STYLES: Dict[str, Dict[str, object]] = {
    "t4": {
        "fill": (243, 232, 255, 255),     # soft purple tint
        "border": (168, 85, 247, 255),    # purple-500
        "label": "T4",
        "rarity_uk": "Епічний (Фіол)",
        "fallback_sprite": "sniper",
    },
    "t5": {
        "fill": (254, 243, 199, 255),     # soft amber/gold tint
        "border": (245, 158, 11, 255),    # amber-500
        "label": "T5",
        "rarity_uk": "Легендарний (Жовтий)",
        "fallback_sprite": "case_elite",
    },
    "t6": {
        "fill": (254, 226, 226, 255),     # soft rose/red tint
        "border": (239, 68, 68, 255),     # red-500
        "label": "T6",
        "rarity_uk": "Міфічний (Червоний)",
        "fallback_sprite": "case",
    },
}

ITEM_NAMES_UK: Dict[str, str] = {
    "helmet": "Шолом",
    "chest": "Броня",
    "pants": "Штани",
    "boots": "Чоботи",
    "gloves": "Рукавиці",
    "sniper": "Снайперка",
    "tank": "Танк",
    "jet": "Винищувач",
    "case": "Міфічний кейс",
    "case_elite": "Елітний кейс",
    "case1": "Кейс 1",
    "case2": "Кейс 2",
    "scrap": "Брухт",
}

_EQUIP_PREFIXES = ("boots", "helmet", "chest", "pants", "gloves")


def validate_tier(tier: str) -> Optional[str]:
    t = str(tier or "").strip().lower()
    return t if t in ALLOWED_TIERS else None


def normalize_item_slug(item: str) -> Optional[str]:
    raw = str(item or "").strip()
    if not raw or not SLUG_RE.match(raw):
        return None
    low = raw.lower()
    if low == "case1":
        return "case_elite"
    if low == "case2":
        return "case"
    for prefix in _EQUIP_PREFIXES:
        if low.startswith(prefix):
            return prefix
    return low


def get_drop_preview_metadata(tier: str, item: str) -> Tuple[str, str, str]:
    """Returns `(item_name_uk, tier_label, rarity_uk)` for Open Graph tags."""
    style = TIER_STYLES[tier]
    slug = normalize_item_slug(item) or str(style["fallback_sprite"])
    item_name = ITEM_NAMES_UK.get(slug, slug.capitalize())
    return item_name, str(style["label"]), str(style["rarity_uk"])


def _remove_near_white_bg(img: Image.Image, threshold: int = 242) -> Image.Image:
    """Removes an opaque near-white background only when all 4 corners look white."""
    rgba = img.convert("RGBA")
    w, h = rgba.size
    if w < 2 or h < 2:
        return rgba
    px = rgba.load()
    corners = [px[0, 0], px[w - 1, 0], px[0, h - 1], px[w - 1, h - 1]]
    if not all(c[3] >= 240 and c[0] >= threshold and c[1] >= threshold and c[2] >= threshold for c in corners):
        return rgba

    # Flood-fill from borders so interior white highlights stay intact
    visited = set()
    stack = [(x, 0) for x in range(w)] + [(x, h - 1) for x in range(w)] + [(0, y) for y in range(h)] + [(w - 1, y) for y in range(h)]
    while stack:
        cx, cy = stack.pop()
        if (cx, cy) in visited or cx < 0 or cy < 0 or cx >= w or cy >= h:
            continue
        visited.add((cx, cy))
        r, g, b, a = px[cx, cy]
        if a >= 200 and r >= threshold and g >= threshold and b >= threshold:
            px[cx, cy] = (r, g, b, 0)
            stack.extend(((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)))
    return rgba


def _load_sprite(tier: str, slug: str) -> Image.Image:
    candidates = [ICONS_DIR / f"{slug}.png", ICONS_DIR / f"{TIER_STYLES[tier]['fallback_sprite']}.png"]
    for path in candidates:
        if path.exists() and path.is_file():
            with Image.open(path) as im:
                return _remove_near_white_bg(im)
    # Last-resort transparent placeholder if sprite assets are missing
    return Image.new("RGBA", (64, 64), (0, 0, 0, 0))


@lru_cache(maxsize=64)
def render_drop_badge_png(tier: str, item_slug: str) -> bytes:
    """Renders and caches a 256x256 site-style rounded rarity badge PNG."""
    valid_tier = validate_tier(tier)
    valid_slug = normalize_item_slug(item_slug)
    if not valid_tier or not valid_slug:
        raise ValueError("Invalid tier or item slug")

    style = TIER_STYLES[valid_tier]
    fill_color = style["fill"]
    border_color = style["border"]

    canvas = Image.new("RGBA", (BADGE_SIZE, BADGE_SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    inset = BORDER_WIDTH // 2
    draw.rounded_rectangle(
        [inset, inset, BADGE_SIZE - 1 - inset, BADGE_SIZE - 1 - inset],
        radius=CORNER_RADIUS,
        fill=fill_color,
        outline=border_color,
        width=BORDER_WIDTH,
    )

    sprite = _load_sprite(valid_tier, valid_slug)
    max_inner = int(BADGE_SIZE * (1.0 - 2.0 * PADDING_RATIO))
    if sprite.width > 0 and sprite.height > 0:
        sprite.thumbnail((max_inner, max_inner), Image.Resampling.LANCZOS)
        offset_x = (BADGE_SIZE - sprite.width) // 2
        offset_y = (BADGE_SIZE - sprite.height) // 2
        canvas.alpha_composite(sprite, dest=(offset_x, offset_y))

    buf = BytesIO()
    canvas.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
