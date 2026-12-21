#!/usr/bin/env python3
"""Kopie fotky s textem (pro pomocníka Sklad DANAPO).
Použití: python3 fotka.py --zdroj URL_nebo_soubor --text "ILUSTRAČNÍ FOTO / cena za 1 ks" --out /share/danapo_sklad/fotky/nahled/x.jpg [--pozice dole|nahore]
Text: „/“ = nový řádek. Fotka se nezmenšuje ani neořezává, pod (nad) ni se přidá bílý pruh s tmavým textem."""
import argparse, io, os, subprocess, sys, urllib.request

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--user", "--break-system-packages", "pillow"], check=False)
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--user", "pillow"], check=False)
    import site, importlib
    sys.path.append(site.getusersitepackages()); importlib.invalidate_caches()
    from PIL import Image, ImageDraw, ImageFont

FONT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "DejaVuSans-Bold.ttf")

a = argparse.ArgumentParser()
a.add_argument("--zdroj", required=True)
a.add_argument("--text", required=True)
a.add_argument("--out", required=True)
a.add_argument("--pozice", default="dole", choices=["dole", "nahore"])
o = a.parse_args()

if o.zdroj.startswith("http"):
    req = urllib.request.Request(o.zdroj, headers={"User-Agent": "Mozilla/5.0 SkladDANAPO"})
    data = urllib.request.urlopen(req, timeout=60).read()
else:
    data = open(o.zdroj, "rb").read()
img = Image.open(io.BytesIO(data))
img = img.convert("RGB")
W, H = img.size
lines = [x.strip() for x in o.text.split("/") if x.strip()]
fs = max(14, int(W * 0.055))
font = ImageFont.truetype(FONT, fs)
d0 = ImageDraw.Draw(img)
while fs > 12 and max(d0.textlength(l, font=font) for l in lines) > W * 0.92:
    fs -= 1
    font = ImageFont.truetype(FONT, fs)
lh = int(fs * 1.3)
pad = int(fs * 0.6)
band = pad * 2 + lh * len(lines)
out = Image.new("RGB", (W, H + band), "white")
y0 = H if o.pozice == "dole" else 0
out.paste(img, (0, band if o.pozice == "nahore" else 0))
d = ImageDraw.Draw(out)
d.line([(0, y0 if o.pozice == "dole" else band - 1), (W, y0 if o.pozice == "dole" else band - 1)], fill="#cccccc", width=max(1, fs // 12))
for i, l in enumerate(lines):
    tw = d.textlength(l, font=font)
    d.text(((W - tw) / 2, y0 + pad + i * lh), l, font=font, fill="#c62828" if i == 0 else "#222222")
os.makedirs(os.path.dirname(os.path.abspath(o.out)), exist_ok=True)
out.save(o.out, "JPEG", quality=90)
print(o.out, out.size)
