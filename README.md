# Osobní Hacker News

Veřejný přehled RSS článků a newsletterů z Feedbinu. Každou hodinu se stáhnou nové položky a přibudou české titulky a jednoodstavcová shrnutí. Stránka ukazuje posledních 48 hodin, podporuje filtry podle složek a hledání v titulcích, zdrojích a shrnutích bez ohledu na diakritiku. Hvězdička u titulku uloží článek do prohlížeče. Filtr **Na později** ho nabídne i po uplynutí 48 hodin.

**Nově přidané** řadí podle prvního zachycení článku v přehledu. Volba **Podle vydání** použije čas vydání uvedený u titulku.

Počítadlo nahoře ukazuje zprávy přidané od posledního označení **Mám přečteno**. Tlačítko je pod poslední novinkou při zobrazení všech novinek. Stav čtení se ukládá v prohlížeči.

**Spotřeba** v záhlaví ukazuje odhad nákladů na model od prvního měření, za den poslední aktualizace a za jednotlivý poslední běh. Součet vychází z historie v `data/usage.json`.

## Nasazení na GitHub Pages

1. Na GitHubu vytvořte **veřejný repozitář** přes **New repository**. Položky pro vytvoření README, `.gitignore` a licence nechte prázdné. V adresáři projektu uložte výchozí soubory a odešlete je do větve `main`. V příkazu nahraďte `UZIVATEL` a `REPOZITAR` skutečnými názvy.

   ```sh
   git add .env.example .gitignore .github README.md requirements.txt data/entries.json src tests
   git commit -m "Přidat agregátor Feedbinu"
   git branch -M main
   git remote add origin https://github.com/UZIVATEL/REPOZITAR.git
   git push -u origin main
   ```

2. Ve Feedbinu přiřaďte soukromé zdroje do složek, které budou vyloučené. Zdroj v kterékoli vyloučené složce se přeskočí, i když zároveň patří do povolené složky. Seznam nastavte před přidáním klíčů pro první běh.
3. V repozitáři otevřete **Settings → Secrets and variables → Actions → Variables**. Pomocí **New repository variable** můžete nastavit následující hodnoty.

   | Proměnná | Hodnota |
   | --- | --- |
   | `EXCLUDED_CATEGORIES` | Názvy složek oddělené čárkami, například `Lifestyle & Beletrie, Interní newslettery`. Výchozí seznam obsahuje `Lifestyle & Beletrie`. Samotná čárka značí prázdný seznam. |
   | `LLM_PROVIDER` | Výchozí `gemini` používá `gemini-3-flash-preview`. Volba `openai` používá `gpt-4o-mini`. |

4. V **Settings → Pages → Build and deployment → Source** vyberte **GitHub Actions**. Pokud prostředí `github-pages` omezuje větve, povolte výchozí větev. Pravidla výchozí větve musí umožnit přímý push aktualizované cache z workflow. [Nastavení zdroje pro GitHub Pages](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site)
5. V **Settings → Secrets and variables → Actions → Secrets** přidejte přes **New repository secret** tři hodnoty.

   | Secret | Hodnota |
   | --- | --- |
   | `FEEDBIN_EMAIL` | Přihlašovací e-mail účtu Feedbin |
   | `FEEDBIN_PASSWORD` | Heslo k účtu Feedbin |
   | `LLM_API_KEY` | Klíč Gemini API z Google AI Studio nebo klíč OpenAI API podle `LLM_PROVIDER` |

6. V **Actions → Aktualizace agregátoru → Run workflow** zvolte výchozí větev a spusťte první běh. Po úspěchu otevřete adresu z kroku **Nasadit na GitHub Pages** nebo ze **Settings → Pages**. Potom se workflow spouští každou hodinu ve 23. minutě UTC.

## Lokální spuštění

Vyžaduje Python 3.12. Vyplňte `.env` podle tabulek výše a spusťte aktualizaci. Otevřete vygenerovaný `dist/index.html` přímo v prohlížeči.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

```sh
python -m src.main
```

Testy běží bez účtů a klíčů. Feedbin a odpovědi modelu nahrazují testovací data.

```sh
python -m pytest -q
```

## Data a provoz

- HTML článku se očistí v paměti. Zvolený poskytovatel LLM obdrží titulek a nejvýše 6 000 znaků očištěného textu. Veřejný repozitář a web používají metadata a vygenerované české shrnutí. Externí odkazy přicházejí o běžné sledovací a osobní parametry i o fragment.
- U položek bez textu může Feedbin nabídnout náhradní text přes svůj odkaz na extrakci. Aplikace zkontroluje shodu adresy a titulku článku před odesláním textu ke shrnutí. [Extrakce textu ve Feedbinu](https://github.com/feedbin/feedbin-api/blob/master/content/entries.md#about-extracted_content_url)
- Přehled každého běhu v GitHub Actions obsahuje počty vstupních, cachovaných a výstupních tokenů, volání bez údajů a odhad v USD podle standardního ceníku. Od 3. prosince 2026 vychází historie ze záznamů těchto běhů. Nové záznamy se ukládají podle ID a čísla pokusu. Denní odhady používají časové pásmo Europe/Prague. Ve výstupních tokenech Gemini je započtené i uvažování modelu. Skutečné účtované částky jsou dostupné v účtu zvoleného poskytovatele. [Ceník Gemini 3 Flash Preview](https://ai.google.dev/gemini-api/docs/pricing#gemini-3-flash-preview), [Ceník GPT-4o mini](https://developers.openai.com/api/docs/models/gpt-4o-mini)
- `data/entries.json` obsahuje záznamy za sedm dní. Starší položky v aktuálním souboru se mažou. Dříve zveřejněná metadata mohou být nadále dostupná v historii commitů. Vyloučené složky proto nastavte před prvním zpracováním příslušného zdroje.
- Při každém běhu se načtou aktuální odběry a složky. Položky ze sedmidenní cache, které chybí v čerstvých výsledcích, se znovu ověří podle ID. Změny složek a odběrů se tak použijí i na starší položky. Při více povolených složkách rozhoduje abecední řazení bez rozlišení velikosti písmen. Hotové shrnutí se použije z cache. U nezařazeného záznamu se dříve vybraná kategorie zachová, pokud složka stále existuje. [Feedbin API pro položky](https://github.com/feedbin/feedbin-api/blob/master/content/entries.md)
- Před zveřejněním nového shrnutí aplikace vyžaduje doslovné pasáže ze stejného článku a samostatné ověření tématu titulku i tvrzení ve shrnutí. Pasáže zůstávají v paměti a kontrolní volání se započítává do přehledu spotřeby. Při neplatné odpovědi dávky zkusí aplikace jednotlivé články. Při přechodné chybě volání zkusí obě poloviny dávky v téže aktualizaci. Položky bez ověřeného shrnutí dostanou původní titulek a čekají na další běh. Log u nich uvádí ID, důvod a dostupný stavový kód HTTP. Pokud selže načítání Feedbinu, zůstane online poslední úspěšně nasazená stránka.
- GitHub může plánovaný workflow ve veřejném repozitáři po 60 dnech bez aktivity vypnout. V **Actions** ho pak lze znovu zapnout. [Zapnutí workflow](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/disable-and-enable-workflows)
