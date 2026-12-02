# Adding a site

Site behavior belongs in a YAML file under `configs/`; do not add domain-specific
selectors or parsing branches to Python.

1. Copy `configs/example.yaml` and give the site a unique `name`.
2. List exact allowed hostnames in `domains`. HTTPS is required; subdomains of
   listed hosts are also accepted.
3. Configure `fields.product_name` (required) and any available metadata using
   exactly one `css` or `jsonld` selector per field. Supported fields are
   `product_name`, `brand`, `model`, `displayed_price`, and `color_names`.
4. Configure `images` using a CSS selector and attribute, a JSON-LD path, or
   both. Relative image URLs resolve against the product URL.
5. Optionally add `groups.specs` or `groups.options` with CSS selectors for
   each row, its key, and its value.
6. Run `python main.py --doctor`, then test a small URL list with `--dry-run`.

Input text files contain one URL per line. Input CSV files must have a `url`
header. The output is a BOM-prefixed `products.csv`; image downloads are stored
in an `images/<product_id>/` folder beside it. Failed URLs remain in the output
with an `error`, and `--resume` retries failed rows while skipping successes.
The default invalid-row limit is 10%; `--max-invalid-rate` accepts a percentage
from 0 to 100. All URLs are processed before a threshold breach returns exit
code 1, and the final summary reports processed, successful, ignored, and failed
rows plus duration.
Respect each site's terms and robots.txt rules.
