"""
Exact sizes of the formats a designer works with, and the arithmetic of print resolution.

The social / web pixel sizes are the platforms' published recommendations (checked in 2026: platforms change them,
the result says so and the agent tells the user to verify the platform's help page for a campaign). Print sizes are
ISO 216 / common Italian and US trade sizes in millimetres.

Resolution arithmetic:
- pixels = millimetres / 25.4 * ppi (bleed added on every side before converting);
- effective ppi of a picture placed at a print size = pixels / inches (the smaller of the two axes);
- the ppi needed at a viewing distance, from the 1-arcminute acuity of normal vision: ppi = 1 / (distance_in *
  tan(1/60 degree)) ~= 3438 / distance in inches (a poster seen at 1 m needs ~87 ppi, a flyer at 30 cm ~291);
- the letter height of a sign for a reading distance from a legibility index in feet per inch of letter height
  (the US Sign Council's guideline: about 30 ft / in for well-spaced upper and lower case on a contrasting
  background; less for condensed or decorative faces).
"""

from __future__ import annotations

import math

from engine.domains.arts.graphics import DesignError

CHECKED = "2026"
MM_PER_INCH = 25.4

# name: (width px, height px, note)
DIGITAL = {
    "instagram_post_square": (1080, 1080, "Instagram feed post 1:1"),
    "instagram_post_portrait": (1080, 1350, "Instagram feed post 4:5 (most screen space in the feed)"),
    "instagram_post_landscape": (1080, 566, "Instagram feed post 1.91:1"),
    "instagram_story": (1080, 1920, "Instagram story 9:16; keep text out of the top and bottom 250 px"),
    "instagram_reel": (1080, 1920, "Instagram reel 9:16; the grid crops the cover to 1080x1440 (3:4)"),
    "instagram_profile": (320, 320, "Instagram profile picture (shown as a circle)"),
    "facebook_post": (1080, 1080, "Facebook feed image 1:1 (1080x1350 4:5 also shown in full)"),
    "facebook_link": (1200, 630, "Facebook link preview 1.91:1"),
    "facebook_cover": (851, 315, "Facebook page cover as displayed on desktop (mobile crops the sides)"),
    "facebook_story": (1080, 1920, "Facebook story 9:16"),
    "facebook_event_cover": (1920, 1005, "Facebook event cover"),
    "linkedin_post": (1200, 627, "LinkedIn shared image 1.91:1"),
    "linkedin_post_square": (1200, 1200, "LinkedIn square image"),
    "linkedin_personal_cover": (1584, 396, "LinkedIn profile background"),
    "linkedin_company_cover": (1128, 191, "LinkedIn company page cover"),
    "youtube_thumbnail": (1280, 720, "YouTube thumbnail 16:9, under 2 MB"),
    "youtube_banner": (2560, 1440, "YouTube channel art; the area visible on every device is 1546x423 in the centre"),
    "youtube_shorts": (1080, 1920, "YouTube Shorts 9:16"),
    "tiktok_video": (1080, 1920, "TikTok 9:16; keep text clear of the right-hand buttons and the caption"),
    "x_post": (1600, 900, "X (Twitter) image 16:9"),
    "x_header": (1500, 500, "X (Twitter) header"),
    "pinterest_pin": (1000, 1500, "Pinterest pin 2:3"),
    "open_graph": (1200, 630, "Open Graph / link preview image"),
    "email_header": (600, 200, "Newsletter header: 600 px wide is the safe width of e-mail clients (export at 2x)"),
    "banner_medium_rectangle": (300, 250, "IAB medium rectangle"),
    "banner_large_rectangle": (336, 280, "IAB large rectangle"),
    "banner_leaderboard": (728, 90, "IAB leaderboard"),
    "banner_billboard": (970, 250, "IAB billboard"),
    "banner_half_page": (300, 600, "IAB half page"),
    "banner_wide_skyscraper": (160, 600, "IAB wide skyscraper"),
    "banner_mobile": (320, 50, "IAB mobile leaderboard"),
    "banner_large_mobile": (320, 100, "IAB large mobile banner"),
    "ecommerce_square": (2000, 2000, "Marketplace product photo: square, product on pure white, ~85% of the frame"),
    "full_hd": (1920, 1080, "Full HD slide / video frame 16:9"),
    "uhd_4k": (3840, 2160, "4K UHD frame 16:9"),
}

# name: (width mm, height mm, note)
PRINT = {
    "a0": (841, 1189, "ISO A0"), "a1": (594, 841, "ISO A1"), "a2": (420, 594, "ISO A2"),
    "a3": (297, 420, "ISO A3"), "a4": (210, 297, "ISO A4"), "a5": (148, 210, "ISO A5"), "a6": (105, 148, "ISO A6"),
    "sra3": (320, 450, "SRA3 press sheet"), "dl": (99, 210, "DL flyer / leaflet (1/3 A4)"),
    "business_card_eu": (85, 55, "Business card, European / Italian standard"),
    "business_card_us": (88.9, 50.8, "Business card, US 3.5 x 2 in"),
    "postcard_a6": (148, 105, "Postcard A6 landscape"),
    "poster_50x70": (500, 700, "Poster 50 x 70 cm"), "poster_70x100": (700, 1000, "Poster 70 x 100 cm"),
    "manifesto_100x140": (1000, 1400, "Italian public billposting sheet 100 x 140 cm"),
    "billboard_6x3": (6000, 3000, "Billboard 6 x 3 m (Italian standard poster site)"),
    "rollup_85x200": (850, 2000, "Roll-up banner 85 x 200 cm (check the bottom area hidden by the cassette)"),
    "letter": (215.9, 279.4, "US Letter"), "tabloid": (279.4, 431.8, "US Tabloid / Ledger"),
    "cd_booklet": (120, 120, "CD booklet"), "square_flyer": (148, 148, "Square flyer 14.8 cm"),
}


def lookup(name: str) -> dict:
    """One named format (digital in px, print in mm)."""
    key = str(name or "").strip().lower().replace(" ", "_").replace("-", "_")
    if key in DIGITAL:
        width, height, note = DIGITAL[key]
        return {"name": key, "kind": "digital", "width_px": width, "height_px": height, "ratio": ratio(width, height),
                "note": note, "checked": CHECKED}
    if key in PRINT:
        width, height, note = PRINT[key]
        return {"name": key, "kind": "print", "width_mm": width, "height_mm": height, "note": note}
    raise DesignError(f"unknown format {name!r}; known: {', '.join(names())}")


def names() -> list[str]:
    return sorted(DIGITAL) + sorted(PRINT)


def search(text: str) -> list[dict]:
    words = [word for word in str(text or "").lower().replace("-", "_").split() if word]
    found = [name for name in names() if all(word in name or word in (DIGITAL.get(name) or PRINT.get(name))[2].lower()
                                             for word in words)]
    return [lookup(name) for name in found]


def ratio(width: float, height: float) -> str:
    if width <= 0 or height <= 0:
        raise DesignError("sizes must be positive")
    if float(width).is_integer() and float(height).is_integer():
        divisor = math.gcd(int(width), int(height))
        a, b = int(width) // divisor, int(height) // divisor
        if a <= 50 and b <= 50:
            return f"{a}:{b}"
    return f"{width / height:.3f}:1"


def mm_to_px(mm: float, ppi: float) -> int:
    return int(math.ceil(round(mm / MM_PER_INCH * ppi, 6)))


def print_pixels(width_mm: float, height_mm: float, ppi: float = 300, bleed_mm: float = 3.0) -> dict:
    """The pixels a picture needs to print at a size and resolution, with the bleed on every side."""
    if width_mm <= 0 or height_mm <= 0 or ppi <= 0 or bleed_mm < 0:
        raise DesignError("sizes and resolution must be positive (bleed may be 0)")
    full_w, full_h = width_mm + 2 * bleed_mm, height_mm + 2 * bleed_mm
    return {"trim_mm": [width_mm, height_mm], "bleed_mm": bleed_mm, "with_bleed_mm": [full_w, full_h], "ppi": ppi,
            "trim_px": [mm_to_px(width_mm, ppi), mm_to_px(height_mm, ppi)],
            "with_bleed_px": [mm_to_px(full_w, ppi), mm_to_px(full_h, ppi)]}


def effective_ppi(width_px: int, height_px: int, width_mm: float, height_mm: float) -> dict:
    """The resolution of a picture stretched to a print size (the lower axis decides), and whether it is distorted."""
    if min(width_px, height_px, width_mm, height_mm) <= 0:
        raise DesignError("sizes must be positive")
    across = width_px / (width_mm / MM_PER_INCH)
    down = height_px / (height_mm / MM_PER_INCH)
    distortion = abs(across - down) / max(across, down)
    return {"ppi": round(min(across, down), 1), "ppi_across": round(across, 1), "ppi_down": round(down, 1),
            "aspect_mismatch_percent": round(100 * distortion, 2)}


def ppi_for_distance(distance_m: float) -> float:
    """The resolution the eye can resolve at a viewing distance (1 arcminute of normal acuity)."""
    if distance_m <= 0:
        raise DesignError("the distance must be positive")
    inches = distance_m * 1000 / MM_PER_INCH
    return 1 / (inches * math.tan(math.radians(1 / 60)))


def letter_height(distance_m: float, legibility_index: float = 30.0) -> dict:
    """Minimum letter (capital) height to read a sign at a distance, from a legibility index in ft per inch."""
    if distance_m <= 0 or legibility_index <= 0:
        raise DesignError("distance and legibility index must be positive")
    distance_ft = distance_m / 0.3048
    height_in = distance_ft / legibility_index
    return {"distance_m": distance_m, "legibility_index_ft_per_in": legibility_index,
            "letter_height_mm": round(height_in * MM_PER_INCH, 1),
            "note": "US Sign Council guideline; condensed, decorative or low-contrast lettering needs more"}


def reading_distance(letter_height_mm: float, legibility_index: float = 30.0) -> float:
    """The farthest distance in metres at which letters of this height are read (inverse of letter_height)."""
    if letter_height_mm <= 0 or legibility_index <= 0:
        raise DesignError("letter height and legibility index must be positive")
    return letter_height_mm / MM_PER_INCH * legibility_index * 0.3048
