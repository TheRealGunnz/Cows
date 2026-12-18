
import math

from PIL import Image, ImageDraw

SIZE, SCALE = 256, 4
INK, WHITE, PINK = "#2b2320", "#fffaf2", "#f7a9a8"

def ellipse(d, cx, cy, rx, ry, fill, outline=INK, width=5):
    d.ellipse([v * SCALE for v in (cx - rx, cy - ry, cx + rx, cy + ry)],
              fill=fill, outline=outline, width=width * SCALE if outline else 0)

def part(canvas, pivot, angle, draw):
    layer = Image.new("RGBA", canvas.size)
    draw(ImageDraw.Draw(layer))
    canvas.alpha_composite(layer.rotate(
        angle, Image.Resampling.BICUBIC, center=[v * SCALE for v in pivot]))

def frame(blink=0.0, chew=0.0, ear=0.0, tilt=0.0):
    head = Image.new("RGBA", (SIZE * SCALE,) * 2)
    for side in (-1, 1):
        def horn(d, s=side):
            ellipse(d, 128 + s * 45, 50, 13, 27, "#f3d9a4")

        def ear_shape(d, s=side):
            ellipse(d, 128 + s * 88, 88, 30, 18, INK if s < 0 else WHITE)
            ellipse(d, 128 + s * 88, 90, 17, 8, PINK, None)

        part(head, (128 + side * 45, 70), -side * 18, horn)
        part(head, (128 + side * 60, 88), -side * (-14 + ear), ear_shape)

    d = ImageDraw.Draw(head)
    ellipse(d, 128, 120, 66, 78, WHITE)
    mask = Image.new("L", head.size)
    ellipse(ImageDraw.Draw(mask), 128, 120, 62, 74, 255, None)
    patch = Image.new("RGBA", head.size)
    ellipse(ImageDraw.Draw(patch), 88, 92, 42, 48, INK, None)
    head.paste(patch, (0, 0), Image.composite(
        patch.getchannel("A"), Image.new("L", head.size), mask))
    ellipse(d, 128, 46, 24, 13, INK, None)

    for x in (99, 157):
        ry = 17 * (1 - blink)
        if blink == 1:
            d.arc([v * SCALE for v in (x - 13, 96, x + 13, 114)], 20, 160,
                  WHITE if x < 128 else INK, 5 * SCALE)
            continue
        ellipse(d, x, 106, 14, ry, "white", INK, 3)
        if blink < 0.6:
            ellipse(d, x + 1, 108, 8, min(10, ry - 3), INK, None)
            ellipse(d, x + 4, 103, 3, min(3, ry / 4), "white", None)

    ellipse(d, 128 + chew * 7, 189 + abs(chew) * 3, 40, 26, "#f08f90")
    ellipse(d, 128 + chew * 2, 167, 60, 34, PINK)
    for side in (-1, 1):
        ellipse(d, 128 + chew * 2 + side * 24, 160, 7, 10, "#a8505a", None)
    d.arc([v * SCALE for v in (102 + chew * 2, 158, 154 + chew * 2, 190)],
          25, 155, INK, 5 * SCALE)

    head = head.rotate(tilt, Image.Resampling.BICUBIC,
                       center=(128 * SCALE, 150 * SCALE))
    canvas = Image.new("RGBA", head.size)
    d = ImageDraw.Draw(canvas)
    d.rounded_rectangle((0, 0, SIZE * SCALE - 1, SIZE * SCALE - 1),
                        56 * SCALE, fill="#8fd16a")
    canvas.alpha_composite(head)
    return canvas.resize((SIZE, SIZE), Image.Resampling.LANCZOS)

def main():
    count = 24
    blinks = {7: 0.6, 8: 1, 9: 0.6}
    frames = []
    for i in range(count):
        turn = 2 * math.pi * i / count
        flick = 14 * math.sin(math.pi * (i - 14) / 3) if 14 <= i <= 20 else 0
        frames.append(frame(blinks.get(i, 0), math.sin(3 * turn), flick,
                            3 * math.sin(turn)))
    frames = [f.quantize(48, Image.Quantize.FASTOCTREE).convert("RGBA")
              for f in frames]
    frames[0].save("static/logo.png", save_all=True, append_images=frames[1:],
                   duration=90, loop=0, optimize=True)
    sheet = Image.new("RGBA", (SIZE * 4, SIZE), "white")
    for n, i in enumerate((0, 2, 8, 15)):
        sheet.alpha_composite(frames[i], (n * SIZE, 0))
    return sheet

if __name__ == "__main__":
    import sys
    sheet = main()
    if len(sys.argv) > 1:
        sheet.save(sys.argv[1])
