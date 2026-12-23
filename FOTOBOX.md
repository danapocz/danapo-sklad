# Fotobox → Sklad DANAPO

## Složka
Fotobox zapisuje do sdílené složky `fotobox` na Synology NAS (účet `fotobox` – zápis jen do této složky).
Home Assistant ve skladu ji má připojenou jako síťové sdílení → v aplikaci `/share/fotobox`
(lze změnit v konfiguraci doplňku: `fotobox_slozka`). Složka se NIKDY nezpřístupňuje do internetu.

## Pořadí zápisu
1. Nejdřív všechny fotky (`.jpg`/`.png`), pak 2. soubor s daty – nejlépe jako `název.tmp` a nakonec přejmenovat na `název.json`.
Aplikace čte jen `*.json`; soubory začínající `.` nebo `~` přeskočí. Zpracované soubory i fotky přesune do `hotovo/`,
nečitelné do `chyby/` (+ `.chyba.txt`).

## Data (JSON – jeden záznam nebo seznam)
```json
{
  "id": "FB-2026-12-28-0001",
  "kod": "73909/2",
  "hmotnost_kg": 0.42,
  "vyska_cm": 8,
  "sirka_cm": 12.5,
  "hloubka_cm": 4.2,
  "fotky": ["73909_2-01.jpg", "73909_2-02.jpg"],
  "cas": "2026-12-28T10:15:00"
}
```
- `id` – jedinečné číslo měření; stejné id se podruhé nezpracuje.
- `kod` – přesný kód varianty ze Shoptetu.
- výška = svisle na talíři, šířka = delší vodorovná strana, hloubka = kratší (aplikace případně prohodí).
- chybějící / `null` / `""` / `0` = beze změny (nic se nemaže).
- `fotky` – jen názvy souborů uložených vedle JSON, jen za měřenou variantu.
  Názvy musí být jedinečné pro každé měření – doporučený tvar `kód_s_podtržítkem-id_měření-01.jpg`, např. `73909_2-FB0001-01.jpg`.
  Pokud je fotka ve složce novější než soubor s daty (přepsalo ji další měření), aplikace měření odmítne do `chyby/`.
- Zpracované měření se archivuje do vlastní podsložky `hotovo/<čas>_<soubor>/` (JSON i jeho fotky) – nic se nepřepisuje.

## Schvalování
- Zkušební provoz (výchozí): nic nejde do nočního importu bez schválení v aplikaci (📷 Fotobox).
- Vždy ke schválení: rozměr nad 50 cm, hmotnost nad 15 kg, změna zhruba 8× a víc (i když byla hodnota 0).
- Fotky: vždy ke schválení s náhledem celé galerie; zatím se nic nenahrazuje a do Shoptetu nejdou (čeká se na veřejné úložiště kopií).
- 🌙 Noční import – náhled: přesně to, co v noci odejde.
