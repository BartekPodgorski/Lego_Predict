# Збір і підготовка даних

| Скрипт | Призначення |
| --- | --- |
| `collect_promoklocki_history.py` | Збирає дані публічних сторінок Promoklocki для побудови зрізу. |
| `build_research_dataset.py` | Будує каталог, цінові ряди, таблиці кандидатів і маніфест із заданих входів. |
| `validate_research_dataset.py` | Перевіряє зафіксований зріз і показує результати калібрування. |

Зафіксовані таблиці є в [`data/snapshots/2026-11-28/`](../data/snapshots/2026-11-28/). Для локальної збірки використовуйте `data/work/`. [Джерела й відтворення](RESEARCH_DATASET.md)

## Прототипи Promoklocki та BrickLink

Нижче описано попередні скрипти, виходи яких записуються в `data/work/prototypes/`. Вони читають архівні XLSX з `data/original/`.

### What is collected

| Script | Source | What it saves |
|---|---|---|
| `promoklocki_update.py` | promoklocki.pl price-history table (PLN) | Published monthly and weekly lowest offers and the displayed catalog price. |
| `bricklink_prices.py` | BrickLink API price guide | average price of **actual sales** of new sets in Europe in the last 6 months (EUR, incl. VAT) |
| `merge_2026.py` | the two files above + original Brickset table | one row per set, `lego_2026_merged.csv` |

Rules the scripts follow:
- nothing is interpolated, estimated or generated; a missing value stays empty;
- periods without an offer are omitted;
- the prototype merge uses published monthly rows. Weekly rows stay in `promoklocki_history.csv`;
- if only the older `promoklocki_daily.csv` is available, the prototype retains its mean-of-daily-prices calculation;
- every line has the time it was downloaded (`scraped_at_utc`, `fetched_at_utc`), so it is visible that the data are current;
- the old `PL_retailPrice` is used only when it is a plain number: in ~2.9k rows the original scraper took
  a wrong table cell (another set's price). The new scraper looks for the retail price by its label.

### How to run (on your own computer)

```bash
cd update_2026
pip install -r requirements.txt

# 1) promoklocki: TEST FIRST, then the full run
python promoklocki_update.py --limit 10 --verbose
python promoklocki_update.py --only-retired --min-year 2014     # ~3.3k pages, ~3 h

# 2) BrickLink: set your keys (see the docstring of bricklink_prices.py), test, then run
export BL_CONSUMER_KEY=...  BL_CONSUMER_SECRET=...  BL_TOKEN=...  BL_TOKEN_SECRET=...
python bricklink_prices.py --limit 10 --verbose
python bricklink_prices.py --only-retired --min-year 2014

# 3) join everything
python merge_2026.py
```

On Windows PowerShell set keys with `$env:BL_CONSUMER_KEY="..."` instead of `export`.

Both downloaders are **resumable**: stop with Ctrl+C at any time and run the same command again.

### What to check in the test run (10 sets)
- **promoklocki**: check `promoklocki_history_status.csv` for `result=ok` and confirm the saved periods in `promoklocki_history.csv`.
  `rrp=None` means the retail-price label was not found; the prototype can use the catalog column of the table when present.
- **BrickLink**: `code=200` and a sensible `avg=`. `401` = wrong keys or token made for another IP.
  `400` for every set = query parameters need adjusting (see `PARAMS` in the script).

### Be polite to the sites
Keep the default delays (2.5–3.5 s for promoklocki, 1 s for BrickLink). Do not run several copies at once.
BrickLink has a daily API call limit; if it is reached the script stops and you continue the next day.

### Do not commit
- API keys (they are read from environment variables, never written to files);
- generated CSV files in `data/work/`, which Git ignores.
