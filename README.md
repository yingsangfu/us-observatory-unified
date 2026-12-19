# 美国社会全景观察（统一旗舰版）

由原 `us-panorama-observatory`（8 大结构支柱观察站）与 `system-a-us-intel-app`（资讯聚合、美国社交节点与增量导入）合并去重而成的**单一仓库**。零 Codex 依赖、零框架构建、单一 SQLite + FTS5 数据库、单一本地端口 `8080`。

## 目录结构

```text
us-observatory-unified/
├── .github/workflows/update-and-check.yml   # 单一 3 小时自动抓取 + 自检 + GitHub Pages
├── data/observatory.db                      # 统一 SQLite + FTS5 数据库（含离线全文）
├── public/
│   ├── index.html                           # v2.0 融合人本工作台前端（含离线阅读器、导入/导出弹窗）
│   ├── manifest.json / sw.js / icon.svg     # PWA 离线安装支持
│   └── data/
│       ├── snapshot.json                    # 前端静态快照（含去重统计）
│       └── health.json                      # 抓取状态与健康检查结果
├── scripts/
│   ├── fetch_observatory.py                 # 统一多源抓取 + URL/标题去重 + FTS5 重建
│   ├── serve.py                             # 单端口 8080 本地服务 + FTS5 搜索 + 增量导入 API
│   └── smoke_check.py                       # 完整性、零重复、零空正文、8 支柱、延迟自检
├── requirements.txt                         # 可选加速依赖（无安装也可纯标准库运行）
└── schema.sql                               # 统一数据库结构
```

## 快速替换旧版（Windows `C:\Users\yfu92\us-observatory`）

1. **停止旧的 `8787` 服务**（如仍在运行，按 `Ctrl+C` 或执行）：
   ```powershell
   Get-NetTCPConnection -LocalPort 8787 -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }
   ```
2. **备份并替换两个旧目录**：
   - 将旧的 `us-panorama-observatory` 与 `system-a-us-intel-app` 移入归档文件夹（或备份后删除）。
   - 将本压缩包解压到 `C:\Users\yfu92\us-observatory\`（或保留目录名 `us-observatory-unified`）。
3. **运行自检并启动唯一服务（`http://127.0.0.1:8080`）**：
   ```powershell
   cd C:\Users\yfu92\us-observatory
   python scripts/smoke_check.py
   python scripts/serve.py --port 8080
   ```
4. **手动更新一次实时数据（可选）**：
   ```powershell
   python scripts/fetch_observatory.py
   # 仅快速验证 RSS 摘要（不逐篇抓取网页正文）：
   python scripts/fetch_observatory.py --no-page-fetch
   ```

## 本地 API（由 `serve.py` 提供）

- `GET /api/health` — 返回最新 `health.json`（含抓取耗时与去重计数）
- `GET /api/search?q=关键词` — 直接调用 SQLite FTS5 毫秒级全文检索
- `POST /api/import` — 将前端「导入增量」弹窗粘贴的 Wave JSON/文本直接写入 `observatory.db` 并同步更新 `snapshot.json`（若部署在 GitHub Pages 等静态环境，自动回退为浏览器 `localStorage` 本地存储）
- `GET /api/export` — 导出完整 JSON 备份

## GitHub Pages 部署

推送至 GitHub 仓库 `main` 分支后，在 **Settings → Pages → Source** 中选择 **GitHub Actions**，工作流 `.github/workflows/update-and-check.yml` 会每 3 小时自动抓取、去重、自检并发布 `public/`。
