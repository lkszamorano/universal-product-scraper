from __future__ import annotations

import csv
import json
from pathlib import Path


def product_html(name: str = "Synthetic Product") -> str:
    return f"""
    <html><h1 class="product-title">{name}</h1>
    <div class="specification"><b class="specification-name">Weight</b>
    <span class="specification-value">2 kg</span></div>
    <span class="product-color">Blue</span><span class="product-color">Black</span>
    <img class="product-image" data-original="/images/a.jpg">
    <img class="product-image" data-original="/images/a.jpg#duplicate">
    <script type="application/ld+json">{{
      "@type":"Product","brand":{{"name":"Synthetic"}}, "offers":{{"price":"19.99"}},
      "image":["/images/a.jpg","/images/b.webp"]
    }}</script></html>"""


def generic_product_html() -> str:
    return """
    <html><head><title>Generic Product</title>
    <meta property="og:price:amount" content="29.50">
    <script type="application/ld+json">{"@type":"Product","name":"Generic Product"}</script>
    <script>window.secret="discard";</script><style>.hidden{}</style>
    </head><body><main><h1>Generic Product</h1>
    <div>Material: Steel</div><img src="/images/generic.jpg" alt="Product"></main>
    <svg><text>discard</text></svg><!-- discard comment --></body></html>"""


def llm_payload() -> dict[str, object]:
    return {
        "product_name": "Generic Product",
        "brand": "Sample",
        "model": "GX-1",
        "displayed_price": "29.50",
        "specs": {"Material": "Steel"},
        "options": {},
        "color_names": ["Silver"],
        "image_urls": ["https://unknown.example/images/generic.jpg"],
    }


def llm_response() -> str:
    return json.dumps(llm_payload())


def write_config(directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "synthetic.yaml"
    path.write_text(
        """name: synthetic
domains: [shop.example.com]
fields:
  product_name: {css: "h1.product-title"}
  brand: {jsonld: "brand.name"}
  displayed_price: {jsonld: "offers.price"}
  color_names: {css: ".product-color"}
groups:
  specs: {row: ".specification", key: ".specification-name", value: ".specification-value"}
images: {css: "img.product-image", attribute: "data-original", jsonld: image}
""",
        encoding="utf-8",
    )
    return path


def write_partial_csv(path: Path) -> None:
    path.write_text(
        "source_url,error\nhttps://shop.example.com/done,\n"
        "https://shop.example.com/failed,timeout\n",
        encoding="utf-8-sig",
    )


class VirtualTime:
    def __init__(self) -> None:
        self.sleeps: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)


def write_urls(path: Path, urls: list[str]) -> None:
    if path.suffix == ".csv":
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["url"])
            writer.writerows((url,) for url in urls)
    else:
        path.write_text("\n".join(urls), encoding="utf-8")
