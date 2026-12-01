"""店铺视图的查询层。

口径（与文档 6.2 / 7.3 对齐）：
- 只看**每个「关键词 × 平台」的最近一次有结果的抓取**，不做跨快照累加，避免老数据撑大店铺分
- 上榜商品数 = 这些快照里该店铺出现的**不同商品**数
- 店铺分 = 上榜商品数 × (基准名次 − 平均名次)，基准名次取「该平台这一页的条数 + 1」
  （基准跟着「一页条数 + 1」走，因此不同平台不可直接比分数。
   所以基准按实际页容量算，仍然只在同平台内可比）
- 候选 = 近 N 天在任一关键词前 40 名里出现 ≥ 2 次，且没被人工标成「监控中 / 已忽略」
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

from store import db
from app.config import list_platforms, load_settings
from engine.search import platform_order, _parse_iso, days_since

STATUSES = ("candidate", "watched", "ignored")
STATUS_LABEL = {"candidate": "候选", "watched": "监控中", "ignored": "已忽略"}
DEFAULT_RANK_BASE = 41
CANDIDATE_HITS = 2
CANDIDATE_WINDOW_DAYS = 7


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _latest_runs_sql() -> str:
    """每个 (platform, keyword) 的最近一次成功抓取。"""
    return """
        SELECT r.id
        FROM runs r
        JOIN (
            SELECT platform, keyword_id, MAX(finished_at) AS mx
            FROM runs
            WHERE status IN ('ok', 'partial') AND finished_at IS NOT NULL
            GROUP BY platform, keyword_id
        ) m ON m.platform = r.platform AND m.keyword_id = r.keyword_id AND m.mx = r.finished_at
        WHERE r.status IN ('ok', 'partial')
    """


def _rows_within(conn: sqlite3.Connection, since_dt: datetime | None) -> list[dict]:
    """最近一次快照里的自然结果 + 商品的 first_seen（判断新品用）。"""
    sql = f"""
        SELECT s.platform, s.shop_name, s.item_id, s.rank, s.run_id,
               i.first_seen_at, r.finished_at
        FROM snapshot_rows s
        JOIN runs r ON r.id = s.run_id
        LEFT JOIN items i ON i.platform = s.platform AND i.item_id = s.item_id
        WHERE s.is_ad = 0 AND s.run_id IN ({_latest_runs_sql()})
    """
    rows = [dict(r) for r in conn.execute(sql)]
    if since_dt is None:
        return rows
    kept = []
    for row in rows:
        dt = _parse_iso(row.get("finished_at"))
        if dt is not None and dt >= since_dt:
            kept.append(row)
    return kept


def _shop_status_map(conn: sqlite3.Connection) -> dict[tuple[str, str], dict]:
    """(platform, shop_name) → {status, note}，来自 shops 表。"""
    out: dict[tuple[str, str], dict] = {}
    for row in conn.execute("SELECT platform, shop_name, shop_id, status, note FROM shops"):
        out[(row["platform"], row["shop_name"])] = dict(row)
        if row["shop_id"] != row["shop_name"]:
            out.setdefault((row["platform"], row["shop_id"]), dict(row))
    return out


def shop_rows(days: int = 30) -> dict[str, list[dict]]:
    """按平台汇总店铺画像。days=0 表示不设时间窗（用全部最近快照）。"""
    since_dt = _now() - timedelta(days=days) if days else None
    names = {p["code"]: p["name"] for p in list_platforms(only_enabled=True)}
    out: dict[str, list[dict]] = {}

    with db.connect() as conn:
        rows = _rows_within(conn, since_dt)
        status_map = _shop_status_map(conn)

    # 每平台的「基准名次」= 这一页出现过的最深名次 + 1
    base: dict[str, int] = {}
    for row in rows:
        if row["rank"]:
            base[row["platform"]] = max(base.get(row["platform"], 0), int(row["rank"]) + 1)

    buckets: dict[tuple[str, str], dict] = {}
    for row in rows:
        platform = row["platform"]
        name = (row.get("shop_name") or "").strip() or "（未识别店铺）"
        bucket = buckets.setdefault(
            (platform, name),
            {"platform": platform, "shop_name": name, "ranks": set(), "items": set(),
             "new_items": set(), "last_at": None},
        )
        if row["item_id"]:
            bucket["items"].add(row["item_id"])
            first_dt = _parse_iso(row.get("first_seen_at"))
            if first_dt is not None and (since_dt is None or first_dt >= since_dt):
                bucket["new_items"].add(row["item_id"])
        if row["rank"]:
            bucket["ranks"].add((int(row["rank"]), row["item_id"]))
        finished = row.get("finished_at")
        if finished and (bucket["last_at"] is None or finished > bucket["last_at"]):
            bucket["last_at"] = finished

    for (platform, name), bucket in buckets.items():
        # 同一商品在多个关键词里出现时，取它最好的那次名次
        best_by_item: dict[str, int] = {}
        for rank, item_id in bucket["ranks"]:
            if item_id and (item_id not in best_by_item or rank < best_by_item[item_id]):
                best_by_item[item_id] = rank
        ranks = list(best_by_item.values())
        item_count = len(ranks)
        avg_rank = round(sum(ranks) / item_count, 2) if ranks else None
        base_rank = base.get(platform, DEFAULT_RANK_BASE)
        score = None
        if avg_rank is not None:
            score = int(round(item_count * max(0.0, base_rank - avg_rank)))
        info = status_map.get((platform, name)) or {}
        # 没人工标过时：够候选条件才叫「候选」，1 件的店不硬凑成候选
        status = info.get("status")
        if status == "candidate" and item_count < CANDIDATE_HITS:
            status = None   # 早期入库时所有店都写成 candidate，这里按当前上榜数纠正
        out.setdefault(platform, []).append(
            {
                "platform": platform,
                "platform_name": names.get(platform, platform),
                "shop_name": name,
                "shop_id": info.get("shop_id"),
                "item_count": item_count,
                "best_rank": min(ranks) if ranks else None,
                "avg_rank": avg_rank,
                "base_rank": base_rank,
                "score": score,
                "new_count": len(bucket["new_items"]),
                "status": status,
                "status_label": STATUS_LABEL.get(status, "") if status else "",
                "candidate": item_count >= CANDIDATE_HITS,
                "last_at": bucket["last_at"],
                "last_days": days_since(bucket["last_at"]),
                "note": info.get("note"),
            }
        )
    for shops in out.values():
        shops.sort(key=lambda s: (s["score"] or 0, s["item_count"]), reverse=True)
    return out


def shop_view(days: int = 30, min_count: int = 0, max_rank: int = 0,
              watched_only: bool = False, new_only: bool = False) -> dict:
    names = {p["code"]: p["name"] for p in list_platforms(only_enabled=True)}
    mine = {str(m.get("name") or "").strip() for m in load_settings().get("my_shops") or []}
    grouped = shop_rows(days=days)
    columns = []
    for code in [c for c in platform_order() if c in names or c in grouped]:
        shops = grouped.get(code, [])
        if min_count:
            shops = [s for s in shops if s["item_count"] >= min_count]
        if max_rank:
            shops = [s for s in shops if s["best_rank"] is not None and s["best_rank"] <= max_rank]
        if watched_only:
            shops = [s for s in shops if s["status"] == "watched"]
        if new_only:
            shops = [s for s in shops if s["new_count"] > 0]
        for shop in shops:
            shop["is_mine"] = shop["shop_name"] in mine
        columns.append(
            {
                "platform": code,
                "name": names.get(code, code),
                "base_rank": shops[0]["base_rank"] if shops else DEFAULT_RANK_BASE,
                "count": len(shops),
                "shops": shops,
            }
        )
    return {
        "ok": True,
        "days": days,
        "filters": {
            "min_count": min_count,
            "max_rank": max_rank,
            "watched_only": watched_only,
            "new_only": new_only,
        },
        "columns": columns,
        "total": sum(c["count"] for c in columns),
        "my_shops": sorted(x for x in mine if x),
    }


def set_shop_status(platform: str, shop_name: str, status: str, note: str | None = None) -> dict:
    """勾「监控 / 忽略 / 候选」，写回 shops.status（行不存在就补一行）。"""
    if status not in STATUSES:
        return {"ok": False, "error": f"状态只能是 {'/'.join(STATUSES)}"}
    name = (shop_name or "").strip()
    if not name:
        return {"ok": False, "error": "缺少店铺名"}
    ts = _now().replace(microsecond=0).isoformat()
    with db.connect() as conn:
        row = conn.execute(
            "SELECT id FROM shops WHERE platform = ? AND (shop_name = ? OR shop_id = ?)",
            (platform, name, name),
        ).fetchone()
        if row:
            conn.execute(
                "UPDATE shops SET status = ?, note = COALESCE(?, note) WHERE id = ?",
                (status, note, row["id"]),
            )
        else:
            conn.execute(
                """INSERT INTO shops(platform, shop_id, shop_name, status, hit_count, best_rank,
                                     first_seen_at, note)
                   VALUES(?,?,?,?,0,NULL,?,?)""",
                (platform, name, name, status, ts, note),
            )
        conn.commit()
    return {"ok": True, "platform": platform, "shop_name": name, "status": status,
            "status_label": STATUS_LABEL[status]}


def refresh_candidates(days: int = CANDIDATE_WINDOW_DAYS) -> dict:
    """把「近 N 天上榜 ≥2 次」的店铺标成候选，同时刷新 hit_count / best_rank。

    人工标过的「监控中 / 已忽略」不动。
    """
    since_dt = _now() - timedelta(days=days)
    with db.connect() as conn:
        rows = _rows_within(conn, since_dt)
        stats: dict[tuple[str, str], dict] = {}
        for row in rows:
            if not row["rank"] or not row["item_id"]:
                continue
            key = (row["platform"], (row.get("shop_name") or "").strip() or "（未识别店铺）")
            st = stats.setdefault(key, {"items": set(), "best": None, "hit": 0})
            st["items"].add(row["item_id"])
            st["hit"] += 1
            if st["best"] is None or row["rank"] < st["best"]:
                st["best"] = row["rank"]

        promoted = 0
        for (platform, name), st in stats.items():
            hit_count = len(st["items"])
            row = conn.execute(
                "SELECT id, status FROM shops WHERE platform = ? AND (shop_name = ? OR shop_id = ?)",
                (platform, name, name),
            ).fetchone()
            if row:
                status = row["status"]
                new_status = status
                if status not in ("watched", "ignored"):
                    if hit_count >= CANDIDATE_HITS:
                        new_status = "candidate"
                        if status != "candidate":
                            promoted += 1
                    else:
                        new_status = None   # 掉到 1 件的，退回「未标记」
                conn.execute(
                    "UPDATE shops SET hit_count = ?, best_rank = ?, status = ? WHERE id = ?",
                    (hit_count, st["best"], new_status, row["id"]),
                )
            else:
                ts = _now().replace(microsecond=0).isoformat()
                conn.execute(
                    """INSERT INTO shops(platform, shop_id, shop_name, status, hit_count, best_rank,
                                         first_seen_at)
                       VALUES(?,?,?,?,?,?,?)""",
                    (platform, name, name,
                     "candidate" if hit_count >= CANDIDATE_HITS else None,
                     hit_count, st["best"], ts),
                )
                if hit_count >= CANDIDATE_HITS:
                    promoted += 1
        conn.commit()
        total = conn.execute("SELECT COUNT(*) FROM shops").fetchone()[0]
        candidates = conn.execute(
            "SELECT COUNT(*) FROM shops WHERE status = 'candidate'"
        ).fetchone()[0]
    return {"ok": True, "days": days, "shops": total, "candidates": candidates,
            "promoted": promoted}
