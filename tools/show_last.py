"""打印最近一次抓取的前 N 条，供人工核对（控制台是 GBK，这里强制 UTF-8 输出）。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from store import db  # noqa: E402


def main(argv: list[str]) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    n = int(argv[1]) if len(argv) > 1 else 5
    with db.session() as conn:
        run = conn.execute(
            """SELECT r.*, k.query FROM runs r JOIN keywords k ON k.id = r.keyword_id
               ORDER BY r.id DESC LIMIT 1"""
        ).fetchone()
        if not run:
            print("还没有任何抓取记录。")
            return 1
        rows = conn.execute(
            "SELECT * FROM snapshot_rows WHERE run_id = ? ORDER BY rank LIMIT ?",
            (run["id"], n),
        ).fetchall()
        total = conn.execute(
            "SELECT COUNT(*) AS c FROM snapshot_rows WHERE run_id = ?", (run["id"],)
        ).fetchone()["c"]

    print(f"run #{run['id']}  {run['platform']} · {run['query']}  "
          f"{run['started_at']}  status={run['status']}  共 {total} 条")
    if run["error"]:
        print(f"error: {run['error']}")
    print()
    for r in rows:
        sales = f"{r['sales_text']}（约 {r['sales_value']}）" if r["sales_text"] else "无销量文案"
        print(f"#{r['rank']:<3} ¥{r['price'] if r['price'] is not None else '-':<8} "
              f"{r['title']}\n     店铺：{r['shop_name']}　销量：{sales}\n     {r['url']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
