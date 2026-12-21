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
while [ ! -f "$STOP" ]; do
  for f in $DIR/pozadavky/*.json; do
    [ -e "$f" ] || continue
    id=$(basename "$f" .json)
    mv "$f" "$DIR/hotovo/$id.json" || continue
    typ=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1])).get('typ',''))" "$DIR/hotovo/$id.json")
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
      zapsat)
        PROMPT="$(cat "$HERE/pravidla_karet.md")

--- SCHVÁLENÉ ZMĚNY ---
$(cat "$DIR/hotovo/$id.json")

--- ÚKOL ---
Fáze ZAPSAT: zapiš přesně schválené změny podle pravidel „Fáze ZAPSAT“ a vrať POUZE výsledný JSON."
        timeout 600 claude -p "$PROMPT" --allowedTools "$ZAPIS" --output-format json 2>>$LOG \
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
