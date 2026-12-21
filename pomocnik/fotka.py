#!/usr/bin/env python3
"""Kopie fotky s textem – pomocník jen zadá práci aplikaci Sklad DANAPO (ta má knihovnu Pillow).
Použití: python3 fotka.py --zdroj URL --text "ILUSTRAČNÍ FOTO / cena za 1 ks" --out /share/danapo_sklad/fotky/nahled/x.jpg [--pozice nahore]
Zadání jde do /share/danapo_sklad/fotky/fronta/, aplikace ho do pár sekund zpracuje a uloží --out."""
import argparse, json, os, sys, time, uuid

a = argparse.ArgumentParser()
a.add_argument("--zdroj", required=True)
a.add_argument("--text", required=True)
a.add_argument("--out", required=True)
a.add_argument("--pozice", default="dole", choices=["dole", "nahore"])
o = a.parse_args()
out = os.path.abspath(o.out)
NAHLED = "/share/danapo_sklad/fotky/nahled"
if not out.startswith(NAHLED + "/") or not out.lower().endswith((".jpg", ".jpeg")):
    print("CHYBA: --out musí být soubor .jpg ve složce " + NAHLED); sys.exit(1)
try:   # když Pillow náhodou je i tady, udělej to rovnou
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from PIL import Image  # noqa
    import importlib.util
    spec = importlib.util.spec_from_file_location("ft", os.path.join(os.path.dirname(os.path.abspath(__file__)), "fotka_text.py"))
    if os.path.isfile(spec.origin):
        ft = importlib.util.module_from_spec(spec); spec.loader.exec_module(ft)
        print(out, ft.udelej(o.zdroj, o.text, out, o.pozice)); sys.exit(0)
except Exception:
    pass
fr = "/share/danapo_sklad/fotky/fronta"
os.makedirs(fr, exist_ok=True)
jid = uuid.uuid4().hex[:10]
if os.path.exists(out):
    os.remove(out)
with open(os.path.join(fr, jid + ".json.tmp"), "w", encoding="utf-8") as f:
    json.dump({"zdroj": o.zdroj, "text": o.text, "out": out, "pozice": o.pozice}, f, ensure_ascii=False)
os.replace(os.path.join(fr, jid + ".json.tmp"), os.path.join(fr, jid + ".json"))
for _ in range(90):
    time.sleep(1)
    if os.path.exists(out):
        print(out, "hotovo (zpracovala aplikace Sklad DANAPO)"); sys.exit(0)
    err = os.path.join(fr, jid + ".chyba")
    if os.path.exists(err):
        print("CHYBA:", open(err, encoding="utf-8").read()); sys.exit(1)
print("CHYBA: aplikace Sklad DANAPO fotku do 90 s nezpracovala (běží verze 0.18.9 nebo novější?)"); sys.exit(1)
