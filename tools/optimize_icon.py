from PIL import Image, ImageOps, ImageDraw


SRC = r"e:\BD课件\EMMC.DESIGN\assets\uavrc_logo.png"
DST = r"e:\BD课件\EMMC.DESIGN\assets\uavrc_logo.png"


def main() -> None:
    img = Image.open(SRC).convert("RGBA")

    # Crop blank borders, then fit into a square canvas.
    alpha = img.split()[-1]
    bbox = alpha.getbbox()
    if bbox:
        img = img.crop(bbox)

    # App icon friendly canvas: light background with subtle rounded corner.
    canvas_size = 1024
    pad = 100
    bg = Image.new("RGBA", (canvas_size, canvas_size), (244, 246, 250, 255))
    mask = Image.new("L", (canvas_size, canvas_size), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle((0, 0, canvas_size - 1, canvas_size - 1), radius=180, fill=255)
    bg.putalpha(mask)

    # Fit logo while keeping enough breathing room.
    target = canvas_size - 2 * pad
    logo = ImageOps.contain(img, (target, target), method=Image.Resampling.LANCZOS)
    x = (canvas_size - logo.width) // 2
    y = (canvas_size - logo.height) // 2
    bg.alpha_composite(logo, (x, y))

    bg.save(DST, format="PNG")


if __name__ == "__main__":
    main()
