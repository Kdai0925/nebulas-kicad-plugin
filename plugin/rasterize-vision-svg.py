"""視覚診断用SVG（boardVisionRender.tsが出す要素だけ）をPNGへ描く。外部の描画ライブラリに頼らない。

対応: rect / polygon / line / circle / text（fill・stroke・stroke-width・opacity・stroke-dasharray）。
使い方: python3 rasterize-vision-svg.py board.svg board.png
"""

import sys
import xml.etree.ElementTree as ET
from PIL import Image, ImageDraw, ImageFont

SUPERSAMPLE = 2
FONT_PATHS = ["/System/Library/Fonts/Helvetica.ttc", "/System/Library/Fonts/Supplemental/Arial.ttf"]


def color(value, opacity):
    if not value or value == "none":
        return None
    value = value.lstrip("#")
    if len(value) == 3:
        value = "".join(c * 2 for c in value)
    return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16), int(255 * opacity))


def font(size, bold):
    for path in FONT_PATHS:
        try:
            return ImageFont.truetype(path, size, index=1 if bold and path.endswith(".ttc") else 0)
        except OSError:
            continue
    return ImageFont.load_default()


def dashed(draw, a, b, fill, width, pattern):
    (x0, y0), (x1, y1) = a, b
    length = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
    if length == 0:
        return
    on, off = pattern
    t = 0.0
    while t < length:
        e = min(length, t + on)
        draw.line([(x0 + (x1 - x0) * t / length, y0 + (y1 - y0) * t / length),
                   (x0 + (x1 - x0) * e / length, y0 + (y1 - y0) * e / length)], fill=fill, width=width)
        t += on + off


def main(source, target):
    root = ET.parse(source).getroot()
    k = SUPERSAMPLE
    width, height = int(float(root.get("width"))), int(float(root.get("height")))
    base = Image.new("RGBA", (width * k, height * k), (0, 0, 0, 255))
    for element in root:
        tag = element.tag.split("}")[-1]
        a = element.attrib
        opacity = float(a.get("opacity", 1)) * float(a.get("fill-opacity", 1))
        stroke_opacity = float(a.get("opacity", 1)) * float(a.get("stroke-opacity", 1))
        fill = color(a.get("fill"), opacity) if tag != "line" else None
        stroke = color(a.get("stroke"), stroke_opacity)
        stroke_width = max(1, round(float(a.get("stroke-width", 1)) * k))
        dash = [float(v) * k for v in a["stroke-dasharray"].split()] if "stroke-dasharray" in a else None
        # 半透明の要素だけ別の層に描いて合成します（不透明な要素は直接描き、速さを保ちます）。
        translucent = any(c and c[3] < 255 for c in (fill, stroke))
        layer = Image.new("RGBA", base.size, (0, 0, 0, 0)) if translucent else base
        draw = ImageDraw.Draw(layer)
        if tag == "rect":
            x, y = float(a.get("x", 0)) * k, float(a.get("y", 0)) * k
            w, h = float(a["width"]) * k, float(a["height"]) * k
            box = [x, y, x + w, y + h]
            if fill:
                draw.rectangle(box, fill=fill)
            if stroke:
                corners = [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
                for p, q in zip(corners, corners[1:]):
                    (dashed(draw, p, q, stroke, stroke_width, dash) if dash else draw.line([p, q], fill=stroke, width=stroke_width))
        elif tag == "polygon":
            points = [tuple(float(v) * k for v in pair.split(",")) for pair in a["points"].split()]
            if len(points) >= 3 and fill:
                draw.polygon(points, fill=fill)
        elif tag == "line" and stroke:
            p = (float(a["x1"]) * k, float(a["y1"]) * k)
            q = (float(a["x2"]) * k, float(a["y2"]) * k)
            if dash:
                dashed(draw, p, q, stroke, stroke_width, dash)
            else:
                draw.line([p, q], fill=stroke, width=stroke_width)
                if a.get("stroke-linecap") == "round":
                    r = stroke_width / 2
                    for cx, cy in (p, q):
                        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=stroke)
        elif tag == "polyline" and stroke:
            points = [tuple(float(v) * k for v in pair.split(",")) for pair in a["points"].split()]
            for p, q in zip(points, points[1:]):
                (dashed(draw, p, q, stroke, stroke_width, dash) if dash else draw.line([p, q], fill=stroke, width=stroke_width))
        elif tag == "circle":
            cx, cy, r = float(a["cx"]) * k, float(a["cy"]) * k, float(a["r"]) * k
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=fill, outline=stroke,
                         width=stroke_width if stroke else 0)
        elif tag == "text" and element.text:
            size = round(float(a.get("font-size", 14)) * k)
            f = font(size, a.get("font-weight") == "bold")
            x, y = float(a["x"]) * k, float(a["y"]) * k
            anchor = {"middle": "ms", "end": "rs"}.get(a.get("text-anchor"), "ls")
            outline = color(a.get("stroke"), 1) if a.get("paint-order") == "stroke" else None
            draw.text((x, y), element.text, font=f, fill=fill or (255, 255, 255, 255), anchor=anchor,
                      stroke_width=round(float(a.get("stroke-width", 0)) * k / 2) if outline else 0,
                      stroke_fill=outline)
        if translucent:
            base = Image.alpha_composite(base, layer)
    base.convert("RGB").resize((width, height), Image.LANCZOS).save(target)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
