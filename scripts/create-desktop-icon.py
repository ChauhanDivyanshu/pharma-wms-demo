from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


output = Path(__file__).resolve().parents[1] / "desktop" / "assets" / "app.ico"
output.parent.mkdir(parents=True, exist_ok=True)
sizes = (16, 24, 32, 48, 64, 128, 256)
images = []
for size in sizes:
    image = Image.new("RGBA", (size, size), "#00444f")
    draw = ImageDraw.Draw(image)
    inset = max(1, size // 12)
    draw.rounded_rectangle((inset, inset, size - inset - 1, size - inset - 1), radius=max(2, size // 6), outline="#d9f0ef", width=max(1, size // 24))
    font_size = max(8, int(size * 0.39))
    try:
        font = ImageFont.truetype("arialbd.ttf", font_size)
    except OSError:
        font = ImageFont.load_default()
    text = "CF"
    box = draw.textbbox((0, 0), text, font=font)
    x = (size - (box[2] - box[0])) / 2 - box[0]
    y = (size - (box[3] - box[1])) / 2 - box[1]
    draw.text((x, y), text, fill="white", font=font)
    images.append(image)
images[-1].save(output, format="ICO", sizes=[(size, size) for size in sizes], append_images=images[:-1])
print(output)
