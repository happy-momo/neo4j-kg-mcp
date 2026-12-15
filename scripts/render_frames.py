"""Playwright headless 截帧：载入 docs/index.html?mode=record，按 __kgSeek 逐帧渲染截屏。

用法: python scripts/render_frames.py [--fps 15] [--out /tmp/kg_frames]
产出 480x240 PNG 帧序列（合成由 make_gif.py 完成）。
"""
import argparse
import pathlib

from playwright.sync_api import sync_playwright

DURATION = 18  # 与 docs/index.html 的 KG_TIMELINE.DURATION 一致


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fps", type=int, default=15)
    parser.add_argument("--out", type=pathlib.Path, default=pathlib.Path("/tmp/kg_frames"))
    args = parser.parse_args()

    page_url = (pathlib.Path(__file__).resolve().parent.parent / "docs" / "index.html").as_uri()
    n_frames = args.fps * DURATION

    args.out.mkdir(parents=True, exist_ok=True)
    for old in args.out.glob("f_*.png"):
        old.unlink()

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--force-device-scale-factor=1"])
        page = browser.new_page(viewport={"width": 480, "height": 240})
        page.goto(page_url + "?mode=record")
        page.wait_for_function("() => window.__kgSeek !== undefined")
        page.wait_for_timeout(500)   # 等首帧渲染稳定

        for i in range(n_frames):
            t = i / args.fps
            page.evaluate(f"window.__kgSeek({t})")
            # 等 rAF 消费 seek 并完成渲染（rAF 周期 ~16.7ms，双帧等待更稳）
            page.evaluate("""() => new Promise(r => requestAnimationFrame(
                                () => requestAnimationFrame(r)))""")
            page.screenshot(path=str(args.out / f"f_{i:04d}.png"))
            if i % 30 == 0:
                print(f"  {i}/{n_frames}")
        browser.close()
    print(f"done: {n_frames} frames -> {args.out}")


if __name__ == "__main__":
    main()
