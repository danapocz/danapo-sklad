# Pomocník aplikace Sklad DANAPO

Běží v doplňku **Claude Code** v HA (používá předplatné a Shoptet připojený přes claude.ai).
Aplikace Sklad ukládá požadavky do `/share/danapo_sklad/pozadavky`, pomocník je zpracuje a výsledek uloží do `/share/danapo_sklad/vysledky`.

## Instalace (jednou, v terminálu Claude Code)
```
mkdir -p /share/danapo_sklad/pomocnik
cd /share/danapo_sklad/pomocnik
for f in pomocnik.sh vytahni_json.py pravidla_karet.md; do
  curl -fsSL -o $f https://raw.githubusercontent.com/danapocz/danapo-sklad/main/pomocnik/$f
done
chmod +x pomocnik.sh
```

## Spuštění (po každém restartu HA / Claude Code)
```
rm -f /share/danapo_sklad/STOP
tmux new-window -d -n pomocnik 'bash /share/danapo_sklad/pomocnik/pomocnik.sh'
```

## Zastavení
```
touch /share/danapo_sklad/STOP
```

Log: `/share/danapo_sklad/pomocnik.log`
