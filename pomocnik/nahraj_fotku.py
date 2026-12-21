#!/usr/bin/env python3
"""Nahraje JEDNU hotovou fotku z /share/danapo_sklad/fotky/nahled do Shoptetu (pro pomocníka Sklad DANAPO).

Použití: python3 /share/danapo_sklad/pomocnik/nahraj_fotku.py "<uploadUrl z product_images_upload_link>" <soubor.jpg>

Náhrada za obecný curl: pomocník smí nahrávat jen soubory ze složky s náhledy
a jen na nahrávací adresu Shoptet MCP (https://mcp.shoptet.com/upload/…).
Vypíše odpověď Shoptetu (JSON s uploadHandle)."""
import os
import sys
import urllib.request

SLOZKA = "/share/danapo_sklad/fotky/nahled"
POVOLENE = (".jpg", ".jpeg", ".png", ".webp", ".gif")
MAX = 15 * 1024 * 1024

if len(sys.argv) != 3:
    sys.exit("Použití: nahraj_fotku.py <uploadUrl> <soubor>")
url, soubor = sys.argv[1].strip(), sys.argv[2].strip()

if not url.startswith("https://mcp.shoptet.com/upload/") or any(c in url for c in " \n\r\"'?#"):
    sys.exit("Odmítnuto: adresa musí být uploadUrl z product_images_upload_link (https://mcp.shoptet.com/upload/…).")
if not url.endswith("/files"):
    url = url.rstrip("/") + "/files"

jmeno = os.path.basename(soubor)
cesta = os.path.realpath(os.path.join(SLOZKA, jmeno))
if os.path.dirname(cesta) != SLOZKA or not jmeno.lower().endswith(POVOLENE) or not os.path.isfile(cesta):
    sys.exit(f"Odmítnuto: soubor musí být obrázek přímo ve {SLOZKA}.")
if os.path.getsize(cesta) > MAX:
    sys.exit("Odmítnuto: soubor je větší než 15 MB.")

with open(cesta, "rb") as f:
    data = f.read()
req = urllib.request.Request(url, data=data, method="POST",
                             headers={"Content-Type": "application/octet-stream", "Accept": "application/json"})
with urllib.request.urlopen(req, timeout=120) as r:
    print(r.read().decode("utf-8", "replace"))
