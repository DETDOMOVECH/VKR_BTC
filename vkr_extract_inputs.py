from __future__ import annotations

import json
from pathlib import Path

import fitz
from ftfy import fix_text
from docx import Document


PDF_PATH = Path("input/vkr_intermediate.pdf")
TASK_PATH = Path("input/vkr_task.docx")
OUT_DIR = Path.cwd() / "vkr_extracted"


def clean_text(text: str) -> str:
    return fix_text(text or "").replace("\u00a0", " ").strip()


def text_in_rect(page: fitz.Page, rect: fitz.Rect) -> str:
    words = page.get_text("words")
    selected: list[tuple[float, float, str]] = []
    for x0, y0, x1, y1, word, *_ in words:
        word_rect = fitz.Rect(x0, y0, x1, y1)
        if word_rect.intersects(rect):
            selected.append((round(y0, 1), round(x0, 1), word))
    selected.sort()
    return clean_text(" ".join(word for _, _, word in selected))


def extract_pdf() -> dict:
    doc = fitz.open(PDF_PATH)
    pages: list[dict] = []
    annotations: list[dict] = []

    for page_index, page in enumerate(doc, start=1):
        text = clean_text(page.get_text("text"))
        pages.append({"page": page_index, "text": text})

        annot = page.first_annot
        while annot:
            info = annot.info or {}
            rect = [round(x, 2) for x in annot.rect]
            annot_rect = annot.rect
            content = clean_text(info.get("content") or "")
            selected_text = text_in_rect(page, annot_rect)
            annotations.append(
                {
                    "page": page_index,
                    "type": annot.type[1],
                    "content": content,
                    "selected_text": selected_text,
                    "title": clean_text(info.get("title") or ""),
                    "subject": clean_text(info.get("subject") or ""),
                    "rect": rect,
                }
            )
            annot = annot.next

    return {"pages": pages, "annotations": annotations}


def iter_docx_text(document: Document) -> list[str]:
    chunks: list[str] = []
    for paragraph in document.paragraphs:
        text = clean_text(paragraph.text)
        if text:
            chunks.append(text)

    for table in document.tables:
        for row in table.rows:
            cells = [clean_text(cell.text).replace("\n", " ") for cell in row.cells]
            if any(cells):
                chunks.append(" | ".join(cells))
    return chunks


def extract_docx() -> dict:
    document = Document(TASK_PATH)
    return {"text_blocks": iter_docx_text(document)}


def main() -> None:
    OUT_DIR.mkdir(exist_ok=True)

    pdf_data = extract_pdf()
    task_data = extract_docx()

    (OUT_DIR / "pdf_pages.json").write_text(
        json.dumps(pdf_data["pages"], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (OUT_DIR / "pdf_annotations.json").write_text(
        json.dumps(pdf_data["annotations"], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (OUT_DIR / "assignment_text.json").write_text(
        json.dumps(task_data["text_blocks"], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    pdf_text = "\n\n".join(f"[стр. {p['page']}]\n{p['text']}" for p in pdf_data["pages"])
    assignment_text = "\n".join(task_data["text_blocks"])

    (OUT_DIR / "pdf_text.txt").write_text(pdf_text, encoding="utf-8")
    (OUT_DIR / "assignment_text.txt").write_text(assignment_text, encoding="utf-8")

    print(
        json.dumps(
            {
                "pdf_pages": len(pdf_data["pages"]),
                "pdf_annotations": len(pdf_data["annotations"]),
                "assignment_blocks": len(task_data["text_blocks"]),
                "out_dir": str(OUT_DIR),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
