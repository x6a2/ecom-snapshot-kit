"""抓取入库流水线：一次 /api/ingest = 一条 run + 一批只追加的 snapshot_rows。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from store import db
from app.config import get_platform, load_settings
from engine.parsing import extract_items
from app.paths import FAILED_DIR, ensure_dirs


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _ensure_keyword(conn, keyword: str) -> int:
    row = conn.execute("SELECT id FROM keywords WHERE query = ?", (keyword,)).fetchone()
    if row:
        return int(row["id"])
    cur = conn.execute(
        "INSERT INTO keywords(query, group_name, source, enabled, created_at) VALUES(?,?,?,?,?)",
        (keyword, None, "manual", 1, now_iso()),
    )
    return int(cur.lastrowid)


def _upsert_item(conn, row: dict, ts: str) -> None:
    conn.execute(
        """
        INSERT INTO items(platform, item_id, shop_id, title, url, first_seen_at, last_seen_at)
        VALUES(?,?,?,?,?,?,?)
        ON CONFLICT(platform, item_id) DO UPDATE SET
            title        = COALESCE(NULLIF(excluded.title, ''), items.title),
            url          = COALESCE(NULLIF(excluded.url, ''), items.url),
            shop_id      = COALESCE(NULLIF(excluded.shop_id, ''), items.shop_id),
            last_seen_at = excluded.last_seen_at
        """,
        (
            row["platform"],
            row["item_id"],
            row["shop_id"],
            row["title"],
            row["url"],
            ts,   # first_seen_at 只在首次插入时生效
            ts,
        ),
    )


def _upsert_shop(conn, row: dict, ts: str) -> None:
    if not row.get("shop_name"):
        return
    shop_id = row.get("shop_id") or row["shop_name"]
    conn.execute(
        """
        INSERT INTO shops(platform, shop_id, shop_name, status, hit_count, best_rank, first_seen_at)
        VALUES(?,?,?,'candidate',0,NULL,?)
        ON CONFLICT(platform, shop_id) DO UPDATE SET
            shop_name = excluded.shop_name
        """,
        (row["platform"], shop_id, row["shop_name"], ts),
    )


def _save_failed_html(platform: str, keyword: str, html: str) -> str | None:
    ensure_dirs()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    safe_kw = "".join(ch if ch.isalnum() else "_" for ch in keyword)[:40]
    path = Path(FAILED_DIR) / f"{stamp}_{platform}_{safe_kw}.html"
    try:
        path.write_text(html, encoding="utf-8")
        return str(path)
    except Exception:
        return None


def ingest_html(
    platform_code: str,
    keyword: str,
    html: str,
    url: str = "",
    captured_at: str | None = None,
) -> dict:
    """解析一页 HTML → 入库。返回本次 run 的摘要（供 /api/ingest 与 CLI 复用）。"""
    platform = get_platform(platform_code)
    settings = load_settings()
    filt = settings["filter"]
    ts = captured_at or now_iso()
    # take 为 null = 第一页筛选后全要（2026-12 起不再截断到 40 条）
    raw_take = platform["search"].get("take")
    take = int(raw_take) if raw_take else None

    rows, stats = extract_items(html, platform, base_url=url)

    # 广告行照样入库（is_ad=1、rank=0），但默认不参与排名与视图。
    # 理由：广告位是「谁在砸钱」的有效信息，有的平台首页大半是广告，
    # 全丢掉就看不见真实竞争格局了；默认视图只看自然位次，开关打开才看广告。
    organic = [r for r in rows if not r["is_ad"]]
    ads = [r for r in rows if r["is_ad"]]

    price_removed = 0
    if filt.get("price_filter_on"):
        low = filt.get("price_min")
        high = filt.get("price_max")

        def keep(r):
            price = r.get("price")
            if price is None:
                return False
            if low is not None and price < float(low):
                return False
            if high is not None and price > float(high):
                return False
            return True

        before = len(organic) + len(ads)
        organic = [r for r in organic if keep(r)]
        ads = [r for r in ads if keep(r)]
        price_removed = before - len(organic) - len(ads)

    selected = organic[:take] if take else organic
    # rank=0 表示「广告，不参与排名」；自然结果从 1 连续编号
    stored_rows = [(rank, row) for rank, row in enumerate(selected, start=1)]
    stored_rows += [(0, row) for row in ads]
    ranked_count = len(stored_rows)

    with db.session() as conn:
        keyword_id = _ensure_keyword(conn, keyword)
        cur = conn.execute(
            "INSERT INTO runs(platform, keyword_id, started_at) VALUES(?,?,?)",
            (platform_code, keyword_id, ts),
        )
        run_id = int(cur.lastrowid)

        for rank, row in stored_rows:
            _upsert_item(conn, row, ts)
            _upsert_shop(conn, row, ts)
            conn.execute(
                """
                INSERT INTO snapshot_rows(
                    run_id, rank, raw_rank, platform, item_id, title, price,
                    sales_text, sales_value, is_ad, shop_name, url
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    run_id, rank, row["raw_rank"], row["platform"], row["item_id"],
                    row["title"], row["price"], row["sales_text"], row["sales_value"],
                    row["is_ad"], row["shop_name"], row["url"],
                ),
            )

        if not selected:
            status = "failed"
            error = f"未解析到商品（节点 {stats['node_count']} 个，跳过 {stats['skipped']}，广告 {len(ads)}）"
            failed_path = _save_failed_html(platform_code, keyword, html)
            if failed_path:
                error += f"；HTML 已存 {failed_path}"
        elif (take is not None and len(selected) < min(take, len(rows))) or stats["skipped"]:
            status = "partial"
            error = None
        else:
            status = "ok"
            error = None

        conn.execute(
            "UPDATE runs SET finished_at = ?, status = ?, error = ? WHERE id = ?",
            (now_iso(), status, error, run_id),
        )

        preview = [
            {
                "rank": rank,
                "title": row["title"],
                "price": row["price"],
                "shop_name": row["shop_name"],
                "sales_text": row["sales_text"],
                "sales_value": row["sales_value"],
                "url": row["url"],
            }
            for rank, row in enumerate(selected[:5], start=1)
        ]

    # 抓完顺手刷新候选（近 7 天上榜 ≥2 次的店铺），失败也不影响入库
    candidates = None
    try:
        from engine.shops import refresh_candidates

        candidates = refresh_candidates()
    except Exception as exc:  # noqa: BLE001 - 候选刷新是附带动作
        candidates = {"ok": False, "error": str(exc)[:200]}

    return {
        "ok": bool(selected),
        "run_id": run_id,
        "platform": platform_code,
        "keyword": keyword,
        "status": status,
        "error": error,
        "node_count": stats["node_count"],
        "parsed": stats["parsed"],
        "ads": len(ads),
        "price_removed": price_removed,
        "saved": len(selected),
        "stored": ranked_count,
        "take": take,
        "preview": preview,
        "candidates": candidates,
    }
