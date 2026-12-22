"""Validated appearance preferences and colour transforms, independent of Qt."""
from colorsys import rgb_to_hls, hls_to_rgb
from dataclasses import dataclass
from functools import lru_cache
import re

PRESETS = {
    "Original (green / teal)": None,
    "Ice blue": "#4ca9ff",
    "Violet": "#b082ff",
    "Emerald": "#35e087",
    "Amber": "#ffbd55",
    "Crimson": "#ff5577",
    "Cyan": "#39dfef",
}
_HEX = re.compile(r"#[0-9a-fA-F]{6}\Z")
# Explicit status indicators should retain their meaning across themes.
_STATUS = {"#4cff9b", "#ff6969", "#e5a2a2"}
_COLOR = re.compile(r"#[\da-fA-F]{6}(?![\da-fA-F])|rgba?\(\s*\d+\s*,\s*\d+\s*,\s*\d+(?:\s*,\s*[\d.]+)?\s*\)", re.I)
_STYLE_ATTR = re.compile(r"""(\bstyle\s*=\s*)(["'])(.*?)\2""", re.I | re.S)


def valid_color(value):
    return value.lower() if isinstance(value, str) and _HEX.fullmatch(value) else None


def _rgb(value):
    return tuple(int(value[i:i+2], 16) for i in (1, 3, 5))


@lru_cache(maxsize=4096)
def tint(source, target):
    """Re-hue the green/teal design family, keeping each shade's lightness.

    Neutral colours and non-theme semantic colours are not transformed.
    Preserve the original saturation, with a neutral option for custom grey.
    """
    if not target or source.lower() in _STATUS:
        return source
    r, g, b = _rgb(source)
    h, lightness, saturation = rgb_to_hls(r/255, g/255, b/255)
    if not (75 <= h * 360 <= 200 and saturation >= .07):
        return source
    th, _, ts = rgb_to_hls(*(v/255 for v in _rgb(target)))
    rgb = hls_to_rgb(th, lightness, saturation if ts > .03 else 0)
    return "#" + "".join(f"{round(v*255):02x}" for v in rgb)


@dataclass(frozen=True)
class Theme:
    accent: str | None = None
    text: str | None = None
    glow: str | None = None
    wave: str | None = None

    @classmethod
    def from_state(cls, state):
        state = state if isinstance(state, dict) else {}
        return cls(**{key: valid_color(state.get(key)) for key in ("accent", "text", "glow", "wave")})

    def to_state(self):
        return dict(accent=self.accent, text=self.text, glow=self.glow, wave=self.wave)

    def color(self, source, channel="accent"):
        target = getattr(self, channel, None) or self.accent
        return tint(source, target)

    def rgb(self, r, g, b, channel="accent"):
        return _rgb(self.color(f"#{r:02x}{g:02x}{b:02x}", channel))

    def stylesheet(self, source):
        # Each declaration has one semantic role. Selection background, borders,
        # gradients and fills use accent; foregrounds use the text override.
        def declaration(match):
            key, value = match.groups()
            role = "text" if key.strip().lower() in ("color", "selection-color") else "accent"
            def replace(token):
                raw = token.group()
                if raw.startswith("#"):
                    return self.color(raw, role)
                values = re.findall(r"[\d.]+", raw)
                rgb = self.rgb(*(int(v) for v in values[:3]), channel=role)
                return raw.split("(")[0] + "(" + ", ".join(map(str, rgb)) + (", " + values[3] if len(values) == 4 else "") + ")"
            return key + ":" + _COLOR.sub(replace, value)
        if self == Theme():
            return source
        return re.sub(r"([\w-]+\s*):([^;{}]+)", declaration, source)

    def html(self, source):
        # Only transform style attributes, never visible message text, URLs or code.
        return re.sub(r"<[^>]+>", lambda tag: _STYLE_ATTR.sub(
            lambda m: m[1] + m[2] + self.stylesheet(m[3]) + m[2], tag[0]), source)
