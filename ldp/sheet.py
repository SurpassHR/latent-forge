"""Contact sheets: twelve labelled thumbnails in one image, one screen at a time.

Reviewing four hundred frames through the studio's large gallery cards costs
four screenshots per dozen images. A contact sheet is the same judgement at
1/4 the round trips: numbered 3x4 grid for the agent, plus an HTML page that a
person can open on the same files.
"""

from __future__ import annotations

import math

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
SOURCES = {"raw": "", "probe": "_probe", "rejected": "_rejected", "reserve": "_reserve"}
CELL = 384
COLS = 3
BACKGROUND = (22, 22, 26)


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def collect(raw_dir: Path, *, source: str = "raw", video: str = "",
            page: int = 1, per_page: int = 12) -> dict:
    """One page of a source folder, ordered by filename."""
    if source not in SOURCES:
        raise ValueError(f"source 取 {', '.join(SOURCES)}")
    base = raw_dir / SOURCES[source] if SOURCES[source] else raw_dir
    if not base.is_dir():
        raise ValueError(f"没有目录 {base}")
    files = sorted(p for p in base.iterdir()
                   if p.is_file() and p.suffix.lower() in IMAGE_EXTS)
    if video:
        files = [p for p in files if p.stem.startswith(video)]
    pages = max(1, math.ceil(len(files) / max(1, per_page)))
    page = min(max(1, page), pages)
    chunk = files[(page - 1) * per_page: page * per_page]
    return {"files": chunk, "page": page, "pages": pages, "total": len(files),
            "source_dir": base}


def render(paths: list[Path], out_path: Path, *, cols: int = COLS, cell: int = CELL) -> dict:
    """Draw a numbered grid; missing files leave a dark cell (never a crash)."""
    rows = max(1, math.ceil(len(paths) / cols))
    gap = 8
    width = cols * cell + (cols + 1) * gap
    height = rows * cell + (rows + 1) * gap
    sheet = Image.new("RGB", (width, height), BACKGROUND)
    draw = ImageDraw.Draw(sheet)
    font = _font(28)
    for index, path in enumerate(paths, 1):
        col, row = (index - 1) % cols, (index - 1) // cols
        x, y = gap + col * (cell + gap), gap + row * (cell + gap)
        try:
            with Image.open(path) as im:
                thumb = im.convert("RGB")
                thumb.thumbnail((cell - 8, cell - 8), Image.LANCZOS)
                sheet.paste(thumb, (x + (cell - thumb.width) // 2,
                                    y + (cell - thumb.height) // 2))
        except Exception:  # noqa: BLE001 - a broken image is a review finding
            draw.rectangle([x, y, x + cell - 1, y + cell - 1], outline=(90, 90, 100))
        label = str(index)
        box = draw.textbbox((0, 0), label, font=font)
        draw.rectangle([x + 6, y + 6, x + 14 + box[2], y + 12 + box[3]], fill=(0, 0, 0))
        draw.text((x + 10, y + 7), label, font=font, fill=(255, 255, 255))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, "JPEG", quality=85)
    return {"sheet": str(out_path), "width": width, "height": height,
            "images": [p.name for p in paths]}


def _html(name: str, page: dict, url_prefix: str, cols: int) -> str:
    cells = []
    for index, path in enumerate(page["files"], 1):
        rel = f"{url_prefix}/{path.name}"
        cells.append(
            f'<figure><a href="{rel}"><img src="{rel}" loading="lazy"></a>'
            f'<figcaption>{index}. {path.name}</figcaption></figure>')
    return ("<!doctype html><meta charset='utf-8'>"
            f"<title>{name} — {page['source_dir'].name} p{page['page']}</title>"
            "<style>body{background:#16161a;color:#ddd;font:13px/1.4 -apple-system,"
            "sans-serif;margin:16px}h1{font-size:15px;font-weight:600}"
            "main{display:grid;grid-template-columns:repeat(" + str(cols) + ",1fr);"
            "gap:10px}figure{margin:0;background:#202027;padding:6px;border-radius:6px}"
            "img{width:100%;display:block}figcaption{margin-top:4px;color:#9a9aa8;"
            "word-break:break-all}</style>"
            f"<h1>{name} · {page['source_dir'].name} · 第 {page['page']}/{page['pages']} 页"
            f" · 共 {page['total']} 张</h1><main>{''.join(cells)}</main>")


def build(raw_dir: Path, data_dir: Path, name: str, *, source: str = "raw",
          video: str = "", page: int = 1, per_page: int = 12,
          cols: int = COLS) -> dict:
    """Write the JPG sheet and its HTML twin under ``data/review/<name>/``."""
    picked = collect(raw_dir, source=source, video=video, page=page, per_page=per_page)
    out = data_dir / "review" / name
    # the video token keeps per-episode probe sheets from overwriting each other
    tag = f"-{video}" if video else ""
    stem = f"sheet-{source}{tag}-{picked['page']}"
    meta = render(picked["files"], out / f"{stem}.jpg", cols=cols)
    sub = SOURCES[source]
    url_prefix = f"/data/raw/{name}/{sub}".rstrip("/")
    (out / f"{stem}.html").write_text(
        _html(name, picked, url_prefix, cols), encoding="utf-8")
    return {
        **meta, "page": picked["page"], "pages": picked["pages"],
        "total": picked["total"], "source": source,
        "html": str(out / f"{stem}.html"),
        "url": f"/data/review/{name}/{stem}.html",
        "sheet_url": f"/data/review/{name}/{stem}.jpg",
        "files": [p.name for p in picked["files"]],
    }
