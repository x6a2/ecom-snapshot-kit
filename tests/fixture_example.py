"""构造一份与 config/platforms/example.yaml 的占位选择器一致的样本页面。

只用于自测：证明「换一个平台 = 换一份 yaml」，引擎代码一行不用改。
"""
from __future__ import annotations

CARDS = [
    {
        "id": "1001",
        "title": "示例商品 一 号",
        "price": "¥ 31 . 5",
        "sales": "400+人付款",
        "shop": "样例旗舰店",
        "ad": False,
    },
    {
        "id": "1002",
        "title": "示例商品 二 号",
        "price": "¥ 199 . 0",
        "sales": "10万+人付款",
        "shop": "另一家专营店",
        "ad": False,
    },
    {
        "id": "1003",
        "title": "示例商品 三 号（广告位）",
        "price": "¥ 9 . 9",
        "sales": "1万+人付款",
        "shop": "广告店",
        "ad": True,
    },
]


def build_example_html(cards=None) -> str:
    cards = cards or CARDS
    blocks = []
    for c in cards:
        ad = '<span class="card-sponsor">广告</span>' if c["ad"] else ""
        blocks.append(
            f'''<div class="product-card" data-id="{c['id']}">
      <a class="product-link" href="https://www.shop.example.test/item/{c['id']}">
        <div class="card-title" title="{c['title']}">{c['title']}…</div>
      </a>
      <div class="card-price">{c['price']}</div>
      <div class="card-sales">{c['sales']}</div>
      <div class="card-shop">{c['shop']}</div>
      {ad}
    </div>'''
        )
    return (
        '<!doctype html><html><head><title>示例平台 - 搜索结果</title></head><body>'
        '<div class="result-list">' + "\n".join(blocks) + "</div></body></html>"
    )
