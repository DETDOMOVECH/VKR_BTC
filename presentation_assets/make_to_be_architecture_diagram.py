from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
import html
import textwrap


OUT_DIR = Path(__file__).resolve().parent
PNG_PATH = OUT_DIR / "to_be_architecture_compact.png"
SVG_PATH = OUT_DIR / "to_be_architecture_compact.svg"

W, H = 1920, 1080
MARGIN_X = 64
COL_GAP = 16
COLS = 7
COL_W = (W - 2 * MARGIN_X - COL_GAP * (COLS - 1)) // COLS

TITLE = "TO-BE архитектура: от события до paper/demo-сделки"

lanes = [
    {
        "system": "ВНЕШНИЕ\nИСТОЧНИКИ",
        "title": "Данные",
        "lines": ["BTCUSDT свечи", "GDELT / новости", "макро / SEC / СМИ"],
        "color": "#EAF1F8",
        "accent": "#2563EB",
    },
    {
        "system": "BACKEND\nСБОР",
        "title": "Нормализация",
        "lines": ["очистка текста", "время, источник", "тип события"],
        "color": "#E8F6F2",
        "accent": "#0F766E",
    },
    {
        "system": "БД / RAG\nКОНТЕКСТ",
        "title": "История",
        "lines": ["события и ссылки", "результаты сделок", "поиск аналогов"],
        "color": "#FFF4D6",
        "accent": "#B45309",
    },
    {
        "system": "LLM\nОЦЕНКА",
        "title": "Оценка новости",
        "lines": ["BTC relevance", "LONG / SHORT / NEUTRAL", "confidence"],
        "color": "#F0ECFF",
        "accent": "#7C3AED",
    },
    {
        "system": "СТРАТЕГИЯ\nРИСК",
        "title": "Сигнал",
        "lines": ["strategy_id", "entry_time", "SL / trailing / BE"],
        "color": "#EAF7FF",
        "accent": "#0284C7",
    },
    {
        "system": "BYBIT API\nDEMO",
        "title": "Исполнение",
        "lines": ["paper/demo сделка", "позиция и ордеры", "без реального риска"],
        "color": "#EAF8EA",
        "accent": "#16A34A",
    },
    {
        "system": "МОНИТОРИНГ\nМЕТРИКИ",
        "title": "Результат",
        "lines": ["P/L и PF", "winrate / drawdown", "причина выхода"],
        "color": "#FFF0E8",
        "accent": "#EA580C",
    },
]


def font(name: str, size: int):
    candidates = [
        Path("C:/Windows/Fonts") / name,
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("C:/Windows/Fonts/segoeui.ttf"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default()


FONT_TITLE = font("arialbd.ttf", 42)
FONT_SYSTEM = font("arialbd.ttf", 27)
FONT_CARD_TITLE = font("arialbd.ttf", 29)
FONT_TEXT = font("arial.ttf", 25)
FONT_SMALL = font("arial.ttf", 24)


def rounded_rect(draw, box, radius, fill, outline=None, width=1):
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


def draw_centered_multiline(draw, text, box, fnt, fill, line_spacing=6):
    x1, y1, x2, y2 = box
    lines = text.split("\n")
    heights = []
    widths = []
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=fnt)
        widths.append(bbox[2] - bbox[0])
        heights.append(bbox[3] - bbox[1])
    total_h = sum(heights) + line_spacing * (len(lines) - 1)
    y = y1 + (y2 - y1 - total_h) / 2
    for line, width_, height_ in zip(lines, widths, heights):
        draw.text((x1 + (x2 - x1 - width_) / 2, y), line, font=fnt, fill=fill)
        y += height_ + line_spacing


def draw_arrow(draw, start, end, color="#334155", width=4):
    sx, sy = start
    ex, ey = end
    draw.line((sx, sy, ex, ey), fill=color, width=width)
    head = 15
    draw.polygon([(ex, ey), (ex - head, ey - head // 2), (ex - head, ey + head // 2)], fill=color)


def draw_dashed_line(draw, points, color="#64748B", width=3, dash=14, gap=10):
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        dx, dy = x2 - x1, y2 - y1
        length = (dx * dx + dy * dy) ** 0.5
        if length == 0:
            continue
        ux, uy = dx / length, dy / length
        pos = 0
        while pos < length:
            end = min(pos + dash, length)
            draw.line((x1 + ux * pos, y1 + uy * pos, x1 + ux * end, y1 + uy * end), fill=color, width=width)
            pos += dash + gap


def make_png():
    image = Image.new("RGB", (W, H), "#FFFFFF")
    draw = ImageDraw.Draw(image)

    draw.rectangle((0, 0, W, H), fill="#FFFFFF")
    draw.text((MARGIN_X, 42), TITLE, font=FONT_TITLE, fill="#111827")
    draw.text(
        (MARGIN_X, 96),
        "Сверху указана система, внутри блока — действие на этом этапе.",
        font=FONT_SMALL,
        fill="#475569",
    )

    header_y = 160
    header_h = 96
    card_y = 330
    card_h = 230
    card_radius = 16

    centers = []
    for i, lane in enumerate(lanes):
        x = MARGIN_X + i * (COL_W + COL_GAP)
        rounded_rect(draw, (x, header_y, x + COL_W, header_y + header_h), 16, lane["color"], "#CBD5E1", 2)
        draw_centered_multiline(draw, lane["system"], (x + 8, header_y + 7, x + COL_W - 8, header_y + header_h - 7), FONT_SYSTEM, "#0F172A")

        rounded_rect(draw, (x, card_y, x + COL_W, card_y + card_h), card_radius, "#FFFFFF", "#CBD5E1", 2)
        draw.rounded_rectangle((x, card_y, x + COL_W, card_y + 12), radius=card_radius, fill=lane["accent"])
        title_bbox = draw.textbbox((0, 0), lane["title"], font=FONT_CARD_TITLE)
        draw.text((x + (COL_W - (title_bbox[2] - title_bbox[0])) / 2, card_y + 34), lane["title"], font=FONT_CARD_TITLE, fill="#111827")

        line_y = card_y + 91
        for line in lane["lines"]:
            wrapped = textwrap.wrap(line, width=20)
            for part in wrapped:
                bbox = draw.textbbox((0, 0), part, font=FONT_TEXT)
                draw.text((x + (COL_W - (bbox[2] - bbox[0])) / 2, line_y), part, font=FONT_TEXT, fill="#334155")
                line_y += 33
            line_y += 2
        centers.append((x + COL_W // 2, card_y + card_h // 2))

    for i in range(len(centers) - 1):
        x1 = MARGIN_X + i * (COL_W + COL_GAP) + COL_W + 5
        x2 = MARGIN_X + (i + 1) * (COL_W + COL_GAP) - 5
        y = card_y + card_h // 2
        draw_arrow(draw, (x1, y), (x2, y), color="#334155", width=4)

    feedback_y = 725
    db_center_x = MARGIN_X + 2 * (COL_W + COL_GAP) + COL_W // 2
    mon_center_x = MARGIN_X + 6 * (COL_W + COL_GAP) + COL_W // 2
    draw_dashed_line(
        draw,
        [
            (mon_center_x, card_y + card_h + 24),
            (mon_center_x, feedback_y),
            (db_center_x, feedback_y),
            (db_center_x, card_y + card_h + 24),
        ],
    )
    draw.polygon(
        [
            (db_center_x, card_y + card_h + 24),
            (db_center_x - 9, card_y + card_h + 42),
            (db_center_x + 9, card_y + card_h + 42),
        ],
        fill="#64748B",
    )

    label = "обратная связь: результаты сделок возвращаются в историческую базу"
    label_bbox = draw.textbbox((0, 0), label, font=FONT_SMALL)
    label_w = label_bbox[2] - label_bbox[0]
    label_x = (db_center_x + mon_center_x - label_w) / 2
    rounded_rect(draw, (label_x - 22, feedback_y - 31, label_x + label_w + 22, feedback_y + 20), 22, "#F8FAFC", "#CBD5E1", 1)
    draw.text((label_x, feedback_y - 23), label, font=FONT_SMALL, fill="#475569")

    note = "Исторический backtest проверяет механику стратегий; целевой режим добавляет real-time LLM-классификацию и demo-исполнение через API."
    wrapped = textwrap.wrap(note, width=118)
    y = 875
    for line in wrapped:
        bbox = draw.textbbox((0, 0), line, font=FONT_SMALL)
        draw.text(((W - (bbox[2] - bbox[0])) / 2, y), line, font=FONT_SMALL, fill="#475569")
        y += 34

    image.save(PNG_PATH, "PNG")


def svg_text_multiline(lines, x, y, size, weight="400", fill="#111827", anchor="middle", line_height=1.25):
    tspans = []
    for i, line in enumerate(lines):
        dy = "0" if i == 0 else f"{size * line_height}"
        tspans.append(f'<tspan x="{x}" dy="{dy}">{html.escape(line)}</tspan>')
    return f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{fill}" text-anchor="{anchor}" font-family="Arial, Segoe UI, sans-serif">{"".join(tspans)}</text>'


def make_svg():
    header_y = 160
    header_h = 96
    card_y = 330
    card_h = 230

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
        '<rect width="100%" height="100%" fill="#FFFFFF"/>',
        f'<text x="{MARGIN_X}" y="76" font-size="42" font-weight="700" fill="#111827" font-family="Arial, Segoe UI, sans-serif">{html.escape(TITLE)}</text>',
        f'<text x="{MARGIN_X}" y="120" font-size="24" fill="#475569" font-family="Arial, Segoe UI, sans-serif">Сверху указана система, внутри блока — действие на этом этапе.</text>',
        '<defs><marker id="arrow" markerWidth="12" markerHeight="12" refX="10" refY="6" orient="auto" markerUnits="strokeWidth"><path d="M2,2 L10,6 L2,10 z" fill="#334155"/></marker></defs>',
    ]

    for i, lane in enumerate(lanes):
        x = MARGIN_X + i * (COL_W + COL_GAP)
        parts.append(f'<rect x="{x}" y="{header_y}" width="{COL_W}" height="{header_h}" rx="16" fill="{lane["color"]}" stroke="#CBD5E1" stroke-width="2"/>')
        parts.append(svg_text_multiline(lane["system"].split("\n"), x + COL_W / 2, header_y + 41, 27, "700", "#0F172A"))

        parts.append(f'<rect x="{x}" y="{card_y}" width="{COL_W}" height="{card_h}" rx="16" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="2"/>')
        parts.append(f'<path d="M{x + 16},{card_y} H{x + COL_W - 16} Q{x + COL_W},{card_y} {x + COL_W},{card_y + 16} V{card_y + 12} H{x} V{card_y + 16} Q{x},{card_y} {x + 16},{card_y} Z" fill="{lane["accent"]}"/>')
        parts.append(f'<text x="{x + COL_W / 2}" y="{card_y + 66}" font-size="29" font-weight="700" fill="#111827" text-anchor="middle" font-family="Arial, Segoe UI, sans-serif">{html.escape(lane["title"])}</text>')
        parts.append(svg_text_multiline(lane["lines"], x + COL_W / 2, card_y + 121, 25, "400", "#334155", "middle", 1.35))

    for i in range(COLS - 1):
        x1 = MARGIN_X + i * (COL_W + COL_GAP) + COL_W + 5
        x2 = MARGIN_X + (i + 1) * (COL_W + COL_GAP) - 12
        y = card_y + card_h / 2
        parts.append(f'<line x1="{x1}" y1="{y}" x2="{x2}" y2="{y}" stroke="#334155" stroke-width="4" marker-end="url(#arrow)"/>')

    feedback_y = 725
    db_center_x = MARGIN_X + 2 * (COL_W + COL_GAP) + COL_W // 2
    mon_center_x = MARGIN_X + 6 * (COL_W + COL_GAP) + COL_W // 2
    points = f"{mon_center_x},{card_y + card_h + 24} {mon_center_x},{feedback_y} {db_center_x},{feedback_y} {db_center_x},{card_y + card_h + 30}"
    parts.append(f'<polyline points="{points}" fill="none" stroke="#64748B" stroke-width="3" stroke-dasharray="14 10"/>')
    parts.append(f'<polygon points="{db_center_x},{card_y + card_h + 24} {db_center_x - 9},{card_y + card_h + 42} {db_center_x + 9},{card_y + card_h + 42}" fill="#64748B"/>')
    parts.append(f'<rect x="{db_center_x + 110}" y="{feedback_y - 32}" width="{mon_center_x - db_center_x - 220}" height="52" rx="22" fill="#F8FAFC" stroke="#CBD5E1"/>')
    parts.append(f'<text x="{(db_center_x + mon_center_x) / 2}" y="{feedback_y + 1}" font-size="24" fill="#475569" text-anchor="middle" font-family="Arial, Segoe UI, sans-serif">обратная связь: результаты сделок возвращаются в историческую базу</text>')

    parts.append(f'<text x="{W / 2}" y="900" font-size="24" fill="#475569" text-anchor="middle" font-family="Arial, Segoe UI, sans-serif">Исторический backtest проверяет механику стратегий; целевой режим добавляет real-time LLM-классификацию и demo-исполнение через API.</text>')
    parts.append("</svg>")
    SVG_PATH.write_text("\n".join(parts), encoding="utf-8")


if __name__ == "__main__":
    make_png()
    make_svg()
    print(PNG_PATH)
    print(SVG_PATH)
