"""框架自测：用一个假平台（config/platforms/example.yaml 的占位选择器）跑通全链路。

证明的是「平台差异全在 yaml 里」：引擎、存储、视图都不知道自己抓的是哪个站。
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

import yaml

from app import config
from app.paths import PLATFORMS_DIR
from engine import ingest, parsing, search, shops
from store import db
from tests.fixture_example import build_example_html


class KitTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        root = Path(self.tmp.name)
        self.db_path = root / "test.db"
        self._old_db = db.DB_PATH
        db.DB_PATH = self.db_path

        # 把 example.yaml 复制成临时平台配置并打开开关
        cfg = yaml.safe_load((PLATFORMS_DIR / "example.yaml").read_text(encoding="utf-8"))
        cfg["enabled"] = True
        (root / "example.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
        self._old_platforms = config.PLATFORMS_DIR
        config.PLATFORMS_DIR = root
        db.init_db()

    def tearDown(self) -> None:
        db.DB_PATH = self._old_db
        config.PLATFORMS_DIR = self._old_platforms
        self.tmp.cleanup()

    def test_extract(self) -> None:
        platform = config.get_platform("example")
        rows, stats = parsing.extract_items(build_example_html(), platform, "https://www.shop.example.test/search")
        self.assertEqual(stats["node_count"], 3)
        self.assertEqual(stats["parsed"], 3)
        self.assertEqual(rows[0]["item_id"], "1001")
        self.assertEqual(rows[0]["price"], 31.5)
        self.assertEqual(rows[0]["sales_value"], 400)
        self.assertEqual(rows[0]["shop_name"], "样例旗舰店")
        self.assertEqual(rows[0]["url"], "https://www.shop.example.test/item/1001")
        self.assertEqual(rows[2]["is_ad"], 1)

    def test_ingest_and_views(self) -> None:
        first = ingest.ingest_html("example", "示例词", build_example_html(),
                                   url="https://www.shop.example.test/search?q=x")
        self.assertEqual(first["status"], "ok")
        self.assertEqual(first["saved"], 2)          # 广告不算自然结果
        self.assertEqual(first["ads"], 1)
        self.assertEqual(first["stored"], 3)

        with db.session() as conn:
            ranks = [r[0] for r in conn.execute(
                "SELECT rank FROM snapshot_rows ORDER BY raw_rank").fetchall()]
        self.assertEqual(ranks, [1, 2, 0])           # 广告 rank=0，不占名次

        view = search.search_view("示例词")
        self.assertEqual(len(view["columns"]), 1)
        col = view["columns"][0]
        self.assertEqual(col["platform"], "example")
        self.assertEqual(col["total"], 2)
        self.assertEqual(len(col["shops"]), 2)

        grouped = shops.shop_rows()
        self.assertIn("example", grouped)
        self.assertEqual(grouped["example"][0]["item_count"], 1)

    def test_second_snapshot_is_appended(self) -> None:
        ingest.ingest_html("example", "示例词", build_example_html())
        ingest.ingest_html("example", "示例词", build_example_html())
        with db.session() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM snapshot_rows").fetchone()[0], 6)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM items").fetchone()[0], 3)


if __name__ == "__main__":
    unittest.main()
