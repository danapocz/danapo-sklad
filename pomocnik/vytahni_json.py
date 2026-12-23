"""Z výstupu `claude -p --output-format json` vytáhne JSON objekt z odpovědi."""
import json, sys
raw = sys.stdin.read()
info = ""
try:
    d = json.loads(raw)
    text = d.get("result", "") or ""
    if d.get("is_error") or not text:
        info = f"claude skončil: {d.get('subtype', '?')}, tahů {d.get('num_turns', '?')}" + (" (chyba)" if d.get("is_error") else "")
except Exception:
    text = raw
    if not raw.strip():
        info = "claude nevrátil nic (spadl, vypršel čas 10–15 min, nebo je potřeba znovu přihlásit Claude Code)"
a, b = text.find("{"), text.rfind("}")
try:
    obj = json.loads(text[a:b + 1])
except Exception as e:  # noqa
    obj = {"chyba": f"pomocník nevrátil platný JSON ({e})" + (f" – {info}" if info else ""), "poznamky": (text or raw)[:800]}
print(json.dumps(obj, ensure_ascii=False))
