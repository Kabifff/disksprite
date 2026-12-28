from PIL import Image, ImageDraw

SIZE = 256
img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
draw = ImageDraw.Draw(img)

# Palette (Pip-Boy Phosphor Green)
BG_DARK = (10, 18, 10, 255)
PANEL = (16, 31, 16, 255)
SCANLINE = (11, 22, 11, 255)
BORDER = (46, 160, 46, 255)
PHOSPHOR = (57, 255, 20, 255)
GLOW = (128, 255, 102, 255)

# Outer CRT housing
draw.rounded_rectangle([12, 12, 244, 244], radius=34, fill=BG_DARK, outline=BORDER, width=8)

# Inner phosphor screen
draw.rounded_rectangle([32, 32, 224, 200], radius=18, fill=PANEL, outline=PHOSPHOR, width=5)

# Subtle CRT scanlines across the screen
for y in range(40, 194, 6):
    draw.line([(38, y), (218, y)], fill=SCANLINE, width=2)

# Retro terminal ">" chevron
draw.line([(68, 80), (118, 116), (68, 152)], fill=GLOW, width=14, joint="curve")

# Blinking-style "_" cursor block
draw.rectangle([134, 140, 190, 156], fill=PHOSPHOR)

# Bottom CRT bezel LEDs / drive activity indicators
draw.ellipse([48, 212, 64, 228], fill=PHOSPHOR)
draw.rectangle([80, 216, 144, 224], fill=BORDER)
draw.rectangle([188, 214, 212, 226], fill=PHOSPHOR)

# Save multi-resolution Windows .ico
img.save(
    "disksprite.ico",
    format="ICO",
    sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
)
print("Generated disksprite.ico")