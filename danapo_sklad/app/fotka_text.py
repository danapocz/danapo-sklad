"""Kopie fotky s textovým pruhem (pro Clauda / pomocníka). Pillow je v obrazu doplňku."""
import io, os, urllib.request
from PIL import Image, ImageDraw, ImageFont

FONTY = ["/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
         os.path.join(os.path.dirname(os.path.abspath(__file__)), "DejaVuSans-Bold.ttf")]


def _font(size):
    for f in FONTY:
        if os.path.isfile(f):
            return ImageFont.truetype(f, size)
    return ImageFont.load_default(size)


def udelej(zdroj, text, out, pozice="dole"):
    if str(zdroj).startswith("http"):
        req = urllib.request.Request(zdroj, headers={"User-Agent": "Mozilla/5.0 SkladDANAPO"})
        data = urllib.request.urlopen(req, timeout=60).read()
    else:
        with open(zdroj, "rb") as f:
            data = f.read()
    img = Image.open(io.BytesIO(data)).convert("RGB")
    W, H = img.size
    lines = [x.strip() for x in str(text).split("/") if x.strip()]
    fs = max(14, int(W * 0.055))
    font = _font(fs)
    d0 = ImageDraw.Draw(img)
    while fs > 12 and max(d0.textlength(l, font=font) for l in lines) > W * 0.92:
        fs -= 1
        font = _font(fs)
    lh, pad = int(fs * 1.3), int(fs * 0.6)
    band = pad * 2 + lh * len(lines)
    res = Image.new("RGB", (W, H + band), "white")
    dole = pozice != "nahore"
    res.paste(img, (0, 0 if dole else band))
    y0 = H if dole else 0
    d = ImageDraw.Draw(res)
    yl = H if dole else band - 1
    d.line([(0, yl), (W, yl)], fill="#cccccc", width=max(1, fs // 12))
    for i, l in enumerate(lines):
        tw = d.textlength(l, font=font)
        d.text(((W - tw) / 2, y0 + pad + i * lh), l, font=font, fill="#c62828" if i == 0 else "#222222")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    tmp = out + ".tmp.jpg"
    res.save(tmp, "JPEG", quality=90)
    os.replace(tmp, out)
    return res.size
