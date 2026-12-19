#!/usr/bin/env python3
"""Sklad DANAPO – jednoduchý skladový systém jako doplněk Home Assistantu.

Jen standardní knihovna Pythonu (žádné instalace navíc).
Data: SQLite v /data/sklad.db (HA je zálohuje spolu s doplňkem).
"""
import csv
import io
import json
import os
import re
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DATA_DIR = "/data" if os.path.isdir("/data") else os.path.join(os.path.dirname(__file__), "..", "data_local")
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "sklad.db")
OPTIONS_PATH = os.path.join(DATA_DIR, "options.json")
STATIC = os.path.join(os.path.dirname(__file__), "static")
PORT = int(os.environ.get("PORT", "8099"))

SKLAD_NEZARAZENE = "Bedny nezařazené"
SKLAD_P1 = "Pozice 1"
TEZKE_KG = 1.5          # od této váhy je kus „těžký“
PLNA_PROCENT = 75       # bedna je plná od tohoto zaplnění

LOCK = threading.RLock()


def options():
    try:
        with open(OPTIONS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def rozmer(text, default):
    try:
        a = [float(x.replace(",", ".")) for x in re.split(r"[x×* ]+", text.strip()) if x]
        if len(a) == 3:
            return a[0] * a[1] * a[2]
    except Exception:
        pass
    return default


def objem_bedny(size):
    o = options()
    if size == "velka":
        return rozmer(o.get("objem_velka_bedna", "60x40x22"), 60 * 40 * 22)
    if size == "mala":
        return rozmer(o.get("objem_mala_bedna", "40x30x17"), 40 * 30 * 17)
    if size == "suplik":
        return 15 * 10 * 20
    return None


# ---------------------------------------------------------------- databáze
def db():
    con = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    return con


CON = db()
CON.executescript(
    """
CREATE TABLE IF NOT EXISTS products(
  code TEXT PRIMARY KEY, name TEXT, pair_code TEXT, ean TEXT,
  w REAL, h REAL, d REAL, weight REAL,
  st_unsorted REAL, st_p1 REAL, st_p2 REAL,
  loc_p1 TEXT, loc_p2 TEXT, fragile INTEGER DEFAULT 0, updated TEXT);
CREATE INDEX IF NOT EXISTS ix_products_ean ON products(ean);
CREATE TABLE IF NOT EXISTS boxes(
  code TEXT PRIMARY KEY, kind TEXT NOT NULL, size TEXT DEFAULT '',
  note TEXT DEFAULT '', status TEXT DEFAULT 've_skladu', created TEXT, created_by TEXT);
CREATE TABLE IF NOT EXISTS box_items(
  box TEXT NOT NULL, product TEXT NOT NULL, qty REAL NOT NULL,
  PRIMARY KEY(box, product));
CREATE TABLE IF NOT EXISTS history(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, user TEXT, action TEXT,
  product TEXT, qty REAL, src TEXT, dst TEXT, note TEXT, undone INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS pending(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, user TEXT, product TEXT, qty REAL,
  from_stock TEXT, to_stock TEXT, location TEXT, history_id INTEGER, done INTEGER DEFAULT 0, done_ts TEXT);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""
)
_pcols = [r[1] for r in CON.execute("PRAGMA table_info(products)")]
for _c in ("loc_un", "img", "variant"):
    if _c not in _pcols:
        CON.execute(f"ALTER TABLE products ADD COLUMN {_c} TEXT")
CON.commit()


def q(sql, args=()):
    with LOCK:
        return [dict(r) for r in CON.execute(sql, args).fetchall()]


def q1(sql, args=()):
    r = q(sql, args)
    return r[0] if r else None


def ex(sql, args=()):
    with LOCK:
        cur = CON.execute(sql, args)
        CON.commit()
        return cur.lastrowid


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def natkey(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s or "")]


# ---------------------------------------------------------------- import ze Shoptetu
def _num(v):
    if v is None:
        return None
    v = str(v).strip().replace(" ", "").replace(",", ".")
    if v == "":
        return None
    try:
        return float(v)
    except ValueError:
        return None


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


def import_csv(raw: bytes):
    """Import exportu produktů ze Shoptetu – CSV i XLSX."""
    if raw[:2] == b"PK":
        it = _xlsx_rows(raw)
        cols = [c.strip() for c in next(it)]
        rd = (dict(zip(cols, r)) for r in it)
    else:
        for enc in ("utf-8-sig", "cp1250"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        first = text.split("\n", 1)[0]
        delim = ";" if first.count(";") >= first.count(",") else ","
        rd = csv.DictReader(io.StringIO(text, newline=""), delimiter=delim)
        cols = rd.fieldnames or []
    if "code" not in cols:
        raise ValueError("V souboru chybí sloupec code – je to export produktů ze Shoptetu?")

    def col(*names):
        for n in names:
            if n in cols:
                return n
        return None

    c_name, c_pair, c_ean = col("name"), col("pairCode"), col("ean")
    c_w, c_h, c_d, c_wt = col("width"), col("height"), col("depth"), col("weight")
    c_su = col("stock:" + SKLAD_NEZARAZENE)
    c_p1, c_p2 = col("stock:" + SKLAD_P1), col("stock:Pozice 2")
    c_l1 = col("stockLocation:" + SKLAD_P1, "stockLocation")
    c_l2 = col("stockLocation:Pozice 2")
    c_lu = col("stockLocation:" + SKLAD_NEZARAZENE)
    c_def, c_img1 = col("defaultImage"), col("image")
    c_vars = [c for c in cols if c.startswith("variant:")]
    n = 0
    ts = now()
    last_name = {}
    with LOCK:
        for r in rd:
            code = (r.get("code") or "").strip()
            if not code:
                continue
            name = (r.get(c_name) or "").strip() if c_name else ""
            pair = (r.get(c_pair) or "").strip() if c_pair else ""
            # varianty mají v exportu často prázdný název – vezmi název hlavní karty
            if name:
                last_name[pair or code] = name
            else:
                name = last_name.get(pair, "")
            # fotka: defaultImage = fotka přiřazená variantě, jinak první fotka karty (image)
            img = image_url((r.get(c_def) or "").strip()) if c_def else ""
            if not img and c_img1:
                img = image_url((r.get(c_img1) or "").strip())
            # popis varianty z variant:* sloupců (např. „1F PE61 B6“)
            var = " / ".join(v for v in ((r.get(c) or "").strip() for c in c_vars) if v)
            vals = dict(
                name=name, pair_code=pair,
                ean=(r.get(c_ean) or "").strip() if c_ean else None,
                w=_num(r.get(c_w)) if c_w else None, h=_num(r.get(c_h)) if c_h else None,
                d=_num(r.get(c_d)) if c_d else None, weight=_num(r.get(c_wt)) if c_wt else None,
                st_unsorted=_num(r.get(c_su)) if c_su else None,
                st_p1=_num(r.get(c_p1)) if c_p1 else None, st_p2=_num(r.get(c_p2)) if c_p2 else None,
                loc_p1=(r.get(c_l1) or "").strip() if c_l1 else None,
                loc_p2=(r.get(c_l2) or "").strip() if c_l2 else None,
                loc_un=(r.get(c_lu) or "").strip() if c_lu else None,
                img=img or None,
                variant=var or None,
            )
            old = q1("SELECT * FROM products WHERE code=?", (code,))
            if old:
                # prázdné hodnoty nic nemažou
                sets = {k: v for k, v in vals.items() if v not in (None, "")}
                if c_lu:  # pozice v bednách nezařazených se ze Shoptetu přebírá vždy (i prázdná)
                    sets["loc_un"] = vals["loc_un"] or ""
                if sets:
                    CON.execute(
                        "UPDATE products SET " + ",".join(f"{k}=?" for k in sets) + ",updated=? WHERE code=?",
                        (*sets.values(), ts, code),
                    )
            else:
                CON.execute(
                    "INSERT INTO products(code,name,pair_code,ean,w,h,d,weight,st_unsorted,st_p1,st_p2,loc_p1,loc_p2,loc_un,img,variant,updated)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (code, *vals.values(), ts),
                )
            n += 1
        CON.execute("INSERT OR REPLACE INTO meta VALUES('last_import',?)", (ts,))
        CON.commit()
    # pozice ze Shoptetu → založ police/bedny, které ještě neznáme
    for r in q("SELECT DISTINCT loc_p1 AS l FROM products WHERE loc_p1<>'' UNION SELECT DISTINCT loc_p2 FROM products WHERE loc_p2<>''"):
        loc = norm_code(r["l"])
        if loc and not q1("SELECT 1 FROM boxes WHERE code=?", (loc,)):
            kind = "bedna" if "(" in loc else "police"
            ex("INSERT INTO boxes(code,kind,size,created,created_by) VALUES(?,?,?,?,?)",
               (loc, kind, "", ts, "import Shoptet"))
    beden = sync_unsorted() if c_lu else 0
    return {"radku": n, "cas": ts, "sloupce_pozice": bool(c_l1), "bedny_nezarazene": beden}


def image_url(v):
    """Fotka z exportu Shoptetu – buď celá adresa, nebo jen název souboru."""
    if not v:
        return ""
    v = v.split(",")[0].strip()
    if v.startswith("//"):
        return "https:" + v
    if v.startswith("http"):
        return v
    return "https://cdn.myshoptet.com/usr/www.danapo.cz/user/shop/big/" + v.lstrip("/")


def unsorted_code(loc):
    """Pozice ze Shoptetu (sklad Bedny nezařazené) → kód bedny v aplikaci: „15“ / „Bedna 15“ → N-15."""
    v = re.sub(r"(?i)^\s*(bedna|bed\.?|b\.?)\s*", "", loc or "").strip()
    if not v:
        return "N-BEZ"
    return v if v.upper().startswith("N-") else "N-" + v


def sync_unsorted():
    """Obsah beden nezařazených = stav ze Shoptetu (sklad Bedny nezařazené + jeho pozice)
    mínus přesuny zařazené v aplikaci, které ještě nejsou zapsané do Shoptetu."""
    ts = now()
    want = {}
    for p in q("SELECT code, st_unsorted, loc_un FROM products WHERE st_unsorted>0"):
        want[(unsorted_code(p["loc_un"]), p["code"])] = p["st_unsorted"]
    for r in q("SELECT h.src AS box, pe.product, SUM(pe.qty) AS n FROM pending pe JOIN history h ON h.id=pe.history_id "
               "WHERE pe.done=0 AND pe.from_stock=? GROUP BY h.src, pe.product", (SKLAD_NEZARAZENE,)):
        k = (r["box"], r["product"])
        if k in want:
            want[k] -= r["n"]
    boxes = {b for b, _ in want}
    with LOCK:
        for b in boxes:
            if not CON.execute("SELECT 1 FROM boxes WHERE code=?", (b,)).fetchone():
                CON.execute("INSERT INTO boxes(code,kind,size,note,created,created_by) VALUES(?,?,?,?,?,?)",
                            (b, "nezarazena", "", "obsah ze Shoptetu" if b != "N-BEZ" else "zboží bez čísla bedny",
                             ts, "Shoptet"))
        shop_boxes = [r[0] for r in CON.execute("SELECT code FROM boxes WHERE kind='nezarazena' AND created_by='Shoptet'")]
        for b in shop_boxes:
            CON.execute("DELETE FROM box_items WHERE box=?", (b,))
        for (b, prod), n in want.items():
            if n > 0:
                CON.execute("INSERT INTO box_items(box,product,qty) VALUES(?,?,?)", (b, prod, n))
        CON.commit()
    return len(boxes)


def import_url():
    url = options().get("export_url", "").strip()
    if not url:
        raise ValueError("V nastavení doplňku chybí adresa exportu (export_url).")
    with urllib.request.urlopen(url, timeout=120) as resp:
        return import_csv(resp.read())


# ---------------------------------------------------------------- logika skladu
def norm_code(s):
    s = (s or "").strip()
    s = re.sub(r"^(BX|PL)[:\s]", "", s, flags=re.I).strip()
    return s


def product_row(code):
    return q1("SELECT * FROM products WHERE code=?", (code,))


def objem_kusu(p):
    if p and p.get("w") and p.get("h") and p.get("d"):
        return p["w"] * p["h"] * p["d"]
    return None


def box_info(code):
    b = q1("SELECT * FROM boxes WHERE code=?", (code,))
    if not b:
        return None
    items = q(
        "SELECT bi.product, bi.qty, p.name, p.variant, p.img, p.w, p.h, p.d, p.weight, p.fragile, p.loc_p1, p.st_unsorted "
        "FROM box_items bi LEFT JOIN products p ON p.code=bi.product WHERE bi.box=? AND bi.qty>0",
        (code,),
    )
    vol = objem_bedny(b["size"])
    used, bez_rozmeru, tezke, krehke = 0.0, 0, False, False
    for it in items:
        v = objem_kusu(it)
        if v:
            used += v * it["qty"]
        else:
            bez_rozmeru += 1
        if (it.get("weight") or 0) >= TEZKE_KG:
            tezke = True
        if it.get("fragile"):
            krehke = True
    b["items"] = items
    b["kusu"] = sum(i["qty"] for i in items)
    b["zaplneni"] = round(100 * used / vol) if vol else None
    b["bez_rozmeru"] = bez_rozmeru
    b["varovani"] = "Křehké zboží je spolu s těžkým" if (tezke and krehke) else ""
    return b


def suggest(product_code, exclude_box=None):
    """Kam zboží uložit: 1) kde už leží (v aplikaci), 2) pozice ze Shoptetu, 3) nic."""
    rows = q(
        "SELECT bi.box FROM box_items bi JOIN boxes b ON b.code=bi.box "
        "WHERE bi.product=? AND bi.qty>0 AND b.kind<>'nezarazena' AND bi.box<>?",
        (product_code, exclude_box or ""),
    )
    if rows:
        return {"kam": rows[0]["box"], "proc": "tady už stejné zboží leží"}
    p = product_row(product_code)
    if p and p.get("loc_p1"):
        return {"kam": norm_code(p["loc_p1"]), "proc": "pozice ze Shoptetu"}
    if p and p.get("loc_p2"):
        return {"kam": norm_code(p["loc_p2"]), "proc": "pozice ze Shoptetu (Pozice 2)"}
    return {"kam": "", "proc": "zatím nemá místo – vyber bednu s volným místem"}


def free_boxes(limit=8):
    out = []
    for b in q("SELECT code FROM boxes WHERE kind='bedna' AND status='ve_skladu'"):
        i = box_info(b["code"])
        if i["zaplneni"] is not None and i["zaplneni"] < PLNA_PROCENT:
            out.append({"code": i["code"], "zaplneni": i["zaplneni"]})
    out.sort(key=lambda x: x["zaplneni"])
    return out[:limit]


def identify(raw):
    code = norm_code(raw)
    if not code:
        return {"typ": "nic"}
    b = q1("SELECT code, kind FROM boxes WHERE code=? COLLATE NOCASE", (code,))
    if b:
        return {"typ": "bedna", "code": b["code"], "kind": b["kind"]}
    p = product_row(code) or q1("SELECT * FROM products WHERE ean=? AND ean<>''", (code,))
    if p:
        return {"typ": "zbozi", "code": p["code"], "name": p["name"]}
    if raw.strip().upper().startswith(("BX", "PL")) or re.match(r"^[A-Z]-\d", code, re.I):
        return {"typ": "nova_bedna", "code": code}
    return {"typ": "nezname", "code": code}


def log(user, action, product, qty, src, dst, note=""):
    return ex(
        "INSERT INTO history(ts,user,action,product,qty,src,dst,note) VALUES(?,?,?,?,?,?,?,?)",
        (now(), user, action, product, qty, src, dst, note),
    )


def add_qty(box, product, qty):
    with LOCK:
        CON.execute(
            "INSERT INTO box_items(box,product,qty) VALUES(?,?,?) "
            "ON CONFLICT(box,product) DO UPDATE SET qty=qty+excluded.qty",
            (box, product, qty),
        )
        CON.execute("DELETE FROM box_items WHERE qty<=0")
        CON.commit()


def next_unsorted_code():
    rows = q("SELECT code FROM boxes WHERE code LIKE 'N-%'")
    n = max([int(r["code"][2:]) for r in rows if r["code"][2:].isdigit()] or [0]) + 1
    return f"N-{n:03d}"


# ---------------------------------------------------------------- API
class H(BaseHTTPRequestHandler):
    server_version = "SkladDANAPO/0.3.2"

    def log_message(self, fmt, *args):
        pass

    def user(self):
        u = self.headers.get("X-Remote-User-Display-Name") or self.headers.get("X-Remote-User-Name") or "neznámý"
        try:  # hlavičky přicházejí v UTF-8, Python je čte jako latin-1
            u = u.encode("latin-1").decode("utf-8")
        except Exception:
            pass
        return u

    def send(self, obj, status=200, ctype="application/json; charset=utf-8", raw=None, filename=None):
        body = raw if raw is not None else json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # klient se odpojil dřív

    def err(self, msg, status=400):
        self.send({"chyba": msg}, status)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def jbody(self):
        b = self.body()
        return json.loads(b.decode("utf-8")) if b else {}

    # ---- GET
    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        path = u.path
        qs = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        try:
            if path in ("/", "/index.html"):
                with open(os.path.join(STATIC, "index.html"), "rb") as f:
                    return self.send(None, ctype="text/html; charset=utf-8", raw=f.read())
            if path == "/api/me":
                return self.send({
                    "user": self.user(),
                    "last_import": (q1("SELECT v FROM meta WHERE k='last_import'") or {}).get("v"),
                    "produktu": q1("SELECT COUNT(*) n FROM products")["n"],
                    "export_nastaven": bool(options().get("export_url")),
                })
            if path == "/api/scan":
                return self.send(identify(qs.get("code", "")))
            if path == "/api/box":
                b = box_info(norm_code(qs.get("code", "")))
                if not b:
                    return self.err("Bedna neexistuje", 404)
                if b["kind"] == "nezarazena":
                    for it in b["items"]:
                        it["navrh"] = suggest(it["product"], b["code"])
                    b["items"].sort(key=lambda it: (it["navrh"]["kam"] == "", natkey(it["navrh"]["kam"])))
                    b["volne_bedny"] = free_boxes()
                return self.send(b)
            if path == "/api/boxes":
                kind = qs.get("kind")
                rows = q("SELECT code FROM boxes" + (" WHERE kind=?" if kind else ""), (kind,) if kind else ())
                out = []
                for r in rows:
                    i = box_info(r["code"])
                    out.append({k: i[k] for k in ("code", "kind", "size", "kusu", "zaplneni", "status", "created_by", "created")})
                out.sort(key=lambda x: natkey(x["code"]))
                return self.send(out)
            if path == "/api/product":
                code = qs.get("code", "")
                p = product_row(code)
                if not p:
                    return self.err("Zboží nenalezeno", 404)
                p["kde"] = q("SELECT box, qty FROM box_items WHERE product=? AND qty>0", (code,))
                p["navrh"] = suggest(code)
                return self.send(p)
            if path == "/api/search":
                t = "%" + qs.get("q", "").strip() + "%"
                return self.send(q(
                    "SELECT code,name,variant,img,st_unsorted,st_p1,loc_p1 FROM products "
                    "WHERE code LIKE ? OR name LIKE ? OR ean LIKE ? OR variant LIKE ? ORDER BY st_unsorted DESC LIMIT 30", (t, t, t, t)))
            if path == "/api/history":
                return self.send(q("SELECT * FROM history ORDER BY id DESC LIMIT 200"))
            if path == "/api/pending":
                return self.send(q(
                    "SELECT pe.*, p.name FROM pending pe LEFT JOIN products p ON p.code=pe.product "
                    "WHERE pe.done=0 ORDER BY pe.id"))
            if path == "/api/pending.csv":
                rows = q("SELECT * FROM pending WHERE done=0 ORDER BY id")
                buf = io.StringIO()
                w = csv.writer(buf, delimiter=";")
                w.writerow(["id", "cas", "kdo", "code", "kusu", "ze_skladu", "do_skladu", "pozice"])
                for r in rows:
                    w.writerow([r["id"], r["ts"], r["user"], r["product"], r["qty"], r["from_stock"], r["to_stock"], r["location"]])
                return self.send(None, ctype="text/csv; charset=utf-8",
                                 raw=buf.getvalue().encode("utf-8-sig"), filename="presuny_shoptet.csv")
            return self.err("Nenalezeno", 404)
        except Exception as e:  # noqa
            return self.err(f"Chyba: {e}", 500)

    # ---- POST
    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        user = self.user()
        try:
            if path == "/api/import":
                return self.send(import_csv(self.body()))
            if path == "/api/import_url":
                return self.send(import_url())
            d = self.jbody()

            if path == "/api/box/new":
                kind = d.get("kind", "nezarazena")
                code = norm_code(d.get("code", "")) or (next_unsorted_code() if kind == "nezarazena" else "")
                if not code:
                    return self.err("Chybí kód bedny")
                if q1("SELECT 1 FROM boxes WHERE code=?", (code,)):
                    return self.err(f"Bedna {code} už existuje")
                ex("INSERT INTO boxes(code,kind,size,note,created,created_by) VALUES(?,?,?,?,?,?)",
                   (code, kind, d.get("size", ""), d.get("note", ""), now(), user))
                log(user, "nova_bedna", "", 0, "", code, kind)
                return self.send(box_info(code))

            if path == "/api/box/update":
                code = norm_code(d.get("code"))
                for k in ("size", "status", "note", "kind"):
                    if k in d:
                        ex(f"UPDATE boxes SET {k}=? WHERE code=?", (d[k], code))
                return self.send(box_info(code))

            if path == "/api/receive":
                # příjem: zboží do bedny nezařazených
                box, prod, qty = norm_code(d["box"]), d["product"].strip(), float(d.get("qty", 1))
                b = q1("SELECT * FROM boxes WHERE code=?", (box,))
                if not b:
                    return self.err("Bedna neexistuje")
                if not product_row(prod):
                    ex("INSERT INTO products(code,name,updated) VALUES(?,?,?)", (prod, "(neznámé – chybí karta)", now()))
                add_qty(box, prod, qty)
                hid = log(user, "prijem", prod, qty, "", box)
                return self.send({"ok": True, "history_id": hid, "box": box_info(box), "product": product_row(prod)})

            if path == "/api/move":
                # zařazení: z bedny (nezařazených) do bedny/police
                src, dst = norm_code(d["src"]), norm_code(d["dst"])
                prod, qty = d["product"].strip(), float(d.get("qty", 1))
                if src == dst:
                    return self.err("Zdroj a cíl jsou stejné")
                sb = q1("SELECT * FROM boxes WHERE code=?", (src,))
                have = q1("SELECT qty FROM box_items WHERE box=? AND product=?", (src, prod))
                if not sb or not have or have["qty"] < qty:
                    return self.err(f"V bedně {src} není {qty:g} ks zboží {prod}")
                db_ = q1("SELECT * FROM boxes WHERE code=?", (dst,))
                if not db_:
                    kind = "bedna" if "(" in dst else "police"
                    ex("INSERT INTO boxes(code,kind,created,created_by) VALUES(?,?,?,?)", (dst, kind, now(), user))
                    db_ = {"kind": kind}
                if db_["kind"] == "nezarazena":
                    return self.err("Cíl je bedna nezařazených – naskenuj cílovou bednu nebo polici")
                add_qty(src, prod, -qty)
                add_qty(dst, prod, qty)
                hid = log(user, "zarazeni", prod, qty, src, dst, d.get("note", ""))
                if sb["kind"] == "nezarazena":
                    ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,history_id) VALUES(?,?,?,?,?,?,?,?)",
                       (now(), user, prod, qty, SKLAD_NEZARAZENE, SKLAD_P1, dst, hid))
                navrh = suggest(prod, src)
                return self.send({"ok": True, "history_id": hid, "jinam": bool(navrh["kam"]) and navrh["kam"] != dst,
                                  "src": box_info(src), "dst": box_info(dst)})

            if path == "/api/undo":
                h = q1("SELECT * FROM history WHERE id=?", (int(d["id"]),))
                if not h or h["undone"]:
                    return self.err("Tento zápis nejde vrátit")
                if h["action"] == "prijem":
                    add_qty(h["dst"], h["product"], -h["qty"])
                elif h["action"] == "zarazeni":
                    add_qty(h["dst"], h["product"], -h["qty"])
                    add_qty(h["src"], h["product"], h["qty"])
                    p = q1("SELECT * FROM pending WHERE history_id=?", (h["id"],))
                    if p and p["done"]:
                        # už zapsáno do Shoptetu → je potřeba zpětný přesun
                        ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,history_id) VALUES(?,?,?,?,?,?,?,?)",
                           (now(), user, h["product"], h["qty"], SKLAD_P1, SKLAD_NEZARAZENE, h["src"], h["id"]))
                    else:
                        ex("DELETE FROM pending WHERE history_id=?", (h["id"],))
                else:
                    return self.err("Tento typ zápisu nejde vrátit")
                ex("UPDATE history SET undone=1 WHERE id=?", (h["id"],))
                log(user, "vraceno", h["product"], h["qty"], h["dst"], h["src"], f"vrácen zápis #{h['id']}")
                return self.send({"ok": True})

            if path == "/api/pending/done":
                ids = [int(i) for i in d.get("ids", [])]
                for i in ids:
                    ex("UPDATE pending SET done=1, done_ts=? WHERE id=?", (now(), i))
                return self.send({"ok": True, "n": len(ids)})

            if path == "/api/product/flag":
                ex("UPDATE products SET fragile=? WHERE code=?", (1 if d.get("fragile") else 0, d["code"]))
                return self.send(product_row(d["code"]))

            return self.err("Nenalezeno", 404)
        except KeyError as e:
            return self.err(f"Chybí údaj {e}")
        except ValueError as e:
            return self.err(str(e))
        except Exception as e:  # noqa
            return self.err(f"Chyba: {e}", 500)


# ---------------------------------------------------------------- zálohy a automatický import
def background():
    last_backup = ""
    last_import = 0.0
    while True:
        try:
            day = datetime.now().strftime("%Y-%m-%d")
            if day != last_backup and os.path.isdir("/share"):
                os.makedirs("/share/danapo_sklad/zalohy", exist_ok=True)
                with LOCK:
                    bk = sqlite3.connect(f"/share/danapo_sklad/zalohy/sklad-{day}.db")
                    CON.backup(bk)
                    bk.close()
                files = sorted(os.listdir("/share/danapo_sklad/zalohy"))
                for f in files[:-30]:
                    os.remove(os.path.join("/share/danapo_sklad/zalohy", f))
                last_backup = day
            if options().get("export_url") and time.time() - last_import > 3600:
                last_import = time.time()
                import_url()
        except Exception as e:  # noqa
            print("Pozadí:", e)
        time.sleep(300)


if __name__ == "__main__":
    threading.Thread(target=background, daemon=True).start()
    print(f"Sklad DANAPO běží na portu {PORT}, data: {DB_PATH}")
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
