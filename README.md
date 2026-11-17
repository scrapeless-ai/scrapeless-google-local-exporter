<p align="center">
  <a href="https://app.scrapeless.com/passport/register?utm_source=github&amp;utm_medium=referral&amp;utm_campaign=scrapeless-google-local-exporter&amp;utm_content=repository-readme"><img src="assets/google-local-exporter-banner.png" alt="Google Local CSV Exporter by Scrapeless" width="100%" /></a>
</p>

# Scrapeless Google Local Exporter

<p align="center">
  <a href="https://app.scrapeless.com/passport/register?utm_source=github&amp;utm_medium=referral&amp;utm_campaign=scrapeless-google-local-exporter&amp;utm_content=repository-readme"><img src="assets/start-free.png" alt="Get started with Scrapeless" width="161" height="28" /></a>
  <a href="https://www.scrapeless.com/en/blog?utm_source=github&amp;utm_medium=referral&amp;utm_campaign=scrapeless-google-local-exporter&amp;utm_content=repository-readme"><img src="assets/blog.png" alt="Read Scrapeless guides" width="168" height="28" /></a>
  <a href="https://x.com/Scrapelessteam?utm_source=github&amp;utm_medium=referral&amp;utm_campaign=scrapeless-google-local-exporter&amp;utm_content=repository-readme"><img src="assets/x.png" alt="Follow Scrapeless on X" width="140" height="28" /></a>
  <a href="https://www.linkedin.com/company/scrapeless/?utm_source=github&amp;utm_medium=referral&amp;utm_campaign=scrapeless-google-local-exporter&amp;utm_content=repository-readme"><img src="assets/linkedin.png" alt="Follow Scrapeless on LinkedIn" width="190" height="28" /></a>
</p>

Export Google Local business listings by industry and city to a validated, deduplicated CSV with Python and Scrapeless.

**[Get $5 in free Scrapeless credits · No credit card required](https://app.scrapeless.com/passport/register?utm_source=github&utm_medium=referral&utm_campaign=scrapeless-google-local-exporter&utm_content=repository-readme)**

- **Documentation:** [Google Search API for Google Local](https://docs.scrapeless.com/en/docs/scraping-api/google-search/endpoints/?utm_source=github&utm_medium=referral&utm_campaign=scrapeless-google-local-exporter&utm_content=repository-readme#google-local)
- **Command help:** `python3 export_local.py --help`

| Command option | Purpose | Makes search requests |
| --- | --- | --- |
| Industry and city | Search Google Local and write a business CSV | Yes |
| `--from-json` | Export the offline example or a saved response | No |
| `--resume` | Continue from an export checkpoint | For pages that still need a request |

## Quick start

Requires **Python 3.9+**. The shell commands below use Bash or Zsh. Live exports also require a Scrapeless API key with available credits.

### 1. Download the project

On this repository page, select **Code > Download ZIP** and extract the archive. Open the project directory in your terminal. Use the actual folder name if it differs from the default.

```bash
cd ~/Downloads/scrapeless-google-local-exporter-main
```

Check that the script and offline example are present. The exporter uses Python's standard library.

```bash
python3 --version
ls export_local.py examples/austin-coffee-shops.json
```

### 2. Configure your API key

For a live export, copy your Scrapeless API key and confirm that your account has available credits. Paste the key into the hidden prompt below. [API key setup](https://docs.scrapeless.com/en/docs/get-started/get-and-protect-your-api-key/?utm_source=github&utm_medium=referral&utm_campaign=scrapeless-google-local-exporter&utm_content=repository-readme)

```bash
printf 'Scrapeless API key: '
read -rs SCRAPELESS_API_KEY
printf '\n'
export SCRAPELESS_API_KEY
```

### 3. Export and check the CSV

Run this command in the same terminal to fetch the first page.

```bash
python3 export_local.py \
  --industry "coffee shops" \
  --city "Austin, Texas, United States" \
  --output output/austin-coffee-shops.csv
```

Check that the CLI reports the source, cards read, invalid cards skipped, duplicates removed, and business rows written. Open `output/austin-coffee-shops.csv` and check the `address` column against the market you requested. On November 16, 2026, the Austin first-page run exported 20 business rows. All 20 addresses included Austin, TX.

### 4. Run the offline example

To reproduce the CSV transformation offline, run the same command with the included synthetic response.

```bash
python3 export_local.py \
  --industry "coffee shops" \
  --city "Austin, Texas, United States" \
  --from-json examples/austin-coffee-shops.json \
  --output output/austin-coffee-shops.offline.csv
```

The sample yields three business rows from five cards. One card has no business name and one is a duplicate.

## Configuration

| Option | Behavior |
| --- | --- |
| `--industry`, `--city` | Required. Use a search term and a full city label that includes the region and country. |
| `--country`, `--language` | Google locale codes, defaulting to `us` and `en`. Set them when targeting another locale. |
| `--pages` | Maximum live pages, defaulting to one. Each page submits a search at offset `0`, `20`, `40`, and so on. An explicitly empty page ends the search. |
| `--from-json` | Read saved Local responses offline. Repeat in contiguous page order. |
| `--start` | Offset of the first saved page, defaulting to `0`. Use with `--from-json` and a nonnegative multiple of 20. |
| `--resume` | Restore the original query and output path from the checkpoint shown in the terminal. |
| `--retry-timed-out-page` | With `--resume`, submit a new task for the saved page after a confirmed task deadline or a repeated result request timeout. |
| `--output` | Destination, defaulting to `output/businesses.csv`. A successful run replaces the file. |

## Usage

### Export two pages

```bash
python3 export_local.py \
  --industry "coffee shops" \
  --city "Austin, Texas, United States" \
  --pages 2 \
  --output output/austin-coffee-shops-two-pages.csv
```

Change `--industry`, `--city`, and `--output` for another market. An explicitly empty page ends the search.

### Resume an interrupted export

Each live run prints a `Checkpoint:` path. The checkpoint saves the query, completed pages, their offsets, and any task ID returned by the API. Use the path printed by your run.

```bash
python3 export_local.py --resume "/path/from-the-checkpoint-line/checkpoint.json"
```

Use the same Scrapeless account for unfinished tasks. The CLI reuses completed pages and polls any saved task ID. If the last request failed before a task ID or a page was saved, resuming submits that page again. Leave the checkpoint in its original directory and remove its containing folder when you no longer need the data. Resume uses the original CSV path and replaces that file after finishing.

If the saved task ends with HTTP 400 and business code `4` (`context deadline exceeded`), Scrapeless did not complete it before its processing deadline. To submit a new task for that page and reuse the previous pages, run:

```bash
python3 export_local.py --resume "/path/from-the-checkpoint-line/checkpoint.json" --retry-timed-out-page
```

The replacement task is a new API request. If the result endpoint returns business code `100599` with `request timeout`, the CLI makes one more lookup for the same task within its polling limit. If that error repeats, the same explicit retry command can submit a replacement. For a submission timeout, use the checkpoint to deliberately retry the page. Other polling errors keep the existing task ID and show the numeric business code when available.

If you recovered a single page as JSON through the result endpoint, supply its original offset. For example, use `--from-json page-20.json --start 20` with the original industry and city to export only the recovered page. [Results and polling](https://docs.scrapeless.com/en/docs/scraping-api/results-and-polling/?utm_source=github&utm_medium=referral&utm_campaign=scrapeless-google-local-exporter&utm_content=repository-readme)

## CSV output

| Columns | Meaning |
| --- | --- |
| `industry`, `city`, `page_start`, `position` | Search input, request offset and rank reported by the source. |
| `name`, `category`, `address` | Listing text. A non-empty name is required. |
| `rating`, `review_count` | Rating from 1 to 5 and nonnegative whole-number review count. Missing or invalid values are blank. |
| `place_id`, `latitude`, `longitude` | Optional ID and valid coordinate pair. The `0,0` placeholder is blank. |

The exporter keeps the first occurrence of each place ID. When an ID is missing, it compares the normalized name and address and uses a matching ID only when the pair resolves to one ID. Same-name businesses at different addresses remain separate. Rows with neither an ID nor an address remain separate as well.

The requested city describes the search origin. A result may lie in a neighboring area. The CSV reflects the returned listings at the requested search offsets, and review coverage is limited to the aggregate count.

## How it works

The API request uses `scraper.google.search` with `tbm="lcl"`, the industry and city in `q`, and the city as `location`. The script accepts a direct `local_results` array and the documented `local_results.places` array. [Google Search API endpoints](https://docs.scrapeless.com/en/docs/scraping-api/google-search/endpoints/?utm_source=github&utm_medium=referral&utm_campaign=scrapeless-google-local-exporter&utm_content=repository-readme#google-local)

## Troubleshooting

- HTTP 201 means the search is pending. The CLI saves the task ID, then polls up to ten times with a three-second wait before each check. Each HTTP request has a 30-second socket timeout.
- An explicit empty results array can produce a header-only CSV. The exporter exits with a nonzero status and keeps the existing CSV if the array is missing, malformed, or nonempty with no valid business names.
- HTTP 429 indicates rate limiting. Wait before resuming and check the account limit.

## Development

```bash
python3 -m unittest discover -s tests -v
```

## Validation scope

An Austin coffee-shop run read 40 cards across two live pages and exported 39 distinct listings. A separate process resumed the original asynchronous task before requesting the second page. Some live requests timed out. The included offline example uses synthetic cards to exercise field validation and deduplication.

## Related projects

[Scrapeless Google Search Scraper](https://github.com/scrapeless-ai/google-scraper?utm_source=github&utm_medium=referral&utm_campaign=scrapeless-google-local-exporter&utm_content=repository-readme) has request examples for more Google Search modes.

## Learn more

- [Google Search API documentation](https://docs.scrapeless.com/en/docs/scraping-api/google-search/introduction/?utm_source=github&utm_medium=referral&utm_campaign=scrapeless-google-local-exporter&utm_content=repository-readme)
- [Scraping API results and polling](https://docs.scrapeless.com/en/docs/scraping-api/results-and-polling/?utm_source=github&utm_medium=referral&utm_campaign=scrapeless-google-local-exporter&utm_content=repository-readme)

## Contact us

Open an issue in this repository for code questions. Include the command, Python version, expected result, and a redacted error. [Scrapeless product support](https://www.scrapeless.com/en/faq?utm_source=github&utm_medium=referral&utm_campaign=scrapeless-google-local-exporter&utm_content=repository-readme)
