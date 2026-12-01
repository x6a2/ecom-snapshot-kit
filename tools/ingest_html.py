"""离线入库：把保存下来的 HTML 喂进同一条解析/入库流水线（调试/验证用）。

    cd ecom-snapshot-kit
    .venv\\Scripts\\python.exe tools\\ingest_html.py --platform example --keyword 关键词 --file page.html
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from store import db  # noqa: E402
from engine.ingest import ingest_html  # noqa: E402

# 控制台默认 GBK，打印 ¥ 会炸；强制 UTF-8 并容忍不可编码字符
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--platform", required=True)
    parser.add_argument("--keyword", required=True)
    parser.add_argument("--file", required=True)
    parser.add_argument("--url", default="")
    args = parser.parse_args()

    html = Path(args.file).read_text(encoding="utf-8", errors="ignore")
    db.init_db()
    summary = ingest_html(args.platform, args.keyword, html, url=args.url)

    print(f"run_id={summary['run_id']} status={summary['status']} nodes={summary['node_count']} "
          f"parsed={summary['parsed']} ads={summary['ads']} saved={summary['saved']}")
    if summary["error"]:
        print("error:", summary["error"])
    print()
    for row in summary["preview"]:
        print(f"#{row['rank']}  ¥{row['price']}  {row['shop_name']}  [{row['sales_text']}]")
        print(f"     {row['title']}")
        print(f"     {row['url']}")
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
