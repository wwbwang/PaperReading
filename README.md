# PaperReading

PaperReading 按来源和年份浏览 2025–2027 年的会议、Workshop 与期刊论文。年份页支持标题、摘要、关键词、主题和公开作者筛选。已有公开评分的届次提供精确均分分布。单篇阅读页支持 LaTeX 摘要和审稿意见。已读、待阅读及分组保存在当前浏览器。

在「全库搜索」可保存搜索词、来源、年份和子方向选项，并在「每日论文」按这些关注主题筛选当日论文。「待阅读」可将完整清单和分组导出为 JSON，或在另一浏览器导入。导入会合并同名分组，保留已有记录和已读状态。

「阅读记录」按标记时间显示已读论文和独立收藏，早期已读记录没有时间时排在末尾。个人备份只包含本网站的阅读状态、待阅读及分组、收藏、关注作者与排序、保存的主题和阅读偏好。恢复会替换当前浏览器的这些数据。只想合并待阅读清单时，用「待阅读」页的导入。

「作者跟踪」的关注动态按首次跟踪时间汇总已核实的论文，合著记录按论文键去重。每日论文按 UTC 查看近 7 天、30 天或最近 90 天内的自选日期。新入库按本机首次观测日期单独统计，首次运行只建立基线。迁移时保留 `.runtime/daily-first-seen.json` 才能延续历史入库时间。

## 本地运行

需要 Python 3.12+、Node.js 24、已安装的 Data 仪表盘构建组件，以及恢复或同步得到的本地论文快照。Git 保存源码、核对记录和来源清单。原始下载、论文导出、审稿缓存和生成网站保存在本地。

```bash
python scripts/build_library.py
python scripts/serve_paperreading.py --host 0.0.0.0 --port 8000
```

首页在 [localhost:8000](http://localhost:8000/)，单篇链接形如 `/iclr/2027/?paper=86vBQaO1Gs`。修改服务脚本后重启服务，修改前端或数据后重建。常规构建使用本地快照，`web/src/data.json` 是编辑模板。需要在编辑器查看实际 ICLR 数据时运行 `python scripts/build_iclr_web.py --year 2027 --prepare-only`。

`/search/` 使用构建时生成的全库索引，可按会议或期刊、年份查询标题、摘要、作者关键词、公开作者和官方日程主题。启用修复子方向后，结果会标出命中的子方向及原字段中的词。首页「各届数据覆盖与统计来源」以库内收录数为分母，并单独保留公开的录取与投稿口径。

全库可按相关度、年份或首页的来源顺序排列。方向和技术分类由文本规则推断，可限定为标题和关键词。录取状态、展示形式、奖项分别筛选，候选与入围单列。服务按索引文件版本在本机 `/tmp` 下复用只读副本，缓存缺失时自动重建。

## 更新数据

在仓库根目录为采集脚本安装依赖。以下命令使用已安装的 Python 3.12 或更新版本：

```bash
python3 -m venv .runtime/venv
source .runtime/venv/bin/activate
python -m pip install beautifulsoup4 requests pypdf PyMuPDF pyarrow
```

- `beautifulsoup4` 用于解析会议日程、论文页和机构仓储。`requests` 用于下载 NeurIPS 公开审稿归档。
- `pypdf` 和 `PyMuPDF` 用于提取公开 PDF 的关键词或会议日程。使用 `pdftotext` 提取 ECCV 关键词或期刊摘要时，还需安装 Poppler。在 Debian／Ubuntu 上运行 `sudo apt-get install poppler-utils`。
- `pyarrow` 用于读取 Parquet 格式的 arXiv 元数据。需要持久浏览器采集 OpenReview 时，运行 `python -m pip install -r requirements-browser.txt`，再按[持久浏览器说明](docs/browser-session.md#环境安装)准备系统组件。

对引用仓库内 `scripts` 包的采集工具，从仓库根目录用模块方式启动，例如 `python -m scripts.sync_iclr_proceedings_links --help`。

```bash
# 优先尝试官方公开接口
python scripts/sync_iclr.py --year 2027 --source openreview

# 使用已校验的 Paper Copilot 镜像，或首次拉取镜像
python scripts/sync_iclr.py --year 2027 --source papercopilot
python scripts/validate_iclr.py iclr2027

# 从源站更新指定届次后重建
python scripts/sync_library.py --venues cvpr tip --years 2025 2026 --refresh-sources
python scripts/build_library.py --venues cvpr tip --years 2025 2026

# 只读取指定日期以来的 Crossref 期刊登记，按正式出版年份增量去重
python -m scripts.sync_journal_deposits --venues tmm pr --since YYYY-MM-DD
python scripts/sync_library.py --apply-local --venues tmm pr --years 2026 2027

# 应用指定届次的本地核对结果并重建该届页面
python scripts/sync_library.py --apply-local --venues iccv --years 2025
python scripts/build_library.py --venues iccv --years 2025
node scripts/verify_presentations.mjs iccv/2025 Oral Highlight
```

用 `--help` 查看各脚本支持的更新范围。按批更新并验证受影响的届次，数据来源、口径及例外随数据变更一起提交。

展示标签核验读取指定届次的已存档名单、逐篇证据和生成页面数据。它报告匹配数，并在发布快照过期、标题匹配有歧义或名单与标签不一致时退出失败。只有首页或作者追踪需要单独重建时，使用 `python scripts/build_library.py --portal-only`。

已有本地网站时，只改门户页的 HTML、共享样式或原生 JS，可运行 `python scripts/build_library.py --portal-pages-only`。它复用已发布的目录和论文别名，保留各届论文数据及索引。

审稿覆盖统计复用本机各届已核验的结果。首次运行会建立基线。后续只重算论文快照、审稿缓存、论坛映射、覆盖规则或发布来源有变化的届次。用 `python scripts/review_coverage.py` 查看报告，需显式复核全库时加 `--full`，确认后可加 `--write` 更新仓库报告。

- [来源覆盖目录](library/catalog.json) 记录各届快照范围。镜像收录量、官方总投稿和录取数按各自来源标注。[统计来源](library/conference-statistics.json)
- [官方日程与展示分类](library/presentations) 保存从会议官方名单核实的 Oral、Spotlight、Highlight 和奖项。
- [公开审稿覆盖](library/review-coverage/editions.json) 按届次记录已下载正文和仍待核对的范围。查看论文时优先使用本地正文。
- [作者跟踪数据](library/authors) 使用已公开的作者名单和身份核对记录。双盲投稿的署名以正式公开为准。
- [关键词补录](library/keywords) 只保存作者或出版社明确列出的关键词。NeurIPS 可在现有 OpenReview 浏览器页运行 `python -m scripts.collect_openreview_keywords --year 2026 --target TARGET_ID`。该命令按届次保存公开字段核验结果。未公开的关键词和官方日程主题不当作作者关键词。
- ACCV 正式 PDF 的关键词使用 `python -m scripts.collect_accv_keywords`（需要 PyMuPDF）。IEEE 已下载页面的署名单位、ORCID、引用快照及开放全文入口使用 `python -m scripts.collect_ieee_details --editions tcsvt/2025 tcsvt/2026 tmm/2025 tmm/2026` 回放，可同时补缺失的官方摘要。
- IEEE 补录构建完成后，用 `python -m scripts.verify_ieee_metadata --editions icassp/2026` 逐条对照站内关键词、出版详情与本地快照。
- NeurIPS、ECCV、ICLR 和 ICML 的官方日程主题使用 `python -m scripts.collect_program_topics --venues neurips iclr icml --year 2026` 等命令保存。ICASSP 2025 可用 `--venues icassp --year 2025` 从归档日程采集场次主题，并补充日程摘要明确列出的关键词。日程主题单独显示，不计入作者关键词。
- `python -m scripts.collect_program_arxiv_links` 仅核对 NeurIPS、ICLR、ICML 官方日程已经给出的 arXiv 链接，使用 DataCite 核对版本、标题和作者，不替换正式论文 PDF。
- `python -m scripts.collect_crossref_details` 从本地期刊归档补入引用快照、ORCID、基金与登记参考文献，不替换 IEEE 的引用数。参考文献只在展开后读取，只有 DOI 能明确对应时才提供站内跳转。
- `python -m scripts.collect_eccv_publication_details` 回放本地 Springer 正式章节。ICASSP 2026 的官方场次索引使用 `python -m scripts.collect_icassp_2026_topics` 更新。重建指定届次后，用 `python -m scripts.verify_supplemental_metadata --editions pr/2026 eccv/2026 icassp/2026` 核对站内数据。
- 以往逐日核验详情保存在 [历史 README](https://github.com/wwbwang/PaperReading/blob/b2fc2095914c7623c0c2712b2f6df9cb3909b5ff/README.md)。

## 审稿与备份

```bash
# 按需更新公开审稿。单篇亦可用 scripts/review_text.py
python scripts/sync_review_text.py --year 2026 2027

# 将快照和公开审稿正文分别备份
python scripts/backup_papers.py create .runtime/review-backups/paper-snapshots.tar.gz
python scripts/backup_reviews.py create .runtime/review-backups/public-reviews.tar.gz

# 在新目录验证并恢复备份
python scripts/backup_papers.py restore .runtime/review-backups/paper-snapshots.tar.gz /path/to/papers-restore
python scripts/backup_reviews.py restore .runtime/review-backups/public-reviews.tar.gz /path/to/reviews-restore
```

公开来源需要用户交互验证时，按[持久浏览器说明](docs/browser-session.md)操作。浏览器私有入口与网站共用端口。

批量补采审稿后，重新创建审稿备份，并恢复到一个新目录核对归档校验值和 SQLite 记录数。Git 推送和论文快照备份不包含本地审稿正文。

## 验证

```bash
python -m unittest discover -s tests -q
npm test
```

部署后检查首页、相关届次、单篇阅读页，以及私有浏览器入口的访问控制。论文正文和审稿仍以各自来源的公开范围为准。
