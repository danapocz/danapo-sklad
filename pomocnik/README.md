# Pomocník aplikace Sklad DANAPO

Běží v doplňku **Claude Code** v HA (používá předplatné a Shoptet připojený přes claude.ai).
Aplikace Sklad ukládá požadavky do `/share/danapo_sklad/pozadavky`, pomocník je zpracuje a výsledek uloží do `/share/danapo_sklad/vysledky`.

## Instalace (jednou, v terminálu Claude Code)
```
mkdir -p /share/danapo_sklad/pomocnik
cd /share/danapo_sklad/pomocnik
for f in pomocnik.sh vytahni_json.py pravidla_karet.md fotka.py nahraj_fotku.py; do
  curl -fsSL -o $f https://raw.githubusercontent.com/danapocz/danapo-sklad/main/pomocnik/$f
done
chmod +x pomocnik.sh
```

## Spuštění (po každém restartu HA / Claude Code)
```
rm -f /share/danapo_sklad/STOP
tmux new-window -d -n pomocnik 'bash /share/danapo_sklad/pomocnik/pomocnik.sh'
```

## Denní zápis
Schválené změny (typ „zapsat“) zapisuje pomocník najednou 1× denně od 18:00 modelem Sonnet. Hned je zapíše, když aplikace vytvoří `/share/danapo_sklad/ZAPSAT_TED` (tlačítko „⚡ Zapsat teď“). Hodinu a model lze změnit proměnnými ZAPIS_HODINA a ZAPIS_MODEL.

## Zastavení
```
touch /share/danapo_sklad/STOP
```

Log: `/share/danapo_sklad/pomocnik.log`

## Úkoly (od 0.18.0)
- Nové úkoly pro sklad: ulož JSON do `/share/danapo_sklad/ukoly_import/` (aplikace ho do 30 s načte a přesune do `hotove/`).
  Tvar: `{"ukoly":[{"ext_id":"jedinečné-id","nazev":"…","popis":"…","pro":"sklad|David|Claude","termin":"RRRR-MM-DD","karta":"47132",
  "sloupce":[{"k":"kod","n":"Typ"},{"k":"ks","n":"Skutečně ks","vypln":true}],"radky":[{"product":"47132/3","data":{"kod":"…"}}]}]}`
  (`vypln: true` = žluté pole, které vyplní sklad; `ext_id` brání zdvojení).
- Stav a vyplněná data všech neuzavřených úkolů: `/share/danapo_sklad/ukoly_export.json` (přepisuje se při každé změně).
- Úkol ve stavu `hotovo` = sklad vyplnil, Claude zapíše do Shoptetu a přepne na `zapsáno`:
  `curl -s -XPOST http://localhost:8099/api/ukol/stav -H 'Content-Type: application/json' -H 'X-Sklad-User: Claude' -d '{"id":ID,"stav":"zapsáno","vysledek":"co se zapsalo"}'`
