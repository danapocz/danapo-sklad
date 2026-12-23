#!/usr/bin/env python3
"""Sklad DANAPO – jednoduchý skladový systém jako doplněk Home Assistantu.

Jen standardní knihovna Pythonu (žádné instalace navíc).
Data: SQLite v /data/sklad.db (HA je zálohuje spolu s doplňkem).
"""
import csv
import io
import json
import os
import sys
import re
import sqlite3
import threading
import time

os.environ["TZ"] = "Europe/Prague"   # HA může doplňku předat jiné pásmo (např. UTC)
time.tzset()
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
    if size == "police":
        return 200 * 60 * 40   # police regálu 2 m × 0,6 m, výška cca 40 cm (5 polic na 2,2 m)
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
CREATE TABLE IF NOT EXISTS users(name TEXT PRIMARY KEY, active INTEGER DEFAULT 1, created TEXT);
"""
)
if "ha_user" not in [r[1] for r in CON.execute("PRAGMA table_info(history)")]:
    CON.execute("ALTER TABLE history ADD COLUMN ha_user TEXT")
if not CON.execute("SELECT 1 FROM users").fetchone():
    for _u in ("David", "Domča"):
        CON.execute("INSERT INTO users(name,created) VALUES(?,datetime('now'))", (_u,))
if not CON.execute("SELECT 1 FROM meta WHERE k='user_bob'").fetchone():
    CON.execute("INSERT OR IGNORE INTO users(name,created) VALUES('Bob',datetime('now'))")
    CON.execute("INSERT INTO meta VALUES('user_bob','1')")
CON.commit()
import unicodedata


def _nrm(t):
    t = unicodedata.normalize("NFKD", (t or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c))


CON.create_function("nrm", 1, _nrm, deterministic=True)
CON.execute("CREATE TABLE IF NOT EXISTS tiskarny(id INTEGER PRIMARY KEY AUTOINCREMENT, nazev TEXT, ip TEXT, port INTEGER DEFAULT 9100, "
            "dpi INTEGER DEFAULT 203, sirka_mm REAL DEFAULT 40, vyska_mm REAL DEFAULT 20)")
if "druh" not in [r[1] for r in CON.execute("PRAGMA table_info(tiskarny)")]:
    CON.execute("ALTER TABLE tiskarny ADD COLUMN druh TEXT DEFAULT 'zbozi'")
    CON.commit()
for _c, _t in (("jazyk", "TEXT DEFAULT 'zpl'"), ("spojeni", "TEXT DEFAULT 'raw'"), ("fronta", "TEXT"), ("orientace", "TEXT DEFAULT 'na_vysku'")):
    if _c not in [r[1] for r in CON.execute("PRAGMA table_info(tiskarny)")]:
        CON.execute(f"ALTER TABLE tiskarny ADD COLUMN {_c} {_t}")
CON.commit()
CTX = threading.local()   # účet HA aktuálního požadavku (pro historii)
if "kind" not in [r[1] for r in CON.execute("PRAGMA table_info(pending)")]:
    CON.execute("ALTER TABLE pending ADD COLUMN kind TEXT DEFAULT 'presun'")
    CON.execute("ALTER TABLE pending ADD COLUMN data TEXT")
if "src_box" not in [r[1] for r in CON.execute("PRAGMA table_info(pending)")]:
    CON.execute("ALTER TABLE pending ADD COLUMN src_box TEXT")
    CON.execute("ALTER TABLE pending ADD COLUMN dst_box TEXT")
    CON.execute("UPDATE pending SET src_box=(SELECT src FROM history h WHERE h.id=pending.history_id),"
                " dst_box=(SELECT dst FROM history h WHERE h.id=pending.history_id)")
_pcols = [r[1] for r in CON.execute("PRAGMA table_info(products)")]
for _c in ("warranty", "purchase_price", "avail", "avail_soldout", "loc_un", "img", "variant", "brand", "category", "price", "vat", "ext_code", "mpn", "visible", "categories", "images", "condition", "short_desc", "novy", "guid", "related", "alternative", "description", "stav"):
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
    """XLSX se čte v samostatném procesu (Python by jinak během parsování brzdil celou aplikaci)."""
    import subprocess
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tf:
        tf.write(raw)
        cesta = tf.name
    try:
        pr = subprocess.Popen([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "xlsx_util.py"), cesta],
                              stdout=subprocess.PIPE, text=True, encoding="utf-8")
        for line in pr.stdout:
            yield json.loads(line)
        if pr.wait() != 0:
            raise ValueError("Čtení XLSX exportu selhalo")
    finally:
        try:
            os.remove(cesta)
        except OSError:
            pass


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
    c_brand, c_cat = col("manufacturer"), col("defaultCategory", "categoryText")
    c_price, c_vat, c_ext, c_mpn = col("price"), col("percentVat"), col("externalCode"), col("partNumber")
    c_vis, c_vvis, c_guid = col("productVisibility"), col("variantVisibility"), col("guid")
    c_cond, c_short = col("itemConditionGrade"), col("shortDescription")
    c_av, c_avs = col("availabilityInStock", "availability"), col("availabilityOutOfStock", "availabilitySoldOut")
    c_war, c_pp = col("warranty"), col("purchasePrice", "purchase_price")
    c_desc = col("description")
    c_imgs = [c for c in cols if re.match(r"^image\d*$", c)]
    c_rel = sorted([c for c in cols if re.match(r"^relatedProduct\d*$", c)], key=lambda c: int(c[14:] or 1))
    c_alt = sorted([c for c in cols if re.match(r"^alternativeProduct\d*$", c)], key=lambda c: int(c[18:] or 1))
    c_cats = sorted([c for c in cols if re.match(r"^categoryText\d*$", c)], key=lambda c: int(c[12:] or 1))
    n = 0
    ts = now()
    last_name = {}
    def _davky(gen, n=300):
        b = []
        for x in gen:
            b.append(x)
            if len(b) >= n:
                yield b
                b = []
        if b:
            yield b
    # čtení exportu (u XLSX pomalé) běží mimo zámek; databáze se zamyká jen po dávkách, aby aplikace nestála
    for davka in _davky(rd):
        with LOCK:
            for r in davka:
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
                    loc_p1=bez_kontroly((r.get(c_l1) or "").strip()) if c_l1 else None,
                    loc_p2=bez_kontroly((r.get(c_l2) or "").strip()) if c_l2 else None,
                    loc_un=bez_kontroly((r.get(c_lu) or "").strip()) if c_lu else None,
                    img=img or None,
                    variant=var or None,
                    brand=(r.get(c_brand) or "").strip() if c_brand else None,
                    category=(r.get(c_cat) or "").strip() if c_cat else None,
                    price=_num(r.get(c_price)) if c_price else None,
                    vat=_num(r.get(c_vat)) if c_vat else None,
                    ext_code=(r.get(c_ext) or "").strip() if c_ext else None,
                    mpn=(r.get(c_mpn) or "").strip() if c_mpn else None,
                    visible=((r.get(c_vvis) or r.get(c_vis) or "").strip() if (c_vis or c_vvis) else None),
                    guid=(r.get(c_guid) or "").strip() if c_guid else None,
                    condition=(r.get(c_cond) or "").strip() if c_cond else None,
                    avail=(r.get(c_av) or "").strip() or None if c_av else None,
                    avail_soldout=(r.get(c_avs) or "").strip() or None if c_avs else None,
                    warranty=(r.get(c_war) or "").strip() or None if c_war else None,
                    purchase_price=_num(r.get(c_pp)) if c_pp else None,
                    short_desc=(r.get(c_short) or "").strip() if c_short else None,
                    description=(r.get(c_desc) or "").strip() if c_desc else None,
                    images=json.dumps(list(dict.fromkeys(image_url(x.strip()) for x in ([r.get(c_def)] + [r.get(c) for c in c_imgs]) if x and x.strip()))[:12]) if (c_imgs or c_def) else None,
                    categories=json.dumps([x.strip() for x in (r.get(c) for c in c_cats) if x and x.strip()], ensure_ascii=False) if c_cats else None,
                    related=json.dumps([x.strip() for x in (r.get(c) for c in c_rel) if x and x.strip()], ensure_ascii=False) if c_rel else None,
                    alternative=json.dumps([x.strip() for x in (r.get(c) for c in c_alt) if x and x.strip()], ensure_ascii=False) if c_alt else None,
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
                        "INSERT INTO products(code," + ",".join(vals) + ",updated) VALUES(?" + ",?" * len(vals) + ",?)",
                        (code, *vals.values(), ts),
                    )
                n += 1
            CON.commit()
    with LOCK:
        CON.execute("INSERT OR REPLACE INTO meta VALUES('last_import',?)", (ts,))
        CON.commit()
    try:   # nezapsané úpravy z aplikace mají přednost před exportem (aby se neukazoval starý text)
        for r in q("SELECT product, data FROM pending WHERE done=0 AND kind='uprava'"):
            z = {k: v for k, v in json.loads(r["data"] or "{}").items() if k in ("name", "short_desc", "description", "ean", "w", "h", "d", "weight", "brand", "mpn", "ext_code", "condition", "vat")}
            if z:
                ex("UPDATE products SET " + ",".join(f"{k}=?" for k in z) + " WHERE code=?", (*z.values(), r["product"]))
        m = {"nazev": "name", "kratky_popis": "short_desc", "popis_html": "description", "ean": "ean", "vaha": "weight"}
        for r in q("SELECT code, zapis FROM ai WHERE zapis_id IS NOT NULL AND zapis_vysledek IS NULL"):
            z = json.loads(r["zapis"] or "{}")
            for k, col_ in m.items():
                if k in z and z[k] not in (None, ""):
                    ex(f"UPDATE products SET {col_}=? WHERE code=?", (z[k], r["code"]))
    except Exception as e:  # noqa
        print("Úpravy přednost:", e)
    try:
        feed_overit()
        vazby_overit()
    except Exception as e:  # noqa
        print("Ověření feedu:", e)
    beden = sync_contents()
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


POZICE_RE = re.compile(r"^[A-Z]-\d+[A-Z]?-[A-Z0-9]+(-[A-Z0-9]+)*(\(\d+\))?$", re.I)
ZONA_VYSAVACE = re.compile(r"^B-2V-", re.I)   # 2. patro vpravo od schodů: díly na vysavače


def je_vysavac(p):
    """Díl / příslušenství k vysavači (patří do sestavy B-2V). Celé vysavače ne.
    Kategorie: Bazarové zboží › … › Vysavače › Příslušenství / díly, nebo „vysavač“ v názvu (hubice do vysavače…)."""
    cat = (p.get("category") or "").lower()
    name = (p.get("name") or "").lower().strip()
    if "podlahové vysava" in cat:
        return False
    if "vysava" in cat and ("příslušenství" in cat or "díly" in cat):
        return True
    if "vysav" in name:
        # celý vysavač má název začínající „Vysavač …“ / „Robotický vysavač …“
        return not re.match(r"^(robotick\w*\s+|tyčov\w*\s+|ruční\s+|aku\w*\s+)?vysava", name)
    return False


KONTROLA_RE = re.compile(r"(?i)^[^\w]*KONTROLA[\s–\-:,]*")
KONTROLA_TXT = "⚠ KONTROLA"


def bez_kontroly(loc):
    """„⚠ KONTROLA – B-2-6-A“ (jak je v Shoptetu) → „B-2-6-A“."""
    return KONTROLA_RE.sub("", loc or "").strip() if loc else loc


def poznamka(code):
    return (q1("SELECT text FROM poznamky WHERE code=?", (code,)) or {}).get("text") or ""


def loc_shoptet(code, loc):
    """Pozice pro zápis do Shoptetu – u zboží s poznámkou pro balení s výstrahou na začátku."""
    loc = bez_kontroly(loc or "")
    if not poznamka(code):
        return loc
    return f"{KONTROLA_TXT} – {loc}" if loc else KONTROLA_TXT


def platna_pozice(code):
    """Platná pozice skladu: budova-patro-regál-police(bedna), např. B-1-4-D(5), B-1-20-D, šuplík B-1-A1-1."""
    return bool(POZICE_RE.match(code or ""))


def first_loc(loc):
    """Pozice ze Shoptetu – když je jich víc (oddělené čárkou), bere se první. Neplatná hodnota → ''."""
    c = norm_code(re.split(r"[,;]", loc or "")[0]).upper()
    return c if platna_pozice(c) else ""


def is_unsorted_target(t):
    t = (t or "").strip()
    return t.upper().startswith("N-") or bool(re.match(r"(?i)^(velk|bedna\s)", t))


def box_kind_for(code):
    if code.startswith("N-"):
        return "nezarazena", ""
    if re.search(r"-[A-H]\d-\d+$", code):   # šuplík, např. B-1-A1-1
        return "bedna", "suplik"
    if "(" in code:
        return "bedna", "mala"
    return "police", "police"


def ensure_box(code, user="Shoptet"):
    if not CON.execute("SELECT 1 FROM boxes WHERE code=?", (code,)).fetchone():
        kind, size = box_kind_for(code)
        CON.execute("INSERT INTO boxes(code,kind,size,note,created,created_by) VALUES(?,?,?,?,?,?)",
                    (code, kind, size, "", now(), user))


def unsorted_label(box):
    """N-15 → „Bedna 15“ (tak se píše do pozice v Shoptetu), N-Velké → „Velké“, N-BEZ → ''."""
    v = box[2:] if box.startswith("N-") else box
    if box == "N-BEZ":
        return ""
    return f"Bedna {v}" if v.isdigit() else v


def sync_contents():
    """Obsah všech beden a polic podle Shoptetu (sklady + pozice) plus přesuny z aplikace,
    které ještě nejsou zapsané do Shoptetu. Ručně založené bedny nezařazených (N-001…) se nemění."""
    want = {}

    def add(box, prod, n):
        if box and n:
            want[(box, prod)] = want.get((box, prod), 0) + n

    for p in q("SELECT code, st_unsorted, loc_un, st_p1, loc_p1, st_p2, loc_p2 FROM products "
               "WHERE st_unsorted>0 OR st_p1>0 OR st_p2>0"):
        if (p["st_unsorted"] or 0) > 0:
            add(unsorted_code(p["loc_un"]), p["code"], p["st_unsorted"])
        if (p["st_p1"] or 0) > 0 and p["loc_p1"]:
            add(first_loc(p["loc_p1"]), p["code"], p["st_p1"])
        if (p["st_p2"] or 0) > 0 and p["loc_p2"]:
            add(first_loc(p["loc_p2"]), p["code"], p["st_p2"])
    for r in q("SELECT src_box, dst_box, product, qty, kind FROM pending "
               "WHERE done=0 AND COALESCE(kind,'presun') IN ('presun','prerazeni','odpis','naskladneni')"):
        if r["kind"] != "naskladneni":
            add(r["src_box"], r["product"], -r["qty"])
        if r["kind"] != "odpis":
            add(r["dst_box"], r["product"], r["qty"])
    manual = {r["code"] for r in q("SELECT code FROM boxes WHERE kind='nezarazena' AND created_by<>'Shoptet'")}
    with LOCK:
        # druh a velikost míst ze Shoptetu podle kódu (oprava starších záznamů bez velikosti)
        for (c, k, sz) in CON.execute("SELECT code, kind, size FROM boxes WHERE kind<>'nezarazena'").fetchall():
            if not platna_pozice(c):
                continue
            nk, ns = box_kind_for(c)
            if (k, sz) != (nk, ns) and (sz in ("", None, "police", "mala", "suplik")):
                CON.execute("UPDATE boxes SET kind=?, size=? WHERE code=?", (nk, ns, c))
        # dříve založené „police“ z neplatných pozic (0, kód produktu…) pryč
        for (c,) in CON.execute("SELECT code FROM boxes WHERE created_by IN ('Shoptet','import Shoptet') AND kind<>'nezarazena'").fetchall():
            if not platna_pozice(c):
                CON.execute("DELETE FROM boxes WHERE code=?", (c,))
        for (b, _), n in want.items():
            if n > 0 and b not in manual:
                ensure_box(b)
        CON.execute("DELETE FROM box_items WHERE box NOT IN (SELECT code FROM boxes WHERE kind='nezarazena' AND created_by<>'Shoptet')")
        for (b, prod), n in want.items():
            if n > 0 and b not in manual:
                CON.execute("INSERT INTO box_items(box,product,qty) VALUES(?,?,?)", (b, prod, n))
        CON.commit()
    return len({b for (b, _), n in want.items() if n > 0 and b.startswith("N-")})


_IMPORT_BEZI = threading.Lock()
_IMPORT_KONEC = [0.0]


def import_url(vynutit=False):
    """Stáhne a načte export. Nikdy dva najednou; automaticky nejvýš jednou za 10 minut (export je velký)."""
    url = options().get("export_url", "").strip()
    if not url:
        raise ValueError("V nastavení doplňku chybí adresa exportu (export_url).")
    if not vynutit and time.time() - _IMPORT_KONEC[0] < 600:
        return {"preskoceno": "načteno před méně než 10 minutami"}
    if not _IMPORT_BEZI.acquire(blocking=False):
        return {"preskoceno": "načítání už běží"}
    t0 = time.time()
    try:
        with urllib.request.urlopen(url, timeout=300) as resp:
            data = resp.read()
        t1 = time.time()
        r = import_csv(data)
        print(f"Import exportu: stažení {t1 - t0:.0f} s ({len(data) / 1e6:.1f} MB), načtení {time.time() - t1:.0f} s")
        return r
    finally:
        _IMPORT_KONEC[0] = time.time()
        _IMPORT_BEZI.release()


# ---------------------------------------------------------------- logika skladu
def norm_code(s):
    s = (s or "").strip()
    s = re.sub(r"^(BX|PL)[:\s]", "", s, flags=re.I).strip()
    return s


def product_row(code):
    return q1("SELECT * FROM products WHERE code=?", (code,))


CM3_NA_KG = 1000   # odhad objemu z váhy, když chybí rozměry
SUPLIK = (10, 15, 20)


def objem_kusu(p, odhad=True):
    if p and p.get("w") and p.get("h") and p.get("d"):
        return p["w"] * p["h"] * p["d"]
    if odhad and p and p.get("weight"):
        return max(20.0, p["weight"] * CM3_NA_KG)
    return None


def je_maly(p):
    """Malé zboží = vejde se do šuplíku 15 × 10 × 20 cm (nebo podle váhy do 0,3 kg, když chybí rozměry)."""
    if (p.get("weight") or 0) > 0.25:
        return False
    if p.get("w") and p.get("h") and p.get("d"):
        return all(a <= b for a, b in zip(sorted([p["w"], p["h"], p["d"]]), SUPLIK))
    return bool(p.get("weight")) and p["weight"] <= 0.15


def je_velky(p):
    """Velké / těžké zboží patří na polici, ne do bedny."""
    if (p.get("weight") or 0) >= 3:
        return True
    v = objem_kusu(p, odhad=False)
    return bool(v) and v > 0.4 * objem_bedny("mala")


def box_info(code):
    b = q1("SELECT * FROM boxes WHERE code=?", (code,))
    if not b:
        return None
    items = q(
        "SELECT bi.product, bi.qty, p.name, p.variant, p.img, p.w, p.h, p.d, p.weight, p.fragile, p.loc_p1, "
        "p.st_unsorted, p.pair_code, p.brand, p.category "
        "FROM box_items bi LEFT JOIN products p ON p.code=bi.product WHERE bi.box=? AND bi.qty>0",
        (code,),
    )
    vol = objem_bedny(b["size"])
    used, bez_rozmeru, tezke, krehke = 0.0, 0, False, False
    for it in items:
        v = objem_kusu(it)
        if v:
            used += v * it["qty"]
        if not (it.get("w") and it.get("h") and it.get("d")):
            bez_rozmeru += 1
        if (it.get("weight") or 0) >= TEZKE_KG:
            tezke = True
        if it.get("fragile"):
            krehke = True
    b["items"] = sorted(items, key=lambda i: natkey(i["product"]))
    b["kusu"] = sum(i["qty"] for i in items)
    b["zaplneni"] = round(100 * used / vol) if vol else None
    b["bez_rozmeru"] = bez_rozmeru
    b["varovani"] = "Křehké zboží je spolu s těžkým" if (tezke and krehke) else ""
    return b


def box_stats():
    """Přehled všech beden najednou: zaplnění, kategorie, výrobci, karty."""
    st = {}
    for r in q("SELECT b.code, b.kind, b.size, bi.product, bi.qty, p.w, p.h, p.d, p.weight, p.pair_code, p.brand, p.category, p.fragile "
               "FROM boxes b LEFT JOIN box_items bi ON bi.box=b.code AND bi.qty>0 LEFT JOIN products p ON p.code=bi.product "
               "WHERE b.kind<>'nezarazena' AND b.status='ve_skladu'"):
        s_ = st.setdefault(r["code"], {"code": r["code"], "kind": r["kind"], "size": r["size"], "used": 0.0,
                                       "pairs": set(), "brands": set(), "cats": set(), "heavy": False, "fragile": False})
        if r["product"]:
            s_["used"] += (objem_kusu(r) or 0) * r["qty"]
            if r["pair_code"]:
                s_["pairs"].add(r["pair_code"])
            if r["brand"]:
                s_["brands"].add(r["brand"])
            if r["category"]:
                s_["cats"].add(r["category"])
            s_["heavy"] |= (r["weight"] or 0) >= TEZKE_KG
            s_["fragile"] |= bool(r["fragile"])
    for s_ in st.values():
        vol = objem_bedny(s_["size"])
        s_["vol"] = vol
        s_["zaplneni"] = round(100 * s_["used"] / vol) if vol else None
    return st


def suggest(product_code, exclude_box=None, stats=None, n=3):
    """Návrhy, kam zboží uložit (nejlepší první):
    1) kde už stejný kód leží, 2) kde leží jiná varianta stejné karty, 3) šuplík pro malé zboží,
    4) bedna se stejnou kategorií/výrobcem a volným místem, 5) jakákoli bedna s volným místem."""
    p = product_row(product_code) or {}
    stats = stats if stats is not None else box_stats()
    out, seen = [], set()

    jen_b = (exclude_box or "").startswith("N-")   # ze zařazení beden nezařazených se ukládá jen do skladu B

    def push(code, proc, force=False):
        if not code or code in seen or code == exclude_box:
            return
        if jen_b and code != "Velké" and not code.upper().startswith("B-"):
            return
        s_ = stats.get(code)
        z = s_["zaplneni"] if s_ else None
        seen.add(code)
        out.append({"kam": code, "proc": proc, "zaplneni": z})

    for r in q("SELECT bi.box FROM box_items bi JOIN boxes b ON b.code=bi.box WHERE bi.product=? AND bi.qty>0 "
               "AND b.kind<>'nezarazena'", (product_code,)):
        push(r["box"], "stejné zboží tu už leží")
    if p.get("loc_p1"):
        push(first_loc(p["loc_p1"]), "pozice ze Shoptetu")
    v = objem_kusu(p) or 50
    tezky = (p.get("weight") or 0) >= TEZKE_KG

    def vejde(s_):
        return s_["zaplneni"] is None or (s_["used"] + v) / s_["vol"] * 100 <= PLNA_PROCENT

    maly = je_maly(p)
    vysavac = je_vysavac(p)

    def ok(s_):
        if bool(ZONA_VYSAVACE.match(s_["code"])) != vysavac:   # díly na vysavače jen do B-2V, ostatní nikdy
            return False
        if s_["kind"] != "bedna":
            return False
        if s_["size"] == "suplik" and not maly:
            return False
        if tezky and s_["fragile"]:
            return False
        if p.get("fragile") and s_["heavy"]:
            return False
        return vejde(s_)

    cand = sorted(stats.values(), key=lambda s_: (s_["zaplneni"] if s_["zaplneni"] is not None else 50))
    if je_velky(p):
        cand = [s_ for s_ in cand if bool(ZONA_VYSAVACE.match(s_["code"])) == je_vysavac(p)]
        for s_ in cand:
            if s_["kind"] == "police" and p.get("category") and p["category"] in s_["cats"]:
                push(s_["code"], "velké zboží → police se stejnou kategorií")
        for s_ in cand:
            if len(out) >= n - 1:
                break
            if s_["kind"] == "police":
                push(s_["code"], "velké zboží → police")
        if exclude_box != "N-Velké":
            push("Velké", "velké zboží – zatím nechat mezi velkými")
        return out[:n]
    if p.get("pair_code"):
        for s_ in cand:
            if p["pair_code"] in s_["pairs"] and ok(s_):
                push(s_["code"], "leží tu jiná varianta stejné karty")
    if vysavac:
        for s_ in cand:
            if len(out) >= n:
                break
            if ok(s_):
                push(s_["code"], "díl na vysavač → sestava B-2V")
    if maly and not vysavac:
        supliky = [s_ for s_ in cand if s_["size"] == "suplik" and ok(s_)]
        # nejdřív šuplík se stejnou kategorií, pak nejprázdnější šuplík
        for s_ in sorted(supliky, key=lambda s_: (p.get("category") not in s_["cats"], s_["zaplneni"] or 0))[:2]:
            push(s_["code"], "malé zboží → šuplík" + (" se stejnou kategorií" if p.get("category") in s_["cats"] else ""))
    for s_ in cand:
        if len(out) >= n:
            break
        if ok(s_) and p.get("category") and p["category"] in s_["cats"] and (not p.get("brand") or p["brand"] in s_["brands"]):
            push(s_["code"], "stejná kategorie a výrobce, je tu místo")
    for s_ in cand:
        if len(out) >= n:
            break
        if ok(s_) and p.get("category") and p["category"] in s_["cats"]:
            push(s_["code"], "stejná kategorie, je tu místo")
    for s_ in cand:
        if len(out) >= n:
            break
        if ok(s_) and s_["size"] != "suplik":
            push(s_["code"], "bedna s volným místem")
    return out[:n]


def parse_loc(code):
    """B-1-4-D(5) → budova B, patro 1, regál 4, police D, bedna 5. Šuplík B-1-A1-1 → regál A, blok 1, šuplík 1."""
    m = re.match(r"^([A-Z])-(\d+[A-Z]?)-([A-Z0-9]+)(?:-([A-Z0-9]+))?(?:\((\d+)\))?$", code or "", re.I)
    if not m:
        return None
    b, fl, rack, shelf, box = m.groups()
    d = {"budova": b.upper(), "patro": fl.upper(), "regal": rack.upper(), "police": (shelf or "").upper(), "bedna": box or ""}
    sm = re.match(r"^([A-H])(\d)$", d["regal"], re.I)
    if sm and shelf and shelf.isdigit():
        d.update(suplik=True, regal=sm.group(1).upper(), blok=sm.group(2), cislo=shelf)
    return d


def free_boxes(limit=8, stats=None):
    stats = stats if stats is not None else box_stats()
    out = [{"code": s_["code"], "zaplneni": s_["zaplneni"]} for s_ in stats.values()
           if s_["kind"] == "bedna" and s_["zaplneni"] is not None and s_["zaplneni"] < PLNA_PROCENT
           and s_["code"].upper().startswith("B-") and s_["size"] != "suplik" and not ZONA_VYSAVACE.match(s_["code"])]
    out.sort(key=lambda x: x["zaplneni"])
    return out[:limit]


def najdi_nezarazenou(raw):
    """„15“, „Bedna 15“, „N-15“, „N-015“ → kód bedny nezařazených (i když ještě neexistuje)."""
    v = norm_code(raw)
    m = re.match(r"(?i)^(bedna|bed\.?)?\s*(N-)?0*(\d+)$", v.strip())
    if not m:
        return None
    n = int(m.group(3))
    if not (m.group(1) or m.group(2)) and n > 999:   # samotné dlouhé číslo = kód zboží, ne bedna
        return None
    for c in (f"N-{n}", f"N-{n:03d}", f"N-{n:02d}"):
        b = q1("SELECT code, kind FROM boxes WHERE code=? COLLATE NOCASE", (c,))
        if b:
            return {"typ": "bedna", "code": b["code"], "kind": b["kind"]}
    return {"typ": "nova_nezarazena", "code": f"N-{n}"}


def identify(raw, bedna=False):
    code = norm_code(raw)
    if not code:
        return {"typ": "nic"}
    if bedna:
        r = najdi_nezarazenou(raw)
        if r:
            return r
    b = q1("SELECT code, kind FROM boxes WHERE code=? COLLATE NOCASE", (code,))
    if b:
        return {"typ": "bedna", "code": b["code"], "kind": b["kind"]}
    p = product_row(code) or q1("SELECT * FROM products WHERE ean=? AND ean<>''", (code,)) or karta_hlavni(code)
    if p:
        return {"typ": "zbozi", "code": p["code"], "name": p["name"]}
    if raw.strip().upper().startswith(("BX", "PL")) or re.match(r"^[A-Z]-\d", code, re.I):
        return {"typ": "nova_bedna", "code": code}
    return {"typ": "nezname", "code": code}


def log(user, action, product, qty, src, dst, note=""):
    return ex(
        "INSERT INTO history(ts,user,action,product,qty,src,dst,note,ha_user) VALUES(?,?,?,?,?,?,?,?,?)",
        (now(), user, action, product, qty, src, dst, note, getattr(CTX, "ha", "")),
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
    server_version = "SkladDANAPO/0.18.6"

    def log_message(self, fmt, *args):
        pass

    def ha_user(self):
        u = self.headers.get("X-Remote-User-Display-Name") or self.headers.get("X-Remote-User-Name") or ""
        try:  # hlavičky přicházejí v UTF-8, Python je čte jako latin-1
            u = u.encode("latin-1").decode("utf-8")
        except Exception:
            pass
        return u

    def user(self):
        """Uživatel vybraný ve Skladu (hlavička X-Sklad-User), jinak účet HA."""
        CTX.ha = self.ha_user()
        u = urllib.parse.unquote(self.headers.get("X-Sklad-User") or "").strip()
        if u and q1("SELECT 1 FROM users WHERE name=? AND active=1", (u,)):
            return u
        return CTX.ha or "neznámý"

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
            if path == "/api/pomocnik/fronta":   # zápisy přes pomocníka (Shoptet MCP), které ještě nemají výsledek nebo selhaly
                out = []
                for r in q("SELECT id, code, ts, user, zadani, zapis, zapis_id, zapis_vysledek FROM ai WHERE zapis_id IS NOT NULL "
                           "AND (zapis_vysledek IS NULL OR zapis_vysledek NOT LIKE '%\"ok\": true%') ORDER BY ts DESC LIMIT 100"):
                    if not r["zapis_vysledek"]:
                        v = _vysledek(r["zapis_id"])
                        if v:
                            ex("UPDATE ai SET zapis_vysledek=? WHERE id=?", (v, r["id"]))
                            r["zapis_vysledek"] = v
                    try:
                        vv = json.loads(r["zapis_vysledek"] or "null")
                    except Exception:
                        vv = None
                    if vv and vv.get("ok"):
                        continue
                    r["name"] = (product_row(r["code"]) or {}).get("name") or ""
                    r["chyba"] = (vv or {}).get("chyba") if vv else None
                    out.append(r)
                return self.send(out)
            if path.startswith("/api/rezervace"):
                r_ = rez_get(self, path, qs)
                if r_ is not None:
                    return r_
            if path.startswith(("/api/fotobox", "/api/noc/")):
                r_ = fotobox_get(self, path, qs)
                if r_ is not None:
                    return r_
            if path.startswith("/api/ukol"):
                r_ = ukoly_get(self, path, qs)
                if r_ is not None:
                    return r_
            if path in ("/", "/index.html"):
                with open(os.path.join(STATIC, "index.html"), "rb") as f:
                    return self.send(None, ctype="text/html; charset=utf-8", raw=f.read())
            if path == "/api/users":
                return self.send([r["name"] for r in q("SELECT name FROM users WHERE active=1 ORDER BY created, name")])
            if path == "/api/me":
                return self.send({
                    "user": self.user(), "ha_user": self.ha_user(),
                    "last_import": (q1("SELECT v FROM meta WHERE k='last_import'") or {}).get("v"),
                    "produktu": q1("SELECT COUNT(*) n FROM products")["n"],
                    "export_nastaven": bool(options().get("export_url")),
                })
            if path == "/api/scan":
                return self.send(identify(qs.get("code", ""), bedna=qs.get("bedna") == "1"))
            if path == "/api/box":
                b = box_info(norm_code(qs.get("code", "")))
                if not b:
                    return self.err("Bedna neexistuje", 404)
                if b["kind"] == "nezarazena":
                    stats = box_stats()
                    for it in b["items"]:
                        it["navrhy"] = suggest(it["product"], b["code"], stats)
                        it["navrh"] = it["navrhy"][0] if it["navrhy"] else {"kam": "", "proc": "zatím nemá místo", "zaplneni": None}
                    b["items"].sort(key=lambda it: (it["navrh"]["kam"] == "", natkey(it["navrh"]["kam"])))
                    b["volne_bedny"] = free_boxes(stats=stats)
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
                p["navrhy"] = suggest(code)
                p["varianty"] = q("SELECT code, variant, st_p1, st_p2, st_unsorted, loc_p1, loc_p2, loc_un FROM products "
                                  "WHERE pair_code=? AND pair_code<>'' ORDER BY length(code), code", (p.get("pair_code") or "",))
                p["admin"] = ("https://www.danapo.cz/admin/produkty-detail/?guid=" + p["guid"]) if p.get("guid") else ""
                return self.send(p)
            if path == "/api/search":
                words = [w for w in _nrm(qs.get("q", "")).split() if w]
                if not words:
                    return self.send([])
                where = " AND ".join(["nrm(COALESCE(code,'')||' '||COALESCE(name,'')||' '||COALESCE(variant,'')||' '||"
                                      "COALESCE(ean,'')||' '||COALESCE(brand,'')) LIKE ?"] * len(words))
                exact = qs.get("q", "").strip()
                return self.send(q(
                    "SELECT code,pair_code,name,variant,img,brand,st_unsorted,st_p1,st_p2,loc_p1,loc_p2,loc_un FROM products "
                    f"WHERE {where} ORDER BY (code=? OR ean=?) DESC, (COALESCE(st_p1,0)+COALESCE(st_p2,0)+COALESCE(st_unsorted,0))>0 DESC, "
                    "length(code), code LIMIT 60", (*[f"%{w}%" for w in words], exact, exact)))
            if path in ("/api/mapa", "/api/regal"):
                floor = qs.get("patro", "B-1").upper()          # např. B-1
                rack = qs.get("regal", "").upper()
                st = box_stats()
                counts = {r["box"]: (r["n"], r["k"]) for r in q(
                    "SELECT box, COUNT(*) n, SUM(qty) k FROM box_items WHERE qty>0 GROUP BY box")}
                out = {}
                for code, x in st.items():
                    L = parse_loc(code)
                    if not L or f'{L["budova"]}-{L["patro"]}' != floor:
                        continue
                    key = ("S-" if L.get("suplik") else "") + L["regal"]
                    n, k = counts.get(code, (0, 0))
                    if path == "/api/mapa":
                        a = out.setdefault(key, {"regal": key, "mist": 0, "polozek": 0, "kusu": 0, "zapl": []})
                        a["mist"] += 1
                        a["polozek"] += n
                        a["kusu"] += k or 0
                        if x["zaplneni"] is not None:
                            a["zapl"].append(x["zaplneni"])
                    elif key == rack:
                        items = q("SELECT bi.product, bi.qty, p.name, p.variant, p.img FROM box_items bi "
                                  "LEFT JOIN products p ON p.code=bi.product WHERE bi.box=? AND bi.qty>0 LIMIT 4", (code,))
                        out[code] = dict(L, code=code, kind=x["kind"], zaplneni=x["zaplneni"], polozek=n, kusu=k or 0,
                                         ukazka=items)
                if path == "/api/mapa":
                    for a in out.values():
                        a["zaplneni"] = round(sum(a["zapl"]) / len(a["zapl"])) if a["zapl"] else None
                        del a["zapl"]
                    return self.send(out)
                return self.send(sorted(out.values(), key=lambda r: natkey(r["code"])))
            if path == "/api/karta":
                k = karta(qs.get("code", ""))
                return self.send(k) if k else self.err("Zboží nenalezeno", 404)
            if path == "/api/stav":   # stavy zboží: texty rámečku a kód pro Shoptet
                url = (_meta("gist_url") or "").replace(GIST_SOUBOR, STAV_SOUBOR) if _meta("gist_url") else ""
                js = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "stav_ramecek.js"), encoding="utf-8").read()
                return self.send({"stavy": STAVY_ZBOZI, "texty": stav_texty(), "url": url,
                                  "kod": "<script>" + js.strip().replace("__URL__", url) + "</script>" if url else "",
                                  "nahrano": _meta("stav_hash") is not None})

            if path == "/api/kategorie":
                cats = set()
                for (c,) in CON.execute("SELECT DISTINCT categories FROM products WHERE categories LIKE '[%'"):
                    try:
                        cats.update(json.loads(c))
                    except Exception:
                        pass
                return self.send({"kategorie": sorted(cats), "stavy": STAVY_ZBOZI, "dostupnosti": list(DOSTUPNOSTI), "viditelnost": VIDITELNOST,
                                  "vyrobci": [r["brand"] for r in q("SELECT DISTINCT brand FROM products WHERE brand<>'' ORDER BY brand")]})
            if path.startswith("/api/foto/"):
                parts = path.split("/")
                fn = os.path.join(SHARE, "fotky", re.sub(r"[^\w.-]", "", parts[3]), re.sub(r"[^\w.-]", "", parts[4]))
                if not os.path.isfile(fn):
                    return self.err("Fotka nenalezena", 404)
                if fn.lower().endswith((".jpg", ".jpeg")) and os.path.getsize(fn) > 700_000 and "/nahled/" not in fn:
                    try:   # starší velké fotky se zmenší při prvním zobrazení
                        with open(fn, "rb") as f:
                            zmensi_fotku(f.read(), fn)
                    except Exception as e:  # noqa
                        print("Zmenšení fotky:", e)
                with open(fn, "rb") as f:
                    ct = "image/png" if fn.lower().endswith(".png") else "image/jpeg"
                    return self.send(None, ctype=ct, raw=f.read())
            if path == "/api/dohledat":
                rid = re.sub(r"[^\w-]", "", qs.get("id", ""))
                fn = os.path.join(SHARE, "vysledky", rid + ".json")
                if os.path.isfile(fn):
                    with open(fn, encoding="utf-8") as f:
                        return self.send({"hotovo": True, "vysledek": json.load(f)})
                return self.send({"hotovo": False, "ceka": os.path.isfile(os.path.join(SHARE, "pozadavky", rid + ".json"))})
            if path == "/api/ai":
                return self.send(ai_seznam(qs.get("code", "")))
            if path == "/api/tiskarny":
                return self.send(q("SELECT * FROM tiskarny ORDER BY nazev"))
            if path == "/api/vychystani":
                return self.send({"objednavky": vychystani_data(),
                                  "posledni": (q1("SELECT v FROM meta WHERE k='orders_last'") or {}).get("v"),
                                  "nastaveno": bool(options().get("orders_url"))})
            if path == "/api/debug":
                return self.send({
                    "boxes_by_kind": q("SELECT kind, size, created_by, COUNT(*) n FROM boxes GROUP BY kind, size, created_by"),
                    "boxes_sample": q("SELECT code, kind, size, created_by FROM boxes WHERE kind<>'nezarazena' ORDER BY RANDOM() LIMIT 15"),
                    "loc_p1_sample": [r["l"] for r in q("SELECT DISTINCT loc_p1 l FROM products WHERE loc_p1<>'' ORDER BY RANDOM() LIMIT 20")],
                    "pending": q("SELECT kind, done, COUNT(*) n FROM pending GROUP BY kind, done"),
                    "verze": H.server_version,
                })
            if path == "/api/prehled_mist":
                st = box_stats()
                return self.send({
                    "bedny": sum(1 for x in st.values() if x["kind"] == "bedna" and x["size"] != "suplik"),
                    "supliky": sum(1 for x in st.values() if x["size"] == "suplik"),
                    "police": sum(1 for x in st.values() if x["kind"] == "police"),
                    "ukazka_supliku": sorted([x["code"] for x in st.values() if x["size"] == "suplik"], key=natkey)[:10],
                })
            if path == "/api/chybne_pozice":
                out = []
                for p in q("SELECT code, name, variant, loc_p1, loc_p2, st_p1, st_p2 FROM products "
                           "WHERE (loc_p1<>'' AND loc_p1 IS NOT NULL) OR (loc_p2<>'' AND loc_p2 IS NOT NULL)"):
                    for sk, loc, n in (("Pozice 1", p["loc_p1"], p["st_p1"]), ("Pozice 2", p["loc_p2"], p["st_p2"])):
                        if loc and not first_loc(loc) and not je_doma(loc) and not _nrm(loc).startswith("udelat"):
                            out.append({"code": p["code"], "name": p["name"], "variant": p["variant"],
                                        "sklad": sk, "pozice": loc, "kusu": n})
                out.sort(key=lambda r: natkey(r["code"]))
                return self.send(out)
            if path == "/api/history":
                return self.send(q("SELECT * FROM history ORDER BY id DESC LIMIT 200"))
            if path == "/api/pending":
                rows = q("SELECT pe.*, p.name FROM pending pe LEFT JOIN products p ON p.code=pe.product "
                         "WHERE pe.done=0 ORDER BY pe.id")
                for r in rows:
                    if r.get("kind") in ("presun", "prerazeni", "pozice", "naskladneni") and r.get("location") is not None:
                        r["location"] = loc_shoptet(r["product"], r["location"])
                return self.send(rows)
            if path == "/api/feed.xml":
                pol, _ = feed_stav()
                return self.send(None, ctype="application/xml; charset=utf-8", raw=feed_xml(pol).encode("utf-8"))
            if path == "/api/feed":
                pol, odl = feed_stav()
                o = options()
                sl = dalsi_slot()
                return self.send({"token": bool(o.get("github_token")), "auto": bool(o.get("feed_auto")),
                                  "url": _meta("gist_url") or "",
                                  "url_vazby": (_meta("gist_url") or "").replace(GIST_SOUBOR, VAZBY_SOUBOR) if _meta("gist_url") else "",
                                  "vazby": len(vazby_stav()), "dalsi": sl.strftime("%H:%M") if sl and o.get("feed_auto") else "",
                                  "posledni": _meta("feed_posledni") or "", "chyba": _meta("feed_chyba") or "",
                                  "pripraveno": len(pol), "odlozene": odl,
                                  "cekaji": q1("SELECT COUNT(*) n FROM pending WHERE done=0 AND feed_id IS NOT NULL AND feed_err IS NULL")["n"]})
            if path == "/api/pending.csv":
                rows = q("SELECT * FROM pending WHERE done=0 ORDER BY id")
                buf = io.StringIO()
                w = csv.writer(buf, delimiter=";")
                w.writerow(["id", "druh", "cas", "kdo", "code", "kusu", "ze_skladu", "do_skladu", "pozice", "udaje"])
                for r in rows:
                    w.writerow([r["id"], r["kind"], r["ts"], r["user"], r["product"], r["qty"], r["from_stock"],
                                r["to_stock"], loc_shoptet(r["product"], r["location"]) if r["kind"] in ("presun", "prerazeni", "pozice", "naskladneni") else r["location"], r["data"] or ""])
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
                return self.send(import_url(vynutit=True))
            d = {} if path == "/api/foto" else self.jbody()
            if path.startswith("/api/rezervace"):
                r_ = rez_post(self, path, d, user)
                if r_ is not None:
                    return r_
            if path.startswith("/api/fotobox"):
                r_ = fotobox_post(self, path, d, user)
                if r_ is not None:
                    return r_
            if path.startswith("/api/ukol"):
                r_ = ukoly_post(self, path, d, user)
                if r_ is not None:
                    return r_

            if path == "/api/users":
                name = (d.get("name") or "").strip()
                if not name:
                    return self.err("Chybí jméno")
                if d.get("action") == "remove":
                    ex("UPDATE users SET active=0 WHERE name=?", (name,))
                else:
                    ex("INSERT INTO users(name,created) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET active=1", (name, now()))
                log(user, "uzivatel", "", 0, "", name, d.get("action", "add"))
                return self.send([r["name"] for r in q("SELECT name FROM users WHERE active=1 ORDER BY created, name")])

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
                # zařazení / přeřazení: z bedny do bedny, police nebo jiné bedny nezařazených (např. „Velké“)
                src, dst = norm_code(d["src"]), norm_code(d["dst"])
                if is_unsorted_target(dst):
                    dst = unsorted_code(dst)
                else:
                    dst = dst.upper()
                    if not platna_pozice(dst):
                        return self.err(f"„{dst}“ není platné místo. Piš ve tvaru B-1-4-D(5), B-1-20-D, šuplík B-1-A1-1, nebo Velké / Bedna 15.")
                prod, qty = d["product"].strip(), float(d.get("qty", 1))
                if src.lower() == dst.lower():
                    return self.err("Zdroj a cíl jsou stejné")
                sb = q1("SELECT * FROM boxes WHERE code=?", (src,))
                have = q1("SELECT qty FROM box_items WHERE box=? AND product=?", (src, prod))
                if not sb or not have or have["qty"] < qty:
                    return self.err(f"V bedně {src} není {qty:g} ks zboží {prod}")
                with LOCK:
                    ensure_box(dst, user)
                    CON.commit()
                db_ = q1("SELECT * FROM boxes WHERE code=?", (dst,))
                add_qty(src, prod, -qty)
                add_qty(dst, prod, qty)
                hid = log(user, "zarazeni", prod, qty, src, dst, d.get("note", ""))
                from_stock = SKLAD_NEZARAZENE if sb["kind"] == "nezarazena" else SKLAD_P1
                to_stock = SKLAD_NEZARAZENE if db_["kind"] == "nezarazena" else SKLAD_P1
                kind = "prerazeni" if from_stock == to_stock == SKLAD_NEZARAZENE else "presun"
                loc = unsorted_label(dst) if db_["kind"] == "nezarazena" else dst
                ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,history_id,kind,src_box,dst_box)"
                   " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (now(), user, prod, qty, from_stock, to_stock, loc, hid, kind, src, dst))
                return self.send({"ok": True, "history_id": hid, "dst_code": dst, "src": box_info(src), "dst": box_info(dst)})

            if path == "/api/vychystat":
                oc, idx, box = d["order"], int(d["idx"]), norm_code(d.get("box", "")).upper() if not str(d.get("box", "")).startswith("N-") else d["box"]
                o = q1("SELECT * FROM orders WHERE code=?", (oc,))
                if not o:
                    return self.err("Objednávka nenalezena")
                it = json.loads(o["items"])[idx]
                qty = float(d.get("qty") or it["ks"])
                hid = log(user, "vychystani", it["kod"], qty, box, "obj. " + oc)
                pid = ex("INSERT INTO picks(order_code,idx,product,qty,box,user,ts,history_id) VALUES(?,?,?,?,?,?,?,?)",
                         (oc, idx, it["kod"], qty, box, user, now(), hid))
                # Shoptet odečetl z Pozice 1 – když se bralo odjinud, je potřeba to v Shoptetu srovnat
                p = product_row(it["kod"]) or {}
                odkud = None
                if box.startswith("N-"):
                    odkud = SKLAD_NEZARAZENE
                elif first_loc(p.get("loc_p2")) == box and first_loc(p.get("loc_p1")) != box:
                    odkud = "Pozice 2"
                loc1 = first_loc(p.get("loc_p1"))
                if not box.startswith("N-") and not loc1 and not je_doma(p.get("loc_p1")) and (platna_pozice(box) or je_doma(box)):
                    # zboží bez pozice – našlo se tady → zapsat pozici do Shoptetu (Pozice 1)
                    ex("DELETE FROM pending WHERE done=0 AND kind='pozice' AND product=?", (it["kod"],))
                    ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,history_id,kind,src_box,dst_box)"
                       " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (now(), user, it["kod"], 0, SKLAD_P1, SKLAD_P1, box, hid, "pozice", "", box))
                if odkud:
                    ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,history_id,kind,src_box,dst_box)"
                       " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (now(), user, it["kod"], qty, odkud, SKLAD_P1, "", hid, "odpis", box, ""))
                return self.send({"ok": True, "history_id": hid, "pick_id": pid})

            if path == "/api/presun_pozice":
                # oprava pozice: zboží neleží tam, kde se myslelo
                code = d["code"].strip()
                src = norm_code(d.get("src", ""))
                dst = norm_code(d.get("dst", ""))
                dst = unsorted_code(dst) if is_unsorted_target(dst) else dst.upper()
                src = unsorted_code(src) if is_unsorted_target(src) else src.upper()
                if not (platna_pozice(dst) or je_doma(dst) or dst.startswith("N-")):
                    return self.err(f"„{dst}“ není platné místo. Piš B-1-4-D(5), Bedna 15, Velké nebo doma A-…")
                if src == dst:
                    return self.err("Odkud a kam je stejné místo")
                have = (q1("SELECT qty FROM box_items WHERE box=? AND product=?", (src, code)) or {}).get("qty") or 0
                qty = float(d.get("qty") or 0) or have or 1
                with LOCK:
                    ensure_box(dst, user)
                    CON.commit()
                if have:
                    add_qty(src, code, -min(have, qty))
                add_qty(dst, code, qty)
                hid = log(user, "presun_pozice", code, qty, src, dst, d.get("note", "oprava pozice"))
                sb = q1("SELECT kind FROM boxes WHERE code=?", (src,)) or {"kind": ""}
                db_ = q1("SELECT kind FROM boxes WHERE code=?", (dst,)) or {"kind": ""}
                pp = product_row(code) or {}
                if sb["kind"] == "nezarazena":
                    fs = SKLAD_NEZARAZENE
                elif src and src in (first_loc(pp.get("loc_p2")), (pp.get("loc_p2") or "").strip().upper()) \
                        and src not in (first_loc(pp.get("loc_p1")), (pp.get("loc_p1") or "").strip().upper()):
                    fs = "Pozice 2"
                else:
                    fs = SKLAD_P1
                ts_ = SKLAD_NEZARAZENE if db_["kind"] == "nezarazena" else SKLAD_P1
                ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,history_id,kind,src_box,dst_box)"
                   " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (now(), user, code, qty, fs, ts_, unsorted_label(dst) if dst.startswith("N-") else dst, hid,
                    "presun" if fs == ts_ == SKLAD_P1 or fs != ts_ else "prerazeni", src, dst))
                if d.get("prepocitat") and src:
                    ukol_zalozit({"typ": "prepocet", "nazev": f"Přepočítat {src} – {code} tam nebyl(o)", "box": src, "karta": code,
                                  "popis": f"Při zařazování se v bedně {src} nenašlo zboží {code}. Přepočítej obsah bedny."}, user)
                return self.send({"ok": True, "history_id": hid, "dst": dst})

            if path == "/api/tiskarny":
                if d.get("smazat"):
                    ex("DELETE FROM tiskarny WHERE id=?", (int(d["smazat"]),))
                elif d.get("orientace_id"):
                    o_ = d.get("orientace") if d.get("orientace") in ("na_vysku", "na_sirku", "na_sirku_180") else "na_vysku"
                    ex("UPDATE tiskarny SET orientace=? WHERE id=?", (o_, int(d["orientace_id"])))
                else:
                    ip = (d.get("ip") or "").strip()
                    if not re.match(r"^\d{1,3}(\.\d{1,3}){3}$", ip):
                        return self.err("Zadej IP adresu tiskárny, např. 10.0.2.254")
                    spoj = "lpd" if d.get("spojeni") == "lpd" else "raw"
                    fronta = re.sub(r"[^\w.-]", "", d.get("fronta") or "")
                    if spoj == "lpd" and not fronta:
                        return self.err("U tiskárny sdílené z Windows (LPD) zadej název sdílení, např. ZEBRA2844")
                    ex("INSERT INTO tiskarny(nazev,ip,port,dpi,sirka_mm,vyska_mm,druh,jazyk,spojeni,fronta,orientace) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       ((d.get("nazev") or ip).strip(), ip, 515 if spoj == "lpd" else int(d.get("port") or 9100), int(d.get("dpi") or 203),
                        float(d.get("sirka_mm") or 40), float(d.get("vyska_mm") or 20), d.get("druh") or "zbozi",
                        "epl" if d.get("jazyk") == "epl" else "zpl", spoj, fronta,
                        d.get("orientace") if d.get("orientace") in ("na_vysku", "na_sirku", "na_sirku_180") else "na_vysku"))
                return self.send(q("SELECT * FROM tiskarny ORDER BY nazev"))
            if path == "/api/tisk":
                t = q1("SELECT * FROM tiskarny WHERE id=?", (int(d.get("tiskarna") or 0),))
                if not t:
                    return self.err("Vyber tiskárnu (Nastavení → Tiskárny)")
                kody = d.get("kody") or [{"code": d.get("code"), "ks": d.get("ks", 1)}]
                if d.get("bedny"):
                    import stitky
                    zpl = b""
                    for bc in d["bedny"]:
                        bc = str(bc).strip().upper()
                        pref = "PL:" if not re.search(r"\(\d+\)$", bc) else "BX:"
                        img = stitky.obrazek(pref + bc, bc, popis_mista(bc), t["sirka_mm"], t["vyska_mm"], t["dpi"] or 203, t.get("orientace") or "na_vysku")
                        zpl += stitky.epl(img) if t.get("jazyk") == "epl" else stitky.zpl(img)
                    kody = [{"code": b, "ks": 1} for b in d["bedny"]]
                elif d.get("velky") or t.get("druh") == "velke":
                    zpl = b"".join(velky_stitek(k["code"], d.get("text", ""), k.get("ks", 1), t) for k in kody if k.get("code"))
                elif t.get("jazyk") == "epl":
                    zpl = b"".join(epl_stitek(k["code"], k.get("ks", 1), t) for k in kody if k.get("code"))
                else:
                    zpl = "".join(zpl_stitek(k["code"], k.get("ks", 1), t["dpi"], t["sirka_mm"], t["vyska_mm"]) for k in kody if k.get("code"))
                try:
                    tisk(t["id"], zpl)
                except OSError as e:
                    return self.err(f"Tiskárna {t['nazev']} ({t['ip']}) neodpovídá: {e}")
                log(user, "tisk", ",".join(k["code"] for k in kody if k.get("code")), sum(float(k.get("ks", 1)) for k in kody), "", t["nazev"], "")
                return self.send({"ok": True, "tiskarna": t["nazev"]})
            if path == "/api/poznamka":
                text = (d.get("text") or "").strip()
                kody = [c.strip() for c in d.get("kody", []) if c and c.strip()]
                for code in kody:
                    p = product_row(code)
                    if not p:
                        continue
                    pred = poznamka(code)
                    if text:
                        ex("INSERT OR REPLACE INTO poznamky(code,text,user,ts) VALUES(?,?,?,?)", (code, text, user, now()))
                    else:
                        ex("DELETE FROM poznamky WHERE code=?", (code,))
                    if bool(pred) != bool(text):
                        # v Shoptetu přidat / odebrat „⚠ KONTROLA“ u pozice
                        if p.get("loc_p1") or not p.get("loc_un"):
                            fs, loc = SKLAD_P1, p.get("loc_p1") or ""
                        else:
                            fs, loc = SKLAD_NEZARAZENE, p.get("loc_un") or ""
                        posl = q1("SELECT location FROM pending WHERE done=0 AND product=? AND to_stock=? AND location IS NOT NULL "
                                  "AND COALESCE(data,'') NOT LIKE 'výstraha%' ORDER BY id DESC LIMIT 1", (code, fs))
                        if posl:
                            loc = posl["location"]
                        hid = log(user, "poznamka", code, 0, "", "", text or "(smazána)")
                        ex("DELETE FROM pending WHERE done=0 AND kind='pozice' AND product=? AND from_stock=?", (code, fs))
                        ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,history_id,kind,src_box,dst_box,data)"
                           " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (now(), user, code, 0, fs, fs, loc, hid, "pozice", "", "",
                                                                "výstraha ⚠ KONTROLA " + ("přidat" if text else "odebrat")))
                return self.send({"ok": True, "kody": kody})

            if path == "/api/hromadna_pozice":
                # všechny kusy vybraných kódů → jedno nové místo (i zboží bez pozice / se špatnou pozicí)
                dst = norm_code(d.get("dst", ""))
                dst = unsorted_code(dst) if is_unsorted_target(dst) else dst.upper()
                if not (platna_pozice(dst) or je_doma(dst) or dst.startswith("N-")):
                    return self.err(f"„{dst}“ není platné místo. Piš B-1-4-D(5), B-2-6-A, Bedna 15, Velké nebo doma A-…")
                with LOCK:
                    ensure_box(dst, user)
                    CON.commit()
                dkind = (q1("SELECT kind FROM boxes WHERE code=?", (dst,)) or {}).get("kind")
                to_stock = SKLAD_NEZARAZENE if dkind == "nezarazena" else SKLAD_P1
                loc = unsorted_label(dst) if dst.startswith("N-") else dst
                vysledek = []
                for code in [c.strip() for c in d.get("kody", []) if c and c.strip()]:
                    p = product_row(code)
                    if not p:
                        continue
                    celkem = 0.0
                    loc2s = {first_loc(p.get("loc_p2")), (p.get("loc_p2") or "").strip().upper()} - {""}
                    for r in q("SELECT bi.box, bi.qty, b.kind FROM box_items bi JOIN boxes b ON b.code=bi.box "
                               "WHERE bi.product=? AND bi.qty>0 AND bi.box<>?", (code, dst)):
                        fs = SKLAD_NEZARAZENE if r["kind"] == "nezarazena" else ("Pozice 2" if r["box"] in loc2s else SKLAD_P1)
                        add_qty(r["box"], code, -r["qty"])
                        add_qty(dst, code, r["qty"])
                        hid = log(user, "presun_pozice", code, r["qty"], r["box"], dst, "hromadná změna pozice")
                        ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,history_id,kind,src_box,dst_box)"
                           " VALUES(?,?,?,?,?,?,?,?,?,?,?)", (now(), user, code, r["qty"], fs, to_stock, loc, hid,
                                                              "prerazeni" if fs == to_stock == SKLAD_NEZARAZENE else "presun", r["box"], dst))
                        celkem += r["qty"]
                    # kusy na Pozici 1 bez platné pozice (nejsou v žádné bedně)
                    bez = (p.get("st_p1") or 0) if not first_loc(p.get("loc_p1")) and not je_doma(p.get("loc_p1")) else 0
                    if bez > 0 and to_stock == SKLAD_P1:
                        add_qty(dst, code, bez)
                        celkem += bez
                    if bez > 0 or celkem == 0:
                        hid = log(user, "presun_pozice", code, bez, p.get("loc_p1") or "", dst, "pozice (bez pozice / špatná)")
                        ex("DELETE FROM pending WHERE done=0 AND kind='pozice' AND product=?", (code,))
                        ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,history_id,kind,src_box,dst_box)"
                           " VALUES(?,?,?,?,?,?,?,?,?,?,?)", (now(), user, code, 0, SKLAD_P1, SKLAD_P1, loc, hid, "pozice", "", dst))
                    vysledek.append({"code": code, "ks": celkem})
                return self.send({"ok": True, "dst": dst, "vysledek": vysledek})


            if path == "/api/nenalezeno":
                # zboží už není (prodáno jinak) → položka „chybí“, po stornu vynulovat sklad v Shoptetu
                oc, idx = d["order"], int(d["idx"])
                o = q1("SELECT * FROM orders WHERE code=?", (oc,))
                if not o:
                    return self.err("Objednávka nenalezena")
                it = json.loads(o["items"])[idx]
                qty = float(d.get("qty") or it["ks"])
                hid = log(user, "nenalezeno", it["kod"], qty, "", "obj. " + oc, d.get("note", "není skladem – vyprodáno jinak"))
                pid = ex("INSERT INTO picks(order_code,idx,product,qty,box,user,ts,history_id) VALUES(?,?,?,?,?,?,?,?)",
                         (oc, idx, it["kod"], qty, "CHYBÍ", user, now(), hid))
                ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,history_id,kind,data) VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (now(), user, it["kod"], qty, SKLAD_P1, "", "", hid, "nulovat",
                    json.dumps({"objednavka": oc, "order_id": o["order_id"], "ks": qty}, ensure_ascii=False)))
                return self.send({"ok": True, "pick_id": pid})

            if path == "/api/vychystat/zpet":
                pk = q1("SELECT * FROM picks WHERE id=? AND undone=0", (int(d["id"]),))
                if not pk:
                    return self.err("Nelze vrátit")
                ex("UPDATE picks SET undone=1 WHERE id=?", (pk["id"],))
                ex("UPDATE history SET undone=1 WHERE id=?", (pk["history_id"],))
                ex("DELETE FROM pending WHERE history_id=? AND done=0", (pk["history_id"],))
                return self.send({"ok": True})

            if path == "/api/objednavky/nacist":
                return self.send({"nacteno": sync_orders(full=True)})

            if path == "/api/foto":
                code = re.sub(r"[^\w-]", "", urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("code", [""])[0])
                if not code:
                    return self.err("Chybí kód")
                raw = self.body()
                if len(raw) > 15_000_000:
                    return self.err("Fotka je moc velká (max 15 MB)")
                d_ = os.path.join(SHARE, "fotky", code.split("/")[0])
                os.makedirs(d_, exist_ok=True)
                cisla = [int(m.group(1)) for m in (re.search(r"_(\d+)\.\w+$", f) for f in os.listdir(d_)) if m]
                n = max(cisla or [0]) + 1
                fn = f"{code}_{n:02d}.jpg"
                try:
                    zmensi_fotku(raw, os.path.join(d_, fn))
                except Exception as e:  # noqa
                    return self.err(f"Fotku nejde přečíst: {e}")
                poradi = foto_seznam(d_)
                return self.send({"ok": True, "soubor": fn, "poradi": poradi})
            if path == "/api/foto/poradi":
                d_ = os.path.join(SHARE, "fotky", re.sub(r"[^\w-]", "", d["code"]))
                if not os.path.isdir(d_):
                    return self.err("Karta nemá žádné fotky")
                ok = [f for f in d.get("poradi", []) if os.path.isfile(os.path.join(d_, re.sub(r"[^\w.-]", "", f)))]
                with open(os.path.join(d_, "_poradi.json"), "w", encoding="utf-8") as f:
                    json.dump(ok, f)
                return self.send({"ok": True, "poradi": foto_seznam(d_)})
            if path == "/api/foto/smazat":
                fn = os.path.join(SHARE, "fotky", re.sub(r"[^\w-]", "", d["code"]), re.sub(r"[^\w.-]", "", d["soubor"]))
                if os.path.isfile(fn):
                    os.remove(fn)
                return self.send({"ok": True})

            if path == "/api/dohledat":
                rid = datetime.now().strftime("%Y%m%d-%H%M%S-") + re.sub(r"[^\w]", "", user)[:10]
                req = {"id": rid, "typ": "dohledat", "zadani": d.get("zadani", ""), "kod": d.get("kod", ""),
                       "kdo": user, "cas": now()}
                with open(os.path.join(SHARE, "pozadavky", rid + ".json"), "w", encoding="utf-8") as f:
                    json.dump(req, f, ensure_ascii=False, indent=1)
                log(user, "dohledat", d.get("kod", ""), 0, "", "", d.get("zadani", ""))
                return self.send({"id": rid})

            if path == "/api/ai/upravit":
                code = (d.get("code") or "").strip()
                p = product_row(code)
                if not p or not p.get("guid"):
                    return self.err("Karta není na shopu (chybí GUID) – nejdřív ji založ.")
                zad = (d.get("zadani") or "").strip() or "Zkontroluj a zaktualizuj kartu podle pravidel."
                rid = datetime.now().strftime("%Y%m%d-%H%M%S-") + "u" + re.sub(r"[^\w]", "", code)[:12]
                snap = {k: p.get(k) for k in ("name", "variant", "short_desc", "ean", "mpn", "ext_code", "brand", "category",
                                              "w", "h", "d", "weight", "price", "condition")}
                req = {"id": rid, "typ": "upravit", "kod": code, "guid": p["guid"], "zadani": zad, "karta_v_aplikaci": snap,
                       "kdo": user, "cas": now()}
                with open(os.path.join(SHARE, "pozadavky", rid + ".json"), "w", encoding="utf-8") as f:
                    json.dump(req, f, ensure_ascii=False, indent=1)
                ex("INSERT INTO ai(id,code,ts,user,zadani) VALUES(?,?,?,?,?)", (rid, code, now(), user, zad))
                log(user, "ai_upravit", code, 0, "", "", zad)
                return self.send({"id": rid})
            if path == "/api/ai/schvalit":
                r = q1("SELECT * FROM ai WHERE id=?", (d.get("id", ""),))
                if not r or not r.get("vysledek"):
                    return self.err("Návrh nenalezen")
                zmeny = d.get("zmeny") or {}
                ceny = zmeny.pop("ceny", None) or {}
                vz = zmeny.pop("vazby", None)
                if vz:
                    uloz_vazby(r["code"], vz, user)
                for kc_, c_ in ceny.items():
                    if c_ not in (None, "") and product_row(kc_):
                        pridej_cenu(kc_, c_, user, "návrh Clauda")
                if not zmeny:
                    if ceny or vz:
                        co = (["ceny"] if ceny else []) + (["související a podobné"] if vz else [])
                        ex("UPDATE ai SET zapis_id=?, zapis=?, zapis_vysledek=? WHERE id=?",
                           (r["id"] + "-f", json.dumps({"feed": co}, ensure_ascii=False),
                            json.dumps({"ok": True, "zapsano": co, "feed": True}, ensure_ascii=False), r["id"]))
                        log(user, "ai_schvaleno", r["code"], 0, "", "", ", ".join(co))
                        return self.send({"ok": True, "jen_ceny": True})
                    return self.err("Nic není vybráno")
                v = json.loads(r["vysledek"])
                wid = r["id"] + "-z"
                req = {"id": wid, "typ": "zapsat", "kod": r["code"], "guid": v.get("guid") or (product_row(r["code"]) or {}).get("guid"),
                       "zmeny": zmeny, "kdo": user, "cas": now()}
                with open(os.path.join(SHARE, "pozadavky", wid + ".json"), "w", encoding="utf-8") as f:
                    json.dump(req, f, ensure_ascii=False, indent=1)
                ex("UPDATE ai SET zapis_id=?, zapis=?, zapis_vysledek=NULL WHERE id=?", (wid, json.dumps(zmeny, ensure_ascii=False), r["id"]))
                log(user, "ai_schvaleno", r["code"], 0, "", "", ", ".join(zmeny.keys()))
                return self.send({"ok": True})
            if path == "/api/pomocnik/zapsat_ted":   # pomocník zapíše čekající změny hned (jinak 1× denně v 18:00)
                open(os.path.join(SHARE, "ZAPSAT_TED"), "w").close()
                log(user, "pomocnik_ted", "", 0, "", "", "")
                return self.send({"ok": True})
            if path == "/api/stav/texty":
                t = d.get("texty") or {}
                ok = {k: {kk: str(vv)[:300] for kk, vv in v.items() if kk in ("n", "b", "x")} for k, v in t.items()
                      if (k in STAVY_ZBOZI or k == "_smisene") and isinstance(v, dict)}
                _meta("stav_texty", json.dumps(ok, ensure_ascii=False))
                log(user, "stav_texty", "", 0, "", "", "")
                return self.send({"ok": True, "texty": stav_texty()})
            if path in ("/api/pomocnik/znovu", "/api/pomocnik/vyrizeno"):   # nepovedený zápis pomocníka
                r = q1("SELECT * FROM ai WHERE id=? AND zapis_id IS NOT NULL", (d.get("id", ""),))
                if not r:
                    return self.err("Záznam nenalezen")
                if path.endswith("vyrizeno"):
                    ex("UPDATE ai SET zapis_vysledek=? WHERE id=?",
                       (json.dumps({"ok": True, "vyrizeno_rucne": user, "cas": now()}, ensure_ascii=False), r["id"]))
                    log(user, "pomocnik_vyrizeno", r["code"], 0, "", "", r.get("zapis") or "")
                    return self.send({"ok": True})
                zm = json.loads(r.get("zapis") or "{}")
                if not zm or "feed" in zm:
                    return self.err("Tady není co znovu posílat")
                wid = re.sub(r"-r\d+$", "", r["zapis_id"]) + "-r" + datetime.now().strftime("%H%M%S")
                req = {"id": wid, "typ": "zapsat", "kod": r["code"], "guid": (product_row(r["code"]) or {}).get("guid"),
                       "zmeny": zm, "kdo": user, "cas": now()}
                with open(os.path.join(SHARE, "pozadavky", wid + ".json"), "w", encoding="utf-8") as f:
                    json.dump(req, f, ensure_ascii=False, indent=1)
                ex("UPDATE ai SET zapis_id=?, zapis_vysledek=NULL WHERE id=?", (wid, r["id"]))
                log(user, "pomocnik_znovu", r["code"], 0, "", "", ", ".join(zm.keys()))
                return self.send({"ok": True})
            if path == "/api/ai/zahodit":
                ex("DELETE FROM ai WHERE id=? AND zapis_id IS NULL", (d.get("id", ""),))
                return self.send({"ok": True})

            if path == "/api/karta/uprava":
                code = d["code"]
                p = product_row(code)
                if not p:
                    return self.err("Zboží nenalezeno")
                povolene = {"description": "description", "name": "name", "price": "price", "vat": "vat", "ean": "ean", "mpn": "mpn", "ext_code": "ext_code",
                            "brand": "brand", "condition": "condition", "stav": "stav", "short_desc": "short_desc", "variant": "variant",
                            "w": "w", "h": "h", "d": "d", "weight": "weight", "avail": "avail", "avail_soldout": "avail_soldout",
                            "warranty": "warranty", "purchase_price": "purchase_price", "visible": "visible"}
                zmeny = {}
                for k, v in (d.get("pole") or {}).items():
                    if k not in povolene:
                        continue
                    if k in ("price", "vat", "w", "h", "d", "weight", "purchase_price"):
                        v = None if v in ("", None) else float(str(v).replace(",", ".").replace(" ", ""))
                    if v != p.get(k):
                        zmeny[k] = v
                vaz = {k: d.get("pole", {}).get(k) for k in ("related", "alternative") if isinstance(d.get("pole", {}).get(k), list)}
                if not zmeny and not vaz:
                    return self.err("Nic se nezměnilo")
                if zmeny:
                    ex("UPDATE products SET " + ",".join(f"{k}=?" for k in zmeny) + " WHERE code=?", (*zmeny.values(), code))
                hid = log(user, "uprava", code, 0, "", "", json.dumps({**zmeny, **vaz}, ensure_ascii=False))
                if vaz:
                    uloz_vazby(code, vaz, user)
                    if not zmeny:
                        return self.send(karta(code))
                if "price" in zmeny and zmeny["price"] is not None and p.get("guid"):
                    pridej_cenu(code, zmeny.pop("price"), user, "úprava v aplikaci")
                auto = {UPRAVA_NA_ZAPIS[k]: v for k, v in zmeny.items() if k in UPRAVA_NA_ZAPIS and v not in (None, "")}
                if p.get("guid"):   # EAN, váha, rozměry, kód výrobce, MPN → noční úplný import (bez pomocníka)
                    nf = {k: zmeny[k] for k in NOC_POLE_VARIANTA if k in zmeny and zmeny[k] not in (None, "")}
                    if any(k in nf for k in ("w", "h", "d")):
                        pp = product_row(code) or {}
                        nf.update({k: pp.get(k) for k in ("w", "h", "d") if pp.get(k)})
                    if noc_pending(code, nf, user):
                        for k in nf:
                            zmeny.pop(k, None)
                for k in UPRAVA_NA_ZAPIS:
                    if k in zmeny and zmeny[k] not in (None, ""):
                        zmeny.pop(k)
                if zmeny.get("visible") in VIDITELNOST:
                    auto["viditelnost"] = zmeny.pop("visible")
                for k_, druh_ in (("warranty", "zaruka"), ("purchase_price", "nakupni")):
                    if k_ in zmeny and zmeny[k_] not in (None, "") and p.get("guid"):
                        ex(f"DELETE FROM pending WHERE done=0 AND kind='{druh_}' AND product=? AND feed_id IS NULL", (code,))
                        ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,kind,data) VALUES(?,?,?,?,?,?,?,?,?)",
                           (now(), user, code, 0, "", "", None, druh_, json.dumps({"hodnota": zmeny.pop(k_)}, ensure_ascii=False)))
                if (zmeny.get("avail") in DOSTUPNOSTI or zmeny.get("avail_soldout") in DOSTUPNOSTI) and p.get("guid"):
                    # dostupnost → denní aktualizační import (u karty s variantami pro všechny varianty)
                    pp = product_row(code) or {}
                    dd = {"skladem": pp.get("avail") if pp.get("avail") in DOSTUPNOSTI else None,
                          "vyprodano": pp.get("avail_soldout") if pp.get("avail_soldout") in DOSTUPNOSTI else None}
                    for kv in [x["code"] for x in (q("SELECT code FROM products WHERE pair_code=? AND pair_code<>''", (pp.get("pair_code") or "",)) or [{"code": code}])]:
                        ex("UPDATE products SET avail=?, avail_soldout=? WHERE code=?", (dd["skladem"], dd["vyprodano"], kv))
                        ex("DELETE FROM pending WHERE done=0 AND kind='dostupnost' AND product=? AND feed_id IS NULL", (kv,))
                        ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,kind,data) VALUES(?,?,?,?,?,?,?,?,?)",
                           (now(), user, kv, 0, "", "", None, "dostupnost", json.dumps(dd, ensure_ascii=False)))
                    zmeny.pop("avail", None); zmeny.pop("avail_soldout", None)
                zmeny.pop("condition", None)   # pole Stav zboží v Shoptetu se nepoužívá (je jen u bazarových produktů)
                if "stav" in zmeny:   # stav varianty → rámeček na shopu (soubor sklad_stav.json) + příznak(y) karty
                    zmeny.pop("stav")
                    pk = priznak_karty(code)
                    if pk:
                        auto["priznak_stavu"] = pk
                if auto and p.get("guid"):
                    zapis_pozadavek(code, auto, user)
                if not zmeny:
                    return self.send(karta(code))
                old = q1("SELECT id, data FROM pending WHERE done=0 AND kind='uprava' AND product=?", (code,))
                if old:
                    data = json.loads(old["data"] or "{}")
                    data.update(zmeny)
                    ex("UPDATE pending SET data=?, ts=?, user=? WHERE id=?", (json.dumps(data, ensure_ascii=False), now(), user, old["id"]))
                else:
                    ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,history_id,kind,data) VALUES(?,?,?,?,?,?,?,?,?,?)",
                       (now(), user, code, 0, "", "", "", hid, "uprava", json.dumps(zmeny, ensure_ascii=False)))
                return self.send(karta(code))

            if path == "/api/novy":
                f_ = d.get("karta") or {}
                if not (f_.get("name") or "").strip():
                    return self.err("Vyplň název produktu")
                base = dalsi_kod()
                varianty = [v for v in (f_.get("varianty") or []) if (v.get("variant") or "").strip()]
                ts = now()
                kody = []
                rows = varianty or [{"variant": ""}]
                for i, v in enumerate(rows, 1):
                    code = f"{base}/{i}" if varianty else base
                    kody.append(code)
                    def g(k, dflt=None):
                        x = v.get(k)
                        return f_.get(k, dflt) if x in (None, "") else x
                    def num(x):
                        return None if x in (None, "") else float(str(x).replace(",", ".").replace(" ", ""))
                    ex("INSERT INTO products(code,name,pair_code,variant,ean,mpn,ext_code,brand,category,categories,price,vat,condition,"
                       "short_desc,w,h,d,weight,novy,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?)",
                       (code, f_["name"].strip(), base if varianty else "", v.get("variant", ""), g("ean", ""), g("mpn", ""),
                        f_.get("ext_code", ""), f_.get("brand", ""), (f_.get("categories") or [""])[0],
                        json.dumps(f_.get("categories") or [], ensure_ascii=False), num(g("price")), num(f_.get("vat")),
                        f_.get("condition", ""), f_.get("short_desc", ""), num(f_.get("w")), num(f_.get("h")), num(f_.get("d")),
                        num(g("weight")), ts))
                    if f_.get("popis_html"):
                        ex("UPDATE products SET description=? WHERE code=?", (f_["popis_html"], code))
                    if (v.get("stav") or f_.get("condition")) in STAVY_ZBOZI:
                        ex("UPDATE products SET stav=? WHERE code=?", (v.get("stav") or f_.get("condition"), code))
                    ex("UPDATE products SET avail=?, avail_soldout=? WHERE code=?", (f_.get("avail") or "Skladem", f_.get("avail_soldout") or "Vyprodáno", code))
                    ex("UPDATE products SET warranty=?, purchase_price=? WHERE code=?",
                       ((f_.get("warranty") or "").strip() or None, num(g("purchase_price")), code))
                    for k_, druh_ in (("warranty", "zaruka"), ("purchase_price", "nakupni")):
                        hv = g(k_)
                        if hv not in (None, ""):
                            ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,kind,data) VALUES(?,?,?,?,?,?,?,?,?)",
                               (ts, user, code, 0, "", "", None, druh_, json.dumps({"hodnota": num(hv) if druh_ == "nakupni" else str(hv).strip()}, ensure_ascii=False)))
                f_["kody"] = kody
                f_["kod"] = base
                hid = log(user, "nova_karta", base, 0, "", "", f_["name"])
                ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,history_id,kind,data) VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (ts, user, base if not varianty else kody[0], 0, "", "", "", hid, "nova_karta", json.dumps(f_, ensure_ascii=False)))
                # přesun fotek nahraných pod dočasným kódem
                tmp = os.path.join(SHARE, "fotky", re.sub(r"[^\w-]", "", f_.get("tmp_id", "")))
                if f_.get("tmp_id") and os.path.isdir(tmp):
                    os.rename(tmp, os.path.join(SHARE, "fotky", base))
                # naskladnění
                for code, v in zip(kody, rows):
                    ks = float(v.get("ks") or (f_.get("ks") if not varianty else 0) or 0)
                    if ks > 0 and (f_.get("misto") or "").strip():
                        dst = norm_code(f_["misto"])
                        dst = unsorted_code(dst) if is_unsorted_target(dst) else dst.upper()
                        with LOCK:
                            ensure_box(dst, user)
                            CON.commit()
                        b = q1("SELECT kind FROM boxes WHERE code=?", (dst,))
                        to_stock = SKLAD_NEZARAZENE if b and b["kind"] == "nezarazena" else SKLAD_P1
                        add_qty(dst, code, ks)
                        h2 = log(user, "naskladneni", code, ks, "", dst, "nová karta")
                        ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,history_id,kind,src_box,dst_box)"
                           " VALUES(?,?,?,?,?,?,?,?,?,?,?)", (ts, user, code, ks, "", to_stock,
                                                              unsorted_label(dst) if dst.startswith("N-") else dst, h2, "naskladneni", "", dst))
                vz_ = {k: [c.strip() for c in (f_.get(src) or []) if str(c).strip()] for k, src in (("related", "souvisejici"), ("alternative", "podobne"))}
                if vz_["related"] or vz_["alternative"]:
                    try:
                        uloz_vazby(base if not varianty else kody[0], vz_, user)
                    except Exception as e:  # noqa
                        print("Vazby nové karty:", e)
                return self.send({"ok": True, "kod": base, "kody": kody})

            if path == "/api/naskladnit":
                code, qty = d["code"].strip(), float(d.get("qty") or 0)
                if qty <= 0:
                    return self.err("Zadej počet kusů")
                if not product_row(code):
                    return self.err("Zboží nenalezeno")
                dst = norm_code(d.get("dst", ""))
                if is_unsorted_target(dst):
                    dst = unsorted_code(dst)
                else:
                    dst = dst.upper()
                    if not (platna_pozice(dst) or je_doma(dst)):
                        return self.err(f"„{dst}“ není platné místo. Piš B-1-4-D(5), Bedna 15, Velké nebo doma A-…")
                with LOCK:
                    ensure_box(dst, user)
                    CON.commit()
                b = q1("SELECT kind FROM boxes WHERE code=?", (dst,))
                to_stock = SKLAD_NEZARAZENE if b and b["kind"] == "nezarazena" else SKLAD_P1
                loc = unsorted_label(dst) if dst.startswith("N-") else dst
                add_qty(dst, code, qty)
                hid = log(user, "naskladneni", code, qty, "", dst, d.get("note", ""))
                ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,history_id,kind,src_box,dst_box)"
                   " VALUES(?,?,?,?,?,?,?,?,?,?,?)", (now(), user, code, qty, "", to_stock, loc, hid, "naskladneni", "", dst))
                return self.send({"ok": True, "history_id": hid, "dst": dst, "sklad": to_stock})

            if path == "/api/product/dims":
                code = d["code"].strip()
                vals = {}
                for k in ("w", "h", "d", "weight"):
                    v = d.get(k)
                    if v not in (None, ""):
                        v = float(str(v).replace(",", "."))
                        if v <= 0 or v > (1000 if k == "weight" else 500):
                            return self.err(f"Nesmyslná hodnota {k}: {v}")
                        vals[k] = v
                if not vals:
                    return self.err("Vyplň aspoň jeden údaj")
                ex("UPDATE products SET " + ",".join(f"{k}=?" for k in vals) + " WHERE code=?", (*vals.values(), code))
                hid = log(user, "rozmery", code, 0, "", "", json.dumps(vals))
                ex("DELETE FROM pending WHERE done=0 AND kind='rozmery' AND product=?", (code,))
                p = product_row(code)
                rozmery_do_shoptetu(code, user)
                return self.send(p)

            if path == "/api/undo":
                h = q1("SELECT * FROM history WHERE id=?", (int(d["id"]),))
                if not h or h["undone"]:
                    return self.err("Tento zápis nejde vrátit")
                if h["action"] == "prijem":
                    add_qty(h["dst"], h["product"], -h["qty"])
                elif h["action"] == "naskladneni":
                    pe = q1("SELECT done FROM pending WHERE history_id=?", (h["id"],))
                    if pe and pe["done"]:
                        return self.err("Už je zapsané v Shoptetu – vrať ručně (odepiš kusy).")
                    add_qty(h["dst"], h["product"], -h["qty"])
                    ex("DELETE FROM pending WHERE history_id=?", (h["id"],))
                elif h["action"] == "zarazeni":
                    add_qty(h["dst"], h["product"], -h["qty"])
                    add_qty(h["src"], h["product"], h["qty"])
                    p = q1("SELECT * FROM pending WHERE history_id=?", (h["id"],))
                    if p and p["done"]:
                        # už zapsáno do Shoptetu → je potřeba zpětný přesun
                        loc = unsorted_label(h["src"]) if h["src"].startswith("N-") else h["src"]
                        ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,history_id,kind,src_box,dst_box)"
                           " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                           (now(), user, h["product"], h["qty"], p["to_stock"], p["from_stock"], loc, h["id"],
                            p["kind"], h["dst"], h["src"]))
                    else:
                        ex("DELETE FROM pending WHERE history_id=?", (h["id"],))
                else:
                    return self.err("Tento typ zápisu nejde vrátit")
                ex("UPDATE history SET undone=1 WHERE id=?", (h["id"],))
                log(user, "vraceno", h["product"], h["qty"], h["dst"], h["src"], f"vrácen zápis #{h['id']}")
                return self.send({"ok": True})

            if path == "/api/feed/odeslat":
                return self.send(feed_odeslat(rucne=True))
            if path == "/api/feed/znovu":
                ids = [int(i) for i in d.get("ids", [])]
                for i in ids:
                    ex("UPDATE pending SET feed_id=NULL, feed_err=NULL WHERE id=? AND done=0", (i,))
                return self.send({"ok": True})

            if path == "/api/pending/done":
                ids = [int(i) for i in d.get("ids", [])]
                for i in ids:
                    ex("UPDATE pending SET done=1, done_ts=? WHERE id=?", (now(), i))
                if options().get("export_url"):
                    threading.Thread(target=lambda: (time.sleep(60), import_url()), daemon=True).start()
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
# ---------------------------------------------------------------- objednávky a vychystávání
import xml.etree.ElementTree as ET
from datetime import timedelta

OTEVRENE_STAVY = {"Nevyřízená", "Vyřizuje se", "Převodem"}
IGNOROVAT_OBJ = {"2588800952"}   # interní (návratové štítky)
CON.executescript("""
CREATE TABLE IF NOT EXISTS orders(code TEXT PRIMARY KEY, order_id TEXT, date TEXT, status TEXT, paid INTEGER,
  shipping TEXT, billing TEXT, items TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS tiskarny(id INTEGER PRIMARY KEY AUTOINCREMENT, nazev TEXT, ip TEXT, port INTEGER DEFAULT 9100,
  dpi INTEGER DEFAULT 203, sirka_mm REAL DEFAULT 40, vyska_mm REAL DEFAULT 20);
CREATE TABLE IF NOT EXISTS ai(id TEXT PRIMARY KEY, code TEXT, ts TEXT, user TEXT, zadani TEXT, vysledek TEXT,
  zapis_id TEXT, zapis TEXT, zapis_vysledek TEXT);
CREATE TABLE IF NOT EXISTS poznamky(code TEXT PRIMARY KEY, text TEXT, user TEXT, ts TEXT);
CREATE TABLE IF NOT EXISTS ukoly(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, user TEXT, typ TEXT, text TEXT,
  box TEXT, product TEXT, done INTEGER DEFAULT 0, done_ts TEXT, done_user TEXT);
CREATE TABLE IF NOT EXISTS picks(id INTEGER PRIMARY KEY AUTOINCREMENT, order_code TEXT, idx INTEGER, product TEXT,
  qty REAL, box TEXT, user TEXT, ts TEXT, history_id INTEGER, undone INTEGER DEFAULT 0);
""")
CON.commit()


def _t(el, path):
    x = el.find(path)
    return (x.text or "").strip() if x is not None and x.text else ""


def parse_orders(raw):
    out = []
    root = ET.fromstring(raw)
    for o in root.iter("ORDER"):
        items, ship, bill = [], "", ""
        for i in o.iter("ITEM"):
            typ = _t(i, "TYPE")
            if typ == "shipping":
                ship = _t(i, "NAME")
            elif typ == "billing":
                bill = _t(i, "NAME")
            elif typ in ("product", "bazaar") and _t(i, "STATUS").lower().startswith("storn"):
                continue   # stornovaná položka objednávky se nechystá
            elif typ in ("product", "bazaar"):
                var = _t(i, "VARIANT_NAME")
                var = re.sub(r"^[^:]{1,60}:\s*", "", var) if var else ""
                try:
                    qty = float(_t(i, "AMOUNT").replace(",", ".") or 1)
                except ValueError:
                    qty = 1
                items.append({"kod": _t(i, "CODE"), "nazev": _t(i, "NAME"), "varianta": var, "ks": qty})
        out.append({"code": _t(o, "CODE"), "order_id": _t(o, "ORDER_ID"), "date": _t(o, "DATE"),
                    "status": _t(o, "STATUS"), "paid": 1 if _t(o, "TOTAL_PRICE/PAID") == "1" else 0,
                    "shipping": ship, "billing": bill, "items": items})
    return out


def fetch_orders(since):
    url = options().get("orders_url", "").strip()
    if not url:
        raise ValueError("Chybí adresa exportu objednávek (orders_url).")
    fmt = (q1("SELECT v FROM meta WHERE k='orders_fmt'") or {}).get("v")
    fmts = [fmt] if fmt else ["%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"]
    last_err = None
    for f in fmts:
        try:
            u = url + ("&" if "?" in url else "?") + "updateTimeFrom=" + urllib.parse.quote(since.strftime(f))
            with urllib.request.urlopen(u, timeout=120) as r:
                data = parse_orders(r.read())
            ex("INSERT OR REPLACE INTO meta VALUES('orders_fmt',?)", (f,))
            return data
        except Exception as e:  # noqa
            last_err = e
    raise last_err


def sync_orders(full=False):
    last = (q1("SELECT v FROM meta WHERE k='orders_last'") or {}).get("v")
    start = datetime.now()
    since = start - timedelta(days=14) if (full or not last) else datetime.strptime(last, "%Y-%m-%d %H:%M:%S") - timedelta(minutes=15)
    data = fetch_orders(since)
    with LOCK:
        for o in data:
            if not o["code"]:
                continue
            CON.execute("INSERT OR REPLACE INTO orders(code,order_id,date,status,paid,shipping,billing,items,updated) "
                        "VALUES(?,?,?,?,?,?,?,?,?)",
                        (o["code"], o["order_id"], o["date"], o["status"], o["paid"], o["shipping"], o["billing"],
                         json.dumps(o["items"], ensure_ascii=False), now()))
        if full:   # smazané objednávky: otevřené v okně, které v plném načtení chybí
            seen = {o["code"] for o in data}
            for (c, d) in CON.execute("SELECT code, date FROM orders WHERE status IN (%s)" %
                                      ",".join("?" * len(OTEVRENE_STAVY)), tuple(OTEVRENE_STAVY)).fetchall():
                if c not in seen and d >= since.strftime("%Y-%m-%d %H:%M:%S"):
                    CON.execute("UPDATE orders SET status='(smazána)' WHERE code=?", (c,))
        CON.execute("INSERT OR REPLACE INTO meta VALUES('orders_last',?)", (start.strftime("%Y-%m-%d %H:%M:%S"),))
        CON.commit()
    return len(data)


def otevrene_objednavky():
    ph = ",".join("?" * len(OTEVRENE_STAVY))
    return [o for o in q(f"SELECT * FROM orders WHERE status IN ({ph}) ORDER BY date", tuple(OTEVRENE_STAVY))
            if o["code"] not in IGNOROVAT_OBJ]


def rezervovano(open_orders):
    r = {}
    for o in open_orders:
        for it in json.loads(o["items"]):
            r[it["kod"]] = r.get(it["kod"], 0) + it["ks"]
    return r


def je_doma(loc):
    """Doma = pozice začínající „A-“ (A-11-E-3(K), A-stul…). Výjimka: staré značení „A-alza…“ je sklad B."""
    loc = (loc or "").strip().upper()
    return bool(re.match(r"^A\s*-", loc)) and not re.match(r"^A\s*-\s*ALZA", loc)


def mista_zbozi(code, need, rez):
    """Kde zboží fyzicky leží (sklad B + bedny nezařazených) a plán, odkud ho vzít.
    Shoptet už objednané kusy odečetl z Pozice 1 → na pozici z Pozice 1 se rezervované kusy přičítají zpět."""
    p = product_row(code) or {}
    loc1 = first_loc(p.get("loc_p1"))
    mista = {}
    for r in q("SELECT bi.box, bi.qty, b.kind FROM box_items bi JOIN boxes b ON b.code=bi.box WHERE bi.product=? AND bi.qty>0", (code,)):
        mista[r["box"]] = r["qty"]
    if loc1:
        mista[loc1] = max(0.0, (p.get("st_p1") or 0) + rez.get(code, 0))
    # doma = jakákoli pozice začínající „A-“ + číslo (i nestandardní, např. A-11-E-3(K))
    raw1 = (p.get("loc_p1") or "").strip().upper()
    raw2 = (p.get("loc_p2") or "").strip().upper()
    if je_doma(raw1):
        mista["A-" + raw1[2:]] = max(0.0, (p.get("st_p1") or 0) + rez.get(code, 0))
    if je_doma(raw2) and (p.get("st_p2") or 0) > 0:
        mista["A2-" + raw2[2:]] = p.get("st_p2") or 0
    # už vychystané kusy (v testovacím režimu Shoptet o nich neví podle boxu) – odečíst
    for r in q("SELECT box, SUM(qty) n FROM picks WHERE product=? AND undone=0 AND order_code IN "
               "(SELECT code FROM orders WHERE status IN (%s)) GROUP BY box" % ",".join("?" * len(OTEVRENE_STAVY)),
               (code, *OTEVRENE_STAVY)):
        if r["box"] in mista:
            mista[r["box"]] = max(0.0, mista[r["box"]] - r["n"])
    doma = sum(v for k, v in mista.items() if k.upper().startswith(("A-", "A2-")))
    sklad_b = {k: v for k, v in mista.items() if v > 0 and (k.upper().startswith("B-") or k.startswith("N-"))}
    # nejlepší: bedna, která se tím vyprázdní (poslední kusy), pak nejmenší zásoba, pak po trase
    order = sorted(sklad_b.items(), key=lambda kv: (0 if kv[1] <= need else 1, kv[1], natkey(kv[0])))
    plan, zbyva = [], need
    for k, v in order:
        if zbyva <= 0:
            break
        t = min(v, zbyva)
        plan.append({"box": k, "ks": t})
        zbyva -= t
    doma_mista = [{"box": (k[3:] if k.startswith("A2-") else k), "ks": v} for k, v in mista.items() if k.upper().startswith(("A-", "A2-"))]
    celkem = sum(v for k, v in mista.items() if v > 0 and (k.upper().startswith(("A-", "A2-", "B-")) or k.startswith("N-")))
    # fyzicky skladem podle Shoptetu (i bez pozice) = součet skladů + kusy už odečtené objednávkami
    shoptet_fyz = max(0.0, (p.get("st_p1") or 0) + (p.get("st_p2") or 0) + (p.get("st_unsorted") or 0) + rez.get(code, 0))
    celkem = max(celkem, shoptet_fyz)
    return {"doma": doma, "doma_mista": doma_mista, "skladem": celkem, "mista": [{"box": k, "ks": v} for k, v in sorted(sklad_b.items(), key=lambda kv: natkey(kv[0]))],
            "plan": plan, "chybi": max(0, zbyva), "loc_shoptet": p.get("loc_p1") or "",
            "objednano": rez.get(code, 0),
            "shoptet": [{"sklad": n, "ks": k or 0, "pozice": l} for n, k, l in (
                ("Pozice 1", p.get("st_p1"), p.get("loc_p1")), ("Pozice 2", p.get("st_p2"), p.get("loc_p2")),
                ("Bedny nezařazené", p.get("st_unsorted"), p.get("loc_un"))) if (k or 0) != 0 or l or (n == "Pozice 1" and rez.get(code))]}


def patro_mista(box):
    if box.startswith("N-"):
        return "Bedny nezařazené"
    m = re.match(r"^B-(\d+[A-Z]?)", box, re.I)
    return f"Sklad B – {m.group(1)}. patro" if m else "Bez pozice – hledat"


def vychystani_data():
    oo = otevrene_objednavky()
    rez = rezervovano(oo)
    # kolik kusů daného kódu ještě zbývá vychystat ve všech otevřených objednávkách
    zbyva_celkem = {}
    for o in oo:
        for idx, it in enumerate(json.loads(o["items"])):
            vz = q1("SELECT COALESCE(SUM(qty),0) n FROM picks WHERE order_code=? AND product=? AND undone=0", (o["code"], it["kod"]))["n"]
            zbyva_celkem[it["kod"]] = zbyva_celkem.get(it["kod"], 0) + max(0, it["ks"] - vz)
    out = []
    for o in oo:
        items = json.loads(o["items"])
        hotovo = 0
        for idx, it in enumerate(items):
            p = product_row(it["kod"]) or {}
            vz = q1("SELECT COALESCE(SUM(qty),0) n FROM picks WHERE order_code=? AND product=? AND undone=0", (o["code"], it["kod"]))["n"]
            it.update(idx=idx, img=p.get("img"), vychystano=vz, hotovo=vz >= it["ks"])
            it["picks"] = q("SELECT id, box, qty, user FROM picks WHERE order_code=? AND product=? AND undone=0", (o["code"], it["kod"]))
            it["varianta"] = it.get("varianta") or p.get("variant") or ""
            it["poznamka"] = poznamka(it["kod"])
            m = mista_zbozi(it["kod"], max(0, it["ks"] - vz), rez)
            it.update(m)
            # doma: na pozici A je dost kusů / vyrábí se („udělat“) / prodává se do mínusu a sežene se (pozice A, nic skladem)
            lokace = [(p.get(k) or "").strip().lower() for k in ("loc_p1", "loc_p2", "loc_un")]
            if any(l.startswith("udělat") or l.startswith("udelat") for l in lokace) and not m["plan"]:
                it["doma_typ"] = "vyrobit"
            elif m["doma"] >= it["ks"] and not m["plan"]:
                it["doma_typ"] = "doma"
            elif not m["plan"] and (je_doma(p.get("loc_p1")) or je_doma(p.get("loc_p2"))):
                it["doma_typ"] = "sehnat"
            else:
                it["doma_typ"] = ""
            it["jen_doma"] = (not it["hotovo"]) and bool(it["doma_typ"])
            it["zbyde"] = max(0.0, m["skladem"] - zbyva_celkem.get(it["kod"], 0))
            it["jinde_obj"] = zbyva_celkem.get(it["kod"], 0) - max(0, it["ks"] - vz)
            if it["doma_typ"] and not it["doma_mista"]:
                lp = (p.get("loc_p1") or p.get("loc_p2") or "").strip()
                it["doma_mista"] = [{"box": lp.upper() if lp else "DOMA", "ks": 0}]
            if it["hotovo"] or it["jen_doma"]:
                hotovo += 1
        o["cela_doma"] = all(i["jen_doma"] or i["hotovo"] for i in items) and any(i["jen_doma"] for i in items)
        o["ma_doma"] = any(i.get("doma_typ") or any((pk["box"] or "").upper().startswith("A") for pk in i["picks"]) for i in items)
        o["doma_zbyva"] = sum(1 for i in items if i["jen_doma"])
        o.update(items=items, hotovo=hotovo, celkem=len(items),
                 admin=f"https://www.danapo.cz/admin/objednavky-detail/?id={o['order_id']}")
        out.append(o)
    return out


# ---------------------------------------------------------------- karta produktu, nové produkty, pomocník
SHARE = "/share/danapo_sklad" if os.path.isdir("/share") else os.path.join(DATA_DIR, "share")
for _d in ("pozadavky", "vysledky", "fotky", "hotovo"):
    os.makedirs(os.path.join(SHARE, _d), exist_ok=True)
PRVNI_KOD = 100001
VIDITELNOST = {"visible": "Viditelný", "hidden": "Skrytý", "blocked": "Viditelný, nelze koupit", "detailOnly": "Jen přes odkaz", "cashDeskOnly": "Jen na pokladně"}
DOSTUPNOSTI = {"Skladem": -1, "Vyprodáno": -2, "Momentálně nedostupné": -3, "Objednáno": -4, "Na dotaz": -5}   # ids ze Shoptetu
STAVY_ZBOZI = ["použité, v pořádku, záruka", "nové", "nové, rozbalené", "nové – dlouho skladované", "použité, nefunkční / na díly"]
# texty rámečku na shopu (nadpis, barva, text) – upravitelné v Nastavení, ukládají se do meta „stav_texty“
STAV_TEXTY_VYCHOZI = {
    "použité, v pořádku, záruka": {"n": "POUŽITÉ ZBOŽÍ", "b": "#e67e22", "x": "Funkční, prověřené. Záruka 1 rok."},
    "nové": {"n": "NOVÉ ZBOŽÍ", "b": "#2b7bd8", "x": "Nové, nepoužité. Záruka 2 roky."},
    "nové, rozbalené": {"n": "NOVÉ – ROZBALENÉ", "b": "#2b7bd8", "x": "Nepoužité, otevřené balení. Záruka 2 roky."},
    "nové – dlouho skladované": {"n": "NOVÉ – PŮVODNÍ ZÁSOBY", "b": "#8e44ad", "x": "Nepoužité, z dlouholetých zásob. Projevy stáří jsou zohledněny v ceně."},
    "použité, nefunkční / na díly": {"n": "NA DÍLY", "b": "#444444", "x": "Nefunkční nebo neověřené, prodej na náhradní díly."},
}
STAV_SMISENE = {"n": "NOVÉ I POUŽITÉ", "b": "#666666", "x": "Na této kartě jsou nové i použité kusy – stav je uveden u každé varianty."}
STAV_SOUBOR = "sklad_stav.json"


def stav_texty():
    t = {k: dict(v) for k, v in STAV_TEXTY_VYCHOZI.items()}
    t["_smisene"] = dict(STAV_SMISENE)
    try:
        for k, v in json.loads(_meta("stav_texty") or "{}").items():
            if k in t and isinstance(v, dict):
                t[k].update({kk: str(vv) for kk, vv in v.items() if kk in ("n", "b", "x")})
    except Exception:
        pass
    return t


def stav_json():
    """Soubor pro rámeček na shopu: texty stavů + kód varianty → stav (jen kódy, kterým byl stav nastaven v aplikaci)."""
    t = stav_texty()
    idx = {k: i for i, k in enumerate(STAVY_ZBOZI)}
    k = {r["code"]: idx[r["stav"]] for r in q("SELECT code, stav FROM products WHERE stav IS NOT NULL AND stav<>'' ORDER BY code") if r["stav"] in idx}
    return json.dumps({"v": 1, "t": [t[s_] for s_ in STAVY_ZBOZI], "m": t["_smisene"], "k": k}, ensure_ascii=False, separators=(",", ":"))


def priznak_karty(code):
    """Příznak(y) celé karty podle stavů variant: nove / pouzite / oba (None = stav nenastaven)."""
    p = product_row(code) or {}
    kody = q("SELECT stav FROM products WHERE pair_code=? AND pair_code<>''", (p.get("pair_code") or "",)) or [p]
    druhy = {("nove" if str(r.get("stav")).startswith("nov") else "pouzite") for r in kody if r.get("stav")}
    return "oba" if len(druhy) == 2 else (druhy.pop() if druhy else None)


def pridej_cenu(code, cena, user, zdroj=""):
    cena = float(str(cena).replace(",", ".").replace(" ", ""))
    ex("DELETE FROM pending WHERE done=0 AND kind='cena' AND product=? AND feed_id IS NULL", (code,))
    ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,kind,data) VALUES(?,?,?,?,?,?,?,?,?)",
       (now(), user, code, 0, "", "", None, "cena", json.dumps({"cena": cena, "zdroj": zdroj}, ensure_ascii=False)))


UPRAVA_NA_ZAPIS = {"name": "nazev", "short_desc": "kratky_popis", "description": "popis_html"}


def zapis_pozadavek(code, zmeny, user, zadani="", pending_id=None):
    """Pošle pomocníkovi požadavek „zapsat“ (Shoptet MCP) a založí záznam v tabulce ai."""
    p = product_row(code) or {}
    rid = datetime.now().strftime("%Y%m%d-%H%M%S-") + "z" + re.sub(r"[^\w]", "", code)[:12]
    req = {"id": rid, "typ": "zapsat", "kod": code, "guid": p.get("guid"), "zmeny": zmeny, "kdo": user, "cas": now()}
    with open(os.path.join(SHARE, "pozadavky", rid + ".json"), "w", encoding="utf-8") as f:
        json.dump(req, f, ensure_ascii=False, indent=1)
    ex("INSERT INTO ai(id,code,ts,user,zadani,vysledek,zapis_id,zapis) VALUES(?,?,?,?,?,?,?,?)",
       (rid + "-a", code, now(), user, zadani or "ruční úprava karty", json.dumps({"rucne": True, "pending_id": pending_id}),
        rid, json.dumps(zmeny, ensure_ascii=False)))
    return rid


def rozmery_do_shoptetu(code, user):
    """Rozměry a váha zadané ve skladu → pomocník je zapíše přes Shoptet MCP (u karty, která už je na shopu)."""
    p = product_row(code) or {}
    if not p.get("guid"):
        return None   # nová karta – rozměry jdou se založením
    z = {k: p.get(k) for k in ("w", "h", "d", "weight") if p.get(k)}
    return noc_pending(code, z, user)   # noční úplný import


def uloz_vazby(code, vaz, user):
    p = product_row(code) or {}
    kar = karta(code) or {}
    data = {k: [x["code"] for x in kar.get("vazby", {}).get(k, [])] for k in ("related", "alternative")}
    data.update({k: v for k, v in vaz.items() if isinstance(v, list)})
    pr = q("SELECT code FROM products WHERE pair_code=? AND pair_code<>''", (p.get("pair_code") or "",)) or [{"code": code}]
    ex("DELETE FROM pending WHERE done=0 AND kind='vazby' AND product IN (%s)" % ",".join("?" * len(pr)), tuple(x["code"] for x in pr))
    ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,kind,data) VALUES(?,?,?,?,?,?,?,?,?)",
       (now(), user, code, 0, "", "", None, "vazby", json.dumps(data, ensure_ascii=False)))


def _vysledek(rid):
    fn = os.path.join(SHARE, "vysledky", rid + ".json")
    if os.path.isfile(fn):
        with open(fn, encoding="utf-8") as f:
            return f.read()
    return None


def ai_seznam(code):
    out = []
    for r in q("SELECT * FROM ai WHERE code=? ORDER BY ts DESC LIMIT 5", (code,)):
        if not r["vysledek"]:
            v = _vysledek(r["id"])
            if v:
                ex("UPDATE ai SET vysledek=? WHERE id=?", (v, r["id"]))
                r["vysledek"] = v
        if r["zapis_id"] and not r["zapis_vysledek"]:
            v = _vysledek(r["zapis_id"])
            if v:
                ex("UPDATE ai SET zapis_vysledek=? WHERE id=?", (v, r["id"]))
                r["zapis_vysledek"] = v
                try:   # zapsané hodnoty hned i do aplikace
                    if json.loads(v).get("ok"):
                        z = json.loads(r["zapis"] or "{}")
                        m = {"nazev": "name", "kratky_popis": "short_desc", "popis_html": "description", "ean": "ean", "vaha": "weight"}
                        for k, col in m.items():
                            if k in z:
                                ex(f"UPDATE products SET {col}=? WHERE code=?", (z[k], r["code"]))
                        if isinstance(z.get("rozmery"), dict):
                            ex("UPDATE products SET w=?, h=?, d=? WHERE code=?",
                               (z["rozmery"].get("w"), z["rozmery"].get("h"), z["rozmery"].get("d"), r["code"]))
                    try:
                        vv = json.loads(r["vysledek"] or "{}")
                        if vv.get("pending_id") and json.loads(v).get("ok"):
                            ex("UPDATE pending SET done=1, done_ts=? WHERE id=?", (now(), vv["pending_id"]))
                    except Exception:
                        pass
                except Exception as e:  # noqa
                    print("AI zápis do aplikace:", e)
        for k in ("vysledek", "zapis", "zapis_vysledek"):
            try:
                r[k] = json.loads(r[k]) if r[k] else None
            except Exception:
                r[k] = {"chyba": "neplatný výsledek"}
        r["ceka"] = os.path.isfile(os.path.join(SHARE, "pozadavky", r["id"] + ".json"))
        out.append(r)
    return out


def dalsi_kod():
    """Další volné číslo z řady aplikace (od 100001)."""
    with LOCK:
        # řada aplikace 100001–899999; staré kódy ze Shoptetu mimo řadu (např. 943695) ji nesmí posunout
        pouzite = set()
        mx = PRVNI_KOD - 1
        for (c,) in CON.execute("SELECT code FROM products"):
            base = (c or "").split("/")[0]
            if base.isdigit():
                pouzite.add(int(base))
                if PRVNI_KOD <= int(base) <= 899999:
                    mx = max(mx, int(base))
        last = int((q1("SELECT v FROM meta WHERE k='posledni_kod'") or {}).get("v") or 0)
        if last > 899999:
            last = 0
        n = max(mx, last) + 1
        while n in pouzite:
            n += 1
        CON.execute("INSERT OR REPLACE INTO meta VALUES('posledni_kod',?)", (str(n),))
        CON.commit()
    return str(n)


def karta_hlavni(code):
    """Kód celé karty bez lomítka (např. 62884) → první varianta."""
    if not code or "/" in code:
        return None
    return q1("SELECT * FROM products WHERE pair_code=? OR code LIKE ? ORDER BY length(code), code LIMIT 1", (code, code + "/%"))


def karta(code):
    p = product_row(code) or karta_hlavni(code)
    if p:
        code = p["code"]
    if not p:
        return None
    pc = p.get("pair_code") or ""
    if pc:
        var = q("SELECT * FROM products WHERE pair_code=? ORDER BY length(code), code", (pc,))
    else:
        var = [p]
    for v in var:
        v["kde"] = q("SELECT box, qty FROM box_items WHERE product=? AND qty>0", (v["code"],))
        v["poznamka"] = poznamka(v["code"])
        for k in ("images", "categories"):
            try:
                v[k] = json.loads(v.get(k) or "[]")
            except Exception:
                v[k] = []
    hlavni = dict(next((v for v in var if v["code"] == code), var[0]))
    hlavni["navrhy"] = suggest(code)
    base = code.split("/")[0]
    g = hlavni.get("guid") or next((v.get("guid") for v in var if v.get("guid")), "")
    hlavni["admin"] = ("https://www.danapo.cz/admin/produkty-detail/?guid=" + g) if g else ""
    hlavni["varianty"] = var

    def _vaz(k):
        for v in [hlavni] + var:
            try:
                x = json.loads(v.get(k) or "[]")
            except Exception:
                x = []
            if x:
                return x
        return []
    if not hlavni.get("description"):
        hlavni["description"] = next((v.get("description") for v in var if v.get("description")), "")
    hlavni["vazby"] = {}
    for k in ("related", "alternative"):
        cek = q1("SELECT data FROM pending WHERE done=0 AND kind='vazby' AND product IN (%s) ORDER BY id DESC LIMIT 1" %
                 ",".join("?" * len(var)), tuple(v["code"] for v in var))
        kody = _vaz(k)
        if cek:
            kody = json.loads(cek["data"]).get(k, kody)
        hlavni["vazby"][k] = [dict(code=c, **{kk: (product_row(c) or karta_hlavni(c) or {}).get(kk) for kk in ("name", "img")}) for c in kody]
    hlavni["ceka"] = q("SELECT id, kind, data, ts, user FROM pending WHERE done=0 AND product IN (%s)" %
                       ",".join("?" * len(var)), tuple(v["code"] for v in var))
    fd = os.path.join(SHARE, "fotky", base)
    hlavni["fotky_nove"] = foto_seznam(fd) if os.path.isdir(fd) else []
    return hlavni


FOTO_PRIPONY = (".jpg", ".jpeg", ".png", ".webp", ".gif")


def foto_seznam(d_):
    """Fotky karty v nastaveném pořadí (_poradi.json), nové na konec."""
    soubory = sorted(f for f in os.listdir(d_) if f.lower().endswith(FOTO_PRIPONY))
    try:
        with open(os.path.join(d_, "_poradi.json"), encoding="utf-8") as f:
            por = [x for x in json.load(f) if x in soubory]
    except Exception:
        por = []
    return por + [f for f in soubory if f not in por]


def zmensi_fotku(data, out, maxpx=1600, kvalita=85):
    """Fotka do obvyklé velikosti: otočení podle EXIF, delší strana max 1600 px, JPEG ~200–400 kB."""
    import io
    from PIL import Image, ImageOps
    img = Image.open(io.BytesIO(data))
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        bg = Image.new("RGB", img.size, "white")
        bg.paste(img, mask=img.split()[-1])
        img = bg
    else:
        img = img.convert("RGB")
    img.thumbnail((maxpx, maxpx), Image.LANCZOS)
    tmp = out + ".tmp"
    img.save(tmp, "JPEG", quality=kvalita, optimize=True, progressive=True)
    os.replace(tmp, out)


# ---------------------------------------------------------------- tisk štítků (Zebra, ZPL přes síť)
import socket


def zpl_stitek(code, ks=1, dpi=203, w_mm=40, h_mm=20):
    """Štítek: čárový kód (Code 128) přes šířku + pod ním velké číslo kódu."""
    d = dpi / 25.4
    W, H = int(w_mm * d), int(h_mm * d)
    code = re.sub(r"[\^~]", "", code)
    # odhad šířky Code 128 v automatickém režimu (dvojice číslic se kódují jedním znakem)
    znaku, i = 0, 0
    for m in re.finditer(r"\d{4,}|.", code):
        t = m.group(0)
        znaku += (len(t) // 2 + len(t) % 2 + 1) if len(t) >= 4 else 1
    moduly = (znaku + 3) * 11 + 13
    by = 3 if moduly * 3 <= W - 16 else (2 if moduly * 2 <= W - 16 else 1)
    x = max(0, (W - moduly * by) // 2)
    bar_h = int(H * 0.52)
    fh = int(H * 0.30) if len(code) <= 9 else int(H * 0.24)
    fw = int(fh * (0.8 if len(code) <= 9 else 0.62))
    return (f"^XA^CI28^PW{W}^LL{H}^LH0,0"
            f"^FO{x},{int(H*0.06)}^BY{by}^BCN,{bar_h},N,N,N,A^FD{code}^FS"
            f"^FO0,{int(H*0.06)+bar_h+int(H*0.04)}^A0N,{fh},{fw}^FB{W},1,0,C^FD{code}^FS"
            f"^PQ{max(1, int(ks))}^XZ")


def tisk(tiskarna_id, zpl):
    t = q1("SELECT * FROM tiskarny WHERE id=?", (int(tiskarna_id),))
    if not t:
        raise ValueError("Tiskárna nenalezena")
    data = zpl if isinstance(zpl, bytes) else zpl.encode("utf-8")
    if t.get("spojeni") == "lpd":
        lpd_tisk(t["ip"], t.get("fronta") or "", data, int(t["port"] or 515))
    else:
        with socket.create_connection((t["ip"], int(t["port"] or 9100)), timeout=6) as sck:
            sck.sendall(data)
    return t


def lpd_tisk(ip, fronta, data, port=515):
    """Tisk na tiskárnu sdílenou z Windows (Služba tisku LPD) – data jdou „raw“ (řídicí znak l)."""
    import random
    job = f"{random.randint(0, 999):03d}"
    host = "skladdanapo"
    ctl = f"H{host}\nPsklad\nJstitek\nldfA{job}{host}\nUdfA{job}{host}\nNstitek\n".encode()

    def ack(s_, co):
        r = s_.recv(1)
        if r != b"\x00":
            raise OSError(f"LPD odmítl ({co}) – zkontroluj název sdílení tiskárny a že běží Služba tisku LPD")
    with socket.create_connection((ip, port), timeout=10) as s_:
        s_.sendall(b"\x02" + fronta.encode() + b"\n"); ack(s_, "fronta " + fronta)
        s_.sendall(f"\x02{len(ctl)} cfA{job}{host}\n".encode()); ack(s_, "řídicí soubor")
        s_.sendall(ctl + b"\x00"); ack(s_, "řídicí data")
        s_.sendall(f"\x03{len(data)} dfA{job}{host}\n".encode()); ack(s_, "datový soubor")
        s_.sendall(data + b"\x00"); ack(s_, "data")


def _bitmapa_epl(x, y, img):
    """Pillow obrázek (L) → příkaz EPL GW (1 = bílá, 0 = černá)."""
    img = img.convert("1")
    w, h = img.size
    wb = (w + 7) // 8
    px = img.load()
    out = bytearray()
    for yy in range(h):
        for bx in range(wb):
            b = 0
            for k in range(8):
                xx = bx * 8 + k
                bila = xx >= w or px[xx, yy] != 0
                b = (b << 1) | (1 if bila else 0)
            out.append(b)
    return f"GW{x},{y},{wb},{h},".encode() + bytes(out) + b"\n"


def _text_obrazek(radky, sirka, max_fs, min_fs=18, max_vyska=None):
    """Vykreslí řádky textu (s diakritikou) do bitmapy dané šířky; text zalomí a zmenší, aby se vešel."""
    from PIL import Image, ImageDraw
    import fotka_text
    fs = max_fs
    while True:
        font = fotka_text._font(fs)
        d0 = ImageDraw.Draw(Image.new("L", (10, 10)))
        out = []
        for r in radky:
            slova, akt = r.split(), ""
            for sl in slova:
                zk = (akt + " " + sl).strip()
                if d0.textlength(zk, font=font) <= sirka or not akt:
                    akt = zk
                else:
                    out.append(akt); akt = sl
            out.append(akt)
        lh = int(fs * 1.22)
        if not max_vyska or lh * len(out) <= max_vyska or fs <= min_fs:
            break
        fs -= 2
    img = Image.new("L", (sirka, max(1, lh * len(out))), 255)
    d = ImageDraw.Draw(img)
    for i, r in enumerate(out):
        tw = d.textlength(r, font=font)
        d.text(((sirka - tw) / 2, i * lh), r, font=font, fill=0)
    return img


def epl_stitek(code, ks, t):
    """Malý štítek pro tiskárny EPL (např. Zebra LP 2844)."""
    dpm = (t.get("dpi") or 203) / 25.4
    W, H = int(t["sirka_mm"] * dpm), int(t["vyska_mm"] * dpm)
    code = re.sub(r'["\\]', "", code)
    bar_h = int(H * 0.5)
    img = _text_obrazek([code], W - 10, int(H * 0.3), max_vyska=int(H * 0.36))
    return (f"\nN\nq{W}\nQ{H},24\nB{max(0, W // 2 - 110)},{int(H*0.06)},0,1,2,4,{bar_h},N,\"{code}\"\n").encode() + \
        _bitmapa_epl(5, int(H * 0.06) + bar_h + 6, img) + f"P{max(1, int(ks))}\n".encode()


def velky_stitek(code, text, ks, t):
    """Velký štítek (např. 100×150 mm): čárový kód, velké číslo kódu a vlastní text (co je v krabici)."""
    import stitky
    p = product_row(code) or {}
    text = (text or "").strip() or (p.get("name") or "")
    img = stitky.obrazek(code, code, text, t.get("sirka_mm") or 100, t.get("vyska_mm") or 150, t.get("dpi") or 203, t.get("orientace") or "na_vysku")
    return stitky.epl(img, ks) if t.get("jazyk") == "epl" else stitky.zpl(img, ks)


def popis_mista(code):
    """B-1-5-C(4) → Sklad B · 1. patro · regál 5 · police C · bedna 4"""
    m = re.match(r"^([A-Z])-(\d+)(V?)-([\w]+)-([A-Z])(?:\((\d+)\))?$", code)
    if code.startswith("N-"):
        return "Bedna nezařazených"
    if not m:
        return ""
    t = [f"Sklad {m[1]}", f"{m[2]}. patro" + (" (vysavače)" if m[3] else ""), f"regál {m[4]}", f"police {m[5]}"]
    if m[6]:
        t.append(f"bedna {m[6]}")
    return " · ".join(t)



# ---------------------------------------------------------------- automatický zápis do Shoptetu (XML feed přes tajný GitHub Gist)
SKLAD_P2 = "Pozice 2"
SKLADY = [(SKLAD_P1, "st_p1", "loc_p1"), (SKLAD_P2, "st_p2", "loc_p2"), (SKLAD_NEZARAZENE, "st_unsorted", "loc_un")]
FEED_DRUHY = ("presun", "prerazeni", "odpis", "naskladneni", "pozice", "nulovat", "cena", "rezervace", "rezervace_zpet", "nakupni", "dostupnost")
FEED_CASY = "08:24,09:24,10:24,11:24,12:24,13:24,14:24,15:24,16:24,17:24,18:24,19:24"
_STARE_CASY = "07:00,07:50,08:40,09:30,10:20,11:10,12:00,12:50,13:40,14:30,15:20,16:10,17:00,17:50,18:40,19:30"
GIST_SOUBOR = "sklad_feed.xml"
for _c in ("feed_id", "feed_err"):
    if _c not in [r[1] for r in CON.execute("PRAGMA table_info(pending)")]:
        CON.execute(f"ALTER TABLE pending ADD COLUMN {_c} " + ("INTEGER" if _c == "feed_id" else "TEXT"))
for _r in CON.execute("SELECT pe.id, pe.src_box, p.loc_p1, p.loc_p2 FROM pending pe JOIN products p ON p.code=pe.product "
                      "WHERE pe.done=0 AND pe.kind='presun' AND pe.from_stock=? AND COALESCE(pe.src_box,'')<>''", (SKLAD_P1,)).fetchall():
    _l2 = {first_loc(_r[3]), (_r[3] or "").strip().upper()} - {""}
    _l1 = {first_loc(_r[2]), (_r[2] or "").strip().upper()} - {""}
    if _r[1] in _l2 and _r[1] not in _l1:
        CON.execute("UPDATE pending SET from_stock='Pozice 2' WHERE id=?", (_r[0],))
if not CON.execute("SELECT 1 FROM meta WHERE k='oprava_overeni_0145'").fetchone():
    try:
        CON.execute("UPDATE pending SET done=0, done_ts=NULL, feed_id=NULL WHERE done=1 AND feed_id IS NOT NULL")
    except sqlite3.OperationalError:
        pass
    CON.execute("INSERT OR REPLACE INTO meta VALUES('oprava_overeni_0145','1')")
CON.execute("CREATE TABLE IF NOT EXISTS feedy(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, slot TEXT, overit_po TEXT, "
            "polozek INTEGER, ocekavano TEXT, overeno INTEGER DEFAULT 0, chyba TEXT)")
CON.commit()


def _meta(k, v=None):
    if v is None:
        return (q1("SELECT v FROM meta WHERE k=?", (k,)) or {}).get("v")
    ex("INSERT OR REPLACE INTO meta VALUES(?,?)", (k, str(v)))


def feed_casy():
    out = []
    c = (options().get("feed_casy") or "").strip()
    if not c or c == _STARE_CASY or c.startswith("07:24,08:24"):
        c = FEED_CASY   # Shoptet nabízí jen časy xx:24
    for t in c.replace(";", ",").split(","):
        m = re.match(r"^\s*(\d{1,2})[:.](\d{2})\s*$", t)
        if m:
            out.append((int(m.group(1)), int(m.group(2))))
    return sorted(out)


def dalsi_slot(od=None):
    od = od or datetime.now()
    for d in range(0, 3):
        den = (od + timedelta(days=d)).replace(second=0, microsecond=0)
        for h, m in feed_casy():
            t = den.replace(hour=h, minute=m)
            if t > od:
                return t
    return None


def _f(x):
    """Číslo i z textu („1“, „1,0“, None) – data z exportu/aplikace nemusí mít číselný typ."""
    try:
        return float(str(x).replace(",", ".").strip()) if x not in (None, "") else 0.0
    except ValueError:
        return 0.0


def prodano_od(code, ts):
    """Kolik kusů daného kódu přišlo v objednávkách od času ts (Shoptet je už odečetl)."""
    n = 0.0
    for o in q("SELECT items, status FROM orders WHERE date>=?", (ts,)):
        if (o["status"] or "").lower().startswith("storn"):
            continue
        for it in json.loads(o["items"] or "[]"):
            if it.get("kod") == code:
                n += _f(it.get("ks"))
    return n


def feed_stav():
    """Cílový stav skladů a pozic pro produkty se změnami: export ze Shoptetu + nezapsané změny z aplikace.
    Vrací (polozky, odlozene) – odložené jsou položky s čerstvou objednávkou nebo čekající na ověření."""
    rows = q("SELECT * FROM pending WHERE done=0 AND feed_err IS NULL AND COALESCE(kind,'presun') IN (%s) ORDER BY id"
             % ",".join("?" * len(FEED_DRUHY)), FEED_DRUHY)
    li = _meta("last_import") or now()
    hranice = (datetime.strptime(li, "%Y-%m-%d %H:%M:%S") - timedelta(minutes=30)).strftime("%Y-%m-%d %H:%M:%S")
    per, odlozene = {}, {}
    for r in rows:
        per.setdefault(r["product"], []).append(r)
    polozky = []
    for code, rr in per.items():
        p = product_row(code)
        if not p or not p.get("guid"):
            odlozene[code] = "není na shopu (nová karta)"
            continue
        if any(r["feed_id"] for r in rr):
            odlozene[code] = "čeká na ověření předchozího zápisu"
            continue
        if prodano_od(code, hranice) > 0:
            odlozene[code] = "čerstvá objednávka – pojede příště"
            continue
        amt = {s: _f(p.get(a)) for s, a, _ in SKLADY}
        loc = {s: bez_kontroly(p.get(l) or "") for s, _, l in SKLADY}
        zaklad = {"amt": dict(amt), "loc": dict(loc), "cena": _f(p.get("price"))}
        ubylo, nastaveno = set(), set()
        cena = None
        zaruka = nakupni = dost = None
        for r in rr:
            if r["kind"] == "dostupnost":
                dost = {k: v for k, v in json.loads(r["data"] or "{}").items() if k in ("skladem", "vyprodano") and v}
                continue
            if r["kind"] == "cena":
                try:
                    cena = float(json.loads(r["data"] or "{}").get("cena"))
                except Exception:
                    pass
                continue
            if r["kind"] == "zaruka":
                zaruka = str(json.loads(r["data"] or "{}").get("hodnota") or "").strip() or None
                continue
            if r["kind"] == "nakupni":
                try:
                    nakupni = float(json.loads(r["data"] or "{}").get("hodnota"))
                except Exception:
                    pass
                continue
            qty = _f(r["qty"])
            if r["from_stock"] in amt and qty:
                amt[r["from_stock"]] -= qty
                ubylo.add(r["from_stock"])
            if r["to_stock"] in amt and qty:
                amt[r["to_stock"]] += qty
            if (r["data"] or "").startswith("výstraha"):
                continue   # jen přidání/odebrání ⚠ KONTROLA – pozice se nemění
            if r["kind"] in ("presun", "prerazeni", "naskladneni", "pozice") and r["to_stock"] in amt:
                loc[r["to_stock"]] = bez_kontroly(r["location"] or "")
                nastaveno.add(r["to_stock"])
        for s in ubylo - nastaveno:
            if amt[s] <= 0:
                loc[s] = ""
        loc_out = {s: (loc_shoptet(code, v) if s in (SKLAD_P1, SKLAD_NEZARAZENE) and (v or s == SKLAD_P1) else v)
                   for s, v in loc.items()}
        polozky.append({"code": code, "name": p.get("name") or "", "pair": p.get("pair_code") or "",
                        "amt": amt, "loc": loc_out, "ids": [r["id"] for r in rr], "cena": cena, "zaklad": zaklad,
                        "zaruka": zaruka, "nakupni": nakupni, "dost": dost})
    return polozky, odlozene


def _n(x):
    return str(int(x)) if float(x).is_integer() else str(x)


def feed_xml(polozky):
    import xml.sax.saxutils as su
    e = su.escape

    def stock(it):
        w = "".join(f"<WAREHOUSE><NAME>{e(s)}</NAME><VALUE>{_n(it['amt'][s])}</VALUE><LOCATION>{e(it['loc'][s])}</LOCATION></WAREHOUSE>"
                    for s, _, _ in SKLADY)
        cena = f"<PRICE_VAT>{_n(it['cena'])}</PRICE_VAT>" if it.get("cena") is not None else ""
        if it.get("nakupni") is not None:
            cena += f"<PURCHASE_PRICE>{_n(it['nakupni'])}</PURCHASE_PRICE>"
        if (it.get("dost") or {}).get("skladem"):
            cena += f"<AVAILABILITY_IN_STOCK>{e(it['dost']['skladem'])}</AVAILABILITY_IN_STOCK>"
        if (it.get("dost") or {}).get("vyprodano"):
            cena += f"<AVAILABILITY_OUT_OF_STOCK>{e(it['dost']['vyprodano'])}</AVAILABILITY_OUT_OF_STOCK>"
        return f"{cena}<STOCK><AMOUNT>{_n(sum(it['amt'].values()))}</AMOUNT><WAREHOUSES>{w}</WAREHOUSES></STOCK>"

    # čas v souboru: Shoptet přeskočí import, když se obsah nezměnil – stejné změny poslané znovu by jinak nezapsal
    out = ['<?xml version="1.0" encoding="utf-8"?>', f"<!-- Sklad DANAPO {now()} -->", "<SHOP>"]
    skup = {}
    for it in polozky:
        skup.setdefault(it["pair"] or ("#" + it["code"]), []).append(it)
    for k, its in skup.items():
        if k.startswith("#"):
            it = its[0]
            zr = f"<WARRANTY>{e(it['zaruka'])}</WARRANTY>" if it.get("zaruka") else ""
            out.append(f"<SHOPITEM id=\"{e(it['code'])}\"><NAME>{e(it['name'])}</NAME>{zr}<CODE>{e(it['code'])}</CODE>{stock(it)}</SHOPITEM>")
        else:
            v = "".join(f"<VARIANT><CODE>{e(it['code'])}</CODE>{stock(it)}</VARIANT>" for it in its)
            zv = next((x["zaruka"] for x in its if x.get("zaruka")), None)
            zr = f"<WARRANTY>{e(zv)}</WARRANTY>" if zv else ""
            out.append(f"<SHOPITEM id=\"{e(k)}\"><NAME>{e(its[0]['name'])}</NAME>{zr}<VARIANTS>{v}</VARIANTS></SHOPITEM>")
    out.append("</SHOP>")
    return "\n".join(out)


def gist_nahraj(obsah, soubor=None):
    soubor = soubor or GIST_SOUBOR
    tok = (options().get("github_token") or "").strip()
    if not tok:
        raise ValueError("V nastavení doplňku chybí github_token.")
    gid = _meta("gist_id")
    body = {"files": {soubor: {"content": obsah}}}
    if gid:
        url, method = f"https://api.github.com/gists/{gid}", "PATCH"
    else:
        url, method = "https://api.github.com/gists", "POST"
        body.update(description="Sklad DANAPO – feed pro Shoptet (automatický import)", public=False)
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method=method, headers={
        "Authorization": "Bearer " + tok, "Accept": "application/vnd.github+json", "User-Agent": "sklad-danapo"})
    with urllib.request.urlopen(req, timeout=60) as r:
        d = json.loads(r.read())
    if not gid:
        _meta("gist_id", d["id"])
        _meta("gist_url", f"https://gist.githubusercontent.com/{d['owner']['login']}/{d['id']}/raw/{GIST_SOUBOR}")
    return _meta("gist_url")


PRAZDNY_FEED = '<?xml version="1.0" encoding="utf-8"?>\n<SHOP>\n</SHOP>'
VAZBY_SOUBOR = "sklad_vazby.xml"


NOC_POLE_VARIANTA = ("ean", "weight", "w", "h", "d", "ext_code", "mpn")   # pole, která jdou nočním úplným importem
STAV_NA_GRADE = {"použité, v pořádku, záruka": "used", "použité, nefunkční / na díly": "used", "nové, rozbalené": "open_box"}


def noc_pending(code, pole, user):
    """Změna polí karty, která zapíše noční úplný import (EAN, váha, rozměry, kód výrobce, MPN, stav zboží)."""
    pole = {k: v for k, v in pole.items() if v not in (None, "")}
    if not pole:
        return None
    old = q1("SELECT id, data FROM pending WHERE done=0 AND kind='noc' AND product=?", (code,))
    if old:
        d_ = json.loads(old["data"] or "{}")
        d_.update(pole)
        ex("UPDATE pending SET data=?, ts=?, user=? WHERE id=?", (json.dumps(d_, ensure_ascii=False), now(), user, old["id"]))
        return old["id"]
    return ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,kind,data) VALUES(?,?,?,?,?,?,?,?,?)",
              (now(), user, code, 0, "", "", None, "noc", json.dumps(pole, ensure_ascii=False)))


def _noc_xml(f, e):
    """XML prvky nočních polí jedné varianty / jednoduché karty."""
    o = ""
    if f.get("ean"):
        o += f"<EAN>{e(str(f['ean']))}</EAN>"
    if f.get("ext_code"):
        o += f"<EXTERNAL_CODE>{e(str(f['ext_code']))}</EXTERNAL_CODE>"
    if f.get("mpn"):
        o += f"<PART_NUMBER>{e(str(f['mpn']))}</PART_NUMBER>"
    lg = "".join(f"<{t}>{_n(float(f[k]))}</{t}>" for k, t in (("weight", "WEIGHT"), ("w", "WIDTH"), ("h", "HEIGHT"), ("d", "DEPTH"))
                 if f.get(k) not in (None, ""))
    return o + (f"<LOGISTIC>{lg}</LOGISTIC>" if lg else "")


def vazby_stav():
    """Čekající změny pro noční úplný import: související/podobné, záruka, EAN, váha, rozměry, kód výrobce, MPN, stav zboží."""
    out = {}
    for r in q("SELECT * FROM pending WHERE done=0 AND kind IN ('vazby','zaruka','noc') ORDER BY id"):
        p = product_row(r["product"])
        if not p or not p.get("guid"):
            continue
        key = p.get("pair_code") or ("#" + p["code"])
        it = out.setdefault(key, {"p": p, "data": {}, "ids": [], "ts": r["ts"]})
        dta = json.loads(r["data"] or "{}")
        if r["kind"] == "zaruka":
            it["data"]["zaruka"] = str(dta.get("hodnota") or "").strip()
        elif r["kind"] == "noc":
            if dta.get("grade"):
                it["data"]["grade"] = dta["grade"]
            it.setdefault("var", {}).setdefault(r["product"], {}).update({k: v for k, v in dta.items() if k in NOC_POLE_VARIANTA})
        else:
            it["data"].update({k: v for k, v in dta.items() if k in ("related", "alternative")})
        it["ids"].append(r["id"])
        it["ts"] = min(it["ts"], r["ts"])
    return out


def vazby_aktualni(p, k):
    """Současné vazby karty podle exportu (hlavní karta nebo kterákoli varianta)."""
    for v in [p] + q("SELECT * FROM products WHERE pair_code=? AND pair_code<>''", (p.get("pair_code") or "",)):
        try:
            x = json.loads((v or {}).get(k) or "[]")
        except Exception:
            x = []
        if x:
            return x
    return []


def vazby_xml():
    import xml.sax.saxutils as su
    e = su.escape
    o = ['<?xml version="1.0" encoding="utf-8"?>', "<SHOP>"]
    st = vazby_stav()
    if not st:
        # Shoptet nebere prázdný feed – pošle se jeden produkt s vazbami přesně podle exportu (nic nezmění)
        r = q1("SELECT * FROM products WHERE related LIKE '[\"%' AND guid<>'' ORDER BY code LIMIT 1")
        if r:
            st = {(r.get("pair_code") or ("#" + r["code"])): {"p": r, "ids": [],
                  "data": {"related": json.loads(r["related"] or "[]"), "alternative": json.loads(r.get("alternative") or "[]")}}}
    for key, it in st.items():
        p, dta = it["p"], it["data"]
        # prázdný prvek Shoptet nemění; vazby se přesto posílají celé (seznam se nahrazuje)
        rel = "".join(f"<CODE>{e(kod_pro_vazbu(c))}</CODE>" for c in (dta["related"] if "related" in dta else vazby_aktualni(p, "related")))
        alt = "".join(f"<CODE>{e(kod_pro_vazbu(c))}</CODE>" for c in (dta["alternative"] if "alternative" in dta else vazby_aktualni(p, "alternative")))
        zr = f"<WARRANTY>{e(dta['zaruka'])}</WARRANTY>" if dta.get("zaruka") else ""
        if dta.get("grade"):
            zr += f"<ITEM_CONDITION><GRADE>{e(dta['grade'])}</GRADE></ITEM_CONDITION>"
        var = it.get("var") or {}
        if key.startswith("#"):
            kod = f"<CODE>{e(p['code'])}</CODE>" + _noc_xml(var.get(p["code"]) or {}, e)
        else:
            kody = [x["code"] for x in q("SELECT code FROM products WHERE pair_code=? ORDER BY code", (p["pair_code"],))]
            kod = "<VARIANTS>" + "".join(f"<VARIANT><CODE>{e(c)}</CODE>{_noc_xml(var.get(c) or {}, e)}</VARIANT>" for c in kody) + "</VARIANTS>"
        o.append(f'<SHOPITEM id="{e(key.lstrip("#"))}"><NAME>{e(p.get("name") or "")}</NAME>' + zr
                 + (f"<RELATED_PRODUCTS>{rel}</RELATED_PRODUCTS>" if rel else "")
                 + (f"<ALTERNATIVE_PRODUCTS>{alt}</ALTERNATIVE_PRODUCTS>" if alt else "") + f"{kod}</SHOPITEM>")
    o.append("</SHOP>")
    return "\n".join(o)


def _karta_dle_kodu(c):
    """Kód z aplikace (62878) → řádek produktu: přesný kód, nebo karta s variantami (pair_code / 62878/1…)."""
    c = str(c).strip()
    return product_row(c) or q1("SELECT * FROM products WHERE pair_code=? OR code LIKE ? ORDER BY length(code), code LIMIT 1",
                                (c, c + "/%"))


def kod_pro_vazbu(c):
    """Karta s variantami nemá v Shoptetu vlastní kód (62878), jen kódy variant (62878/1…) – do importu jde kód první varianty."""
    c = str(c).strip()
    p = _karta_dle_kodu(c)
    if not p:
        return c
    if p["code"] == c and not p.get("pair_code"):
        return c
    if p.get("pair_code"):
        v = q1("SELECT code FROM products WHERE pair_code=? ORDER BY length(code), code LIMIT 1", (p["pair_code"],))
        return v["code"] if v else p["code"]
    return p["code"]


def kod_karty(c):
    """Opačně: kód varianty nebo karty → jednotný klíč karty (pro porovnání vazeb)."""
    p = _karta_dle_kodu(c)
    return (p.get("pair_code") or p["code"]) if p else str(c).strip()


def vazby_overit():
    for key, it in vazby_stav().items():
        p = it["p"]
        sour = [product_row(p["code"])] + q("SELECT * FROM products WHERE pair_code=? AND pair_code<>''", (p.get("pair_code") or "",))
        def mam(k):
            for v in sour:
                try:
                    x = json.loads((v or {}).get(k) or "[]")
                except Exception:
                    x = []
                if x:
                    return x
            return []
        ok_vaz = all(sorted({kod_karty(x) for x in mam(k)}) == sorted({kod_karty(x) for x in it["data"][k]})
                     for k in ("related", "alternative") if k in it["data"])
        noc = datetime.now().replace(hour=4, minute=0, second=0).strftime("%Y-%m-%d %H:%M:%S")
        po_noci = datetime.now().hour >= 4 and it["ts"] < noc[:10] + " 03:00:00"
        if it["data"].get("grade") or it.get("var"):
            ok_vaz = ok_vaz and po_noci
        for c_, f_ in (it.get("var") or {}).items():
            pv = product_row(c_) or {}
            ok_vaz = ok_vaz and all(
                (abs(_f(pv.get(k)) - _f(v)) < 0.01 if k in ("weight", "w", "h", "d") else _stejne(str(pv.get(k) or ""), str(v)))
                for k, v in f_.items())
        z_ = it["data"].get("zaruka")
        if z_:
            w_ = next((v.get("warranty") for v in sour if v and v.get("warranty")), None)
            if w_ is not None:
                ok_vaz = ok_vaz and w_ == z_
            else:   # export záruku neposílá – bere se jako zapsaná po noci, kdy proběhl úplný import
                noc = datetime.now().replace(hour=4, minute=0, second=0).strftime("%Y-%m-%d %H:%M:%S")
                ok_vaz = ok_vaz and datetime.now().hour >= 4 and it["ts"] < noc[:10] + " 03:00:00"
        if ok_vaz:
            for i in it["ids"]:
                ex("UPDATE pending SET done=1, done_ts=? WHERE id=?", (now(), i))


def feed_odeslat(slot=None, rucne=False):
    """Sestaví feed se změnami a nahraje ho. slot = čas, kdy si ho Shoptet stáhne."""
    if rucne:
        feed_overit(vse=True)
        ex("UPDATE pending SET feed_id=NULL WHERE done=0 AND feed_err IS NULL AND feed_id IN (SELECT id FROM feedy WHERE overeno=0)")
        ex("DELETE FROM feedy WHERE overeno=0")
        slot = dalsi_slot(datetime.now() + timedelta(minutes=5))
    polozky, odlozene = feed_stav()
    if not polozky:
        gist_nahraj(PRAZDNY_FEED)
        _meta("feed_posledni", now() + " – prázdný (nic nečeká)")
        return {"polozek": 0, "odlozene": odlozene}
    ts = now()
    slot_s = slot.strftime("%Y-%m-%d %H:%M:%S") if slot else ts
    overit = ((slot or datetime.now()) + timedelta(minutes=50)).strftime("%Y-%m-%d %H:%M:%S")
    gist_nahraj(feed_xml(polozky))
    fid = ex("INSERT INTO feedy(ts,slot,overit_po,polozek,ocekavano) VALUES(?,?,?,?,?)",
             (ts, slot_s, overit, len(polozky), json.dumps(polozky, ensure_ascii=False)))
    for it in polozky:
        for i in it["ids"]:
            ex("UPDATE pending SET feed_id=? WHERE id=?", (fid, i))
    _meta("feed_posledni", f"{ts} – {len(polozky)} položek, Shoptet si je stáhne v {slot_s[11:16]}" + (" (ručně)" if rucne else ""))
    konec = (slot or datetime.now()) + timedelta(minutes=45)
    _meta("feed_vyprazdnit", konec.strftime("%Y-%m-%d %H:%M:%S"))
    return {"polozek": len(polozky), "odlozene": odlozene, "feed_id": fid}


def _stejne(a, b):
    return re.sub(r"\s+", "", (a or "").upper()) == re.sub(r"\s+", "", (b or "").upper())


def feed_overit(vse=False):
    """Po načtení exportu: zapsal Shoptet, co jsme poslali? Ano → hotovo. Ne → chyba k ruční kontrole (neposílat znovu)."""
    li = _meta("last_import") or ""
    vysl = []
    for f in q("SELECT * FROM feedy WHERE overeno=0" + ("" if vse else " AND overit_po<=?"), () if vse else (li,)):
        chyby = []
        for it in json.loads(f["ocekavano"]):
            p = product_row(it["code"]) or {}
            ok_loc = all(_stejne(bez_kontroly(p.get(l) or ""), bez_kontroly(it["loc"][s])) for s, _, l in SKLADY)
            prod = prodano_od(it["code"], f["ts"])   # prodej Shoptet odečítá z Pozice 1
            ok_amt = all(abs(_f(p.get(a)) - (_f(it["amt"][s]) - (prod if s == SKLAD_P1 else 0))) < 0.01 for s, a, _ in SKLADY)
            ok_cena = it.get("cena") is None or abs(_f(p.get("price")) - _f(it["cena"])) < 0.01
            # záruku a nákupní cenu jde ověřit jen, když je export posílá (jinak se bere jako zapsané)
            ok_cena = ok_cena and (not it.get("zaruka") or p.get("warranty") in (None, "") or p.get("warranty") == it["zaruka"]) \
                and (it.get("nakupni") is None or p.get("purchase_price") is None or abs(_f(p.get("purchase_price")) - _f(it["nakupni"])) < 0.01) \
                and all(not (it.get("dost") or {}).get(k_) or p.get(a_) in (None, "") or p.get(a_) == it["dost"][k_]
                        for k_, a_ in (("skladem", "avail"), ("vyprodano", "avail_soldout")))
            if ok_loc and ok_amt and ok_cena:
                for i in it["ids"]:
                    ex("UPDATE pending SET done=1, done_ts=? WHERE id=? AND done=0", (now(), i))
            elif vse:
                continue   # ještě nezapsáno – pošle se znovu
            elif it.get("zaklad") and all(_stejne(bez_kontroly(p.get(l) or ""), it["zaklad"]["loc"][s]) for s, _, l in SKLADY) \
                    and all(abs(_f(p.get(a)) - (_f(it["zaklad"]["amt"][s]) - (prod if s == SKLAD_P1 else 0))) < 0.01 for s, a, _ in SKLADY):
                # Shoptet nic nezměnil (soubor si nestáhl) → poslat znovu v dalším přenosu, žádná chyba
                for i in it["ids"]:
                    ex("UPDATE pending SET feed_id=NULL WHERE id=? AND done=0", (i,))
            else:
                chyby.append(it["code"])
                for i in it["ids"]:
                    ex("UPDATE pending SET feed_err=? WHERE id=? AND done=0",
                       (f"Shoptet nezapsal (poslán {f['ts']}) – zkontroluj kartu a pak ✔ nebo ↻", i))
        if not vse:
            ex("UPDATE feedy SET overeno=1, chyba=? WHERE id=?", (", ".join(chyby) or None, f["id"]))
        vysl.append({"feed": f["id"], "chyby": chyby})
    return vysl


def feed_tik():
    """Volá se každou minutu z pozadí."""
    o = options()
    if not o.get("github_token"):
        return
    nyni = datetime.now()
    vypr = _meta("feed_vyprazdnit")
    if vypr and nyni.strftime("%Y-%m-%d %H:%M:%S") >= vypr:
        gist_nahraj(PRAZDNY_FEED)
        ex("DELETE FROM meta WHERE k='feed_vyprazdnit'")
    # po stažení Shoptetem načíst export a ověřit zápis
    for f in q("SELECT id, overit_po FROM feedy WHERE overeno=0"):
        if nyni.strftime("%Y-%m-%d %H:%M:%S") >= f["overit_po"] and (_meta("last_import") or "") < f["overit_po"] and o.get("export_url"):
            import_url()
            break
    vx = vazby_xml()
    import hashlib
    hx = hashlib.sha1(vx.encode()).hexdigest()
    if _meta("vazby_hash") != hx and _meta("gist_id"):
        gist_nahraj(vx, VAZBY_SOUBOR)
        _meta("vazby_hash", hx)
    sx = stav_json()   # rámeček stavu zboží na shopu
    hs = hashlib.sha1(sx.encode()).hexdigest()
    if _meta("stav_hash") != hs and _meta("gist_id"):
        try:
            gist_nahraj(sx, STAV_SOUBOR)
            _meta("stav_hash", hs)
        except Exception as e:  # noqa
            print("Stav – nahrání:", e)
    if not o.get("feed_auto"):
        return
    slot = dalsi_slot(nyni)
    if slot and timedelta(minutes=2) <= slot - nyni <= timedelta(minutes=20):
        key = slot.strftime("%Y-%m-%d %H:%M")
        if _meta("feed_slot") != key:
            _meta("feed_slot", key)
            feed_odeslat(slot)


def background():
    last_backup = ""
    last_import = 0.0
    last_orders, last_full = 0.0, 0.0
    while True:
        try:
            if options().get("orders_url") and time.time() - last_orders > 110:
                full = time.time() - last_full > 600
                last_orders = time.time()
                sync_orders(full=full)
                if full:
                    last_full = time.time()
        except Exception as e:  # noqa
            print("Objednávky:", e)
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
        time.sleep(60)


def feed_smycka():
    """Přenos do Shoptetu běží zvlášť, aby ho nezdrželo dlouhé načítání exportu."""
    while True:
        try:
            feed_tik()
            ex("DELETE FROM meta WHERE k='feed_chyba'")
        except Exception as e:  # noqa
            print("Feed:", e)
            _meta("feed_chyba", f"{now()} {e}")
        time.sleep(30)


# ---------------------------------------------------------------- úkoly (náhrada Excelu „Úkoly sklad“)
UKOL_STAVY = ("otevřený", "rozpracovaný", "dotaz", "hotovo", "zapsáno", "zrušeno")
UKOL_PRO = ("sklad", "David", "Claude")
for _c in ("nazev", "popis", "karta", "pro", "termin", "stav", "sloupce", "vysledek", "zdroj", "ext_id", "upraveno", "upravil"):
    try:
        CON.execute(f"ALTER TABLE ukoly ADD COLUMN {_c} TEXT")
    except Exception:
        pass
CON.execute("CREATE TABLE IF NOT EXISTS ukoly_radky(id INTEGER PRIMARY KEY AUTOINCREMENT, ukol INTEGER, poradi INTEGER, "
            "product TEXT, data TEXT, ts TEXT, user TEXT)")
CON.execute("UPDATE ukoly SET nazev=COALESCE(nazev,text), pro=COALESCE(pro,'sklad'), "
            "karta=COALESCE(karta,product), stav=CASE WHEN done=1 THEN 'hotovo' ELSE 'otevřený' END WHERE stav IS NULL")
CON.commit()

UKOL_FILTRY = {
    "sklad": "pro='sklad' AND stav IN ('otevřený','rozpracovaný')",
    "david": "(pro='David' AND stav IN ('otevřený','rozpracovaný')) OR stav='dotaz'",
    "claude": "(pro='Claude' AND stav IN ('otevřený','rozpracovaný')) OR stav='hotovo'",
    "hotove": "stav IN ('hotovo','zapsáno','zrušeno')",
    "vse": "1=1",
}


def _ukol_cols(u):
    try:
        return json.loads(u.get("sloupce") or "[]")
    except Exception:
        return []


def ukol_detail(uid):
    u = q1("SELECT * FROM ukoly WHERE id=?", (uid,))
    if not u:
        return None
    u["sloupce"] = _ukol_cols(u)
    rows = q("SELECT * FROM ukoly_radky WHERE ukol=? ORDER BY poradi, id", (uid,))
    for r in rows:
        r["data"] = json.loads(r["data"] or "{}")
        p = product_row(r["product"]) if r["product"] else None
        r["nazev"] = (p or {}).get("name") or ""
        r["variant"] = (p or {}).get("variant") or ""
    u["radky"] = rows
    if u.get("karta"):
        p = product_row(u["karta"]) or karta_hlavni(u["karta"])
        u["karta_nazev"] = (p or {}).get("name") or ""
    return u


def _ukol_postup(u):
    """Kolik žlutých polí je vyplněno."""
    vyp = [c["k"] for c in _ukol_cols(u) if c.get("vypln")]
    if not vyp:
        return None
    celkem = hotovo = 0
    for r in q("SELECT data FROM ukoly_radky WHERE ukol=?", (u["id"],)):
        d = json.loads(r["data"] or "{}")
        celkem += 1
        if any(str(d.get(k) or "").strip() for k in vyp):
            hotovo += 1
    return {"radku": celkem, "vyplneno": hotovo}


def ukoly_seznam(f):
    w = UKOL_FILTRY.get(f, UKOL_FILTRY["sklad"])
    rows = q(f"SELECT * FROM ukoly WHERE {w} ORDER BY CASE WHEN termin IS NULL OR termin='' THEN 1 ELSE 0 END, termin, id DESC LIMIT 300")
    for r in rows:
        r["postup"] = _ukol_postup(r)
        r.pop("sloupce", None)
    return rows


def ukoly_pocty():
    return {k: q1(f"SELECT COUNT(*) n FROM ukoly WHERE {w}")["n"] for k, w in UKOL_FILTRY.items() if k != "vse"}


def ukol_zalozit(d, user, zdroj="aplikace"):
    ext = (d.get("ext_id") or "").strip()
    if ext:
        old = q1("SELECT id FROM ukoly WHERE ext_id=?", (ext,))
        if old:
            return old["id"], False
    nazev = (d.get("nazev") or d.get("text") or "").strip()
    if not nazev:
        raise ValueError("Chybí název úkolu")
    pro = d.get("pro") if d.get("pro") in UKOL_PRO else "sklad"
    stav = d.get("stav") if d.get("stav") in UKOL_STAVY else "otevřený"
    cols = d.get("sloupce") or []
    karta = (d.get("karta") or d.get("product") or "").strip()
    uid = ex("INSERT INTO ukoly(ts,user,typ,text,box,product,nazev,popis,karta,pro,termin,stav,sloupce,vysledek,zdroj,ext_id,done)"
             " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
             (d.get("zadano") or now(), d.get("zadal") or user, d.get("typ", "jine"), nazev, d.get("box", ""), karta,
              nazev, d.get("popis", ""), karta, pro, d.get("termin", ""), stav, json.dumps(cols, ensure_ascii=False),
              d.get("vysledek", ""), zdroj, ext or None, 1 if stav in ("hotovo", "zapsáno", "zrušeno") else 0))
    for i, r in enumerate(d.get("radky") or []):
        ex("INSERT INTO ukoly_radky(ukol,poradi,product,data,ts,user) VALUES(?,?,?,?,?,?)",
           (uid, i, (r.get("product") or "").strip(), json.dumps(r.get("data") or {}, ensure_ascii=False), now(), user))
    log(user, "ukol", karta, 0, "", "", f"#{uid} {nazev}"[:200])
    ukoly_export()
    return uid, True


def ukoly_import(data, user, zdroj="import"):
    items = data.get("ukoly") if isinstance(data, dict) else data
    nove = stare = 0
    for d in items or []:
        _, n = ukol_zalozit(d, user, zdroj)
        nove += n
        stare += (not n)
    return {"nove": nove, "uz_byly": stare}


def ukoly_export():
    """Pro Clauda (pomocník v HA): všechny neuzavřené a hotové úkoly s daty do /share/danapo_sklad/ukoly_export.json."""
    try:
        ids = [r["id"] for r in q("SELECT id FROM ukoly WHERE stav NOT IN ('zapsáno','zrušeno')")]
        out = {"cas": now(), "ukoly": [ukol_detail(i) for i in ids]}
        os.makedirs(SHARE, exist_ok=True)
        tmp = os.path.join(SHARE, "ukoly_export.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        os.replace(tmp, os.path.join(SHARE, "ukoly_export.json"))
    except Exception as e:  # noqa
        print("Export úkolů:", e)


# ---------------------------------------------------------------------------
# Fotobox (zkušební provoz): měření (hmotnost, rozměry) a fotky podle kódu varianty.
# Fotobox ukládá do složky na NAS (v HA připojená jako síťové sdílení, výchozí /share/fotobox):
# nejdřív fotky, pak soubor *.json. Aplikace nic neposílá do Shoptetu bez schválení (zkušební provoz).
FB_DATA = os.path.join(SHARE, "fotobox_data")   # kopie fotek z fotoboxu (aplikace)
FB_MAX_CM, FB_MAX_KG, FB_POMER = 50, 15, 8
CON.execute("CREATE TABLE IF NOT EXISTS fotobox(id TEXT PRIMARY KEY, ts TEXT, soubor TEXT, kod TEXT, karta TEXT, "
            "data TEXT, zmeny TEXT, stav TEXT, duvod TEXT, fotky TEXT, fotky_stav TEXT, vyrizeno TEXT, kdo TEXT, soubory_fotek TEXT)")
if "soubory_fotek" not in [r_[1] for r_ in CON.execute("PRAGMA table_info(fotobox)")]:
    CON.execute("ALTER TABLE fotobox ADD COLUMN soubory_fotek TEXT")
CON.commit()


def fb_slozka():
    return (options().get("fotobox_slozka") or "/share/fotobox").rstrip("/")


def fb_zkusebni():
    return _meta("fotobox_zkusebni") != "0"


def _fb_cislo(v):
    """Číslo z fotoboxu; prázdné, 0 nebo nesmysl = None (nic se nemění)."""
    try:
        f = float(str(v).replace(",", "."))
        return f if f > 0 else None
    except Exception:
        return None


def fb_zpracuj_zaznam(r, slozka, soubor):
    """Jeden záznam měření → řádek v tabulce fotobox (nic se neodesílá)."""
    mid = str(r.get("id") or "").strip()
    kod = str(r.get("kod") or "").strip()
    if not mid:
        raise ValueError("chybí id měření")
    if q1("SELECT id FROM fotobox WHERE id=?", (mid,)):
        return "duplicita"
    p = product_row(kod) if kod else None
    if not p:
        ex("INSERT INTO fotobox(id,ts,soubor,kod,data,stav,duvod) VALUES(?,?,?,?,?,?,?)",
           (mid, now(), soubor, kod, json.dumps(r, ensure_ascii=False), "chyba", f"neznámý kód „{kod}“"))
        return "chyba"
    # hodnoty: výška = svisle, šířka = delší vodorovná, hloubka = kratší
    kg, h_ = _fb_cislo(r.get("hmotnost_kg")), _fb_cislo(r.get("vyska_cm"))
    s_, d_ = _fb_cislo(r.get("sirka_cm")), _fb_cislo(r.get("hloubka_cm"))
    pozn = []
    if s_ and d_ and s_ < d_:
        s_, d_ = d_, s_
        pozn.append("šířka a hloubka prohozeny (šířka = delší strana)")
    nove = {"weight": round(kg, 3) if kg else None, "w": round(s_, 1) if s_ else None,
            "h": round(h_, 1) if h_ else None, "d": round(d_, 1) if d_ else None}
    zmeny, podez = {}, []
    for k, v in nove.items():
        if v is None:
            continue
        stara = _f(p.get(k)) if p.get(k) not in (None, "") else 0
        if abs(stara - v) < (0.0005 if k == "weight" else 0.05):
            continue
        zmeny[k] = {"stara": stara, "nova": v}
        jm = {"weight": "hmotnost", "w": "šířka", "h": "výška", "d": "hloubka"}[k]
        if k == "weight" and v > FB_MAX_KG:
            podez.append(f"{jm} {v} kg je přes {FB_MAX_KG} kg")
        if k != "weight" and v > FB_MAX_CM:
            podez.append(f"{jm} {v} cm je přes {FB_MAX_CM} cm")
        if stara > 0 and (v / stara >= FB_POMER or stara / v >= FB_POMER):
            podez.append(f"{jm} se mění zhruba {round(max(v / stara, stara / v))}× ({stara:g} → {v:g})")
    # fotky: jen názvy souborů vedle json, zkopírovat k aplikaci
    fotky = [str(x).strip() for x in (r.get("fotky") or []) if str(x).strip()]
    ulozene = []
    t_json = os.path.getmtime(os.path.join(slozka, soubor)) if os.path.isfile(os.path.join(slozka, soubor)) else None
    for fn in fotky:   # fotka uložená až po souboru s daty = přepsalo ji jiné (další) měření → nepřijmout
        src = os.path.join(slozka, os.path.basename(fn))
        if t_json and os.path.isfile(src) and os.path.getmtime(src) > t_json + 2:
            raise ValueError(f"fotka „{fn}“ je novější než soubor s daty – nejspíš ji přepsalo další měření; fotky musí mít jedinečné názvy")
    if fotky:
        cil = os.path.join(FB_DATA, re.sub(r"[^\w.-]", "_", mid))
        os.makedirs(cil, exist_ok=True)
        for fn in fotky:
            if fn != os.path.basename(fn) or not fn.lower().endswith(FOTO_PRIPONY):
                raise ValueError(f"neplatný název fotky „{fn}“")
            src = os.path.join(slozka, fn)
            if not os.path.isfile(src):
                raise ValueError(f"fotka „{fn}“ ve složce není")
            with open(src, "rb") as f:
                zmensi_fotku(f.read(), os.path.join(cil, os.path.splitext(fn)[0] + ".jpg"))
            ulozene.append(os.path.splitext(fn)[0] + ".jpg")
    if not zmeny and not ulozene:
        stav, duvod = "bez_zmeny", "hodnoty se nemění"
    elif podez:
        stav, duvod = "ceka", "podezřelé: " + "; ".join(podez)
    elif fb_zkusebni():
        stav, duvod = "ceka", "zkušební provoz – schvaluje David"
    else:
        stav, duvod = "ceka", ""
    if not zmeny and stav == "ceka":
        stav = "bez_zmeny"   # jen fotky – ty mají vlastní schválení
    ex("INSERT INTO fotobox(id,ts,soubor,kod,karta,data,zmeny,stav,duvod,fotky,fotky_stav) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
       (mid, now(), soubor, kod, p.get("pair_code") or kod, json.dumps(r, ensure_ascii=False),
        json.dumps(zmeny, ensure_ascii=False), stav, "; ".join([duvod] + pozn) if pozn else duvod,
        json.dumps(ulozene, ensure_ascii=False) if ulozene else None, "ceka" if ulozene else None))
    if fotky:
        ex("UPDATE fotobox SET soubory_fotek=? WHERE id=?", (json.dumps(fotky, ensure_ascii=False), mid))
    if stav == "ceka" and not podez and not fb_zkusebni():
        fb_schvalit(mid, "fotobox")
    log("fotobox", "fotobox_mereni", kod, 0, "", "", f"{mid}: {stav} {duvod}")
    return stav


def fb_schvalit(mid, user):
    """Schválené měření → noční úplný import (hmotnost, rozměry)."""
    r = q1("SELECT * FROM fotobox WHERE id=?", (mid,))
    if not r or r["stav"] != "ceka":
        return False
    z = {k: v["nova"] for k, v in json.loads(r["zmeny"] or "{}").items()}
    if z:   # v aplikaci se hodnota změní až po nočním importu (export), do té doby je v čekajících
        noc_pending(r["kod"], z, "fotobox")
    ex("UPDATE fotobox SET stav='odeslano', vyrizeno=?, kdo=? WHERE id=?", (now(), user, mid))
    return True


def fb_galerie(mid):
    """Výsledná galerie karty: současné fotky v Shoptetu zůstávají, nové se přidají na konec (nic se nenahrazuje)."""
    r = q1("SELECT * FROM fotobox WHERE id=?", (mid,)) or {}
    p = product_row(r.get("kod") or "") or {}
    stare = json.loads(p.get("images") or "[]")
    nove = json.loads(r.get("fotky") or "[]")
    jine = []
    for o in q("SELECT id, fotky FROM fotobox WHERE karta=? AND id<>? AND fotky_stav IN ('ceka','schvaleno') ORDER BY ts",
               (r.get("karta") or "", mid)):
        jine += [{"url": f"api/fotobox/foto/{re.sub(r'[^\w.-]', '_', o['id'])}/{n}", "osud": f"jiné měření {o['id']}"} for n in json.loads(o["fotky"] or "[]")]
    return {"stare": [{"url": u, "osud": "zůstane"} for u in stare], "jine": jine,
            "nove": [{"url": f"api/fotobox/foto/{re.sub(r'[^\w.-]', '_', mid)}/{n}", "soubor": n, "osud": "přibude"} for n in nove],
            "zmizi": []}


def fotobox_slozka_smycka():
    while True:
        try:
            sl = fb_slozka()
            if os.path.isdir(sl):
                for sub in ("hotovo", "chyby"):
                    os.makedirs(os.path.join(sl, sub), exist_ok=True)
                for fn in sorted(os.listdir(sl), key=lambda x: (os.path.getmtime(os.path.join(sl, x)), x)):   # v pořadí uložení
                    if not fn.endswith(".json") or fn.startswith((".", "~")):
                        continue   # dočasné soubory (.tmp, .part, ~…, .…) se přeskočí
                    pth = os.path.join(sl, fn)
                    try:
                        with open(pth, encoding="utf-8") as f:
                            data = json.load(f)
                        zaz = data if isinstance(data, list) else [data]
                        vys = [fb_zpracuj_zaznam(x, sl, fn) for x in zaz]
                        arch = os.path.join(sl, "hotovo", datetime.now().strftime("%Y%m%d-%H%M%S") + "_" + re.sub(r"[^\w.-]", "_", fn[:-5]))
                        os.makedirs(arch, exist_ok=True)   # každý soubor do vlastní podsložky – nic se nepřepíše
                        os.replace(pth, os.path.join(arch, fn))
                        for x in zaz:   # fotky k němu
                            for ff in (x.get("fotky") or []):
                                src = os.path.join(sl, os.path.basename(str(ff)))
                                if os.path.isfile(src):
                                    os.replace(src, os.path.join(arch, os.path.basename(src)))
                        print("Fotobox", fn, vys)
                    except Exception as e:  # noqa
                        os.replace(pth, os.path.join(sl, "chyby", fn))
                        with open(os.path.join(sl, "chyby", fn + ".chyba.txt"), "w", encoding="utf-8") as f:
                            f.write(f"{now()} {e}\n")
                        print("Fotobox chyba", fn, e)
        except Exception as e:  # noqa
            print("Fotobox složka:", e)
        time.sleep(30)


def fotobox_get(h, path, qs):
    if path == "/api/fotobox":
        f = qs.get("f") or "ceka"
        if f == "ceka":
            rr = q("SELECT * FROM fotobox WHERE stav='ceka' ORDER BY ts")
        elif f == "fotky":
            rr = q("SELECT * FROM fotobox WHERE fotky_stav='ceka' ORDER BY ts")
        elif f == "chyby":
            rr = q("SELECT * FROM fotobox WHERE stav='chyba' ORDER BY ts DESC LIMIT 200")
        else:
            rr = q("SELECT * FROM fotobox ORDER BY ts DESC LIMIT 200")
        for r in rr:
            r["zmeny"] = json.loads(r["zmeny"] or "{}")
            r["fotky"] = json.loads(r["fotky"] or "[]")
            r["nazev"] = (product_row(r["kod"]) or {}).get("name")
            if f == "fotky":
                r["galerie"] = fb_galerie(r["id"])
        sl = fb_slozka()
        return h.send({"zaznamy": rr, "zkusebni": fb_zkusebni(), "slozka": sl, "slozka_ok": os.path.isdir(sl),
                       "pocty": {k: (q1(f"SELECT COUNT(*) n FROM fotobox WHERE {w}") or {}).get("n", 0) for k, w in
                                 (("ceka", "stav='ceka'"), ("fotky", "fotky_stav='ceka'"), ("chyby", "stav='chyba'"))}})
    if path == "/api/noc/nahled":   # co přesně odejde v noci (úplný import Sklad vazby)
        rr = []
        for key, it in vazby_stav().items():
            for c_, f_ in (it.get("var") or {}).items():
                pv = product_row(c_) or {}
                rr.append({"kod": c_, "pole": {k: {"stara": pv.get(k), "nova": v} for k, v in f_.items()}})
            if it["data"].get("zaruka") or it["data"].get("related") is not None or it["data"].get("alternative") is not None:
                rr.append({"kod": key.lstrip("#"), "pole": {k: {"nova": v} for k, v in it["data"].items()}})
        return h.send({"polozky": rr, "xml": vazby_xml()})
    if path.startswith("/api/fotobox/foto/"):
        parts = path.split("/")
        fn = os.path.join(FB_DATA, re.sub(r"[^\w.-]", "", parts[4]), re.sub(r"[^\w.-]", "", parts[5]))
        if not os.path.isfile(fn):
            return h.err("Fotka nenalezena", 404)
        with open(fn, "rb") as f:
            return h.send(None, ctype="image/jpeg", raw=f.read())
    return None


def fotobox_post(h, path, d, user):
    mid = str(d.get("id") or "")
    if path == "/api/fotobox/schvalit":
        return h.send({"ok": fb_schvalit(mid, user)})
    if path == "/api/fotobox/zamitnout":
        ex("UPDATE fotobox SET stav='zamitnuto', vyrizeno=?, kdo=? WHERE id=? AND stav='ceka'", (now(), user, mid))
        return h.send({"ok": True})
    if path == "/api/fotobox/fotky":   # schválit / zahodit fotky; do Shoptetu zatím nic (není úložiště)
        st = "schvaleno" if d.get("schvalit") else "zahozeno"
        ex("UPDATE fotobox SET fotky_stav=? WHERE id=? AND fotky_stav='ceka'", (st, mid))
        log(user, "fotobox_fotky_" + st, (q1("SELECT kod FROM fotobox WHERE id=?", (mid,)) or {}).get("kod", ""), 0, "", "", mid)
        return h.send({"ok": True})
    if path == "/api/fotobox/zkusebni":
        _meta("fotobox_zkusebni", "1" if d.get("zapnuto") else "0")
        return h.send({"ok": True, "zkusebni": fb_zkusebni()})
    return None


def ukoly_slozka():
    """Úkoly od Clauda: JSON soubory ve /share/danapo_sklad/ukoly_import/ se načtou a přesunou do hotove/."""
    dr = os.path.join(SHARE, "ukoly_import")
    os.makedirs(os.path.join(dr, "hotove"), exist_ok=True)
    while True:
        try:
            for fn in sorted(os.listdir(dr)):
                if not fn.endswith(".json"):
                    continue
                p = os.path.join(dr, fn)
                with open(p, encoding="utf-8") as f:
                    data = json.load(f)
                r = ukoly_import(data, "Claude", "složka")
                os.replace(p, os.path.join(dr, "hotove", fn))
                print("Úkoly ze složky", fn, r)
        except Exception as e:  # noqa
            print("Složka úkolů:", e)
        time.sleep(30)


def ukoly_get(h, path, qs):
    if path == "/api/ukoly":
        if not qs.get("f"):   # starý tvar (úvodní stránka)
            return h.send(ukoly_seznam("sklad"))
        return h.send(ukoly_seznam(qs["f"]))
    if path == "/api/ukoly/pocty":
        return h.send(ukoly_pocty())
    if path == "/api/ukol":
        u = ukol_detail(int(qs.get("id") or 0))
        return h.send(u) if u else h.err("Úkol nenalezen", 404)
    if path == "/api/ukoly/export":
        st = qs.get("stav")
        rows = q("SELECT id FROM ukoly" + (" WHERE stav=?" if st else ""), (st,) if st else ())
        return h.send({"cas": now(), "ukoly": [ukol_detail(r["id"]) for r in rows]})
    if path == "/api/ukoly/karta":
        k = (qs.get("code") or "").split("/")[0]
        return h.send(q("SELECT u.id,u.nazev,u.stav,u.pro FROM ukoly u WHERE stav NOT IN ('zapsáno','zrušeno') AND "
                        "(u.karta=? OR u.karta LIKE ? OR u.id IN (SELECT ukol FROM ukoly_radky WHERE product=? OR product LIKE ?))",
                        (k, k + "/%", k, k + "/%")))
    return None


def ukoly_post(h, path, d, user):
    if path == "/api/ukol":
        uid, _ = ukol_zalozit(d, user)
        return h.send({"ok": True, "id": uid})
    if path == "/api/ukoly/import":
        return h.send(ukoly_import(d, user))
    if path == "/api/ukol/hotovo":   # starý tvar
        d["stav"] = "hotovo"
        path = "/api/ukol/stav"
    if path == "/api/ukol/stav":
        uid = int(d["id"])
        st = d.get("stav")
        if st not in UKOL_STAVY:
            return h.err("Neznámý stav")
        u = q1("SELECT * FROM ukoly WHERE id=?", (uid,))
        if not u:
            return h.err("Úkol nenalezen")
        vys = d.get("vysledek")
        if st == "dotaz" and not (vys or u.get("vysledek") or "").strip():
            return h.err("Napiš do poznámky, co nesedí nebo na co se ptáš.")
        ex("UPDATE ukoly SET stav=?, vysledek=COALESCE(?,vysledek), done=?, done_ts=?, done_user=?, upraveno=?, upravil=? WHERE id=?",
           (st, vys, 1 if st in ("hotovo", "zapsáno", "zrušeno") else 0, now() if st in ("hotovo", "zapsáno") else u.get("done_ts"),
            user if st in ("hotovo", "zapsáno") else u.get("done_user"), now(), user, uid))
        log(user, "ukol", u.get("karta") or "", 0, u.get("stav") or "", st, f"#{uid} {u.get('nazev') or ''}"[:200])
        ukoly_export()
        return h.send({"ok": True})
    if path == "/api/ukol/upravit":
        uid = int(d["id"])
        sets, args = [], []
        for k in ("nazev", "popis", "pro", "termin", "vysledek", "karta"):
            if k in d:
                if k == "pro" and d[k] not in UKOL_PRO:
                    continue
                sets.append(f"{k}=?")
                args.append(d[k])
        if "sloupce" in d:
            sets.append("sloupce=?")
            args.append(json.dumps(d["sloupce"], ensure_ascii=False))
        if sets:
            ex(f"UPDATE ukoly SET {', '.join(sets)}, upraveno=?, upravil=? WHERE id=?", (*args, now(), user, uid))
            ukoly_export()
        return h.send(ukol_detail(uid))
    if path == "/api/ukol/radek":
        r = q1("SELECT * FROM ukoly_radky WHERE id=?", (int(d["id"]),))
        if not r:
            return h.err("Řádek nenalezen")
        data = json.loads(r["data"] or "{}")
        data[d["k"]] = d.get("v", "")
        p_ = product_row(r["product"]) if r["product"] else None
        if p_:   # stav skladu v okamžiku zápisu – pozdější prodeje / naskladnění se pak dají odečíst
            data["_sklad"] = sum((p_.get(c) or 0) for c in ("st_p1", "st_p2", "st_unsorted"))
            data["_cas"] = now()
        ex("UPDATE ukoly_radky SET data=?, ts=?, user=? WHERE id=?", (json.dumps(data, ensure_ascii=False), now(), user, r["id"]))
        ex("UPDATE ukoly SET stav='rozpracovaný', upraveno=?, upravil=? WHERE id=? AND stav='otevřený'", (now(), user, r["ukol"]))
        ukoly_export()
        return h.send({"ok": True})
    if path == "/api/ukol/radek/novy":
        uid = int(d["ukol"])
        code = (d.get("product") or "").strip()
        n = (q1("SELECT MAX(poradi) m FROM ukoly_radky WHERE ukol=?", (uid,)) or {}).get("m")
        rid = ex("INSERT INTO ukoly_radky(ukol,poradi,product,data,ts,user) VALUES(?,?,?,?,?,?)",
                 (uid, (n or 0) + 1, code, json.dumps(d.get("data") or {}, ensure_ascii=False), now(), user))
        ukoly_export()
        return h.send({"ok": True, "id": rid})
    if path == "/api/ukol/radek/smazat":
        ex("DELETE FROM ukoly_radky WHERE id=?", (int(d["id"]),))
        ukoly_export()
        return h.send({"ok": True})
    return None



def fotky_fronta():
    """Úpravy fotek pro pomocníka (fotka.py zadá práci do /share/danapo_sklad/fotky/fronta)."""
    fr = os.path.join(SHARE, "fotky", "fronta")
    os.makedirs(fr, exist_ok=True)
    while True:
        try:
            for fn in sorted(os.listdir(fr)):
                if not fn.endswith(".json"):
                    continue
                p = os.path.join(fr, fn)
                try:
                    with open(p, encoding="utf-8") as f:
                        z = json.load(f)
                    out = os.path.abspath(z["out"])
                    if not out.startswith(os.path.abspath(os.path.join(SHARE, "fotky", "nahled")) + os.sep) or not out.lower().endswith((".jpg", ".jpeg")):
                        raise ValueError("výstup musí být .jpg ve /share/danapo_sklad/fotky/nahled")
                    import fotka_text
                    fotka_text.udelej(z["zdroj"], z["text"], out, z.get("pozice", "dole"))
                    os.remove(p)
                except Exception as e:  # noqa
                    with open(p[:-5] + ".chyba", "w", encoding="utf-8") as f:
                        f.write(str(e))
                    os.replace(p, p + ".chybna")
        except Exception as e:  # noqa
            print("Fronta fotek:", e)
        time.sleep(2)


# ---------------------------------------------------------------- rezervace a předobjednávky (bedna Objednávky)
CON.executescript("""
CREATE TABLE IF NOT EXISTS rezervace(id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, user TEXT, zakaznik TEXT, telefon TEXT,
  poznamka TEXT, termin TEXT, stav TEXT DEFAULT 'otevrena', konec_ts TEXT, konec_user TEXT, doklad TEXT);
CREATE TABLE IF NOT EXISTS rezervace_polozky(id INTEGER PRIMARY KEY AUTOINCREMENT, rez INTEGER, product TEXT, ks REAL,
  stav TEXT, odkud TEXT, sklad TEXT, nachystano INTEGER DEFAULT 0, ts TEXT, user TEXT);
""")
CON.commit()
REZ_BEDNA = "Objednávky"


def rez_detail(rid):
    r = q1("SELECT * FROM rezervace WHERE id=?", (rid,))
    if not r:
        return None
    r["polozky"] = q("SELECT * FROM rezervace_polozky WHERE rez=? ORDER BY id", (rid,))
    for it in r["polozky"]:
        p = product_row(it["product"]) or {}
        it["nazev"] = p.get("name") or ""
        it["variant"] = p.get("variant") or ""
        it["img"] = p.get("img") or ""
        if it["stav"] == "ceka":
            it["skladem"] = rez_volne(it["product"])
    return r


def rez_nezapsano(code):
    """Rezervované kusy, které Shoptet (a tím export) ještě nezná – aby se stejný kus nerezervoval dvakrát."""
    r = q1("SELECT COALESCE(SUM(CASE WHEN kind='rezervace' THEN qty ELSE -qty END),0) n FROM pending "
           "WHERE done=0 AND product=? AND kind IN ('rezervace','rezervace_zpet')", (code,))
    return float((r or {}).get("n") or 0)


def rez_volne(code):
    return max(0.0, mista_zbozi(code, 1, {})["skladem"] - rez_nezapsano(code))


def _rez_odecti(it, user):
    """Rezervovat kusy: odečíst ze skladu (aplikace i Shoptet přes feed). Vrací místo, odkud vzít."""
    code, ks = it["product"], float(it["ks"])
    m = mista_zbozi(code, ks, {})
    volne = max(0.0, m["skladem"] - rez_nezapsano(code))
    if volne < ks:
        raise ValueError(f"{code}: volných jen {fmt_ks(volne)} ks")
    plan = m["plan"][0]["box"] if m["plan"] else ((m["doma_mista"] or [{}])[0].get("box") or first_loc(m.get("loc_shoptet")) or "")
    p = product_row(code) or {}
    if plan.startswith("N-") and (p.get("st_unsorted") or 0) >= ks:
        sklad = SKLAD_NEZARAZENE
    elif (p.get("st_p1") or 0) >= ks or (p.get("st_p2") or 0) < ks:
        sklad = SKLAD_P1
    else:
        sklad = "Pozice 2"
    if q1("SELECT 1 FROM box_items WHERE box=? AND product=?", (plan, code)):
        add_qty(plan, code, -ks)
    hid = log(user, "rezervace", code, ks, plan, REZ_BEDNA, f"rezervace #{it['rez']}")
    ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,history_id,kind,src_box,dst_box) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
       (now(), user, code, ks, sklad, "", "", hid, "rezervace", plan, REZ_BEDNA))
    ex("UPDATE rezervace_polozky SET stav='rezervovano', odkud=?, sklad=?, ts=?, user=? WHERE id=?", (plan, sklad, now(), user, it["id"]))


def _rez_vrat(it, user, kam=None):
    """Vrátit rezervované kusy do skladu (zrušení / výdej přes objednávku v Shoptetu)."""
    code, ks = it["product"], float(it["ks"])
    kam = kam or it.get("odkud") or ""
    if kam and q1("SELECT 1 FROM boxes WHERE code=?", (kam,)):
        add_qty(kam, code, ks)
    hid = log(user, "rezervace_zpet", code, ks, REZ_BEDNA, kam, f"rezervace #{it['rez']}")
    ex("INSERT INTO pending(ts,user,product,qty,from_stock,to_stock,location,history_id,kind,src_box,dst_box) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
       (now(), user, code, ks, "", it.get("sklad") or SKLAD_P1, "", hid, "rezervace_zpet", REZ_BEDNA, kam))


def fmt_ks(x):
    return str(int(x)) if float(x).is_integer() else str(x)


REZ_FILTRY = {
    "nachystat": "r.stav='otevrena' AND EXISTS(SELECT 1 FROM rezervace_polozky i WHERE i.rez=r.id AND i.stav='rezervovano' AND i.nachystano=0)",
    "objednavky": "r.stav='otevrena' AND EXISTS(SELECT 1 FROM rezervace_polozky i WHERE i.rez=r.id AND i.nachystano=1)",
    "ceka": "r.stav='otevrena' AND EXISTS(SELECT 1 FROM rezervace_polozky i WHERE i.rez=r.id AND i.stav='ceka')",
    "hotove": "r.stav IN ('vydano','zruseno')",
}


def rez_get(h, path, qs):
    if path == "/api/rezervace":
        f = qs.get("f") or "nachystat"
        rows = q(f"SELECT r.* FROM rezervace r WHERE {REZ_FILTRY.get(f, REZ_FILTRY['nachystat'])} ORDER BY r.id DESC LIMIT 300")
        for r in rows:
            r["polozky"] = q("SELECT product, ks, stav, nachystano, odkud FROM rezervace_polozky WHERE rez=?", (r["id"],))
            for it in r["polozky"]:
                it["nazev"] = (product_row(it["product"]) or {}).get("name") or ""
        return h.send(rows)
    if path == "/api/rezervace/volne":
        return h.send({"volne": rez_volne((qs.get("code") or "").strip())})
    if path == "/api/rezervace/pocty":
        return h.send({k: q1(f"SELECT COUNT(*) n FROM rezervace r WHERE {w}")["n"] for k, w in REZ_FILTRY.items() if k != "hotove"})
    if path == "/api/rezervace/detail":
        r = rez_detail(int(qs.get("id") or 0))
        return h.send(r) if r else h.err("Rezervace nenalezena", 404)
    if path == "/api/rezervace/kod":   # otevřené rezervace daného zboží (karta, příjem)
        k = (qs.get("code") or "").strip()
        return h.send(q("SELECT r.id, r.zakaznik, i.ks, i.stav, i.product FROM rezervace r JOIN rezervace_polozky i ON i.rez=r.id "
                        "WHERE r.stav='otevrena' AND (i.product=? OR i.product LIKE ?)", (k, k.split("/")[0] + "/%")))
    return None


def rez_post(h, path, d, user):
    if path == "/api/rezervace/nova":
        zak = (d.get("zakaznik") or "").strip()
        pol = [x for x in (d.get("polozky") or []) if (x.get("product") or "").strip() and float(x.get("ks") or 0) > 0]
        if not zak:
            return h.err("Napiš jméno zákazníka")
        if not pol:
            return h.err("Přidej aspoň jednu položku")
        for x in pol:
            if not product_row(x["product"].strip()):
                return h.err(f"Zboží {x['product']} nenalezeno")
        rid = ex("INSERT INTO rezervace(ts,user,zakaznik,telefon,poznamka,termin,stav) VALUES(?,?,?,?,?,?,'otevrena')",
                 (now(), user, zak, d.get("telefon", ""), d.get("poznamka", ""), d.get("termin", "")))
        out = []
        for x in pol:
            iid = ex("INSERT INTO rezervace_polozky(rez,product,ks,stav,ts,user) VALUES(?,?,?,?,?,?)",
                     (rid, x["product"].strip(), float(x["ks"]), "ceka", now(), user))
            it = q1("SELECT * FROM rezervace_polozky WHERE id=?", (iid,))
            try:
                _rez_odecti(it, user)
                out.append(f"{it['product']}: rezervováno")
            except ValueError:
                out.append(f"{it['product']}: čeká na zboží")
        log(user, "rezervace", "", 0, "", "", f"#{rid} {zak}: " + "; ".join(out))
        return h.send({"ok": True, "id": rid, "vysledek": out})
    if path == "/api/rezervace/rezervovat":   # předobjednávka → zboží už je
        it = q1("SELECT * FROM rezervace_polozky WHERE id=?", (int(d["id"]),))
        if not it or it["stav"] != "ceka":
            return h.err("Položka nečeká na zboží")
        _rez_odecti(it, user)
        return h.send(rez_detail(it["rez"]))
    if path == "/api/rezervace/nachystano":
        it = q1("SELECT * FROM rezervace_polozky WHERE id=?", (int(d["id"]),))
        if not it or it["stav"] != "rezervovano":
            return h.err("Položka není rezervovaná")
        ex("UPDATE rezervace_polozky SET nachystano=?, ts=?, user=? WHERE id=?", (0 if d.get("zpet") else 1, now(), user, it["id"]))
        log(user, "rezervace_nachystano", it["product"], it["ks"], it["odkud"] or "", REZ_BEDNA, f"rezervace #{it['rez']}")
        return h.send(rez_detail(it["rez"]))
    if path == "/api/rezervace/upravit":
        rid = int(d["id"])
        for k in ("zakaznik", "telefon", "poznamka", "termin"):
            if k in d:
                ex(f"UPDATE rezervace SET {k}=? WHERE id=?", (d[k], rid))
        return h.send(rez_detail(rid))
    if path == "/api/rezervace/vydano":
        r = rez_detail(int(d["id"]))
        if not r or r["stav"] != "otevrena":
            return h.err("Rezervace není otevřená")
        doklad = d.get("doklad") or "vydej"
        for it in r["polozky"]:
            if it["stav"] == "rezervovano" and doklad == "objednavka":
                _rez_vrat(it, user)   # objednávka v Shoptetu odečte sama – vrátit, ať se neodečte dvakrát
            if it["stav"] == "ceka":
                ex("UPDATE rezervace_polozky SET stav='zruseno' WHERE id=?", (it["id"],))
        ex("UPDATE rezervace SET stav='vydano', konec_ts=?, konec_user=?, doklad=? WHERE id=?", (now(), user, doklad, r["id"]))
        log(user, "rezervace_vydano", "", 0, REZ_BEDNA, "", f"#{r['id']} {r['zakaznik']} ({doklad})")
        return h.send(rez_detail(r["id"]))
    if path == "/api/rezervace/zrusit":
        r = rez_detail(int(d["id"]))
        if not r or r["stav"] != "otevrena":
            return h.err("Rezervace není otevřená")
        for it in r["polozky"]:
            if it["stav"] == "rezervovano":
                _rez_vrat(it, user, (d.get("kam") or {}).get(str(it["id"])))
            ex("UPDATE rezervace_polozky SET stav='zruseno' WHERE id=?", (it["id"],))
        ex("UPDATE rezervace SET stav='zruseno', konec_ts=?, konec_user=? WHERE id=?", (now(), user, r["id"]))
        log(user, "rezervace_zrusena", "", 0, "", "", f"#{r['id']} {r['zakaznik']}")
        return h.send(rez_detail(r["id"]))
    return None



if __name__ == "__main__":
    threading.Thread(target=background, daemon=True).start()
    threading.Thread(target=feed_smycka, daemon=True).start()
    threading.Thread(target=ukoly_slozka, daemon=True).start()
    threading.Thread(target=fotobox_slozka_smycka, daemon=True).start()
    threading.Thread(target=fotky_fronta, daemon=True).start()
    try:   # rozměry zadané ve skladu dřív čekaly v seznamu „K zápisu“ – teď je zapíše pomocník
        for r_ in q("SELECT id, product, user FROM pending WHERE done=0 AND kind='rozmery'"):
            if rozmery_do_shoptetu(r_["product"], r_["user"] or "sklad"):
                ex("UPDATE pending SET done=1, done_ts=? WHERE id=?", (now(), r_["id"]))
    except Exception as e:  # noqa
        print("Rozměry do Shoptetu:", e)
    try:   # 0.20.8 posílal záruku denním importem, který ji neumí – vrátit do nočního úplného importu
        if not _meta("zaruka_znovu"):
            for r_ in q("SELECT MAX(id) AS id FROM pending WHERE kind='zaruka' AND done=1 AND feed_id IS NOT NULL GROUP BY product"):
                ex("UPDATE pending SET done=0, done_ts=NULL, feed_id=NULL, ts=? WHERE id=?", (now(), r_["id"]))
            _meta("zaruka_znovu", now())
    except Exception as e:  # noqa
        print("Záruka znovu:", e)
    ukoly_export()
    print(f"Sklad DANAPO běží na portu {PORT}, data: {DB_PATH}")
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
