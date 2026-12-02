# Universal Product Scraper

Collect product details and original image files from HTTPS product pages. The
tool reads URLs from a text or CSV file and writes a spreadsheet-friendly CSV
plus a local image folder. It is designed for store operators and researchers;
Python development is not required for normal runs.

## Two extraction methods

The scraper uses a hybrid approach:

- **YAML configuration:** When a domain is listed in `configs/`, configured CSS
  selectors and Schema.org JSON-LD extract the product. This method is
  deterministic and does not send page content to an AI service.
- **LLM fallback:** For a domain without a YAML configuration, enable the
  optional OpenAI or Claude provider. The page is reduced to a limited,
  relevant text representation before it is sent to the selected API. The
  response is checked against a strict product-data schema; unsupported or
  malformed results are recorded as errors instead of guessed.

Add a site configuration by following [docs/ADDING_SITES.md](docs/ADDING_SITES.md).
The sample configuration only matches `shop.example.com` and is a template.

## Windows 10 and 11 installation

1. Install Python 3.11 or newer from [python.org](https://www.python.org/downloads/).
   During installation, enable **Add Python to PATH**.
2. Open PowerShell and change to the project folder:

   ```powershell
   cd C:\Projects\universal-product-scraper
   ```

3. Create and activate a private Python environment:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

   If PowerShell blocks activation, use `.\.venv\Scripts\python.exe` in place
   of `python` in the commands below.
4. Install the pinned packages:

   ```powershell
   python -m pip install -r requirements.txt
   ```
5. Put one HTTPS product URL per line in `urls.txt`, or use a CSV file with a
   `url` column. Run the environment and configuration check:

   ```powershell
   python main.py --doctor
   ```

6. Start with a no-write preview, then collect:

   ```powershell
   python main.py --input urls.txt --dry-run
   python main.py --input urls.txt
   ```

## Optional OpenAI or Claude setup

1. Copy the example environment file:

   ```powershell
   Copy-Item .env.example .env
   ```
2. Edit `.env` and set `LLM_PROVIDER` to `openai` or `claude`, set `LLM_MODEL`
   to a model available to your account, and provide the matching
   `OPENAI_API_KEY` or `ANTHROPIC_API_KEY`.
3. Check the settings and run the scraper:

   ```powershell
   python main.py --doctor --enable-llm
   python main.py --input urls.txt --enable-llm
   ```

An existing `LLM_PROVIDER` also activates fallback without the flag. Keep API
keys private. LLM requests are sent to the selected provider and may incur
charges. `--dry-run` prevents local output and image downloads, but does not
prevent an enabled LLM API request.

## Everyday commands

```powershell
# Use the existing CSV to skip successful URLs and retry failed ones.
python main.py --input urls.txt --resume

# Select input, output, configuration folder, and courtesy delay in seconds.
python main.py --input urls.csv --output results\products.csv `
  --configs-dir configs --delay 1.5

# Validate local setup. LLM credentials are checked only when enabled.
python main.py --doctor
python main.py --doctor --enable-llm

# Enable generic LLM fallback for sites without a YAML configuration.
python main.py --input urls.txt --enable-llm
```

By default, the scraper waits one second between HTTP requests and observes
each site's `robots.txt`. Requests use HTTPS, have explicit timeouts, and do
not automatically follow redirects. Failures for individual URLs are logged
and saved in the CSV; the remaining URLs are still processed. The default
invalid-row limit is 10 percent; use `--max-invalid-rate 25` to change it.

## Output files

- `products.csv` is written as **UTF-8 with BOM (`utf-8-sig`)** for convenient
  opening in Excel. Each row represents a source URL. Structured values such
  as specifications, options, colors, and image URL lists are stored as JSON
  text in their cells.
- The columns include `source_url`, `site`, `product_name`, `brand`, `model`,
  `displayed_price`, `specs`, `options`, `color_names`, `image_urls`,
  `local_image_paths`, `collected_at`, `extraction_method`, and `error`.
- Downloaded images are organized beside the selected output file:

  ```text
  images/
    <product_id>/
      001_<stable-image-hash>.jpg
      002_<stable-image-hash>.webp
  ```

  Each product ID is a stable hash of its canonical HTTPS product URL. Image
  links returned by the LLM must also be present in the page HTML.
- `--resume` preserves previous rows, skips only successful URLs, and retries
  failed ones. The CSV is updated after each processed URL.

The `--dry-run` option performs extraction and validation but writes no CSV or
image files. Review each site's terms and robots rules before collecting data.
