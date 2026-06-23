from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
import html
import textwrap


OUT_DIR = Path(__file__).resolve().parent
PNG_PATH = OUT_DIR / "bybit_execution_flow.png"
SVG_PATH = OUT_DIR / "bybit_execution_flow.svg"

W, H = 1920, 1080
TITLE = "После LLM-сигнала: исполнение и учет paper/demo-сделки"
SUBTITLE = "TO-BE контур: LLM дает решение, backend создает сигнал, Bybit Demo API исполняет ордер, БД хранит результат сделки."
NOTE = "Целевое правило входа: should_trade = true, direction = LONG/SHORT, confidence >= 0.80. В прототипе жесткий порог не фиксировался."

cards = [
    {
        "n": "1",
        "title": "LLM приняла событие",
        "lines": ["BTC relevance", "LONG / SHORT / NEUTRAL", "confidence"],
        "tag": "llm_evaluations",
        "accent": "#7C3AED",
        "fill": "#F4F0FF",
    },
    {
        "n": "2",
        "title": "Создается сигнал",
        "lines": ["strategy_id", "direction", "planned_entry_time", "llm_confidence"],
        "tag": "strategy_signals",
        "accent": "#0284C7",
        "fill": "#EAF7FF",
    },
    {
        "n": "3",
        "title": "Проверка риска",
        "lines": ["дубликаты", "лимит риска", "активные позиции", "размер позиции"],
        "tag": "risk gate",
        "accent": "#B45309",
        "fill": "#FFF4D6",
    },
    {
        "n": "4",
        "title": "Запрос в Bybit",
        "lines": ["POST /v5/order/create", "Market order", "Buy для LONG", "Sell для SHORT"],
        "tag": "Bybit Demo API",
        "accent": "#16A34A",
        "fill": "#EAF8EA",
    },
    {
        "n": "5",
        "title": "Открытие позиции",
        "lines": ["BTCUSDT", "qty", "entry_time / price"],
        "tag": "paper/demo",
        "accent": "#16A34A",
        "fill": "#EAF8EA",
    },
    {
        "n": "6",
        "title": "Сопровождение",
        "lines": ["stop-loss", "trailing stop", "breakeven", "max hold"],
        "tag": "strategy rules",
        "accent": "#0284C7",
        "fill": "#EAF7FF",
    },
    {
        "n": "7",
        "title": "Закрытие сделки",
        "lines": ["stop-loss", "trailing", "breakeven", "timeout"],
        "tag": "exit logic",
        "accent": "#EA580C",
        "fill": "#FFF0E8",
    },
    {
        "n": "8",
        "title": "Учет результата",
        "lines": ["pnl_pct", "exit_reason", "MFE / MAE", "status"],
        "tag": "paper_trades",
        "accent": "#0F766E",
        "fill": "#E8F6F2",
    },
]


def font(name: str, size: int):
    for candidate in [
        Path("C:/Windows/Fonts") / name,
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("C:/Windows/Fonts/segoeui.ttf"),
    ]:
        if candidate.exists():
            return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default()


FONT_TITLE = font("arialbd.ttf", 40)
FONT_SUBTITLE = font("arial.ttf", 25)
FONT_NOTE = font("arial.ttf", 22)
FONT_NUM = font("arialbd.ttf", 26)
FONT_CARD_TITLE = font("arialbd.ttf", 29)
FONT_TEXT = font("arial.ttf", 24)
FONT_TAG = font("arialbd.ttf", 21)
FONT_LEDGER = font("arialbd.ttf", 25)


def rounded(draw, box, radius, fill, outline=None, width=1):
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


def text_center(draw, text, x, y, fnt, fill):
    bbox = draw.textbbox((0, 0), text, font=fnt)
    draw.text((x - (bbox[2] - bbox[0]) / 2, y), text, font=fnt, fill=fill)


def multiline_center(draw, lines, cx, y, fnt, fill, line_gap=3):
    for line in lines:
        wrapped = textwrap.wrap(line, width=24) or [line]
        for part in wrapped:
            bbox = draw.textbbox((0, 0), part, font=fnt)
            draw.text((cx - (bbox[2] - bbox[0]) / 2, y), part, font=fnt, fill=fill)
            y += 27 + line_gap
    return y


def arrow(draw, start, end, color="#334155", width=4):
    sx, sy = start
    ex, ey = end
    draw.line((sx, sy, ex, ey), fill=color, width=width)
    if abs(ex - sx) >= abs(ey - sy):
        if ex >= sx:
            head = [(ex, ey), (ex - 16, ey - 8), (ex - 16, ey + 8)]
        else:
            head = [(ex, ey), (ex + 16, ey - 8), (ex + 16, ey + 8)]
    else:
        if ey >= sy:
            head = [(ex, ey), (ex - 8, ey - 16), (ex + 8, ey - 16)]
        else:
            head = [(ex, ey), (ex - 8, ey + 16), (ex + 8, ey + 16)]
    draw.polygon(head, fill=color)


def card_box(i):
    margin_x = 72
    gap_x = 34
    card_w = (W - 2 * margin_x - 3 * gap_x) / 4
    card_h = 260
    top_y = 238
    bottom_y = 585
    if i < 4:
        x = margin_x + i * (card_w + gap_x)
        y = top_y
    else:
        reverse_pos = 7 - i
        x = margin_x + reverse_pos * (card_w + gap_x)
        y = bottom_y
    return int(x), int(y), int(x + card_w), int(y + card_h)


def draw_card(draw, item, box):
    x1, y1, x2, y2 = box
    cx = (x1 + x2) / 2
    rounded(draw, box, 18, "#FFFFFF", "#CBD5E1", 2)
    rounded(draw, (x1, y1, x2, y1 + 16), 18, item["accent"], item["accent"], 1)
    rounded(draw, (x1 + 20, y1 + 29, x1 + 68, y1 + 77), 24, item["fill"], item["accent"], 2)
    text_center(draw, item["n"], x1 + 44, y1 + 39, FONT_NUM, item["accent"])
    draw.text((x1 + 84, y1 + 37), item["title"], font=FONT_CARD_TITLE, fill="#111827")
    multiline_center(draw, item["lines"], cx, y1 + 96, FONT_TEXT, "#334155")
    tag_bbox = draw.textbbox((0, 0), item["tag"], font=FONT_TAG)
    tag_w = tag_bbox[2] - tag_bbox[0] + 34
    rounded(draw, (cx - tag_w / 2, y2 - 40, cx + tag_w / 2, y2 - 8), 16, item["fill"], item["accent"], 1)
    text_center(draw, item["tag"], cx, y2 - 35, FONT_TAG, item["accent"])


def make_png():
    img = Image.new("RGB", (W, H), "#FFFFFF")
    draw = ImageDraw.Draw(img)
    draw.text((72, 48), TITLE, font=FONT_TITLE, fill="#111827")
    draw.text((72, 101), SUBTITLE, font=FONT_SUBTITLE, fill="#475569")

    note_x, note_y, note_w, note_h = 72, 153, W - 144, 54
    rounded(draw, (note_x, note_y, note_x + note_w, note_y + note_h), 18, "#F8FAFC", "#CBD5E1", 1)
    draw.text((note_x + 24, note_y + 14), NOTE, font=FONT_NOTE, fill="#475569")

    boxes = [card_box(i) for i in range(8)]
    for item, box in zip(cards, boxes):
        draw_card(draw, item, box)

    for i in range(3):
        x1, y1, x2, y2 = boxes[i]
        nx1, ny1, nx2, ny2 = boxes[i + 1]
        arrow(draw, (x2 + 8, (y1 + y2) / 2), (nx1 - 12, (ny1 + ny2) / 2))
    x1, y1, x2, y2 = boxes[3]
    nx1, ny1, nx2, ny2 = boxes[4]
    arrow(draw, ((x1 + x2) / 2, y2 + 16), ((nx1 + nx2) / 2, ny1 - 16))
    for i in range(4, 7):
        x1, y1, x2, y2 = boxes[i]
        nx1, ny1, nx2, ny2 = boxes[i + 1]
        arrow(draw, (x1 - 8, (y1 + y2) / 2), (nx2 + 12, (ny1 + ny2) / 2))

    ledger_y = 925
    rounded(draw, (72, ledger_y, W - 72, ledger_y + 78), 20, "#F8FAFC", "#CBD5E1", 1)
    label = "Таблицы учета в БД:"
    draw.text((104, ledger_y + 25), label, font=FONT_LEDGER, fill="#111827")
    ledger_items = [
        ("llm_evaluations", "решение модели"),
        ("strategy_signals", "план сделки"),
        ("paper_trades", "фактический результат"),
    ]
    x = 430
    for idx, (name, desc) in enumerate(ledger_items):
        rounded(draw, (x, ledger_y + 18, x + 330, ledger_y + 60), 18, "#FFFFFF", "#CBD5E1", 1)
        text_center(draw, name, x + 165, ledger_y + 29, FONT_TAG, "#0F172A")
        text_center(draw, desc, x + 165, ledger_y + 66, FONT_NOTE, "#475569")
        x += 470
        if idx < 2:
            draw.text((x - 88, ledger_y + 25), "→", font=FONT_LEDGER, fill="#64748B")

    img.save(PNG_PATH, "PNG")


def svg_text(x, y, text, size, weight="400", fill="#111827", anchor="start"):
    return f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" fill="{fill}" text-anchor="{anchor}" font-family="Arial, Segoe UI, sans-serif">{html.escape(text)}</text>'


def svg_multiline(lines, cx, y, size=24, fill="#334155"):
    out = []
    for line in lines:
        out.append(svg_text(cx, y, line, size, "400", fill, "middle"))
        y += 30
    return "\n".join(out)


def make_svg():
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
        '<rect width="100%" height="100%" fill="#FFFFFF"/>',
        '<defs><marker id="arrow" markerWidth="12" markerHeight="12" refX="10" refY="6" orient="auto" markerUnits="strokeWidth"><path d="M2,2 L10,6 L2,10 z" fill="#334155"/></marker></defs>',
        svg_text(72, 80, TITLE, 40, "700"),
        svg_text(72, 128, SUBTITLE, 25, "400", "#475569"),
        '<rect x="72" y="153" width="1776" height="54" rx="18" fill="#F8FAFC" stroke="#CBD5E1"/>',
        svg_text(96, 188, NOTE, 22, "400", "#475569"),
    ]

    boxes = [card_box(i) for i in range(8)]
    for item, box in zip(cards, boxes):
        x1, y1, x2, y2 = box
        cx = (x1 + x2) / 2
        parts.append(f'<rect x="{x1}" y="{y1}" width="{x2 - x1}" height="{y2 - y1}" rx="18" fill="#FFFFFF" stroke="#CBD5E1" stroke-width="2"/>')
        parts.append(f'<rect x="{x1}" y="{y1}" width="{x2 - x1}" height="16" rx="8" fill="{item["accent"]}"/>')
        parts.append(f'<rect x="{x1 + 20}" y="{y1 + 29}" width="48" height="48" rx="24" fill="{item["fill"]}" stroke="{item["accent"]}" stroke-width="2"/>')
        parts.append(svg_text(x1 + 44, y1 + 62, item["n"], 26, "700", item["accent"], "middle"))
        parts.append(svg_text(x1 + 84, y1 + 61, item["title"], 29, "700", "#111827"))
        parts.append(svg_multiline(item["lines"], cx, y1 + 110, 24, "#334155"))
        tag_w = max(180, len(item["tag"]) * 12 + 40)
        parts.append(f'<rect x="{cx - tag_w / 2}" y="{y2 - 40}" width="{tag_w}" height="32" rx="16" fill="{item["fill"]}" stroke="{item["accent"]}"/>')
        parts.append(svg_text(cx, y2 - 17, item["tag"], 21, "700", item["accent"], "middle"))

    def line_arrow(sx, sy, ex, ey):
        parts.append(f'<line x1="{sx}" y1="{sy}" x2="{ex}" y2="{ey}" stroke="#334155" stroke-width="4" marker-end="url(#arrow)"/>')

    for i in range(3):
        x1, y1, x2, y2 = boxes[i]
        nx1, ny1, nx2, ny2 = boxes[i + 1]
        line_arrow(x2 + 8, (y1 + y2) / 2, nx1 - 12, (ny1 + ny2) / 2)
    x1, y1, x2, y2 = boxes[3]
    nx1, ny1, nx2, ny2 = boxes[4]
    line_arrow((x1 + x2) / 2, y2 + 16, (nx1 + nx2) / 2, ny1 - 16)
    for i in range(4, 7):
        x1, y1, x2, y2 = boxes[i]
        nx1, ny1, nx2, ny2 = boxes[i + 1]
        line_arrow(x1 - 8, (y1 + y2) / 2, nx2 + 12, (ny1 + ny2) / 2)

    ledger_y = 925
    parts.append(f'<rect x="72" y="{ledger_y}" width="{W - 144}" height="78" rx="20" fill="#F8FAFC" stroke="#CBD5E1"/>')
    parts.append(svg_text(104, ledger_y + 51, "Таблицы учета в БД:", 25, "700"))
    ledger_items = [
        ("llm_evaluations", "решение модели"),
        ("strategy_signals", "план сделки"),
        ("paper_trades", "фактический результат"),
    ]
    x = 430
    for idx, (name, desc) in enumerate(ledger_items):
        parts.append(f'<rect x="{x}" y="{ledger_y + 18}" width="330" height="42" rx="18" fill="#FFFFFF" stroke="#CBD5E1"/>')
        parts.append(svg_text(x + 165, ledger_y + 47, name, 21, "700", "#0F172A", "middle"))
        parts.append(svg_text(x + 165, ledger_y + 74, desc, 22, "400", "#475569", "middle"))
        x += 470
        if idx < 2:
            parts.append(svg_text(x - 88, ledger_y + 50, "→", 25, "700", "#64748B"))
    parts.append("</svg>")
    SVG_PATH.write_text("\n".join(parts), encoding="utf-8")


if __name__ == "__main__":
    make_png()
    make_svg()
    print(PNG_PATH)
    print(SVG_PATH)
