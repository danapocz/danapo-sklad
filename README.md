# Sklad DANAPO – doplněk pro Home Assistant

Skladový systém pro danapo.cz: bedny, police, příjem zboží do beden nezařazených a jejich zařazení na pozice.

## Instalace
1. HA → Nastavení → Doplňky → Obchod s doplňky → ⋮ → Repozitáře → vložit `https://github.com/danapocz/danapo-sklad`
2. Najít „Sklad DANAPO“ → Instalovat → Spustit → zapnout „Zobrazit v postranním panelu“.
3. V záložce Konfigurace lze vyplnit `export_url` (adresa CSV exportu produktů ze Shoptetu) – data se pak načítají samy každou hodinu.

Data jsou v databázi doplňku (zálohuje se se zálohou HA) a každý den navíc v `/share/danapo_sklad/zalohy`.
