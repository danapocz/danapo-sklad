"""Velké štítky jako obrázek (Pillow) – čárový kód Code 128, velký text, popis; na výšku i na šířku; výstup EPL (GW) nebo ZPL (GF)."""
import re
from PIL import Image, ImageDraw
import fotka_text

_P = ["212222","222122","222221","121223","121322","131222","122213","122312","132212","221213","221312","231212","112232",
      "122132","122231","113222","123122","123221","223211","221132","221231","213212","223112","312131","311222","321122",
      "321221","312212","322112","322211","212123","212321","232121","111323","131123","131321","112313","132113","132311",
      "211313","231113","231311","112133","112331","132131","113123","113321","133121","313121","211331","231131","213113",
      "213311","213131","311123","311321","331121","312113","312311","332111","314111","221411","431111","111224","111422",
      "121124","121421","141122","141221","112214","112412","122114","122411","142112","142211","241211","221114","413111",
      "241112","134111","111242","121142","121241","114212","124112","124211","411212","421112","421211","212141","214121",
      "412121","111143","111341","131141","114113","114311","411113","411311","113141","114131","311141","411131","211412",
      "211214","211232","2331112"]


def code128(data):
    """Moduly (1 = čára) pro Code 128 s automatickým přepínáním B/C."""
    codes, i, cur = [], 0, None
    while i < len(data):
        run = len(re.match(r"\d*", data[i:]).group(0))
        if run >= 4 or (run >= 2 and run == len(data) - i and run % 2 == 0):
            if cur != "C":
                codes.append(105 if cur is None else 99); cur = "C"
            n = run - run % 2
            for k in range(0, n, 2):
                codes.append(int(data[i + k:i + k + 2]))
            i += n
            continue
        if cur != "B":
            codes.append(104 if cur is None else 100); cur = "B"
        codes.append(ord(data[i]) - 32)
        i += 1
    chk = codes[0] + sum(c * (k + 1) for k, c in enumerate(codes[1:]))
    codes += [chk % 103, 106]
    bits = ""
    for c in codes:
        for j, w in enumerate(_P[c]):
            bits += ("1" if j % 2 == 0 else "0") * int(w)
    return bits


def _zalom(d, radky, font, sirka):
    out = []
    for r in radky:
        akt = ""
        for sl in r.split():
            zk = (akt + " " + sl).strip()
            if d.textlength(zk, font=font) <= sirka or not akt:
                akt = zk
            else:
                out.append(akt); akt = sl
        out.append(akt)
    return out


def _text(d, x, y, w, h, radky, max_fs, min_fs=16):
    fs = max_fs
    while True:
        font = fotka_text._font(fs)
        rr = _zalom(d, radky, font, w)
        lh = int(fs * 1.2)
        if (lh * len(rr) <= h and max(d.textlength(r, font=font) for r in rr) <= w) or fs <= min_fs:
            break
        fs -= 2
    yy = y
    for r in rr:
        tw = d.textlength(r, font=font)
        d.text((x + (w - tw) / 2, yy), r, font=font, fill=0)
        yy += lh
    return yy


def obrazek(carovy, velky, popis, w_mm, h_mm, dpi=203, orientace="na_vysku"):
    """Vrátí obrázek štítku v orientaci, v jaké vyjíždí z tiskárny (šířka = šířka role)."""
    dpm = dpi / 25.4
    W, H = int(w_mm * dpm), int(h_mm * dpm)
    sirka = orientace.startswith("na_sirku")
    CW, CH = (H, W) if sirka else (W, H)        # plátno ve směru čtení
    img = Image.new("L", (CW, CH), 255)
    d = ImageDraw.Draw(img)
    m = int(4 * dpm)
    bits = code128(carovy)
    modul = max(2, min(6, (CW - 2 * m) // len(bits)))
    bw = modul * len(bits)
    bh = int(CH * (0.30 if sirka else 0.22))
    x0 = (CW - bw) // 2
    for k, b in enumerate(bits):
        if b == "1":
            d.rectangle([x0 + k * modul, m, x0 + (k + 1) * modul - 1, m + bh], fill=0)
    y = m + bh + int(2 * dpm)
    y = _text(d, m, y, CW - 2 * m, int(CH * (0.22 if sirka else 0.16)), [velky], int(CH * (0.2 if sirka else 0.13)))
    y += int(2 * dpm)
    radky = [r for r in str(popis or "").splitlines() if r.strip()]
    if radky:
        _text(d, m, y, CW - 2 * m, CH - y - m, radky, int(CH * (0.1 if sirka else 0.065)))
    if orientace == "na_sirku":
        img = img.transpose(Image.ROTATE_270)
    elif orientace == "na_sirku_180":
        img = img.transpose(Image.ROTATE_90)
    return img


def epl(img, ks=1):
    img = img.convert("1")
    w, h = img.size
    wb = (w + 7) // 8
    px = img.load()
    raw = bytearray()
    for yy in range(h):
        for bx in range(wb):
            b = 0
            for k in range(8):
                xx = bx * 8 + k
                b = (b << 1) | (1 if xx >= w or px[xx, yy] != 0 else 0)
            raw.append(b)
    return f"\nN\nq{w}\nQ{h},24\nGW0,0,{wb},{h},".encode() + bytes(raw) + f"\nP{max(1, int(ks))}\n".encode()


def zpl(img, ks=1):
    img = img.convert("1")
    w, h = img.size
    wb = (w + 7) // 8
    px = img.load()
    hx = []
    for yy in range(h):
        row = bytearray()
        for bx in range(wb):
            b = 0
            for k in range(8):
                xx = bx * 8 + k
                b = (b << 1) | (1 if xx < w and px[xx, yy] == 0 else 0)
            row.append(b)
        hx.append(row.hex().upper())
    n = wb * h
    return f"^XA^PW{w}^LL{h}^LH0,0^FO0,0^GFA,{n},{n},{wb},{''.join(hx)}^FS^PQ{max(1, int(ks))}^XZ".encode()
