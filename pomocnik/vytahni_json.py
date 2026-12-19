"""Z výstupu `claude -p --output-format json` vytáhne JSON objekt z odpovědi."""
import json, sys
raw = sys.stdin.read()
try:
    text = json.loads(raw).get("result", "")
except Exception:
    text = raw
a, b = text.find("{"), text.rfind("}")
try:
    obj = json.loads(text[a:b + 1])
except Exception as e:  # noqa
    obj = {"chyba": f"pomocník nevrátil platný JSON ({e})", "poznamky": text[:800]}
print(json.dumps(obj, ensure_ascii=False))
