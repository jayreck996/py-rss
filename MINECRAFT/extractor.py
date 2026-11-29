import json
import re
import time
from typing import Optional
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup
from playwright.async_api import async_playwright

from .models import Article, Image

_cache: dict[str, tuple[float, Article]] = {}
CACHE_TTL = 3600

LISTING_URL = "https://www.minecraft.net/en-us/article"
_BASE = "https://www.minecraft.net"
_ARTICLE_RE = re.compile(r"^/en-us/article/[^/]+$")


def _browser_args() -> list[str]:
    return [
        "--disable-blink-features=AutomationControlled",
        "--no-sandbox",
        "--disable-dev-shm-usage",
    ]


def _ctx_kwargs() -> dict:
    return dict(
        user_agent=(
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        viewport={"width": 1280, "height": 800},
        locale="en-US",
        timezone_id="America/New_York",
        extra_http_headers={
            "Accept-Language": "en-US,en;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "sec-ch-ua": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
            "sec-ch-ua-mobile": "?0",
            "sec-ch-ua-platform": '"Linux"',
        },
    )


_STEALTH = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
Object.defineProperty(navigator, 'languages', { get: () => ['en-US', 'en'] });
Object.defineProperty(navigator, 'vendor', { get: () => 'Google Inc.' });
Object.defineProperty(navigator, 'platform', { get: () => 'Linux x86_64' });
window.chrome = { runtime: {} };
"""


async def discover_listing() -> list[str]:
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=_browser_args())
        try:
            ctx = await browser.new_context(**_ctx_kwargs())
            await ctx.add_init_script(_STEALTH)
            page = await ctx.new_page()
            await page.goto(LISTING_URL, wait_until="domcontentloaded", timeout=30_000)
            try:
                await page.wait_for_selector("a[href*='/article/']", timeout=10_000)
            except Exception:
                pass
            html = await page.content()
        finally:
            await browser.close()

    soup = BeautifulSoup(html, "lxml")
    seen: set[str] = set()
    urls: list[str] = []
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href.startswith("/"):
            parsed_path = urlparse(href).path
        else:
            parsed_path = urlparse(href).path if href.startswith(_BASE) else ""
        if _ARTICLE_RE.match(parsed_path):
            full = _BASE + parsed_path
            if full not in seen:
                seen.add(full)
                urls.append(full)
    return urls


async def extract(url: str, *, use_cache: bool = True) -> Article:
    if use_cache and url in _cache:
        ts, article = _cache[url]
        if time.time() - ts < CACHE_TTL:
            return article

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=_browser_args())
        try:
            ctx = await browser.new_context(**_ctx_kwargs())
            await ctx.add_init_script(_STEALTH)
            page = await ctx.new_page()
            await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
            # Wait for content paragraphs — signals Next.js hydration finished
            try:
                await page.wait_for_selector(
                    "main p, article p, [class*='article'] p",
                    timeout=20_000,
                )
            except Exception:
                # Fallback: container appeared but paragraphs slow; wait a bit more
                try:
                    await page.wait_for_selector("article, main", timeout=5_000)
                except Exception:
                    pass
                await page.wait_for_timeout(3_000)
            html = await page.content()
            # Capture inner_text as last-resort fallback
            _inner_text = ""
            for sel in ("article", "main"):
                try:
                    t = await page.inner_text(sel, timeout=10_000)
                    if len(t.strip()) > 200:
                        _inner_text = t.strip()
                        break
                except Exception:
                    pass
        finally:
            await browser.close()

    soup = BeautifulSoup(html, "lxml")

    body_text = _extract_body(soup, _inner_text)
    if not body_text:
        title_tag = soup.find("title")
        page_title = title_tag.get_text(strip=True)[:120] if title_tag else "no-title"
        body_tag = soup.find("body")
        body_snippet = body_tag.get_text(" ", strip=True)[:300] if body_tag else "no-body"
        raise ValueError(
            f"Minecraft article body not found (title={page_title!r}, snippet={body_snippet!r})"
        )

    title = (
        _meta(soup, "og:title")
        or _meta(soup, "twitter:title")
        or _jsonld_field(soup, "headline")
        or (soup.h1.get_text(strip=True) if soup.h1 else None)
    )
    summary = (
        _meta(soup, "og:description")
        or _meta(soup, "description")
        or _jsonld_field(soup, "description")
    )
    published_at = (
        _meta(soup, "article:published_time")
        or _jsonld_field(soup, "datePublished")
        or _jsonld_field(soup, "dateCreated")
        or _time_element_date(soup)
    )
    author = _jsonld_author(soup) or _meta(soup, "author")
    og_image = _meta(soup, "og:image") or _meta(soup, "twitter:image")
    cover_image = Image(url=og_image) if og_image else None
    images = _body_images(soup, url)
    tags = _extract_tags(soup)

    article = Article(
        url=url,
        title=title,
        author=author,
        published_at=published_at,
        summary=summary,
        cover_image=cover_image,
        body_html=body_text,
        body_text=body_text,
        images=images,
        tags=tags,
    )
    _cache[url] = (time.time(), article)
    return article


def _extract_body(soup: BeautifulSoup, inner_text: str = "") -> Optional[str]:
    # Try progressively broader selectors; require >200 chars of content
    for selector in (
        '[class*="article-body"]',
        '[class*="articleBody"]',
        '[class*="article-content"]',
        '[class*="articleContent"]',
        '[class*="post-body"]',
        '[class*="story-body"]',
        "article",
        "main article",
        "main",
    ):
        el = soup.select_one(selector)
        if el:
            for dead in el.find_all(["script", "style", "nav", "header", "footer", "aside"]):
                dead.decompose()
            text = el.decode_contents().strip()
            if len(text) > 200:
                return text
    # Last resort: use captured inner_text, wrap paragraphs in <p> tags
    if inner_text:
        paras = [p.strip() for p in inner_text.split("\n\n") if len(p.strip()) > 30]
        if paras:
            return "".join(f"<p>{p}</p>" for p in paras)
    return None


def _meta(soup: BeautifulSoup, name: str) -> Optional[str]:
    tag = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name})
    return tag.get("content", "").strip() or None if tag else None


def _jsonld_field(soup: BeautifulSoup, field: str) -> Optional[str]:
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "{}")
            for item in data.get("@graph", [data]):
                if isinstance(item, dict) and field in item:
                    val = item[field]
                    if isinstance(val, str):
                        return val.strip() or None
        except (json.JSONDecodeError, AttributeError):
            continue
    return None


def _jsonld_author(soup: BeautifulSoup) -> Optional[str]:
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "{}")
            for item in data.get("@graph", [data]):
                if not isinstance(item, dict):
                    continue
                author = item.get("author")
                if isinstance(author, dict):
                    return author.get("name", "").strip() or None
                if isinstance(author, list):
                    names = [a.get("name", "") for a in author if isinstance(a, dict)]
                    return ", ".join(filter(None, names)) or None
        except (json.JSONDecodeError, AttributeError):
            continue
    return None


def _time_element_date(soup: BeautifulSoup) -> Optional[str]:
    for t in soup.find_all("time"):
        dt = t.get("datetime", "").strip()
        if re.match(r"20\d\d-[01]\d-[0-3]\d", dt):
            return dt[:10]
    return None


def _body_images(soup: BeautifulSoup, base_url: str) -> list[Image]:
    images: list[Image] = []
    seen: set[str] = set()
    container = (
        soup.select_one('[class*="article-body"]')
        or soup.select_one("article")
        or soup.select_one("main")
    )
    if not container:
        return images
    for img in container.find_all("img"):
        src = img.get("src") or img.get("data-src") or ""
        if not src or src in seen:
            continue
        seen.add(src)
        full = urljoin(base_url, src) if not src.startswith("http") else src
        try:
            w = int(img.get("width", 0)) or None
            h = int(img.get("height", 0)) or None
        except (ValueError, TypeError):
            w = h = None
        if w and w < 50:
            continue
        images.append(Image(url=full, alt=img.get("alt"), width=w, height=h))
    return images


def _extract_tags(soup: BeautifulSoup) -> list[str]:
    tags: list[str] = []
    for el in soup.select(
        "[class*='tag' i], [class*='category' i], [class*='topic' i], [rel='tag']"
    ):
        text = el.get_text(strip=True)
        if text and len(text) < 60 and text not in tags:
            tags.append(text)
    return tags
