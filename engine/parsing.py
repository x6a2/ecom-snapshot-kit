"""HTML → 商品行。

解析规则与品类无关：只用配置里的选择器，销量文案用正则族匹配。
"""
from __future__ import annotations

import hashlib
import math
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

WAN_RE = re.compile(r"(\d+(?:\.\d+)?)\s*万")
NUM_RE = re.compile(r"(\d+(?:\.\d+)?)")
EMPTY_SALES = {"", "-", "--", "暂无", "无", "null"}


# ---------------------------------------------------------------- 基础工具
def clean_text(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"\s+", " ", value).strip()


def as_list(selector) -> list[str]:
    if not selector:
        return []
    if isinstance(selector, str):
        return [selector]
    return [s for s in selector if s]


def _select_one(node, selectors):
    for sel in as_list(selectors):
        try:
            found = node.select_one(sel)
        except Exception:  # 选择器写错不该炸掉整批
            continue
        if found is not None:
            return found
    return None


def _select_all(soup, selectors) -> list:
    for sel in as_list(selectors):
        try:
            found = soup.select(sel)
        except Exception:
            continue
        if found:
            return found
    return []


def _text(node, selectors) -> str:
    el = _select_one(node, selectors)
    return clean_text(el.get_text(" ", strip=True)) if el is not None else ""


def _text_compact(node, selectors) -> str:
    """不带分隔符取文本：`¥ 23 . 9` 这种被 font/span 拆开的数字要靠它拼回来。"""
    el = _select_one(node, selectors)
    if el is None:
        return ""
    return re.sub(r"\s+", "", el.get_text("", strip=True))


def _attr(node, selectors, name: str | None) -> str:
    if not name:
        return ""
    el = _select_one(node, selectors)
    if el is None:
        return ""
    return clean_text(el.get(name) or "")


def _leaf_texts(node, limit: int = 80) -> list[str]:
    """卡片里所有「没有子元素」的文本块，用于没选择器可用的字段兜底。"""
    out: list[str] = []
    for el in node.find_all(True):
        if el.find(True) is not None:
            continue
        text = clean_text(el.get_text(" ", strip=True))
        if text:
            out.append(text)
            if len(out) >= limit:
                break
    return out


def _first_leaf_match(node, pattern: re.Pattern | None) -> str:
    if pattern is None:
        return ""
    for text in _leaf_texts(node):
        if pattern.search(text):
            return text
    return ""


def normalize_url(href: str, base_url: str = "") -> str:
    href = clean_text(href)
    if not href:
        return ""
    if href.startswith("//"):
        return "https:" + href
    if href.startswith("/") and base_url:
        return urljoin(base_url, href)
    return href


# ---------------------------------------------------------------- 数值解析
def sig2(value: float) -> int:
    """只取 2 位有效数字（销量本来就是区间估算）。"""
    if value <= 0:
        return 0
    digits = math.floor(math.log10(value))
    factor = 10 ** (digits - 1)
    return int(round(value / factor) * factor)


def parse_sales(text: str | None) -> int | None:
    """`20万+条评价` → 200000 / `3.2万+人付款` → 32000 / `5000+` → 5000 / `暂无` → None。"""
    raw = clean_text(text)
    if raw.lower() in EMPTY_SALES:
        return None
    m = WAN_RE.search(raw)
    if m:
        return sig2(float(m.group(1)) * 10000)
    m = NUM_RE.search(raw.replace(",", ""))
    if m:
        return sig2(float(m.group(1)))
    return None


def parse_price(text: str | None) -> float | None:
    # 去掉所有空白：有的页面 get_text(" ") 会得到 `¥ 23 . 9`
    raw = re.sub(r"\s+", "", clean_text(text)).replace(",", "")
    if not raw:
        return None
    if "万" in raw:
        m = NUM_RE.search(raw)
        return round(float(m.group(1)) * 10000, 2) if m else None
    m = NUM_RE.search(raw)
    return round(float(m.group(1)), 2) if m else None


# ---------------------------------------------------------------- 主体
def has_sign_block(html: str, platform: dict) -> bool:
    selector = (platform.get("selectors") or {}).get("sign_block")
    if not selector:
        return False
    try:
        soup = _make_soup(html)
        return soup.select_one(selector) is not None
    except Exception:
        return False


def _make_soup(html: str) -> BeautifulSoup:
    try:
        return BeautifulSoup(html, "lxml")
    except Exception:
        return BeautifulSoup(html, "html.parser")


def extract_items(html: str, platform: dict, base_url: str = "") -> tuple[list[dict], dict]:
    """返回 (rows, stats)。rows 里保留原始位次 raw_rank 与是否广告。"""
    soup = _make_soup(html)
    selectors = platform.get("selectors") or {}
    alt = platform.get("selectors_alt") or {}

    list_selectors = as_list(selectors.get("item_list")) + as_list(alt.get("item_list"))
    nodes = _select_all(soup, list_selectors)

    item_cfg = platform.get("item_id") or {}
    item_re = (item_cfg.get("regex") or "").strip()
    item_attr = (item_cfg.get("attr") or "").strip()
    shop_re = ((platform.get("shop_id") or {}).get("regex") or "").strip()
    item_pattern = re.compile(item_re) if item_re else None
    shop_pattern = re.compile(shop_re) if shop_re else None

    title_attr = platform.get("title_attr")
    url_template = (platform.get("item_url_template") or "").strip()
    shop_leaf = platform.get("shop_leaf_regex")
    sales_leaf = platform.get("sales_leaf_regex")
    shop_pattern_fallback = re.compile(shop_leaf) if shop_leaf else None
    sales_pattern_fallback = re.compile(sales_leaf) if sales_leaf else None
    ad_texts = {str(t).strip() for t in (platform.get("ad_text") or []) if str(t).strip()}
    # 有的站：商品链接在卡片的父级 <a> 上，卡片内部只有客服/店铺链接
    link_scope = (platform.get("link_scope") or "").strip()
    # 有的站把价格拆成整数位与小数位两个元素
    price_parts = [str(x) for x in (platform.get("price_parts") or []) if str(x).strip()]
    # 有的站店铺名前面带「3年老店」「回头客2万」这类装饰，去掉才能跨快照对齐同一家店
    shop_strips = [re.compile(x) for x in (platform.get("shop_strip") or []) if str(x).strip()]
    ad_href_re = (platform.get("ad_href_regex") or "").strip()
    ad_href_pattern = re.compile(ad_href_re) if ad_href_re else None
    fingerprint_id = (item_cfg.get("fallback") or "").strip() == "fingerprint"

    def pick(key: str):
        return as_list(selectors.get(key)) + as_list(alt.get(key))

    rows: list[dict] = []
    skipped = 0
    for raw_rank, node in enumerate(nodes, start=1):
        item_id = clean_text(node.get(item_attr) or "") if item_attr else ""

        title = _attr(node, pick("title"), title_attr) or _text(node, pick("title"))

        url = normalize_url(_attr(node, pick("link"), "href"), base_url)
        if not url and link_scope == "parent" and node.parent is not None:
            link_el = node.parent if node.parent.name == "a" else _select_one(node.parent, ["a[href]"])
            if link_el is not None and link_el.has_attr("href"):
                url = normalize_url(link_el["href"], base_url)
        if item_pattern is not None:
            haystack = " ".join([url, clean_text(node.get("data-sku") or ""), url_template])
            m = item_pattern.search(url or "") or item_pattern.search(haystack)
            if m and not item_id:
                item_id = next((g for g in m.groups() if g), "")

        if url_template and item_id:
            url = url_template.format(item_id=item_id)

        if not title and not url and not item_id:
            skipped += 1
            continue

        shop_name = _text(node, pick("shop")) or _first_leaf_match(node, shop_pattern_fallback)
        for pattern in shop_strips:
            shop_name = pattern.sub("", shop_name).strip()

        # 页面上没有商品 id 时用「店铺+标题」指纹兜底，前缀 ~ 标明不是平台 id
        if not item_id and fingerprint_id and (shop_name or title):
            digest = hashlib.sha1(f"{shop_name}|{title}".encode("utf-8")).hexdigest()[:16]
            item_id = f"~{digest}"

        if not item_id:
            skipped += 1
            continue

        shop_href = normalize_url(_attr(node, pick("shop"), "href"), base_url)
        shop_id = ""
        if shop_pattern is not None and shop_href:
            m = shop_pattern.search(shop_href)
            if m:
                shop_id = next((g for g in m.groups() if g), "")
        if not shop_id:
            shop_id = shop_name

        sales_text = _text(node, pick("sales")) or _first_leaf_match(node, sales_pattern_fallback)
        is_ad = 1 if _select_one(node, pick("ad_flag")) is not None else 0
        if not is_ad and ad_href_pattern is not None and ad_href_pattern.search(url or ""):
            is_ad = 1
        if not is_ad and ad_texts:
            is_ad = 1 if any(t in ad_texts for t in _leaf_texts(node, limit=40)) else 0

        if price_parts:
            price_text = "".join(_text_compact(node, [s]) for s in price_parts)
        else:
            price_text = _text_compact(node, pick("price"))

        rows.append(
            {
                "raw_rank": raw_rank,
                "platform": platform["code"],
                "item_id": item_id,
                "title": title,
                "price": parse_price(price_text),
                "sales_text": sales_text,
                "sales_value": parse_sales(sales_text),
                "is_ad": is_ad,
                "shop_name": shop_name,
                "shop_id": shop_id,
                "url": url,
            }
        )

    stats = {"node_count": len(nodes), "skipped": skipped, "parsed": len(rows)}
    return rows, stats
