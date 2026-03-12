from __future__ import annotations

import argparse
import json
import csv
import logging
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

from selenium import webdriver
from selenium.common.exceptions import (
    NoSuchElementException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)



# Data model

@dataclass
class Product:
    """Represents a single FoodCity product with all scraped attributes."""

    url: str
    name: Optional[str] = None
    brand: Optional[str] = None
    size: Optional[str] = None
    price: Optional[float] = None
    ingredients: Optional[str] = None
    description: Optional[str] = None
    errors: list[str] = field(default_factory=list)

    def is_complete(self) -> bool:
        """Return True if all the primary fields were successfully extracted."""
        required = [self.name, self.brand, self.price]
        return all(v is not None for v in required)

    def to_dict(self) -> dict:
        return asdict(self)

# Selectors

class _Selectors:
    
    PAGE_READY_SIGNAL = (By.CSS_SELECTOR, "div.product-detail, h1.product-title, main")

    # core fields
    PRODUCT_NAME   = [
        (By.CSS_SELECTOR,  "h1.product-title"),
        (By.CSS_SELECTOR,  "h1[class*='product']"),
        (By.XPATH,         "//h1"),
    ]
    BRAND          = [
        (By.CSS_SELECTOR,  "a.product-brand"),
        (By.CSS_SELECTOR,  "span.brand, [class*='brand']"),
        (By.XPATH,         "//*[contains(@class,'brand')]"),
    ]
    SIZE           = [
        (By.CSS_SELECTOR,  "span.product-size"),
        (By.CSS_SELECTOR,  "[class*='size'], [class*='volume'], [class*='weight']"),
        (By.XPATH,         "//*[contains(@class,'size') or contains(@class,'volume')]"),
    ]
    PRICE          = [
        (By.CSS_SELECTOR,  "span.product-price"),
        (By.CSS_SELECTOR,  "[class*='price'] .value, [class*='Price']"),
        (By.XPATH,         "//*[contains(@class,'price') and not(contains(@class,'was'))]"),
    ]
    INGREDIENTS    = [
        (By.CSS_SELECTOR,  "div.ingredients p, div.product-ingredients"),
        (By.XPATH,         "//*[contains(translate(text(),'INGREDIENTS','ingredients'),'ingredients')]"
                           "/following-sibling::*[1]"),
        (By.XPATH,         "//*[contains(@class,'ingredient')]"),
    ]
    DESCRIPTION    = [
        (By.CSS_SELECTOR,  "div.product-description p"),
        (By.CSS_SELECTOR,  "[class*='description'] p"),
        (By.XPATH,         "//div[contains(@class,'description')]//p"),
    ]
    IMAGE = [
        (By.XPATH,        "//img[contains(@class,'product') or contains(@class,'Product')]"),
        (By.CSS_SELECTOR, "img.product-image, img[class*='product']"),
        (By.XPATH,        "//div[contains(@class,'product')]//img"),
    ]


SEL = _Selectors()

# Driver
def build_driver(headless: bool = True, implicit_wait: int = 0) -> webdriver.Chrome:
    
    options = Options()
    if headless:
        options.add_argument("--headless=new")

    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--window-size=1920,1080")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)
    options.add_argument(
        "user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )

    from selenium.webdriver.chrome.service import Service
    from webdriver_manager.chrome import ChromeDriverManager

    driver = webdriver.Chrome(service=Service(ChromeDriverManager().install()), options=options)
    driver.implicitly_wait(implicit_wait)

    #for masking webdriver
    driver.execute_cdp_cmd(
        "Page.addScriptToEvaluateOnNewDocument",
        {"source": "Object.defineProperty(navigator,'webdriver',{get:()=>undefined})"},
    )

    logger.info("WebDriver initialised (headless=%s)", headless)
    return driver

# Extraction helpers

def _first_match(driver: webdriver.Chrome, selector_list: list[tuple]) -> Optional[str]:
    for by, value in selector_list:
        try:
            elements = driver.find_elements(by, value)
            for el in elements:
                text = el.text.strip()
                if text:
                    return text
        except WebDriverException:
            continue
    return None


def _parse_price(raw: Optional[str]) -> Optional[float]:
    if raw is None:
        return None
    match = re.search(r"[\d]+\.[\d]{1,2}", raw.replace(",", ""))
    return float(match.group()) if match else None


def _clean_ingredients(raw: Optional[str]) -> Optional[str]:
    if raw is None:
        return None
    return " ".join(raw.split())



# Core scraping logic

def scrape_product(driver: webdriver.Chrome, url: str, timeout: int = 15) -> Product:
    product = Product(url=url)
    logger.info("Scraping → %s", url)

    try:
        driver.get(url)

        #wait until pages loads.
        try:
            WebDriverWait(driver, timeout).until(
                EC.presence_of_element_located(SEL.PAGE_READY_SIGNAL)
            )
        except TimeoutException:
            logger.warning("Page-ready signal not found within %ds, continuing anyway.", timeout)

        #wait for javascript to loapd
        time.sleep(1.5)

        #extract each field
        product.name        = _first_match(driver, SEL.PRODUCT_NAME)
        product.brand       = _first_match(driver, SEL.BRAND)
        product.size        = _first_match(driver, SEL.SIZE)
        product.price       = _parse_price(_first_match(driver, SEL.PRICE))
        product.ingredients = _clean_ingredients(_first_match(driver, SEL.INGREDIENTS))
        product.description = _first_match(driver, SEL.DESCRIPTION)

        if product.is_complete():
            logger.info("Extracted: %s — %s @ $%s", product.brand, product.name, product.price)
        else:
            missing = [f for f in ("name", "brand", "price") if getattr(product, f) is None]
            logger.warning("Incomplete — missing fields: %s", missing)
            product.errors.append(f"Missing required fields: {missing}")

    except WebDriverException as exc:
        msg = f"WebDriver error on {url}: {exc.msg}"
        logger.error(msg)
        product.errors.append(msg)

    return product



# Batch scraper

def scrape_all(
    urls: list[str],
    *,
    headless: bool = True,
    delay: float = 1.5,
    timeout: int = 15,
) -> list[Product]:
    
    results: list[Product] = []
    driver = build_driver(headless=headless)

    try:
        for i, url in enumerate(urls, start=1):
            logger.info("[%d/%d] processing url", i, len(urls))
            product = scrape_product(driver, url, timeout=timeout)
            results.append(product)

            if i < len(urls):
                time.sleep(delay)
    finally:
        driver.quit()
        logger.info("WebDriver closed.")

    return results



def save_json(products: list[Product], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump([p.to_dict() for p in products], fh, indent=2, ensure_ascii=False)
    logger.info("Saved %d product(s) → %s", len(products), path)

def save_csv(products: list[Product], path: Path) -> None:
    
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = ["url", "name", "brand", "size", "price", "ingredients", "description", "errors"]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for p in products:
            row = p.to_dict()
            row["errors"] = "; ".join(row["errors"])
            writer.writerow(row)
    logger.info("Saved CSV  → %s", path)


def print_summary(products: list[Product]) -> None:
    
    width = 80
    print("\n" + "=" * width)
    print(f"{'SCRAPE RESULTS':^{width}}")
    print("=" * width)
    for p in products:
        print(f"\n  Name        : {p.name}")
        print(f"  Brand       : {p.brand}")
        print(f"  Size        : {p.size}")
        print(f"  Price       : {'${:.2f}'.format(p.price) if p.price else 'N/A'}")
        print(f"  Description : {(p.description or '')[:80]}{'…' if len(p.description or '') > 80 else ''}")
        print(f"  Ingredients : {(p.ingredients or '')[:80]}{'…' if len(p.ingredients or '') > 80 else ''}")
        if p.errors:
            print(f"  Errors    : {'; '.join(p.errors)}")
        print("  " + "-" * (width - 2))

    ok = sum(1 for p in products if p.is_complete())
    print(f"\n  Total: {len(products)} | Complete: {ok} | Incomplete: {len(products) - ok}")
    print("=" * width + "\n")



DEFAULT_URLS = [
    "https://www.foodcity.com/product//0008730056010",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="FoodCity product scraper — extracts structured product data via Selenium.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--urls",
        metavar="FILE",
        help="Path to a plain-text file with one product URL per line. "
             "Defaults to a built-in sample URL.",
    )
    parser.add_argument(
        "--output",
        metavar="FILE",
        default="products.json",
        help="Output JSON file path (default: products.json).",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=1.5,
        metavar="SECONDS",
        help="Polite delay between requests in seconds (default: 1.5).",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=15,
        metavar="SECONDS",
        help="Page-load timeout per product (default: 15).",
    )
    parser.add_argument(
        "--no-headless",
        action="store_true",
        help="Show the browser window.",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
 
    if args.urls:
        url_file = Path(args.urls)
        if not url_file.exists():
            raise FileNotFoundError(f"URL file not found: {url_file}")
        urls = [line.strip() for line in url_file.read_text().splitlines() if line.strip()]
        logger.info("Loaded %d URL(s) from %s", len(urls), url_file)
    else:
        urls = DEFAULT_URLS
        logger.info("No --urls file provided, using %d default URL(s).", len(urls))
 
    products = scrape_all(
        urls,
        headless=not args.no_headless,
        delay=args.delay,
        timeout=args.timeout,
    )
 
    print_summary(products)
 
    # save both JSON and CSV into the same folder as main.py
    script_dir = Path(__file__).parent
    save_json(products, script_dir / args.output)
    save_csv(products, script_dir / Path(args.output).stem + "_output.csv")


if __name__ == "__main__":
    main()