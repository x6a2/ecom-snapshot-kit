"""搜索视图的查询层：把「某个关键词 + 某平台」最新一次快照摊成按店铺分组的表。

只读，不改数据。三个视图（搜索/店铺/新品）里搜索视图先落地，其余复用这里的取数。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from store import db
from app.config import list_platforms, load_settings

def platform_order() -> list[str]:
    """平台的展示顺序：按 config/platforms/ 里文件名的字母序，代码里不写任何平台名。"""
    return [p["code"] for p in list_platforms(only_enabled=True)]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def days_since(value: str | None) -> float | None:
    dt = _parse_iso(value)
    if dt is None:
        return None
    return round((_now() - dt).total_seconds() / 86400, 2)


def latest_run_per_platform(keyword: str) -> dict[str, dict]:
    """每个平台各取「该关键词」最近一次有结果的 run。"""
    sql = """
        SELECT r.id, r.platform, r.started_at, r.finished_at, r.status,
               (SELECT COUNT(*) FROM snapshot_rows s WHERE s.run_id = r.id) AS rows
        FROM runs r JOIN keywords k ON k.id = r.keyword_id
        WHERE k.query = ? AND r.finished_at IS NOT NULL
              AND r.status IN ('ok', 'partial')
        ORDER BY r.finished_at DESC
    """
    out: dict[str, dict] = {}
    with db.connect() as conn:
        for row in conn.execute(sql, (keyword,)):
            code = row["platform"]
            if code not in out:
                out[code] = dict(row)
    return out


def keyword_list() -> list[dict]:
    """下拉框用：库里出现过的关键词（按最近抓取时间倒序）。"""
    sql = """
        SELECT k.query, MAX(r.finished_at) AS last_at,
               COUNT(DISTINCT r.platform) AS platforms,
               COUNT(DISTINCT r.id) AS runs
        FROM keywords k JOIN runs r ON r.keyword_id = k.id
        WHERE r.finished_at IS NOT NULL AND r.status IN ('ok', 'partial')
        GROUP BY k.query
        ORDER BY last_at DESC
    """
    with db.connect() as conn:
        return [dict(r) for r in conn.execute(sql)]


VIEWED_PREFIX = "viewed:"


def get_viewed(keyword: str) -> str | None:
    """上次「看过这个词」的时间点。新品判定用它当基线。"""
    with db.connect() as conn:
        return db.get_ui_state(conn, f"{VIEWED_PREFIX}{keyword}")


def set_viewed(keyword: str, at: str | None = None) -> str:
    stamp = at or _now().isoformat(timespec="seconds")
    with db.connect() as conn:
        db.set_ui_state(conn, f"{VIEWED_PREFIX}{keyword}", stamp)
        conn.commit()
    return stamp


def previous_run(keyword: str, platform: str, current_run_id: int) -> dict | None:
    """同平台、同关键词、当前这次之前的那次有结果的 run（用来比名次）。"""
    sql = """
        SELECT r.id, r.finished_at, r.status
        FROM runs r JOIN keywords k ON k.id = r.keyword_id
        WHERE k.query = ? AND r.platform = ? AND r.id < ?
              AND r.finished_at IS NOT NULL AND r.status IN ('ok', 'partial')
        ORDER BY r.id DESC LIMIT 1
    """
    with db.connect() as conn:
        row = conn.execute(sql, (keyword, platform, current_run_id)).fetchone()
        return dict(row) if row else None


def _load_rows(run_id: int) -> list[dict]:
    sql = """
        SELECT s.rank, s.raw_rank, s.is_ad, s.item_id, s.title, s.price,
               s.sales_text, s.sales_value, s.shop_name, s.url,
               i.first_seen_at
        FROM snapshot_rows s
        LEFT JOIN items i ON i.platform = s.platform AND i.item_id = s.item_id
        WHERE s.run_id = ?
    """
    with db.connect() as conn:
        return [dict(r) for r in conn.execute(sql, (run_id,))]


def search_view(
    keyword: str,
    include_ads: bool = False,
    price_on: bool = False,
    price_min: float | None = None,
    price_max: float | None = None,
) -> dict:
    settings = load_settings()
    new_days = float(settings["new_item_days"])
    my_shops = [s for s in (settings.get("my_shops") or []) if s]

    platforms = {p["code"]: p["name"] for p in list_platforms(only_enabled=True)}
    runs = latest_run_per_platform(keyword)
    viewed_at = get_viewed(keyword)

    order = [c for c in platform_order() if c in platforms]
    order += [c for c in runs if c not in order]

    columns = []
    for code in order:
        run = runs.get(code)
        column: dict[str, Any] = {
            "platform": code,
            "name": platforms.get(code, code),
            "run_id": run["id"] if run else None,
            "finished_at": run["finished_at"] if run else None,
            "status": run["status"] if run else None,
            "total": 0,
            "ads_hidden": 0,
            "ads_total": 0,
            "price_hidden": 0,
            "prev_run_id": None,
            "prev_finished_at": None,
            "prev_ago_days": None,
            "delta": {"up": 0, "down": 0, "same": 0, "new_in": 0, "out": 0},
            "shops": [],
        }
        if run:
            prev = previous_run(keyword, code, run["id"])
            column.update(
                _column_rows(
                    run["id"], include_ads, price_on, price_min, price_max,
                    new_days, viewed_at, prev,
                )
            )
        columns.append(column)

        for shop in column["shops"]:
            shop["is_mine"] = any(
                m == shop["shop_name"] or (shop.get("shop_id") and m == shop["shop_id"]) for m in my_shops
            )
            shop["is_candidate"] = shop["count"] >= 2

    last_at = max((c["finished_at"] for c in columns if c["finished_at"]), default=None)
    return {
        "ok": True,
        "keyword": keyword,
        "include_ads": include_ads,
        "price": {"on": price_on, "min": price_min, "max": price_max},
        "columns": columns,
        "last_capture": last_at,
        "days_ago": days_since(last_at),
        "new_item_days": new_days,
        "viewed_at": viewed_at,
        "my_shops": my_shops,
        "keywords": keyword_list(),
    }


def _column_rows(
    run_id: int,
    include_ads: bool,
    price_on: bool,
    price_min: float | None,
    price_max: float | None,
    new_days: float,
    viewed_at: str | None,
    prev: dict | None,
) -> dict:
    rows = _load_rows(run_id)
    viewed_dt = _parse_iso(viewed_at)

    # 看广告时按原始位次排（广告夹在自然结果中间，这就是它真实的曝光位置）；
    # 不看广告时按剔广告后的 rank 排。
    rows.sort(key=lambda r: r["raw_rank"] if include_ads else (r["rank"] or 9999))

    all_rows = len(rows)
    ads_total = sum(1 for r in rows if r["is_ad"])
    ads_hidden = 0
    price_hidden = 0
    kept: list[dict] = []
    for row in rows:
        if row["is_ad"] and not include_ads:
            ads_hidden += 1
            continue
        if price_on:
            price = row["price"]
            if price is None:
                price_hidden += 1
                continue
            if price_min is not None and price < price_min:
                price_hidden += 1
                continue
            if price_max is not None and price > price_max:
                price_hidden += 1
                continue
        age = days_since(row["first_seen_at"])
        row["age_days"] = age
        # 新品判定：有「上次查看时间」就比它（上次看之后才出现 = 真·新）；
        # 没看过就退回「first_seen 距今 ≤ N 天」。
        if viewed_dt is not None:
            first_dt = _parse_iso(row["first_seen_at"])
            row["is_new"] = 1 if (first_dt is not None and first_dt > viewed_dt) else 0
        else:
            row["is_new"] = 1 if (age is not None and age <= new_days) else 0
        kept.append(row)

    # ── 和上一次快照比名次 ────────────────────────────────
    prev_rank: dict[str, int] = {}
    prev_rows: list[dict] = []
    if prev:
        for r in _load_rows(prev["id"]):
            if r["is_ad"]:
                continue
            prev_rank[r["item_id"]] = r["rank"]
            prev_rows.append(r)
    current_ids = {row["item_id"] for row in kept}
    delta_count = {"up": 0, "down": 0, "same": 0, "new_in": 0, "out": 0}

    def _delta_of(row: dict) -> int | None:
        if row["is_ad"] or not prev_rank:
            return None
        before = prev_rank.get(row["item_id"])
        if before is None:
            return None
        return int(before) - int(row["rank"])

    groups: dict[str, dict] = {}

    def _group(name: str) -> dict:
        return groups.setdefault(
            name,
            {"shop_name": name, "shop_id": None, "count": 0, "best_rank": None,
             "sales_sum": 0, "items": [], "new_count": 0, "out_count": 0},
        )

    for row in kept:
        name = (row.get("shop_name") or "").strip() or "（未识别店铺）"
        group = _group(name)
        delta = _delta_of(row)
        if delta is not None:
            delta_count["up" if delta > 0 else "down" if delta < 0 else "same"] += 1
        elif prev:
            delta_count["new_in"] += 1
        group["count"] += 1
        group["items"].append(
            {
                "rank": row["rank"],
                "raw_rank": row["raw_rank"],
                "title": row["title"],
                "price": row["price"],
                "sales_text": row["sales_text"],
                "sales_value": row["sales_value"],
                "url": row["url"],
                "item_id": row["item_id"],
                "is_ad": row["is_ad"],
                "is_new": row["is_new"],
                "first_seen_at": row["first_seen_at"],
                "prev_rank": prev_rank.get(row["item_id"]),
                "delta": delta,
            }
        )
        if row["is_new"]:
            group["new_count"] += 1
        if group["best_rank"] is None or (row["rank"] and row["rank"] < group["best_rank"]):
            group["best_rank"] = row["rank"] or None
        group["sales_sum"] += int(row["sales_value"] or 0)

    # 上次在榜、这次掉出去的商品：也算信号，接在对应店铺的最后一条（标「掉出」）
    if prev:
        for old in prev_rows:
            if old["item_id"] in current_ids:
                continue
            if price_on and old["price"] is not None:
                if (price_min is not None and old["price"] < price_min) or (
                    price_max is not None and old["price"] > price_max
                ):
                    continue
            name = (old.get("shop_name") or "").strip() or "（未识别店铺）"
            group = _group(name)
            group["items"].append(
                {
                    "rank": None,
                    "raw_rank": old["raw_rank"],
                    "title": old["title"],
                    "price": old["price"],
                    "sales_text": old["sales_text"],
                    "sales_value": old["sales_value"],
                    "url": old["url"],
                    "item_id": old["item_id"],
                    "is_ad": 0,
                    "is_new": 0,
                    "first_seen_at": old["first_seen_at"],
                    "prev_rank": old["rank"],
                    "delta": None,
                    "dropped": 1,
                }
            )
            group["out_count"] += 1
            delta_count["out"] += 1

    shops = sorted(
        groups.values(),
        key=lambda g: (g["best_rank"] or 9999, -g["count"], g["shop_name"]),
    )
    return {
        "total": len(kept),
        "prev_run_id": prev["id"] if prev else None,
        "prev_finished_at": prev["finished_at"] if prev else None,
        "prev_ago_days": days_since(prev["finished_at"]) if prev else None,
        "delta": delta_count,
        "ads_hidden": ads_hidden,
        "ads_total": ads_total,
        "price_hidden": price_hidden,
        "all_rows": all_rows,
        "shops": shops,
    }


NEW_BASELINE_KEY = "__new_items__"


def new_baseline() -> str | None:
    return get_viewed(NEW_BASELINE_KEY)


def new_items(since: str | None = None) -> dict:
    """新品视图：某个时间点之后第一次见到的商品，配上它最近一次上榜的名次。

    基线默认取「上次打开新品视图的时间」，没有就用「7 天前」。
    """
    baseline = since or new_baseline()
    since_dt = _parse_iso(baseline)
    if since_dt is None:
        since_dt = _now().replace(microsecond=0) - timedelta(days=7)
        baseline = since_dt.isoformat()

    sql = """
        SELECT i.platform, i.item_id, i.title, i.first_seen_at,
               s.rank, s.price, s.sales_text, s.sales_value, s.shop_name,
               COALESCE(s.url, i.url) AS url,
               k.query, r.id AS run_id, r.finished_at
        FROM items i
        JOIN (
            SELECT platform, item_id, MAX(run_id) AS run_id
            FROM snapshot_rows WHERE is_ad = 0
            GROUP BY platform, item_id
        ) m ON m.platform = i.platform AND m.item_id = i.item_id
        JOIN snapshot_rows s ON s.run_id = m.run_id AND s.item_id = i.item_id
        JOIN runs r ON r.id = s.run_id
        JOIN keywords k ON k.id = r.keyword_id
        ORDER BY i.first_seen_at DESC, s.rank ASC
        LIMIT 2000
    """
    with db.connect() as conn:
        raw = [dict(r) for r in conn.execute(sql)]
    # 时间戳带不同时区偏移，统一解析后比较（纯字符串比较会错）
    rows = []
    for row in raw:
        first_dt = _parse_iso(row["first_seen_at"])
        if first_dt is not None and first_dt > since_dt:
            rows.append(row)

    by_platform: dict[str, dict] = {}
    for row in rows:
        code = row["platform"]
        bucket = by_platform.setdefault(code, {"platform": code, "count": 0, "items": []})
        age = days_since(row["first_seen_at"])
        bucket["items"].append(
            {
                "item_id": row["item_id"],
                "title": row["title"],
                "url": row["url"],
                "price": row["price"],
                "sales_text": row["sales_text"],
                "sales_value": row["sales_value"],
                "shop_name": row["shop_name"],
                "rank": row["rank"],
                "query": row["query"],
                "first_seen_at": row["first_seen_at"],
                "age_days": age,
            }
        )
        bucket["count"] += 1

    names = {p["code"]: p["name"] for p in list_platforms(only_enabled=True)}
    columns = []
    for code in [c for c in platform_order() if c in names or c in by_platform]:
        bucket = by_platform.get(code, {"platform": code, "count": 0, "items": []})
        bucket["name"] = names.get(code, code)
        columns.append(bucket)
    return {
        "ok": True,
        "since": baseline,
        "since_days": days_since(baseline),
        "total": len(rows),
        "columns": columns,
    }
