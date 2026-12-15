"""PNG 帧序列 → 960×480 GIF（2x 最近邻放大，保持像素感）。

用法: python scripts/make_gif.py [--src /tmp/kg_frames] [--fps 15] [--max-mb 1.5]
体积超限时自动降帧率重合成（15fps → 12fps → 10fps）。
"""
import argparse
import pathlib

from PIL import Image

OUT = pathlib.Path(__file__).resolve().parent.parent / "assets" / "demo.gif"


def build(src: pathlib.Path, fps: int, out: pathlib.Path) -> float:
    frames = sorted(src.glob("f_*.png"))
    if not frames:
        raise SystemExit(f"no frames in {src}")
    step = max(1, round(15 / fps))           # 从 15fps 母带降采样
    picked = frames[::step]
    imgs = []
    for f in picked:
        im = Image.open(f).convert("RGB")
        im = im.resize((960, 480), Image.NEAREST)
        imgs.append(im.convert("P", palette=Image.ADAPTIVE, colors=64))
    imgs[0].save(out, save_all=True, append_images=imgs[1:],
                 duration=round(1000 / fps), loop=0, optimize=True)
    return out.stat().st_size / 1024 / 1024


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--src", type=pathlib.Path, default=pathlib.Path("/tmp/kg_frames"))
    parser.add_argument("--fps", type=int, default=15)
    parser.add_argument("--max-mb", type=float, default=1.5)
    args = parser.parse_args()

    size = None
    for fps in (args.fps, 12, 10):
        size = build(args.src, fps, OUT)
        print(f"fps={fps}: {OUT} = {size:.2f} MB")
        if size <= args.max_mb:
            print("OK")
            return
        print("超限，降帧重试...")
    raise SystemExit(f"仍超限: {size:.2f} MB > {args.max_mb} MB")


if __name__ == "__main__":
    main()
