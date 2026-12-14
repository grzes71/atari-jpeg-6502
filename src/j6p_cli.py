"""Command line for the J6P codec.

  j6p encode picture.png out.j6p --quality 30 [--mode E] [--preview out.png]
  j6p decode in.j6p out.png [--scale 2]
  j6p info in.j6p
  j6p xex in.j6p view.xex [--mads path]
  j6p prepare photo.png picture.png [--mode E] [--dither]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


import j6p
import prepare_image


def _encode(args: argparse.Namespace) -> int:
    picture = j6p.load_png(args.input, args.mode)
    data = j6p.encode(picture, args.quality)
    args.output.write_bytes(data)
    decoded = j6p.decode(data)
    changed = int((decoded.pixels != picture.pixels).sum())
    h, w = picture.pixels.shape
    raw = w * h * (2 if picture.ncolors == 4 else 1) // 8
    print(
        f"{args.output}: mode {picture.mode} {w}x{h}, quality {args.quality}, "
        f"{len(data)} bytes ({100 * len(data) / raw:.1f}% of {raw}), {changed} pixels changed"
    )
    if args.preview:
        j6p.save_png(decoded, args.preview, args.scale)
    return 0


def _decode(args: argparse.Namespace) -> int:
    picture = j6p.decode(args.input.read_bytes())
    j6p.save_png(picture, args.output, args.scale)
    h, w = picture.pixels.shape
    print(f"{args.output}: mode {picture.mode} {w}x{h}, colors {picture.colors}")
    return 0


def _info(args: argparse.Namespace) -> int:
    data = args.input.read_bytes()
    magic, antic, w, h, colors, template, length = j6p.HEADER.unpack_from(data)
    mode = j6p.MODE_BY_BYTE.get(antic, "?")
    ncolors = j6p.MODES[mode][1] if mode in j6p.MODES else 0
    print(f"magic {magic!r}, mode {mode}, {w}x{h}, colors {list(colors[:ncolors])}")
    print(f"template {template}, table {j6p.table_size(ncolors, template)} bytes, bitstream {length} bytes, file {len(data)} bytes")
    return 0


def _xex(args: argparse.Namespace) -> int:
    import j6p_6502

    data = args.input.read_bytes()
    j6p.decode(data)  # validate before assembling
    xex, _ = j6p_6502.build_viewer(data, args.mads)
    args.output.write_bytes(xex)
    print(f"{args.output}: viewer {len(xex)} bytes")
    return 0


def _prepare(args: argparse.Namespace) -> int:
    from PIL import Image

    image, registers = prepare_image.convert(Image.open(args.input), args.mode, args.dither)
    prepare_image.save(image, registers, args.output)
    print(f"{args.output}: {image.size[0]}x{image.size[1]} mode {args.mode}, colors {registers}")
    return 0


def quality_arg(text: str) -> int:
    value = int(text)
    if not 1 <= value <= 100:
        raise argparse.ArgumentTypeError("quality must be between 1 (lossless) and 100 (most lossy)")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="j6p", description="J6P picture codec for Atari ANTIC D/E/F")
    sub = parser.add_subparsers(dest="command", required=True)

    enc = sub.add_parser("encode", help="indexed PNG -> .j6p")
    enc.add_argument("input", type=Path)
    enc.add_argument("output", type=Path)
    enc.add_argument("-q", "--quality", type=quality_arg, default=1, help="1 = lossless ... 100 = most lossy (default 1)")
    enc.add_argument("--mode", choices=sorted(j6p.MODES), help="ANTIC mode (default: E for 4 colors, F for 2 colors wider than 160)")
    enc.add_argument("--preview", type=Path, help="also write the decoded picture as PNG")
    enc.add_argument("--scale", type=int, default=2, help="preview scale (default 2)")
    enc.set_defaults(func=_encode)

    dec = sub.add_parser("decode", help=".j6p -> PNG")
    dec.add_argument("input", type=Path)
    dec.add_argument("output", type=Path)
    dec.add_argument("--scale", type=int, default=1)
    dec.set_defaults(func=_decode)

    info = sub.add_parser("info", help="show a .j6p header")
    info.add_argument("input", type=Path)
    info.set_defaults(func=_info)

    xex = sub.add_parser("xex", help=".j6p -> Atari viewer .xex (needs MADS)")
    xex.add_argument("input", type=Path)
    xex.add_argument("output", type=Path)
    xex.add_argument("--mads", help="path to the MADS assembler (default: $MADS or PATH)")
    xex.set_defaults(func=_xex)

    prep = sub.add_parser("prepare", help="RGB picture -> indexed PNG for a mode")
    prep.add_argument("input", type=Path)
    prep.add_argument("output", type=Path)
    prep.add_argument("--mode", choices=sorted(j6p.MODES), default="E")
    prep.add_argument("--dither", action="store_true")
    prep.set_defaults(func=_prepare)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (j6p.J6PError, OSError, RuntimeError) as exc:
        print(f"j6p: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
