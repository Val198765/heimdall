"""Design system tokens for the Heimdall PDF report engine.

The visual language combines clean, high-white-space institutional layouts (Vanguard /
Mackenzie-style restraint) with dense, well-organised data modules (BlackRock / JMTL-style
tear-sheet information design).
"""

from __future__ import annotations

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle

# ---------------------------------------------------------------------------------------------
# Page geometry
# ---------------------------------------------------------------------------------------------
PAGE_W, PAGE_H = A4  # 595.27 x 841.89 pt
M = 36.0  # 12.7 mm outer margin
CONTENT_W = PAGE_W - 2 * M

# ---------------------------------------------------------------------------------------------
# Palette (Mackenzie-like navy / cool blue / orange, clean white surface)
# ---------------------------------------------------------------------------------------------
NAVY = "#0B2A4A"
BLUE = "#1C5D8C"
PALE_BLUE = "#DFEAF3"
CARD_BLUE = "#F2F6F9"
ORANGE = "#EF7F36"
ORANGE_SOFT = "#F8D9C4"
SLATE = "#5B6B7A"
MUTED = "#7A8895"
INK = "#17212B"
RULE = "#D6DEE6"
LIGHT_RULE = "#E3E9EF"
ZEBRA = "#F5F8FB"
WHITE = "#FFFFFF"
POS = "#1D7A5C"
NEG = "#A94B4B"
AMBER = "#B7791F"
WARN_BG = "#FBF3E4"
WARN_BORDER = "#E7CF9F"
DARK_HEADER = "#111111"

# Semantic values used throughout pages.
PALETTE = {
    "navy": NAVY, "blue": BLUE, "pale_blue": PALE_BLUE, "card_blue": CARD_BLUE,
    "orange": ORANGE, "orange_soft": ORANGE_SOFT, "slate": SLATE, "muted": MUTED,
    "ink": INK, "rule": RULE, "light_rule": LIGHT_RULE, "zebra": ZEBRA,
    "white": WHITE, "pos": POS, "neg": NEG, "amber": AMBER,
    "warn_bg": WARN_BG, "warn_border": WARN_BORDER, "dark_header": DARK_HEADER,
}

# Matplotlib hex strings
M_NAVY = NAVY
M_BLUE = BLUE
M_ORANGE = ORANGE
M_GREY = "#98A5B2"
M_PALE_BLUE = "#9FC2DE"
M_RED = NEG
M_GREEN = POS
M_SLATE = SLATE


def hx(value: str) -> colors.Color:
    return colors.HexColor(value)


# ---------------------------------------------------------------------------------------------
# Typography: a restrained serif display / sans body pairing using PDF-standard faces so output
# is deterministic across Windows and the Docker image without bundling font binaries.
# ---------------------------------------------------------------------------------------------
SANS = "Helvetica"
SANS_BOLD = "Helvetica-Bold"
SERIF = "Times-Roman"
SERIF_BOLD = "Times-Bold"
SERIF_ITALIC = "Times-Italic"


def paragraph_styles() -> dict[str, ParagraphStyle]:
    return {
        "body": ParagraphStyle(
            "PdfBody", fontName=SANS, fontSize=8.2, leading=11.2, textColor=hx(INK),
            spaceAfter=0,
        ),
        "body_small": ParagraphStyle(
            "PdfBodySmall", fontName=SANS, fontSize=7.4, leading=10.0, textColor=hx(INK),
        ),
        "lede": ParagraphStyle(
            "PdfLede", fontName=SANS, fontSize=8.9, leading=12.2, textColor=hx(SLATE),
        ),
        "note": ParagraphStyle(
            "PdfNote", fontName=SANS, fontSize=6.5, leading=8.7, textColor=hx(SLATE),
        ),
        "tiny": ParagraphStyle(
            "PdfTiny", fontName=SANS, fontSize=5.9, leading=7.8, textColor=hx(MUTED),
        ),
        "card": ParagraphStyle(
            "PdfCard", fontName=SANS, fontSize=7.0, leading=9.6, textColor=hx(INK),
        ),
    }
