"""Compile the existing themed monogram into a Windows application icon."""
from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / 'data/logo/themes/green.png'
OUTPUT = ROOT / 'desktop_app/electron/app.ico'
PNG_OUTPUT = ROOT / 'desktop_app/electron/app.png'

logo = Image.open(SOURCE).convert('RGBA')
canvas = Image.new('RGBA', (1024, 1024), (0, 0, 0, 0))
draw = ImageDraw.Draw(canvas)
draw.rounded_rectangle((8, 8, 1015, 1015), radius=216, fill=(12, 34, 24, 255),
                       outline=(96, 173, 124, 255), width=12)
logo.thumbnail((864, 864), Image.Resampling.LANCZOS)
canvas.alpha_composite(logo, ((1024 - logo.width) // 2, (1024 - logo.height) // 2))
canvas.save(OUTPUT, format='ICO', sizes=[(16, 16), (24, 24), (32, 32),
                                        (48, 48), (64, 64), (128, 128), (256, 256)])
canvas.save(PNG_OUTPUT, format='PNG')
print(OUTPUT)
