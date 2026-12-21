"""Čtení XLSX exportu – běží v samostatném procesu, aby aplikace během načítání nezpomalila."""
import io
import json
import sys


def _xlsx_rows(raw: bytes):
    """Přečte první list XLSX (jen standardní knihovna)."""
    import zipfile
    import xml.etree.ElementTree as ET
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    z = zipfile.ZipFile(io.BytesIO(raw))
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns):
            shared.append("".join(t.text or "" for t in si.iter("{%s}t" % ns["m"])))
    sheets = sorted(n for n in z.namelist() if n.startswith("xl/worksheets/sheet"))
    M = "{%s}" % ns["m"]

    def colidx(ref):
        n = 0
        for ch in ref:
            if ch.isalpha():
                n = n * 26 + (ord(ch.upper()) - 64)
            else:
                break
        return n - 1

    # čte list postupně řádek po řádku, aby velký export nezabral moc paměti
    with z.open(sheets[0]) as fh:
        for ev, row in ET.iterparse(fh, events=("end",)):
            if row.tag != M + "row":
                continue
            vals = {}
            for c in row.findall(M + "c"):
                t = c.get("t")
                if t == "inlineStr":
                    v = "".join(x.text or "" for x in c.iter(M + "t"))
                else:
                    ve = c.find(M + "v")
                    v = ve.text if ve is not None else ""
                    if t == "s" and v != "":
                        v = shared[int(v)]
                    elif t in (None, "n") and v:
                        try:
                            f = float(v)
                            v = str(int(f)) if f.is_integer() else str(f)
                        except ValueError:
                            pass
                vals[colidx(c.get("r") or "A")] = v or ""
            row.clear()
            if vals:
                yield [vals.get(i, "") for i in range(max(vals) + 1)]


if __name__ == "__main__":   # python3 xlsx_util.py soubor.xlsx → řádky jako JSON na stdout
    with open(sys.argv[1], "rb") as f:
        data = f.read()
    out = sys.stdout
    for r in _xlsx_rows(data):
        out.write(json.dumps(r, ensure_ascii=False) + "\n")
