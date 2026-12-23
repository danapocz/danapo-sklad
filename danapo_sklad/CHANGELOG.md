## 0.20.9
- Záruka se zapisuje nočním úplným importem („Sklad vazby“ – zaškrtnout Záruka), ne přes den (Shoptet ji v aktualizaci nenabízí). Karta jen se změnou záruky se pošle se svými současnými vazbami, takže se nic nezmění. V „K zápisu“ je na kartě 🌙 V noci.

## 0.23.1
- Fotobox: každé měření má vlastní kopii fotek (podle id) a vlastní archivní podsložku hotovo/<čas>_<soubor>/ – opakované měření se stejnými názvy fotek nic nepřepíše.
- Fotka novější než soubor s daty (přepsaná dalším měřením) → měření do chyby/.
- Náhled galerie ukazuje i čekající fotky z jiných měření téže karty (žlutě).

## 0.23.0 – fotobox (zkušební provoz)
- Příjem měření z fotoboxu ze složky (výchozí /share/fotobox, NAS): id, kód varianty, hmotnost, rozměry, názvy fotek. Popis v FOTOBOX.md.
- Menu 📷 Fotobox: měření ke schválení, fotky ke schválení (náhled výsledné galerie – nic se nenahrazuje), chyby, vše.
- 🌙 Noční import – náhled: co přesně v noci odejde (i XML).
- Zkušební provoz: vše jen po schválení. Podezřelé hodnoty (nad 50 cm, nad 15 kg, změna ~8× a víc) vždy ke schválení.
- Fotky se zatím do Shoptetu neposílají (čeká se na úložiště kopií schválených fotek).

## 0.22.5
- Rámeček: varianta bez nastaveného stavu na kartě s oběma příznaky = použité, pokud v názvu varianty není „nov…“ (pak nové). Po nastavení stavu v aplikaci platí ten.
- Kód zkrácen kvůli limitu pole Záhlaví (8 192 znaků).

## 0.22.4
- Rámeček: karta s oběma příznaky a bez stavů variant ukáže „NOVÉ I POUŽITÉ“ (dřív nic).

## 0.22.3
- Kód rámečku: spouští se až po načtení celé stránky (příznaky se v šabloně doplňují později). Na shopu už vložen a ověřen.

## 0.22.2
- Kód rámečku zkrácen na ~1 700 znaků a vkládá se do Záhlaví (zápatí je plné, limit pole 8 192 znaků).

## 0.22.1
- Kód rámečku pro Shoptet zkrácen na ~2 200 znaků (pole HTML kódu má limit 10 000).

## 0.22.0 – stav zboží u variant a rámeček na shopu
- Stav zboží se nastavuje u každé varianty zvlášť (5 stavů, nově „nové – dlouho skladované“).
- Příznaky karty podle variant: jen nové → Nové, jen použité → Použité, smíšené → oba.
- Rámeček u ceny na shopu podle vybrané varianty; texty, nadpisy a barvy v Nastavení → Stav zboží na shopu; kód pro Shoptet (vložit jednou do HTML kódu – zápatí).
- Varianty bez nastaveného stavu se na shopu řídí příznakem karty.

## 0.21.1
- Stav zboží se do Shoptetu nezapisuje (pole existuje jen u bazarových produktů) – změna stavu v aplikaci nastaví jen příznak Nové / Použité, žádný ruční řádek.

## 0.21.0 – méně práce pro pomocníka (šetří limit Clauda)
- Dostupnost (skladem / při vyprodání) jde denním aktualizačním importem (v Shoptetu zaškrtnout „Dostupnost“ v importu Sklad aplikace).
- EAN, váha, rozměry, kód výrobce, MPN a stav zboží (použité / rozbalené) jdou nočním úplným importem (v Shoptetu zaškrtnout EAN, Hmotnost, Rozměry, Kód výrobce, Číslo dílu (MPN), Stav zboží v importu Sklad vazby). Rozměry ze skladu taky.
- Stav „nové“ (bez stavu) dál ručně v adminu; DPH ručně v adminu.
- Pomocník zapisuje schválené změny najednou 1× denně v 18:00 levnějším modelem (Sonnet); tlačítko „⚡ Zapsat teď“ v K zápisu → Pomocník.

## 0.20.12
- K zápisu → Pomocník: u nepovedeného zápisu tlačítka „↻ Zkusit znovu“ (pošle stejnou změnu pomocníkovi) a „✔ Vyřízeno“ (řádek zmizí, když je na shopu vše správně).

## 0.20.11
- Oprava: záruka zadaná ve verzi 0.20.8 odešla denním importem, který ji neumí zapsat, a aplikace ji brala jako hotovou. Po aktualizaci se taková záruka vrátí do čekajících a odejde nočním úplným importem.

## 0.20.10
- Oprava: podobné/související na karty s variantami (např. 62878) se do nočního importu posílaly jako 62878 a Shoptet je ignoroval. Teď jde kód první varianty (62878/1) a kontrola zápisu porovnává správně.

## 0.20.8
- Karta: Záruka (nabídka 1 rok / 2 roky / 3 roky / 6 měsíců / bez záruky, nová karta 1 rok) a Nákupní cena – zapisují se automatickým přenosem přes den (v importu „Sklad aplikace“ musí být zaškrtnuté Záruka a Nákupní cena).
- Viditelnost jde měnit (Viditelný / Skrytý / Viditelný, nelze koupit / Jen přes odkaz / Jen na pokladně) – zapisuje pomocník.
- Když export obsahuje sloupce warranty a purchasePrice, aplikace je načte a zápis ověří.

## 0.20.7
- „K zápisu do Shoptetu“ rozdělené na karty podle toho, kdy a jak se co zapíše: ☀ Přes den (xx:24), 🌙 V noci (úplný import ~3:00), 🤖 Pomocník (do pár minut, i chyby), ✋ Ručně v adminu. U každé karty krátké vysvětlení.

## 0.20.6
- Zařadit bednu: štítek bedny se pozná i jako „3“, „Bedna 3“, „N-3“ (stejně jako v příjmu).

## 0.20.5
- Související / podobné: při psaní názvu (stačí části slov, např. „potenc tesla“) aplikace nabízí odpovídající karty s fotkou a počtem kusů; klik nebo Enter přidá. Kód nebo sken funguje dál.

## 0.20.4
- Karta: fotky nahrané v aplikaci se po založení karty na shopu už neukazují vedle fotek ze Shoptetu (byly tam dvakrát).

## 0.20.3
- Načítání velkého exportu (XLSX, každou hodinu) běží v samostatném procesu – aplikace během něj už nezpomaluje.

## 0.20.2
- Rezervace k nachystání se ukazují nahoře ve Vychystávání (všechny režimy) a jako upozornění na úvodní stránce.

## 0.20.1
- Rozměry a váha zadané ve skladu (zařazení, příjem) se samy zapíšou do Shoptetu přes pomocníka. Dřív zůstávaly v seznamu „K zápisu“; ty čekající se po aktualizaci pošlou také.

## 0.20.0
- Nová karta **🛒 Rezervace** (rezervace a předobjednávky pro zákazníky, bedna Objednávky): záložky K nachystání / V bedně Objednávky / Čeká na zboží / Vydané–zrušené, počet k nachystání v menu.
- Nová rezervace z menu nebo z karty („🛒 Rezervovat pro zákazníka“): zákazník, telefon, poznámka, termín (nepovinný), zboží skenem. Co je volné, se hned odečte ze skladu (aplikace + Shoptet přes automatický přenos); co není, čeká jako předobjednávka.
- Nachystání: aplikace řekne, odkud vzít; sken kusu = „v bedně Objednávky“.
- Vydáno zákazníkovi / Vydáno – zakládám objednávku v Shoptetu (kusy se vrátí, odečte je objednávka) / Zrušit (kusy se vrátí na původní místo).
- Při naskladnění a příjmu aplikace ohlásí, když na zboží čeká zákazník; karta ukazuje své rezervace.

## 0.19.8
- Karta: Dostupnost (skladem) a Dostupnost při vyprodání (Skladem / Vyprodáno / Momentálně nedostupné / Objednáno / Na dotaz). Nová karta má výchozí Skladem / Vyprodáno. Změnu zapíše pomocník do všech variant karty.
- Pokud export obsahuje sloupce dostupnosti, aplikace je načte.

## 0.19.7
- Oprava související/podobné: karty s variantami (např. 62878) nemají v Shoptetu vlastní kód, import je přeskakoval. Teď se posílá kód první varianty (62878/1); ověření porovnává podle karet.

## 0.19.6
- „Načíst teď z exportu“: když už načítání běží na pozadí, aplikace to napíše (dřív ukázala „Načteno – řádků.“).

## 0.19.5
- Nová karta: celý popis od Clauda se uloží i do aplikace (dřív se na kartě neukázal, dokud ho nepřinesl export).
- Nová karta: Claude při dohledání navrhne i související a podobné produkty; ve formuláři nové karty jdou upravit a po založení na shopu se zapíšou nočním importem.

## 0.19.4
- Fotky se při nahrání zmenší na obvyklou velikost (delší strana 1600 px, JPEG, otočení podle telefonu) – už v prohlížeči, takže i nahrání je rychlé. Starší velké fotky se zmenší při prvním zobrazení.
- Pořadí fotek: pod náhledem ◀ ▶ posun a ★ „dát jako hlavní“.

## 0.19.3
- Karta: fotky jdou přidat i u karty, která čeká na založení na shopu (klik na 📷 v místě fotky nebo tlačítko „📷 Přidat fotky“). Na mobilu jde vybrat fotku z galerie i foťák.

## 0.19.2
- Oprava: kódy nových karet zase z řady 100001… (starý kód 943695 ze Shoptetu řadu posunul na 943696). Obsazená čísla se přeskočí.

## 0.19.1
- Velké štítky na šířku: u tiskárny volba Orientace (na výšku / na šířku / na šířku otočeně), jde změnit i u přidané tiskárny.
- Štítky beden a polic: v detailu bedny „🖨 Štítek bedny“, v regálu „🖨 Štítky celého regálu“. Čárový kód BX:… / PL:…, velký kód místa a popis (Sklad B · 1. patro · regál 5 · police C · bedna 4).
- Velký štítek se celý kreslí jako obrázek (vlastní Code 128) – stejný vzhled na EPL i ZPL tiskárnách.

## 0.19.0
- Velké štítky (např. 10×15 cm na krabice): čárový kód, velké číslo kódu a vlastní text s diakritikou. Na kartě tlačítko „🖨 Velký štítek“, v Nastavení se pro každé zařízení vybere tiskárna na malé i velké štítky.
- Tiskárny sdílené z Windows (Služba tisku LPD, např. Zebra LP 2844 na USB) a jazyk EPL.

## 0.18.9
- Úpravu fotek (kopie s textem) dělá přímo doplněk Sklad DANAPO – má v sobě knihovnu Pillow a písmo. Pomocník (fotka.py) jen zadá práci do /share/danapo_sklad/fotky/fronta a počká na výsledek; nic se v Claude Code neinstaluje.
- Výstup fotky jen do /share/danapo_sklad/fotky/nahled (.jpg).

## 0.18.8
- Claude na kartě umí fotky: na požádání udělá kopii fotky s textem (např. „ILUSTRAČNÍ FOTO / cena za 1 ks“), v návrhu ukáže náhled ke schválení a po schválení ji nahraje na kartu jako další fotku (původní zůstane). Pomocník: nový skript fotka.py + písmo, povolený zápis fotek.

## 0.18.7
- Karta: změna „Stav zboží“ nastaví v Shoptetu i příznak – „nové…“ → Nové (custom1), „použité…“ → Použité (custom2); ostatní příznaky zůstanou. Zapisuje pomocník přes Shoptet MCP.

## 0.18.6
- Oprava chyby „unsupported operand type(s) for -: str and float“ při Nahrát teď (čísla z dat se převádějí bezpečně).

## 0.18.5
- Rychlost: načítání exportu (XLSX s popisy) už neblokuje aplikaci – databáze se zamyká jen po dávkách; nikdy dvě načítání najednou, automaticky nejvýš 1× za 10 min (ruční vždy). Do protokolu se píše, jak dlouho stažení a načtení trvalo.

## 0.18.4
- Přenos: když si Shoptet soubor nestáhl (nic se nezměnilo), položky se samy pošlou znovu – žádné „⚠ nezapsal“.
- Feed obsahuje čas vytvoření (Shoptet jinak stejný obsah přeskočí).

## 0.18.3
- Časy přenosu podle nabídky Shoptetu: 8:24–19:24 (7:24 Shoptet nenabízí). Starý výchozí seznam se přepne sám.

## 0.18.2
- Úkol: zaškrtávátko „Skrýt vyplněné řádky“ (sken kódu skrytý řádek zase ukáže).
- Ke každému vyplněnému řádku se uloží stav skladu v okamžiku zápisu („sklad při zápisu 14 ks · 2. 1.“) – pozdější prodeje a naskladnění se při zpracování odečtou a nevypadají jako chyba počtu.

## 0.18.1
- PC: široká tabulka (např. v úkolu) už neroztáhne stránku – posouvá se jen tabulka.

## 0.18.0
- Nová karta **📋 Úkoly** (náhrada Excelu „Úkoly sklad“): záložky Ve skladu (pro kohokoli) / Pro Davida / Pro Clauda / Hotové, počet otevřených úkolů v menu.
- Úkol: název, popis/návod, pro koho, termín, karta; tabulka zboží se žlutými poli k vyplnění (ukládají se samy), poznámka/výsledek, tlačítka Hotovo / Nesedí to – dotaz na Davida / Zapsáno / Vrátit / Zrušit. Na mobilu se řádky zobrazí jako kartičky.
- Sken v úkolu skočí na řádek se zbožím (nebo ho nabídne přidat).
- Nový úkol z menu i z karty produktu („➕ Úkol k této kartě“); na kartě se ukazují její otevřené úkoly.
- Import úkolů od Clauda: Nastavení → Úkoly – import (JSON), nebo složka /share/danapo_sklad/ukoly_import/; export stavu do /share/danapo_sklad/ukoly_export.json.

## 0.17.8
- Příjem do bedny: štítek bedny se pozná i jako „15“, „Bedna 15“, „N-15“ nebo „N-015“ (dřív se číslo 15 bralo jako kód zboží a příjem nereagoval). Když bedna v aplikaci ještě není, nabídne její založení. Číslo bedny jde i napsat ručně.

## 0.17.7
- Karta: požadavky na Clauda jsou sbalené pod oknem „Odeslat Claudovi“ – každý jeden řádek se stavem (zpracovává / čeká na schválení / vyřízeno), otevře se kliknutím.
- Oprava: návrh, ze kterého se schválily jen ceny nebo související/podobné produkty, zůstával otevřený jako neschválený – teď se označí jako vyřízený.

## 0.17.6
- Karta: přehlednější hlavička na PC – vlevo jedna velká fotka a pod ní malé náhledy (klik přepne), vpravo údaje; název se zalamuje a neuřízne; viditelnost slovem (Viditelný / Skrytý). Na mobilu vše pod sebou.

## 0.17.5
- Oprava: automatický přenos běží ve vlastním vlákně (dřív ho mohlo zdržet dlouhé načítání exportu a přenos se vynechal); nahrává se 2–20 min před časem Shoptetu.

## 0.17.4
- Karta: hotové požadavky Clauda a zápisy jsou sbalené pod „Dřívější požadavky a zápisy“, vidět je jen rozpracovaný návrh.

## 0.17.3
- Feed vazeb nikdy není prázdný (Shoptet prázdný feed nevaliduje) – bez změn obsahuje jeden produkt s vazbami přesně podle exportu.

## 0.17.2
- Karta: celý popis produktu – načte se z exportu, upravuje se přímo v textu (tučně, nadpisy, seznamy) nebo jako HTML; uložením se zapíše do Shoptetu přes pomocníka.

## 0.17.1
- Úpravy z aplikace, které ještě nejsou v Shoptetu, mají přednost před hodinovým exportem – na kartě se neukáže starý text.

## 0.17.0
- Související a podobné produkty: načítají se z exportu (šablona 43), na kartě je vidíš s fotkou a přidáváš/odebíráš kódem. Claude je navrhuje v návrhu karty.
- Zápis vazeb do Shoptetu druhým automatickým importem (úplný, 1× denně v noci, soubor sklad_vazby.xml v Gistu). Po načtení exportu se ověří a odškrtnou.

## 0.16.1
- Karta: úpravy přímo na místě – klikneš na údaj (název, cena, EAN, rozměry, popis…, i ceny a EAN variant v tabulce), přepíšeš, dole lišta „💾 Uložit změny“ uloží vše najednou. Při odchodu z karty s neuloženými změnami se aplikace zeptá.

## 0.16.0
- Návrh Clauda obsahuje všechny varianty (popisek, pořadí, EAN, kód výrobce, rozměry, váha, cena) a případný nový parametr variant – vše se schvaluje v aplikaci a zapíše bez ručního zásahu.
- Ceny: zapisují se automatickým přenosem (feed, PRICE_VAT) – ze schváleného návrhu i z ruční úpravy ceny v aplikaci. V Shoptetu je třeba zaškrtnout „Cena“ v položkách aktualizace.
- Ruční úprava karty v aplikaci (název, krátký popis, EAN, váha, rozměry) se zapíše do Shoptetu automaticky přes pomocníka.

## 0.15.2
- Tisk štítku celé karty (kód bez lomítka, např. 62884) na kartě s variantami. Sken takového kódu otevře kartu.

## 0.15.1
- Karta: náhled fotky u každé varianty (v tabulce variant i v hromadné tabulce), kliknutím zvětšení.

## 0.15.0
- Karta: „🤖 Claude – kontrola a úprava karty“. Zadání odešle pomocníkovi, ten vrátí návrh (název, krátký popis, popis, EAN, kód výrobce, rozměry, váha, meta), David porovná, upraví a schválí; schválené pole zapíše pomocník do Shoptetu (MCP). Cena a kategorie jen jako návrh.
- Pomocník: nové typy požadavků „upravit“ a „zapsat“.

## 0.14.6
- Čas aplikace vždy v českém pásmu (HA předával UTC, časy byly o hodinu pozadu).

## 0.14.5
- Oprava: ověření zápisu porovnává počty po skladech (dřív jen součet, takže přesun mezi sklady se mylně označil jako zapsaný). Chybně odškrtnuté řádky se vrátí do „K zápisu“.

## 0.14.4
- Feed: SHOPITEM má atribut id (Shoptet ho vyžaduje).

## 0.14.3
- Časy přenosu podle Shoptetu (xx:24, 7:24–19:24). Ruční „Nahrát teď“ míří na nejbližší čas Shoptetu a znovu zahrne dosud neověřené položky.

## 0.14.2
- Oprava: Opravit pozici / hromadná změna z pozice skladu Pozice 2 (např. „udělat“) se zapisovala jako z Pozice 1. Opraveny i dříve zadané přesuny.

## 0.14.1
- Boční tlačítko myši / zpět v prohlížeči vrací o krok v aplikaci.
- Karta: zobrazí i sklady s 0 ks, které mají zapsanou pozici (např. P1 0 (A-1-E-9)).
- Opravit pozici: v „Kam“ lze kliknutím vybrat známou pozici (zapsané pozice, bedny, návrhy) nebo napsat novou.

## 0.14.0
- Automatický zápis přesunů, pozic, naskladnění a ⚠ KONTROLA do Shoptetu: aplikace nahrává XML feed do tajného GitHub Gistu, Shoptet si ho stahuje automatickým importem (aktualizace „Množství a pozice na skladě“). Po dalším exportu aplikace zápis ověří a řádky sama odškrtne; nesedí-li, označí je k ruční kontrole.
- Položky s čerstvou objednávkou se odkládají na další přenos.
- Nastavení: github_token, feed_auto (zapnout až po vyzkoušení), feed_casy.

## 0.13.0
- Poznámka pro balení u zboží (karta produktu, i pro všechny varianty naráz). Ve vychystávání se ukáže žlutě s ⚠️.
- Do Shoptetu se k pozici zapíše výstraha „⚠ KONTROLA – pozice“ (při načtení ze Shoptetu se zase odstraní).

## 0.12.0
- Karta produktu: „Pozice a štítky – hromadně“ – zaškrtnout varianty (nebo vše), přesunout všechny jejich kusy na novou pozici jedním krokem (i zboží bez pozice / se špatnou pozicí), vytisknout štítky vybraných (1 ks každé nebo podle počtu kusů).
- Oprava: start na nové databázi (tabulka tiskáren).

## 0.11.1
- Tiskárny mají druh (zboží / bedny); štítky zboží jen na tiskárny pro zboží.
- Nastavení: „Toto zařízení tiskne na…“ – výchozí tiskárna pro každé zařízení, pak se už neptá.

## 0.11.0
- Tisk štítků na Zebry po síti (ZPL, port 9100): štítek 40×20 mm s čárovým kódem a velkým číslem kódu.
- Nastavení → Tiskárny (název, IP, 203/300 dpi, rozměr štítku, zkušební štítek).
- Karta produktu: Tisk štítku (počet kusů); po naskladnění a po uložení nové karty tlačítko pro tisk.

## 0.10.3
- K zápisu do Shoptetu: tlačítko ✔ u každého řádku (označit jako zapsaný jen jeden).

## 0.10.2
- Stornované položky v objednávce (stav položky „Stornována“) se nechystají.

## 0.10.1
- Vychystané položky se párují podle kódu zboží (ne podle pořadí) – po úpravě objednávky (výměna varianty) se nepřenesou na jinou položku.
- Vynulování skladu platí i po odebrání položky z objednávky.

## 0.10.0
- Vychystávání: „📍 Je jinde“ (vše je tam → přesun všech kusů + zápis pozice; jen tenhle kus → volitelně úkol přepočítat) a „❌ Není“ (vyprodáno jinak → po stornu vynulovat sklad v Shoptetu, aby se kus nevrátil).
- Karta produktu: „📍 Opravit pozici“ (odkud, kam, kolik, úkol přepočítat).
- Úkoly na úvodní stránce (zatím přepočty).

## 0.9.5
- Vychystávání: kód položky je odkaz na kartu (místo zvláštního odkazu „karta“).

## 0.9.4
- Vychystávání: zboží bez pozice ukazuje skutečný počet (Shoptet + kusy odečtené objednávkami), „bez zapsané pozice“ místo „nic“ a nápovědu, kde hledat.

## 0.9.3
- Vychystávání: odkaz 📄 karta u každé položky (oprava počtů/pozice, zpět se vrátíš).
- „skladem X → zbyde Y“ (po vychystání všech otevřených objednávek; upozorní na stejné zboží v jiné objednávce).
- Nová záložka 🏠 Sklad A (doma): objednávky s položkami z domova, pozice, tlačítka Vzato / Vyrobeno / Sehnáno; položky ze skladu B pro přehled.

## 0.9.2
- Odkaz do adminu otevírá kartu podle GUID (dřív podle kódu → mohla se otevřít jiná karta).
- Šipka zpět vrací na předchozí obrazovku (i hledání s výsledky), ne na úvod.
- Stránka Zboží má jen jedno pole; Enter s kódem/EAN rovnou otevře kartu.

## 0.9.1
- Horní pole: když napsaný text není kód ani bedna, otevře se hledání (jeden výsledek → rovnou karta).

## 0.9.0
- Jednotná karta produktu (prohlížení, úprava, nový produkt): fotky, stav, identifikace (výrobce, kód značky, MPN, EAN), cena + DPH, kategorie, varianty, logistika, sklad + naskladnění, popis, čekající zápisy.
- Nový produkt: kód z řady aplikace od 100001 (varianty /1, /2…), fotky z mobilu/PC, naskladnění rovnou do bedny, „Dohledat za mě“ přes pomocníka v Claude Code (žlutě návrhy, upozornění na existující kartu).
- Úpravy existujících karet se ukládají a čekají na zápis do Shoptetu.
- Import: cena, DPH, kód značky, MPN, viditelnost, kategorie, všechny fotky.
- Složka pomocnik/ – skript pro Claude Code.

## 0.8.0
- Nová karta 🔎 Zboží: hledání podle názvu, kódu, EAN, varianty, výrobce (víc slov, bez diakritiky), karta zboží se všemi variantami, stavem, pozicemi, odkazem do adminu.
- Naskladnění existujícího zboží (počet + místo s návrhy) → hned v aplikaci, do Shoptetu přes „K zápisu“ (správný sklad a pozice, u beden „Bedna 15“).
- Pozice „udělat“ se nehlásí jako chybná.

## 0.7.7
- Vychystávání: pozice „udělat“ = 🔧 vyrobit (David); pozice doma A-… bez kusů a nic ve skladu B = 🛒 sehnat (David). Obojí patří do „Celé z domova“.

## 0.7.6
- Vychystávání: u položky bez pozice se ukáže celý stav ze Shoptetu (Pozice 1/2, bedny nezařazené, kusy a pozice).

## 0.7.5
- Doma = jakákoli pozice „A-…“ (A-stul, A-11-E-3(K)); výjimka staré „A-alza“ = sklad B.
- Vychystání zboží bez pozice z místa, kde se našlo → zápis pozice do Shoptetu (Pozice 1) v „K zápisu do Shoptetu“.

## 0.7.4
- Oprava: změny z 0.7.3 se do verze nedostaly (pozice A-… doma, bez skákání na začátek).

## 0.7.3
- Pozice „A-číslo…“ (i nestandardní, např. A-11-E-3(K)) = doma.
- Po potvrzení „Vzato“ stránka zůstane na stejném místě (neskáče na začátek).

## 0.7.2
- Vzaté položky a nachystané objednávky zešednou a zůstávají vidět, dokud se v Shoptetu nezmění stav.
- Nezaplacené objednávky (mimo dobírku) se zobrazují i hromadně, s označením NEZAPLACENO.

## 0.7.1
- Vychystávání: objednávky, které jdou celé z domova (pozice A), jsou ve sbalené sekci „Celé z domova“.

## 0.7.0
- Vychystávání (testovací režim): objednávky ze Shoptetu (stavy Nevyřízená, Vyřizuje se, Převodem) každé 2 min; po objednávkách i hromadně po trase.
- Návrh, odkud vzít: bedna, která se vyprázdní, pak nejmenší zásoba, další kusy jinde, „doma“ (pozice A).
- Vzato z jiného skladu (bedny nezařazené / Pozice 2) → oprava odpisu v „K zápisu do Shoptetu“.
- Nové nastavení orders_url.

## 0.6.3
- Oprava: bedny založené první verzí („import Shoptet“) neměly velikost → zaplnění null, šuplíky brané jako police.
- Ladicí přehled /api/debug.

## 0.6.2
- Mapa: zaplnění v % u každé bedny, šuplíku i police (odhad); regál na plánku ukazuje průměrné zaplnění.
- Oprava: starší bedny ze Shoptetu bez velikosti (nešlo spočítat zaplnění), šuplíky dříve brané jako police.

## 0.6.1
- Přidán uživatel Bob.

## 0.6.0
- Výběr uživatele při otevření Skladu (bez hesla), zapamatuje se na zařízení, po 2 h nečinnosti se zeptá znovu; „změnit“ v záhlaví.
- Historie ukládá jméno uživatele skladu i účet HA.
- Nastavení: přidání a odebrání uživatelů.

## 0.5.0
- Nová karta Mapa skladu: patro → plánek s regály (barva = zaplnění) → regál po policích E–A s bednami → obsah bedny. Šuplíkové regály A–H po blocích 1–3 × 8 šuplíků.

## 0.4.5
- Přesnější poznání dílů na vysavače (kategorie Vysavače › Příslušenství / díly, nebo „vysavač“ v názvu dílu); celé vysavače do B-2V nepatří.

## 0.4.4
- Pozice s písmenem u patra (B-2V-2-A(5)) jsou platné.
- Sestava B-2V = díly na vysavače: zboží s „vysavač“ v kategorii/názvu se navrhuje jen tam, ostatní zboží nikdy.

## 0.4.3
- Malé zboží: návrh až 2 šuplíků (nejdřív se stejnou kategorií, pak nejprázdnější), bez ohledu na to, co v šuplíku leží.
- Nastavení: přehled, kolik beden, polic a šuplíků aplikace zná.

## 0.4.2
- Platí jen pozice ve tvaru B-1-4-D(5) / B-1-20-D / B-1-A1-1; nesmysly z pole Pozice (0, kód produktu…) se ignorují.
- Nastavení: seznam chybných pozic ve Shoptetu k opravě.
- Ruční zadání neplatného místa aplikace odmítne s nápovědou.

## 0.4.1
- Při zařazování beden nezařazených se navrhují jen místa ve skladu B.

## 0.4.0
- Obsah všech beden a polic se načítá ze Shoptetu (Pozice 1/2 + pozice), plus nezapsané přesuny z aplikace.
- Chytřejší návrhy místa (až 3): kde leží stejný kód, jiná varianta karty, šuplík pro malé zboží, bedna se stejnou kategorií/výrobcem a volným místem; velké zboží → police / Velké.
- Zaplnění beden odhadnuté z váhy, když chybí rozměry.
- Místo jde napsat ručně (i „Velké“ = přeřazení mezi nezařazenými).
- Rozměry a váha jdou zapsat v aplikaci (klik na rozměry / „bez rozměrů“), čekají pak na zápis do Shoptetu.
- Tlačítko pro kopírování kódu; kliknutí už neruší označení textu.

## 0.3.2
- Fotka varianty z exportu Sklad_aplikace (defaultImage), jinak první fotka karty.
- U variant se zobrazuje název varianty (ze sloupců variant:*), hledat jde i podle něj.

## 0.3.1
- Náhled fotky u zboží (bedna, zařazení, hledání, detail); kliknutím se otevře velká fotka. Varianta má svoji fotku, jinak titulní fotku karty.

## 0.3.0
- Bedny nezařazených se zakládají a plní samy ze Shoptetu (sklad „Bedny nezařazené“ + jeho pozice, např. 15 → bedna N-15).
- Zařazené, ale do Shoptetu ještě nezapsané kusy se v bedně znovu neobjeví.

## 0.2.0
- Zobrazení pro PC: boční menu, přehled na úvodní stránce, příjem ve dvou sloupcích, zařazení bedny jako tabulka s ukládáním bez skenování a tiskem seznamu.
- Hledání zboží podle názvu, kódu nebo EAN při příjmu (pro zboží bez štítku).

## 0.1.2
- Čas v českém pásmu (dříve UTC).
- Import XLSX čte postupně – výrazně méně paměti.
- Odpojení klienta už nepíše chybu do logu.

## 0.1.1
- Import exportu produktů i ve formátu XLSX (stávající export Shoptetu).

## 0.1.0
- První verze: příjem do bedny nezařazených, zařazení na pozice, přesuny k zápisu do Shoptetu, historie s vrácením, import exportu Shoptetu.
