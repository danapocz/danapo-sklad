#!/bin/bash
# Pomocník aplikace Sklad DANAPO – běží v doplňku Claude Code (v okně tmuxu).
# Zpracovává požadavky z /share/danapo_sklad/pozadavky a výsledky ukládá do /share/danapo_sklad/vysledky.
# Spuštění:  tmux new-window -d -n pomocnik 'bash /share/danapo_sklad/pomocnik/pomocnik.sh'
# Zastavení: touch /share/danapo_sklad/STOP   (smaž ten soubor před dalším spuštěním)
DIR=/share/danapo_sklad
HERE="$(cd "$(dirname "$0")" && pwd)"
LOG=$DIR/pomocnik.log
STOP=$DIR/STOP
mkdir -p $DIR/pozadavky $DIR/vysledky $DIR/hotovo $DIR/fotky/nahled
echo "$(date '+%F %T') pomocník startuje" | tee -a $LOG
CTI="mcp__claude_ai_Shoptet__product_search,mcp__claude_ai_Shoptet__product_find_by_code,mcp__claude_ai_Shoptet__product_detail,mcp__claude_ai_Shoptet__categories_list,mcp__claude_ai_Shoptet__brands_list,mcp__claude_ai_Shoptet__products_by_category,WebSearch,WebFetch,Bash(python3 /share/danapo_sklad/pomocnik/fotka.py:*)"
ZAPIS="mcp__claude_ai_Shoptet__product_find_by_code,mcp__claude_ai_Shoptet__product_detail,mcp__claude_ai_Shoptet__product_update,mcp__claude_ai_Shoptet__variant_parameters_list,mcp__claude_ai_Shoptet__variant_parameter_create,mcp__claude_ai_Shoptet__variant_parameter_values_add,mcp__claude_ai_Shoptet__product_images_upload_link,mcp__claude_ai_Shoptet__product_images_add,mcp__claude_ai_Shoptet__job_status,mcp__claude_ai_Shoptet__job_result,Bash(python3 /share/danapo_sklad/pomocnik/fotka.py:*),Bash(python3 /share/danapo_sklad/pomocnik/nahraj_fotku.py:*)"
# Zápisy schválených změn (typ „zapsat“) se nedělají hned, ale najednou 1× denně v ZAPIS_HODINA
# (šetří limit účtu Claude) – nebo hned, když aplikace vytvoří soubor ZAPSAT_TED (tlačítko „Zapsat teď“).
ZAPIS_HODINA=${ZAPIS_HODINA:-18}
ZAPIS_MODEL=${ZAPIS_MODEL:-sonnet}
TED=$DIR/ZAPSAT_TED
zapsat_davku() {
  ids=()
  for f in $DIR/pozadavky/*.json; do
    [ -e "$f" ] || continue
    t=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1])).get('typ',''))" "$f")
    [ "$t" = "zapsat" ] || continue
    id=$(basename "$f" .json)
    mv "$f" "$DIR/hotovo/$id.json" && ids+=("$id")
  done
  [ ${#ids[@]} -gt 0 ] || return 0
  echo "$(date '+%F %T') zápis dávky: ${#ids[@]} karet (${ids[*]})" | tee -a $LOG
  POZ=$(python3 -c "
import json,sys
print(json.dumps([json.load(open(sys.argv[1]+'/'+i+'.json')) for i in sys.argv[2:]], ensure_ascii=False, indent=1))" "$DIR/hotovo" "${ids[@]}")
  PROMPT="$(cat "$HERE/pravidla_karet.md")

--- SCHVÁLENÉ ZMĚNY (více karet najednou) ---
$POZ

--- ÚKOL ---
Fáze ZAPSAT pro každou kartu v seznamu zvlášť: zapiš přesně schválené změny podle pravidel „Fáze ZAPSAT“. Chyba u jedné karty nesmí zastavit ostatní.
Na konci vrať POUZE jeden JSON objekt: {\"vysledky\": {\"<id požadavku>\": <výsledný JSON té karty podle pravidel>, …}} – pro každé id ze seznamu."
  lim=$(( 300 * ${#ids[@]} )); [ $lim -gt 3600 ] && lim=3600
  timeout $lim claude -p "$PROMPT" --model "$ZAPIS_MODEL" --allowedTools "$ZAPIS" --output-format json 2>>$LOG \
    | python3 "$HERE/vytahni_json.py" > "$DIR/vysledky/davka.tmp"
  python3 - "$DIR/vysledky" "${ids[@]}" <<'PY'
import json, os, sys
d, ids = sys.argv[1], sys.argv[2:]
try:
    o = json.load(open(os.path.join(d, "davka.tmp")))
except Exception as e:
    o = {"chyba": f"dávka nevrátila výsledek ({e})"}
v = o.get("vysledky") if isinstance(o.get("vysledky"), dict) else {}
for i in ids:
    r = v.get(i) or {"ok": False, "chyba": o.get("chyba") or "pomocník k této kartě nevrátil výsledek", "poznamky": o.get("poznamky", "")}
    with open(os.path.join(d, i + ".tmp"), "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False)
    os.replace(os.path.join(d, i + ".tmp"), os.path.join(d, i + ".json"))
PY
  rm -f "$DIR/vysledky/davka.tmp"
  echo "$(date '+%F %T') zápis dávky hotov" | tee -a $LOG
}
while [ ! -f "$STOP" ]; do
  # 1× denně (v ZAPIS_HODINA, jen jednou za den) nebo na tlačítko z aplikace
  if [ -f "$TED" ] || { [ "$(date +%H)" -ge "$ZAPIS_HODINA" ] && [ "$(cat $DIR/zapis_den 2>/dev/null)" != "$(date +%F)" ]; }; then
    rm -f "$TED"
    [ "$(date +%H)" -ge "$ZAPIS_HODINA" ] && date +%F > $DIR/zapis_den
    zapsat_davku
  fi
  for f in $DIR/pozadavky/*.json; do
    [ -e "$f" ] || continue
    typ=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1])).get('typ',''))" "$f")
    [ "$typ" = "zapsat" ] && continue   # čeká na denní dávku
    id=$(basename "$f" .json)
    mv "$f" "$DIR/hotovo/$id.json" || continue
    echo "$(date '+%F %T') $id – $typ" | tee -a $LOG
    case "$typ" in
      dohledat)
        PROMPT="$(cat "$HERE/pravidla_karet.md")

--- POŽADAVEK Z APLIKACE ---
$(cat "$DIR/hotovo/$id.json")

--- ÚKOL ---
Fáze DOHLEDAT: nic nezakládej ani neměň, jen hledej. Na konci vrať POUZE jeden JSON objekt podle schématu „Výstup DOHLEDAT“."
        timeout 900 claude -p "$PROMPT" --allowedTools "$CTI" --output-format json 2>>$LOG \
          | python3 "$HERE/vytahni_json.py" > "$DIR/vysledky/$id.tmp" && mv "$DIR/vysledky/$id.tmp" "$DIR/vysledky/$id.json"
        ;;
      upravit)
        PROMPT="$(cat "$HERE/pravidla_karet.md")

--- POŽADAVEK Z APLIKACE ---
$(cat "$DIR/hotovo/$id.json")

--- ÚKOL ---
Fáze UPRAVIT: nic neměň, jen připrav návrh. Na konci vrať POUZE jeden JSON objekt podle schématu „Výstup UPRAVIT“."
        timeout 900 claude -p "$PROMPT" --allowedTools "$CTI" --output-format json 2>>$LOG \
          | python3 "$HERE/vytahni_json.py" > "$DIR/vysledky/$id.tmp" && mv "$DIR/vysledky/$id.tmp" "$DIR/vysledky/$id.json"
        ;;
      *)
        echo "{\"chyba\": \"neznámý typ požadavku: $typ\"}" > "$DIR/vysledky/$id.json" ;;
    esac
    echo "$(date '+%F %T') $id hotovo" | tee -a $LOG
  done
  sleep 5
done
echo "$(date '+%F %T') pomocník zastaven (STOP)" | tee -a $LOG
