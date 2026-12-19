# Sklad DANAPO

## Verze 0.1 – příjem a zařazení beden nezařazených
- **Příjem do bedny nezařazených:** založ bednu (kód N-001…) nebo naskenuj její štítek, pak skenuj zboží. Každý sken = +1 ks (lze nastavit víc).
- **Zařadit bednu na pozice:** naskenuj bednu nezařazených → seznam podle trasy s navrženým místem → naskenuj zboží → naskenuj cílovou bednu/polici. Při jiném místě než návrh se aplikace zeptá.
- **K zápisu do Shoptetu:** přesuny ze skladu „Bedny nezařazené“ na „Pozice 1“ s pozicí. Zapisuje je Claude nebo ručně, pak „Vše zapsáno“.
- **Historie:** každý zápis s možností vrátit.

Štítky: bedna `BX:kód`, police `PL:kód`, zboží svůj kód (nebo EAN).

## Nastavení
- `export_url` – CSV nebo XLSX export produktů ze Shoptetu (sloupce code, name, ean, weight, width, height, depth, stock:…, stockLocation:…).
- `orders_url` – XML export objednávek (ordersFeed.xml), stejný jako pro pohled „K vychystání“ v HA.
- `objem_mala_bedna`, `objem_velka_bedna` – vnitřní rozměry beden v cm (š x h x v).
