# ecom-snapshot-kit

用**你自己的浏览器**抓电商搜索结果页，把榜单按快照存进本地 SQLite，然后看三个视图：
谁卖得好、哪家店在上新、跨平台名次差。

框架本身不认识任何具体的站。平台差异**全部**在这个文件里：
`config/platforms/*.yaml`（选择器、URL 模板、翻页方式）。想抓一个新站，复制一份
`example.yaml` 改成你的站就行，代码一行不用动。

```
你的浏览器（已登录）+ MV3 扩展
        │  读取搜索结果页 DOM（不注入、不改页面、不模拟登录）
        ▼
  本地 FastAPI（127.0.0.1:8787）
        │  解析 → 快照入库（只追加，从不覆盖）
        ▼
   data/monitor.db（SQLite）+ 单页前端（搜索视图 / 新品 / 店铺）
```

## 为什么是「半自动」

平台会识别自动化浏览器（指纹、CDP 连接、异常的滚动节奏）。用 Playwright/Selenium
自启浏览器去登录抓列表，几乎必进验证页，而且有封号风险。

这个工具反过来：**浏览器是你自己的，扩展只是读页面**。页面由人来打开、由人来过验证，
扩展负责「读一份 DOM → POST 给本地服务」。慢一点，但不会被判成机器人，也不需要任何
账号凭证。

## 快速开始

需要 Python 3.11+（3.12 推荐）和 Edge 或 Chrome。

1. **起服务**：双击 `start.bat`。首次会自动建 `.venv` 并装依赖，然后开
   http://127.0.0.1:8787
2. **装扩展**：双击 `装扩展.bat`（或手动打开 `edge://extensions` → 打开「开发人员模式」→
   「加载解压缩的扩展」→ 选 `extension/` 目录）。
   装之前在 `extension/manifest.json` 的 `host_permissions` 里加上你要抓的站，例如
   `"https://你的站.example/*"`（本地服务那两个不用动）。权限只影响「能不能读那个站的页面」，
   所以这里故意不预置任何站。
3. **写平台配置**：把 `config/platforms/example.yaml` 复制成 `config/platforms/你的站.yaml`，
   改 `code` / `name` / `url_template` / 选择器，再把 `enabled` 设成 `true`
4. **抓一次**：在浏览器里打开你站的搜索结果页（登录、排序都按你要的设好）→ 点扩展图标 →
   「只读当前标签页」。成功会提示「入库 N 条」
5. **看结果**：回到 http://127.0.0.1:8787 刷新，选关键词

> 网页上的「抓取」按钮是整批模式：扩展会在后台开自己的标签页，按关键词逐个导航。
> 有的站需要手动点「销量」排序或过验证码，所以扩展也支持「只读当前标签页」这条手动路径。

## 怎么填自己的平台配置

`config/platforms/example.yaml` 里每个字段都有注释，重点几个：

| 字段 | 作用 |
|---|---|
| `code` / `name` / `enabled` | 机器名（出现在 URL 和库里）/ 显示名 / 是否启用 |
| `search.url_template` | `{kw}` 关键词、`{page}` 页码，其余按你的站填 |
| `search.sort_click` / `sort_text` | 进页面后先点哪个排序（CSS 选择器；填文字则按可见文字点最内层元素） |
| `search.take` | `null` = 这一页过滤后全要；数字 = 只要前 N 条 |
| `selectors.item_list` | 列表容器（一个卡片 = 一个元素）。**这是唯一必须填对的选择器** |
| `selectors.title/price/sales/shop/link` | 卡片内的字段；支持写多个（`selectors_alt` 是兜底列表） |
| `title_attr` | 标题从元素的 `title` 属性读（很多站文本被截断成省略号） |
| `item_id` | `source: attribute` 直接读属性（如 `data-id`），或 `source: href` 用正则从链接里抠；`fallback: fingerprint` 表示用「店名+标题」算指纹当 id（站上拿不到稳定 id 时） |
| `item_url_template` | 页面里没有商品链接时，用 id 拼出详情页 URL；`null` = 直接用卡片里的链接 |
| `shop_leaf_regex` | 店铺元素里还混着「3年老店」这类装饰时，用正则从最内层文本里挑真店名 |
| `sales_leaf_regex` | 同上，销量文案被拆成多段时用 |
| `ad_text` / `ad_href_regex` | 怎么认广告（文本含「广告」或链接域名是竞价域名）。广告会入库但 `rank=0`，不占名次 |

调试两个工具：

```
# 把一份存下来的 HTML 喂进解析器，看看能抠出什么
python tools\ingest_html.py --platform 你的code --keyword 关键词 --file page.html

# 打印最近一次抓取的前 N 条
python tools\show_last.py 5
```

选择器不对时，最省事的办法是让扩展「只读当前标签页」故意失败一次，HTML 会存到
`data/failed/`，然后拿它慢慢调 `example.yaml` 的副本。

## 目录

```
app/          进程外壳：FastAPI 装配、配置加载、路径、启动入口（与平台无关）
engine/       引擎：解析调度、入库、快照对比、店铺聚合（与平台无关）
store/        SQLite schema 与连接
web/          单页前端（三个视图，无构建链）
config/       settings.example.yaml + platforms/example.yaml
extension/    MV3 扩展：读页面 → POST
tools/        离线入库、查看最近结果
tests/        用 example.yaml 的假平台跑通全链路自测
dist/         打包产物（不进 git）
```

## 数据语义（重要）

- **快照只追加**：每次抓取是一个 `run`，每个商品在每个 run 里有一行 `snapshot_rows`。
  同一关键词抓 10 次就是 10 组快照，历史永不覆盖 —— 这是「名次升降」和「什么时候第一次
  见到」的唯一来源。
- **`rank` 是过滤后的名次**：广告行 `rank=0` 且 `is_ad=1`；价格过滤只影响视图不改库。
- **`first_seen_at`** 只在商品第一次出现时写。视图里的「新」= `first_seen_at` 晚于「你上次
  打开这个关键词的时间」（存在 `ui_state` 里，存在库里，跟着数据走）。
- **店铺分** = 上榜商品数 × (基准名次 − 平均名次)，基准名次 = 该平台一页条数 + 1。
  只用于同一平台内排序，跨平台不可比。
- 统计只取每个「关键词 × 平台」**最近一次**快照，不跨快照累加。

## 自测

```
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

3 个用例：用假平台（`example.yaml` 的占位选择器）验证解析、入库（广告不占名次）、
二次抓取是追加而不是覆盖。跑通说明「平台差异确实只在 yaml 里」。

## 已知限制

- 扩展整批模式最快 30 秒才接单（MV3 service worker 会被回收，只能靠 alarm，Chrome 最短 30 秒）
- 改了扩展代码必须在 `edge://extensions` 点「重新加载」
- 页面结构一改，选择器就要跟着改（这是这类工具的固有成本，不是 bug）
- 店铺「新品数」用的是跨关键词的 `first_seen_at`，没有平台的新品标签可用
- 不做定时任务、不做跨平台销量归一化、不自动登录、不绕验证

## 许可

MIT，见 `LICENSE`。
