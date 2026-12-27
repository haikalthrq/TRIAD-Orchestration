#!/usr/bin/env python3
"""Universal neutral-screenshot resizer & 1-turn labeled contact-sheet builder.

Shrinks high-res captures to 1024-1280px JPEGs for Reviewer Pass 1 while creating
ONE labeled grid contact sheet so the Orchestrator verifies framing in 1 read turn
instead of N sequential turns.

Requires: Pillow (`pip install pillow`)
"""
from __future__ import annotations

import argparse
import math
import pathlib
from PIL import Image, ImageDraw, ImageFont


def resize_to_jpeg(src: pathlib.Path, dst: pathlib.Path, max_width: int, quality: int) -> tuple[int, int, int, int]:
    orig_bytes = src.stat().st_size
    im = Image.open(src).convert("RGB")
    w, h = im.size
    if w > max_width:
        nh = int(round(h * max_width / w))
        im = im.resize((max_width, nh), Image.Resampling.LANCZOS)
        w, h = im.size
    dst.parent.mkdir(parents=True, exist_ok=True)
    im.save(dst, format="JPEG", quality=quality, optimize=True)
    return w, h, orig_bytes, dst.stat().st_size


def build_contact_sheet(images: list[pathlib.Path], out_path: pathlib.Path, cols: int, thumb_w: int = 480) -> pathlib.Path:
    if not images:
        raise ValueError("No input images provided for contact sheet")

    loaded: list[tuple[str, Image.Image]] = []
    for p in images:
        im = Image.open(p).convert("RGB")
        w, h = im.size
        th = int(round(h * thumb_w / w))
        loaded.append((p.name, im.resize((thumb_w, th), Image.Resampling.LANCZOS)))

    pad = 12
    label_h = 26
    cell_h = max(im.size[1] for _, im in loaded) + label_h
    cols = max(1, min(cols, len(loaded)))
    rows = math.ceil(len(loaded) / cols)

    sheet_w = cols * thumb_w + (cols + 1) * pad
    sheet_h = rows * cell_h + (rows + 1) * pad
    sheet = Image.new("RGB", (sheet_w, sheet_h), (24, 26, 30))
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default()

    for idx, (label, thumb) in enumerate(loaded):
        r, c = divmod(idx, cols)
        x = pad + c * (thumb_w + pad)
        y = pad + r * (cell_h + pad)
        draw.rectangle([x, y, x + thumb_w, y + label_h], fill=(38, 42, 48))
        draw.text((x + 8, y + 6), f"[{idx + 1}] {label}", fill=(235, 240, 245), font=font)
        sheet.paste(thumb, (x, y + label_h))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, format="JPEG", quality=82, optimize=True)
    return out_path


def _fit_tile(im: Image.Image, target_w: int, target_h: int, bg_rgb: tuple[int, int, int] = (24, 26, 30)) -> Image.Image:
    cw, ch = im.size
    if cw <= 0 or ch <= 0:
        return Image.new("RGB", (target_w, target_h), bg_rgb)
    scale = min(target_w / cw, target_h / ch)
    nw, nh = max(1, int(round(cw * scale))), max(1, int(round(ch * scale)))
    resized = im.resize((nw, nh), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (target_w, target_h), bg_rgb)
    canvas.paste(resized, ((target_w - nw) // 2, (target_h - nh) // 2))
    return canvas


def build_comparison_sheet(
    pairs: list[tuple[pathlib.Path, pathlib.Path]],
    out_path: pathlib.Path,
    tile_w: int = 640,
    quality: int = 88,
) -> pathlib.Path:
    """Build a 2-column side-by-side comparison sheet (REF on left, CANDIDATE on right) for visual-parity QA."""
    if not pairs:
        raise ValueError("No image pairs provided for comparison sheet")

    rows_loaded: list[tuple[str, Image.Image, str, Image.Image]] = []
    max_h = 0
    for idx, (ref_p, cand_p) in enumerate(pairs, 1):
        with Image.open(ref_p) as raw_ref:
            ref_im = raw_ref.convert("RGB")
        with Image.open(cand_p) as raw_cand:
            cand_im = raw_cand.convert("RGB")
        rh = max(1, int(round(ref_im.size[1] * tile_w / ref_im.size[0])))
        ch = max(1, int(round(cand_im.size[1] * tile_w / cand_im.size[0])))
        max_h = max(max_h, min(max(rh, ch), tile_w))
        rows_loaded.append((f"REF [{idx}]: {ref_p.name}", ref_im, f"CANDIDATE [{idx}]: {cand_p.name}", cand_im))

    pad = 12
    label_h = 26
    tile_h = max(120, max_h)
    max_lbl_chars = max(16, (tile_w - 16) // 6)
    sheet_w = 2 * tile_w + 3 * pad
    sheet_h = len(rows_loaded) * (tile_h + label_h) + (len(rows_loaded) + 1) * pad
    sheet = Image.new("RGB", (sheet_w, sheet_h), (24, 26, 30))
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default()

    for r, (ref_lbl, ref_im, cand_lbl, cand_im) in enumerate(rows_loaded):
        y = pad + r * (tile_h + label_h + pad)
        for c, (lbl, im) in enumerate(((ref_lbl, ref_im), (cand_lbl, cand_im))):
            x = pad + c * (tile_w + pad)
            clipped = lbl if len(lbl) <= max_lbl_chars else (lbl[: max_lbl_chars - 3] + "...")
            draw.rectangle([x, y, x + tile_w, y + label_h], fill=(38, 42, 48))
            draw.text((x + 8, y + 6), clipped, fill=(235, 240, 245), font=font)
            sheet.paste(_fit_tile(im, tile_w, tile_h), (x, y + label_h))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, format="JPEG", quality=quality, optimize=True)
    return out_path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Resize neutral views, build a 1-turn Orchestrator contact sheet, and/or build REF vs CANDIDATE comparison sheets."
    )
    ap.add_argument("--inputs", nargs="*", default=[], help="Input image files (or pairs of src=dst_name)")
    ap.add_argument(
        "--pair",
        action="append",
        nargs=2,
        metavar=("REF", "CANDIDATE"),
        default=[],
        help="Repeatable side-by-side ground-truth pair (REF on left, CANDIDATE on right)",
    )
    ap.add_argument("--out-dir", required=True, help="Output directory for resized neutral JPEGs")
    ap.add_argument("--sheet", default="", help="Contact sheet output path (default: <out-dir>/contact_sheet.jpg)")
    ap.add_argument("--pair-out", default="", help="Comparison sheet output path (default: <out-dir>/compare_pair.jpg)")
    ap.add_argument("--max-width", type=int, default=1280, help="Max width in px for individual neutral JPEGs")
    ap.add_argument("--quality", type=int, default=82, help="JPEG quality (default 82)")
    ap.add_argument("--cols", type=int, default=4, help="Grid columns for contact sheet")
    ap.add_argument("--thumb-width", type=int, default=480, help="Thumbnail width per tile")
    ap.add_argument("--pair-width", type=int, default=640, help="Tile width per side in --pair comparison sheets (default 640)")
    args = ap.parse_args(argv)

    if not args.inputs and not args.pair:
        ap.error("at least one of --inputs or --pair is required")

    out_dir = pathlib.Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    outputs: list[pathlib.Path] = []
    tot_in, tot_out = 0, 0
    for spec in args.inputs:
        if "=" in spec and not pathlib.Path(spec).exists():
            src_s, dst_name = spec.split("=", 1)
            src = pathlib.Path(src_s)
            dst = out_dir / dst_name
        else:
            src = pathlib.Path(spec)
            dst = out_dir / (src.stem + ".jpg")
        w, h, b_in, b_out = resize_to_jpeg(src, dst, args.max_width, args.quality)
        tot_in += b_in
        tot_out += b_out
        outputs.append(dst)
        print(f"VIEW {dst.name}: {w}x{h} {b_in}B -> {b_out}B")

    if outputs:
        sheet_path = pathlib.Path(args.sheet) if args.sheet else (out_dir / "contact_sheet.jpg")
        build_contact_sheet(outputs, sheet_path, args.cols, args.thumb_width)
        pct = (1.0 - tot_out / tot_in) * 100.0 if tot_in else 0.0
        print(f"CONTACT_SHEET {sheet_path} ({sheet_path.stat().st_size}B) tiles={len(outputs)}")
        print(f"TOTAL_VIEWS_BYTES {tot_in}B -> {tot_out}B (delta={pct:+.1f}%)")

    if args.pair:
        pair_paths = [(pathlib.Path(r), pathlib.Path(c)) for r, c in args.pair]
        pair_out = pathlib.Path(args.pair_out) if args.pair_out else (out_dir / "compare_pair.jpg")
        build_comparison_sheet(pair_paths, pair_out, tile_w=args.pair_width, quality=max(args.quality, 86))
        print(f"COMPARE_SHEET {pair_out} ({pair_out.stat().st_size}B) pairs={len(pair_paths)}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
