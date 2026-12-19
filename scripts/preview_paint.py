"""Render planned mouse paths locally without a provider, Windows or desktop input."""
import argparse
from pathlib import Path
import sys
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from freefall import paint


def render(lines):
    return render_plan(paint.paths(lines))


def render_plan(plan):
    swatches = {rgb: (i, -1) for i, rgb in enumerate(paint.COLORS)}
    keys = {point: "#" + rgb for rgb, point in swatches.items()}
    canvas = paint.Canvas(0, (0, 0, 960, 720), (-1, -1), swatches)
    image = Image.new("RGB", (1922, 1442), "white")
    pen = ImageDraw.Draw(image)
    color = "black"
    for stroke in paint.moves(plan, canvas):
        if len(stroke) == 1:
            color = keys.get(stroke[0], color)
        else:
            pen.line([(2*x, 2*y) for x, y in stroke], fill=color, width=5, joint="curve")
    return image.resize((961, 721), Image.Resampling.LANCZOS)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    render(args.plan.read_text(encoding="utf-8-sig").splitlines()).save(args.output, format="PNG")
