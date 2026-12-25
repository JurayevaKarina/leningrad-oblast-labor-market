"""Draw the municipality coverage map from the checked-in OSM-derived boundaries."""

import json
from math import cos, radians

from PIL import Image, ImageDraw, ImageFilter
from reportlab.graphics import renderPDF
from reportlab.graphics.shapes import Drawing, Line, Path, Rect, String
from reportlab.lib.colors import HexColor


def map_pdf(geojson, counts, output):
    features = json.loads(geojson.read_text(encoding="utf-8"))["features"]
    names = [feature["properties"]["district"].removesuffix(" район") for feature in features]
    if set(counts) - set(names) or len(names) != 18:
        raise ValueError("Unmatched or missing municipality boundaries")
    longitudes, latitudes = zip(*(point for feature in features
                                  for ring in feature["geometry"]["coordinates"] for point in ring))
    west, east, south, north = min(longitudes), max(longitudes), min(latitudes), max(latitudes)
    longitude_factor = cos(radians((north + south) / 2))
    scale = 418 / ((east - west) * longitude_factor)
    height = (north - south) * scale
    width, header, footer = 460, 45, 122
    top = footer + height
    chart = Drawing(width, top + header)
    ink, muted = HexColor("#1C2633"), HexColor("#48576A")
    palette = [HexColor(color) for color in ("#EBEFF2", "#DBE9F3", "#9FC2D9", "#508AB1", "#255B86")]
    chart.add(Rect(0, 0, width, top + header, fillColor=HexColor("#FFFFFF"), strokeColor=None))

    def text(x, y, value, size=9, color=ink, bold=False, anchor="start"):
        chart.add(String(x, y, value, fontSize=size, fillColor=color, textAnchor=anchor,
                         fontName="AxisBold" if bold else "Axis"))

    def project(lon, lat):
        return 21 + (lon - west) * longitude_factor * scale, (lat - south) * scale

    text(5, top + 26, "Где находятся объекты с численностью", 14, bold=True)
    text(5, top + 10, "99 записей с одной привязкой к району · ещё 1 запись относится к двум районам", 9, muted)
    for name, feature in zip(names, features):
        count = counts.get(name, 0)
        shade = 0 if count == 0 else 1 if count <= 4 else 2 if count <= 9 else 3 if count <= 14 else 4
        boundary = Path(fillColor=palette[shade], strokeColor=HexColor("#FFFFFF"), strokeWidth=.65)
        mask = Image.new("L", (width, int(height) + 2))
        draw = ImageDraw.Draw(mask)
        for index, ring in enumerate(feature["geometry"]["coordinates"]):
            points = [project(*point) for point in ring]
            boundary.moveTo(points[0][0], points[0][1] + footer)
            for x, y in points[1:]:
                boundary.lineTo(x, y + footer)
            boundary.closePath()
            draw.polygon(points, fill=255 if index == 0 else 0)
        chart.add(boundary)
        while True:
            eroded = mask.filter(ImageFilter.MinFilter(3))
            if eroded.getbbox() is None:
                break
            mask = eroded
        x1, y1, x2, y2 = mask.getbbox()
        x, y = (x1 + x2) / 2, (y1 + y2) / 2 + footer
        if name == "Сосновоборский":
            chart.add(Line(x, y, x - 11, y + 10, strokeColor=muted, strokeWidth=.7))
            x, y = x - 15, y + 11
        text(x, y - 3, str(count), 9, HexColor("#FFFFFF") if shade >= 3 else ink, True, "middle")

    text(5, 107, "Записи по району", 9, bold=True)
    for i, label in enumerate(("0", "1–4", "5–9", "10–14", "15 и более")):
        x = 119 + i * 64
        chart.add(Rect(x, 104, 13, 9, fillColor=palette[i], strokeColor=None))
        text(x + 17, 105, label, 8, muted)
    for i, (name, count) in enumerate(sorted(((name, counts.get(name, 0)) for name in names),
                                             key=lambda pair: (-pair[1], pair[0]))):
        x, y = 5 + (i // 6) * 152, 86 - (i % 6) * 13
        text(x, y, name, 8.5)
        text(x + 130, y, str(count), 8.5, bold=True, anchor="end")
    text(5, 4, "Границы © OpenStreetMap contributors · Выгрузка Russia_geojson_OSM", 8, muted)
    renderPDF.drawToFile(chart, str(output))
