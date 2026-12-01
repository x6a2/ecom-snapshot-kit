"""本地 FastAPI 服务：只监听 127.0.0.1，供浏览器扩展与本地界面调用。"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from store import db
from engine import search as search_mod
from engine import shops as shops_mod
from .config import ConfigError, get_platform, list_platforms, load_settings
from engine.ingest import ingest_html
from .paths import WEB_DIR, ensure_dirs

APP_VERSION = "0.1.0"

app = FastAPI(title="ecom-snapshot-kit", version=APP_VERSION)

# 扩展的 service worker 会从 chrome-extension:// 发起请求；服务只在本机监听。
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def _startup() -> None:
    ensure_dirs()
    db.init_db()


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "version": APP_VERSION}


@app.get("/api/platforms")
def platforms() -> dict:
    """扩展启动时要的一套配置：URL 模板、选择器、点击/滚动要求。"""
    try:
        items = list_platforms(only_enabled=True)
    except ConfigError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {
        "ok": True,
        "platforms": [
            {
                "code": p["code"],
                "name": p["name"],
                "search": p["search"],
                "sort_click": p.get("sort_click"),
                "sort_text": p.get("sort_text"),
                "selectors": p["selectors"],
                "selectors_alt": p.get("selectors_alt") or {},
                "scroll": p.get("scroll", 0),
                # 下面是解析细节，扩展本身用不到，但带上便于排查配置是否生效
                "title_attr": p.get("title_attr"),
                "item_id": p.get("item_id"),
                "item_url_template": p.get("item_url_template"),
                "shop_id": p.get("shop_id"),
                "shop_leaf_regex": p.get("shop_leaf_regex"),
                "sales_leaf_regex": p.get("sales_leaf_regex"),
                "ad_text": p.get("ad_text") or [],
            }
            for p in items
        ],
        "batch": load_settings()["batch"],
    }


@app.post("/api/ingest")
def ingest(payload: dict[str, Any]) -> JSONResponse:
    platform = (payload.get("platform") or "").strip()
    keyword = (payload.get("keyword") or "").strip()
    html = payload.get("html") or ""
    if not platform or not keyword:
        raise HTTPException(status_code=400, detail="platform / keyword 必填")
    if not html:
        raise HTTPException(status_code=400, detail="html 为空")
    try:
        get_platform(platform)
    except ConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    summary = ingest_html(
        platform_code=platform,
        keyword=keyword,
        html=html,
        url=payload.get("url") or "",
        captured_at=payload.get("captured_at"),
    )
    return JSONResponse(summary)


@app.get("/api/last-capture")
def last_capture(platform: str | None = None, keyword: str | None = None) -> dict:
    sql = """
        SELECT r.id, r.platform, r.finished_at, r.status, k.query,
               (SELECT COUNT(*) FROM snapshot_rows s WHERE s.run_id = r.id) AS rows
        FROM runs r JOIN keywords k ON k.id = r.keyword_id
        WHERE r.finished_at IS NOT NULL
    """
    params: list[Any] = []
    if platform:
        sql += " AND r.platform = ?"
        params.append(platform)
    if keyword:
        sql += " AND k.query = ?"
        params.append(keyword)
    sql += " ORDER BY r.finished_at DESC LIMIT 1"
    with db.connect() as conn:
        row = conn.execute(sql, params).fetchone()
    if not row:
        return {"ok": True, "last": None}
    return {"ok": True, "last": dict(row)}


@app.get("/api/runs")
def runs(limit: int = 20) -> dict:
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT r.id, r.platform, k.query AS keyword, r.started_at, r.finished_at,
                   r.status, r.error,
                   (SELECT COUNT(*) FROM snapshot_rows s WHERE s.run_id = r.id) AS rows
            FROM runs r JOIN keywords k ON k.id = r.keyword_id
            ORDER BY r.id DESC LIMIT ?
            """,
            (max(1, min(limit, 200)),),
        ).fetchall()
    return {"ok": True, "runs": [dict(r) for r in rows]}


@app.get("/api/search")
def search(
    keyword: str = "",
    include_ads: int = 0,
    price_on: int = 0,
    price_min: float | None = None,
    price_max: float | None = None,
) -> dict:
    """搜索视图：某个关键词在各平台最新一次快照，按店铺分组。

    keyword 留空时只返回关键词列表（给下拉框），方便首屏调用。
    """
    kw = (keyword or "").strip()
    if not kw:
        return {"ok": True, "keyword": "", "columns": [], "keywords": search_mod.keyword_list(),
                "last_capture": None, "days_ago": None, "my_shops": [], "new_item_days": None}
    return search_mod.search_view(
        keyword=kw,
        include_ads=bool(include_ads),
        price_on=bool(price_on),
        price_min=price_min,
        price_max=price_max,
    )


@app.get("/api/new-items")
def new_items(since: str = "") -> dict:
    """新品视图：since 之后第一次见到的商品（默认用上次打开新品页的时间）。"""
    return search_mod.new_items(since=(since or "").strip() or None)


@app.post("/api/viewed")
def mark_viewed(payload: dict[str, Any]) -> dict:
    """记录「看过这个词」的时间点，下一次打开时用它当「新」的基线。

    前端只在切换关键词/打开新品页时调用（刷新、抓取完自动刷新都不调），
    否则刚抓到的商品会立刻被标成已读。
    """
    keyword = str((payload or {}).get("keyword") or "").strip()
    if not keyword:
        raise HTTPException(status_code=400, detail="缺 keyword")
    stamp = search_mod.set_viewed(keyword)
    return {"ok": True, "keyword": keyword, "viewed_at": stamp}


@app.get("/api/shops")
def shops(days: int = 30, min_count: int = 0, max_rank: int = 0,
          watched: int = 0, new_only: int = 0) -> dict:
    """店铺视图：上榜商品数 / 最好排名 / 店铺分 / 新品数 / 状态。"""
    return shops_mod.shop_view(
        days=max(0, int(days)),
        min_count=max(0, int(min_count)),
        max_rank=max(0, int(max_rank)),
        watched_only=bool(watched),
        new_only=bool(new_only),
    )


@app.post("/api/shops/status")
def shops_status(payload: dict[str, Any]) -> dict:
    """勾「监控 / 忽略 / 候选」，写回 shops.status。"""
    platform = str((payload or {}).get("platform") or "").strip()
    shop_name = str((payload or {}).get("shop_name") or "").strip()
    status = str((payload or {}).get("status") or "").strip()
    if not platform:
        raise HTTPException(status_code=400, detail="缺 platform")
    if status not in shops_mod.STATUSES:
        raise HTTPException(status_code=400,
                            detail=f"status 只能是 {'/'.join(shops_mod.STATUSES)}")
    result = shops_mod.set_shop_status(platform, shop_name, status,
                                       str((payload or {}).get("note") or "") or None)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error", "更新失败"))
    return result


@app.post("/api/shops/refresh")
def shops_refresh(days: int = 7) -> dict:
    """重算候选（近 N 天上榜 ≥2 次），人工标过的状态不动。"""
    return shops_mod.refresh_candidates(days=max(1, int(days)))


# ---------------------------------------------------------------- 抓取请求队列
# 网页上点「抓取」只是投一个请求，真正的采集仍由扩展在自己的标签页里串行完成。
# 服务只保存最近一个请求（内存即可：进程重启后请求作废，扩展会重新问）。
_QUEUE: dict[str, Any] = {"pending": None}


@app.post("/api/capture-request")
def capture_request(payload: dict[str, Any]) -> dict:
    platforms = [str(p).strip() for p in (payload.get("platforms") or []) if str(p).strip()]
    keywords = [str(k).strip() for k in (payload.get("keywords") or []) if str(k).strip()]
    if not platforms:
        raise HTTPException(status_code=400, detail="至少选一个平台")
    if not keywords:
        raise HTTPException(status_code=400, detail="至少填一个关键词")

    available = {p["code"] for p in list_platforms(only_enabled=True)}
    unknown = [p for p in platforms if p not in available]
    if unknown:
        raise HTTPException(status_code=400, detail=f"未知平台：{', '.join(unknown)}")

    batch = load_settings()["batch"]
    limit = int(batch.get("max_keywords_per_platform") or 20)
    if len(keywords) > limit:
        raise HTTPException(status_code=400, detail=f"每个平台最多 {limit} 个关键词，请分批")

    request = {
        "id": uuid.uuid4().hex[:10],
        "platforms": platforms,
        "keywords": keywords,
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "status": "pending",
    }
    _QUEUE["pending"] = request
    return {"ok": True, "request": request, "poll_hint": "扩展一般会在 30 秒内接单"}


@app.get("/api/capture-queue")
def capture_queue() -> dict:
    return {"ok": True, "pending": _QUEUE["pending"]}


@app.post("/api/capture-queue/ack")
def capture_ack(payload: dict[str, Any]) -> dict:
    request = _QUEUE["pending"]
    if not request or request["id"] != str(payload.get("id") or ""):
        return {"ok": False, "error": "请求已失效"}
    status = str(payload.get("status") or "claimed")
    request["status"] = status
    if payload.get("error"):
        request["error"] = str(payload["error"])
    if payload.get("done"):
        _QUEUE["pending"] = None
    return {"ok": True, "request": request}


@app.get("/")
def index():
    page = WEB_DIR / "index.html"
    if page.exists():
        from fastapi.responses import FileResponse

        return FileResponse(page)
    return JSONResponse({"ok": True, "message": "ecom-snapshot-kit 服务已启动（web/index.html 缺失）"})
