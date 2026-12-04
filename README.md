# PaperReading

需要用户登录或网页验证时，可使用[当前机器的持久浏览器](docs/browser-session.md)：运行 `python scripts/browser_session.py start`，从现有网站端口进入返回的私有路径。用户与 agent 操作同一个浏览器，登录状态可保留。

Git 保存应用源码、测试、数据来源记录和校验报告。原始下载、论文 CSV/JSONL、审稿 CSV、构建产物及运行缓存保留在本地，不纳入提交。新检出目录需先按下文同步两个年份的数据，再构建网站；历史快照的来源 URL 和 SHA-256 记录在各年份的 `raw/papercopilot_source.json` 中。

论文库监听 `0.0.0.0:8000`，按会议和年份进入，收录范围为 2025–2027 年的会议、Workshop 与期刊。下表为 ICLR 两个年份的快捷入口。

| 页面 | 地址 | 论文数 | 原始评分尺度 |
| --- | --- | ---: | --- |
| 入口首页 | [PaperReading](http://localhost:8000/) | — | — |
| ICLR 2026 | [进入 2026](http://localhost:8000/iclr/2026/) | 19,814 | 0–10 |
| ICLR 2027 | [进入 2027](http://localhost:8000/iclr/2027/) | 42,762 | 1–4 |

远程环境转发 8000 端口。年份页提供标题、关键词、摘要和作者搜索，以及录取状态和官方展示类别筛选。有公开评分的年份也提供平均分分布。首页可按简称查找来源，例如输入 NIPS 可进入 NeurIPS。

## 加载优化

旧版必须先下载约 97 MB 的完整 2027 数据（gzip 后 28.07 MB），包括所有摘要与详细评分，才能显示页面。当前按页面和所需字段加载数据。

- 首页使用独立静态 HTML/CSS，打开时只加载来源目录。
- 年份页加载全年标题和评分以计算分布。对于较大的快照，页面先显示同一版本的论文数和可直接打开的高分论文，筛选器在背景加载完成后接管。浏览器历史带有筛选，或已启用「隐藏已读」时，页面直接等待恢复当前范围。待阅读、作者页和旧书签里的单篇链接（例如 `/iclr/2027/?paper=Jn7WiQ9LtS`）直接从阅读索引取一篇论文。
- 摘要和关键词按当前页批量读取，每次最多 25 篇。论文条目直接显示完整摘要。同一版快照下返回完整结果的请求可在浏览器缓存一小时。
- 展开论文时，网站通过 `/api/paper-detail` 从该届本地阅读索引按篇读取完整详情，包括全文摘要及详细评分。
- 页面实际出现公式时才加载 KaTeX，浏览器只请求公式用到的字体。年份仪表盘和单篇阅读页共用同源资源。 摘要和审稿意见共用 LaTeX 渲染，支持等宽字叠加加粗、斜体，以及重复包裹的行内公式和常见文本命令。仍无法解析的公式保留原文。

标题与摘要搜索使用本地 SQLite，只返回匹配 ID，不向 OpenReview 发请求，不下载全部摘要；查询参数绑定，保持字面子串匹配。搜索、详情均显示加载或失败状态并支持重试；中止过期搜索，避免快速输入混入旧结果。全文搜索需要本项目的 Python 服务，不能用普通静态服务替代。

至少收录 5,000 篇论文的快照会生成三字符搜索索引，先缩小候选范围，再逐条验证原有匹配条件。短词或缺少索引的快照继续使用原有查询。

构建时生成整届主题排名和逐篇主题索引。首次筛选词云、翻看排名或搜索多选主题时，服务直接使用对应快照的主题索引。旧快照缺少索引时仍可现场计算。

HTML 和 CSS 使用 ETag 重新验证。带内容哈希的评分快照和详情分片使用一年 immutable 缓存。详情版本包含论文快照、原始镜像和网页数据格式版本，字段变更后浏览器会获取新版本。公开的 JSON、HTML 和 CSS 提供 gzip。构建时也为较大的年份页面和论文索引生成 Brotli，服务按浏览器支持的编码选择预压缩文件。SQLite 搜索文件禁止直接通过 HTTP 下载。

大于等于 4 MiB 的首页论文索引使用更高的 Brotli 压缩等级。ICLR 2027 当前索引的传输体积从 1.66 MB 降到 1.51 MB，浏览器解压后读取相同的索引。

本站的年份入口复用 `/dashboard-assets/` 中按内容哈希发布的公共脚本，浏览器切换年份时可直接从缓存读取。轻量 HTML 和脚本在每届页面上线前准备好，重建首页时也会修复缺失或零字节的共用脚本。脚本内容与 Data 构建产物一致，由浏览器校验完整性。原始 Data 构建和逐届完整数据快照仍可用于导出和单独部署。

发布新快照时，内容完全相同的详情分片与前一版本共享存储，原有链接继续有效。运行 `python scripts/snapshot_chunks.py` 可估算旧快照可节省的空间，添加 `--apply` 可执行去重。也可加 `--edition iclr/2027` 单独处理一届。

构建发布后会压缩较旧的搜索索引和摘要分片，保留当前页面与最近保留的页面快照直接读取。旧页面可继续使用原 URL 查询和展开详情。归档逐文件验证解压后的 SHA-256。较旧页面首次搜索时按需解压该版本的索引。升级服务时先重启新服务，再重建或执行手动归档。`python scripts/snapshot_indexes.py` 预览全部历史快照可回收的空间，加 `--apply` 执行。

## 标题、Keywords 与摘要模糊查询

“对应论文”上方新增 **搜索当前筛选结果**：在当前年份、顶部标题/摘要查询、Keywords、作者、状态和均分共同选中的全部论文中，进一步搜索标题或摘要，覆盖所有分页。结果内搜索仅更新列表、匹配数量及分页，保留当前分布与统计以便比较；修改筛选设置后，搜索词继续作用于新的范围。“清除结果内搜索”仅清空该搜索，“重置筛选”清空所有条件。输入后立即标记为查询中并隐藏旧结果，等待 200 ms 再发起本地索引查询，过期请求会被取消；支持失败重试，不批量下载摘要。搜索失败显示范围不可用，响应结构异常显示错误，不作为零篇结果。

列表标题下和展开详情中展示作者原始关键词，点击任意标签即可筛选。**论文模糊查询** 默认“全部（标题 + Keywords + 摘要）”，也可选择“标题 + Keywords”或任一单字段。支持部分词匹配，例如 `diff` 匹配 `diffusion`；忽略大小写、全角/半角差异，连字符和下划线视作分隔符。多个词按 AND 匹配，词序不限，可出现在所选范围的不同字段中，支持针对图像、视频复原的可选子方向扩展。例如输入 `video restoration` 后勾选「包含子方向」，可同时检索视频超分辨率（包括 Video Upscalers）、去噪、去模糊和低光增强等论文。开启扩展后，Video Restoration、视频修复和视频复原使用相同的匹配规则。通过子方向命中的论文会标明具体方向；查询仍遵循当前字段范围与其他筛选。左侧“搜索论文”仍按标题/摘要中的连续文字匹配，页面会说明两者差别。

该模糊查询可与标题/摘要搜索、投稿状态、均分选择及结果内搜索组合；切换查询范围自动重新查询并回到第一页，重置筛选恢复“全部”。点击关键词标签会把词填入模糊查询框，沿用当前查询范围。关键词取自两个年份已固定版本的 Paper Copilot 原始镜像，按 forum ID 关联，构建前核验 SHA-256；保留作者拼写，不从摘要推断关键词。62,576 篇主会记录的镜像 Keywords 字段均非空，其中 ICLR 2027 有 3 篇经词云规则清理后改用标题和摘要提取主题。原始关键词在网站构建时加入本地索引。

`/api/keywords` 每次最多读取 25 篇；`/api/search` 的 `keyword_scope` 支持 `all`、`both`、`keywords`、`title`、`abstract`。网页显式发送 `all` 作为默认值；接口省略范围时保留旧版 `both` 行为。三个文本字段均预先归一化，不请求外部服务、不增加首屏载荷。当前 2027 快照中 `Video Restoration` 在 `both` 下为 17 篇，在 `all` 下为 42 篇；这些是文字匹配数量，不代表主题相关性判断。

「包含子方向」也覆盖压缩视频质量增强及压缩伪影削减的常用表达。在 CVPR 2025 的快照中，用 `Video Restoration` 只查标题并打开扩展，可找到 17 篇，其中新增匹配的两篇属于压缩视频增强。 [RivuletMLP 正式论文](https://openaccess.thecvf.com/content/CVPR2025/html/He_RivuletMLP_An_MLP-based_Architecture_for_Efficient_Compressed_Video_Quality_Enhancement_CVPR_2025_paper.html) · [Plug-and-Play Versatile Compressed Video Enhancement 正式论文](https://openaccess.thecvf.com/content/CVPR2025/html/Zeng_Plug-and-Play_Versatile_Compressed_Video_Enhancement_CVPR_2025_paper.html)

OpenReview 固定版公开投稿归档为 ICML 2025、ICML 2026 和 NeurIPS 2025 分别补入 73、213 和 537 篇论文的作者关键词。NeurIPS 包括数据集与基准赛道的 497 篇和立场论文赛道的 40 篇。六处题名变化按官方日程公开的论坛编号核对，正文和列表沿用正式出版题名。关键词进入搜索、主题筛选和词云，逐篇来源保存在 `library/keywords/`。 [固定版投稿归档](https://huggingface.co/datasets/latkes/ai-research-index-iclr-openreview/tree/4c9e09931a7814d7500630ffd064b74f1c01bcf3/raw) · [ICML 2026 官方日程](https://icml.cc/static/virtual/data/icml-2026-orals-posters.json) · [NeurIPS 2025 官方日程](https://neurips.cc/static/virtual/data/neurips-2025-orals-posters.json)

重放时运行 `python -m scripts.import_track_reviews icmlpos2025 /path/to/icmlpos2025.jsonl --keywords-only`。其余归档名为 `icmlpos2026`、`neuripsdb2025` 和 `neuripspos2025`。导入前核对固定版 SHA-256、投稿及关键词字段的公开权限、论坛、赛道和题名。随后用 `scripts/sync_library.py --apply-local` 和 `scripts/build_library.py` 更新相应届次。

同一固定版归档还为 NeurIPS 2025 剩余 12 篇主会论文补入关键词，可用归档名 `neurips2025` 重放。另从 JMLR 正式 PDF 的 Keywords 栏为 ICML 2025、ICML 2026 和 NeurIPS 2025 的受邀期刊展示分别补入 8、7 和 13 篇。逐条核对出版页所链接的文章编号、PDF 题名和第一作者，并记录 PDF SHA-256。另有 1 篇受邀展示的 PDF 未见明确关键词栏。安装 `pypdf` 后可运行 `python -m scripts.collect_jmlr_keywords --editions icml/2025 icml/2026 neurips/2025` 复查。 [NeurIPS 主会公开归档](https://huggingface.co/datasets/latkes/ai-research-index-iclr-openreview/blob/4c9e09931a7814d7500630ffd064b74f1c01bcf3/raw/neurips2025.jsonl) · [JMLR 正式 PDF 示例](https://www.jmlr.org/papers/volume26/24-0565/24-0565.pdf)

12 月 4 日检查 NeurIPS 2026 主赛道固定版镜像的 7,896 条记录。`keywords` 只含 22 个研究方向代码，且与同条记录的 `primary_area` 经常不同。官方日程也未列出作者关键词，缺少逐篇关键词时，词云从题名和摘要提取主题。 [官方日程](https://neurips.cc/Downloads/2026) · [固定版主赛道目录](https://huggingface.co/datasets/ai-conferences/NeurIPS2026/blob/a8c99e29cf57820539485e02b6e2f91127d616ed/data/train-00000-of-00001.parquet)

为 ICML 2026 和 NeurIPS 2025 的《Annals of Statistics》受邀展示分别补入 5 和 15 个固定版 arXiv 入口。逐篇核对出版 DOI、题名及全体作者，详情保留会议公布的记录。另从作者稿的 Keywords 栏和 PubMed 收录的作者关键词为 NeurIPS 2025／2026 分别补入 9／4 篇。安装 `pypdf` 后，可用 `python -m scripts.collect_arxiv_keywords --editions neurips/2025 neurips/2026 --pdf --id journal-122017` 复查指定稿件。 [固定版作者稿示例](https://arxiv.org/abs/2403.07772v3) · [PubMed 关键词示例](https://pubmed.ncbi.nlm.nih.gov/40963535/)

## 主题词云

词云统计当前筛选的全部论文。优先使用作者 Keywords，缺失时从标题提出英文候选短语，再在标题和摘要中匹配。每个主题在每篇论文中只计一次，字号随篇数增大。鼠标悬停或键盘聚焦可查看篇数与占比。

「按占比排名」可分页浏览全部主题，按包含该主题的论文占当前筛选结果的比例从高到低排序。词云上方显示当前计算占比的论文数，使用提取主题时也会显示作者关键词及标题和摘要分别覆盖的篇数。

点击词语会增加一个主题条件，最多同时选择 12 个。「主题同时包含」要求命中全部所选主题，「主题可以包含」要求命中至少一个。切换偏好在同一浏览器的各届次间共享，已打开的标签页也会同步，刷新采用最近主动选择的方式。浏览器后退和前进会还原当时选中的主题及匹配方式。可点击标签移除主题，或重置全部筛选。词云和主题筛选使用同一份索引，自动提取的主题用于这两项功能。论文详情和 Keywords 搜索使用作者提供的关键词。

搜索框忽略首尾空白。只增加或删除首尾空白时，筛选结果和页码保持原位，浏览器也不会新增一条历史记录。展开的论文仍在当前页时，详情保持展开。

前进、后退或刷新时，如果新快照里已没有历史选中的均分，页面会清掉该均分筛选，保留当时的搜索词和主题。该均分仍在整届快照里时，即使其他筛选让它当前没有论文，也会保留选择。

词云通过 `/api/wordcloud` 异步加载。整届查询直接读取构建时生成的快照排名。筛选后，浏览器发送较短的一组论文 ID，可以是命中的论文，也可以是排除的论文。本地主题索引按实际命中的论文计算词云和占比排名。请求失败可重试。

## 作者搜索

顶部 **作者搜索** 支持姓名部分匹配，忽略大小写、全角/半角、分隔符和常见拉丁字母重音，例如输入 Rafal Scherer 可找到 Rafał Scherer。多个词按 AND 匹配、顺序不限，且必须命中同一位作者。多词拉丁字母姓名从每个姓名词的开头匹配，输入 `Cha Don` 能找到 Chao Dong。作者条件与标题/摘要、Keywords、投稿状态、均分和结果内搜索取交集，同时更新相应统计、分布和列表。修改作者后回到第一页，重置筛选会清除作者条件。展开论文可查看原始作者姓名。

作者仅使用会议公开名单；镜像名单按 forum ID 关联并核验 SHA-256，不从预印本或论文题目推断身份。ICLR 2026 有 19,813 / 19,814 篇提供作者。ICLR 2027 的 12 月 4 日镜像没有会议正式作者名单。ICLR 计划在 12 月 16 日通知决定，随后通过 OpenReview 解除投稿匿名；指南也注明撤稿后会公开署名。网页按实际取得的公开作者名单显示覆盖范围，并在重建索引后自动启用作者搜索。 [ICLR 官方作者指南](https://iclr.cc/Conferences/2027/AuthorGuidelines)

`/api/search` 可附加 `authors` 参数，所有词在同一作者的归一化姓名中匹配。当前年份完全缺少作者数据时返回 HTTP 422 和明确提示，不伪装成零条搜索结果。作者索引保存在本地 SQLite 独立表中，姓名只随展开详情加载，不增加首屏论文数据体积。

采集器保留官方公开的 `authors` 字段，以及镜像中的会议作者字段；官方字段或论文本身限制读者时不导出姓名，`Anonymous`、`Anonymous Authors` 等占位值不进入搜索索引。作者列表随 JSONL 和 CSV 导出，未来更新后构建即可启用搜索。网站数据结构变更会更新独立缓存版本，旧页面和新数据不会混用；构建仅重新压缩新增或更新的静态文件。

作者解析会保留姓名里的撇号、引号和重音，分号可以区分作者，HTML 转义中的分号随对应字符解析。NeurIPS 2025 和 2026 的历史转义问题已按原始名单修复。

NeurIPS 2026 官方日程使用个人资料中的姓名。94 篇论文的姓名或署名顺序已用作者公开的同题会议版本或日程所列项目的会议引用复核。网站采用经核对的姓名和顺序，逐篇依据保存在 `library/paper-links/neurips-2026.json`。[NeurIPS 官方说明](https://neurips.cc/Conferences/2026/PosterInstructions)

## 公开审稿正文

在论文详情中点击评分即可展开对应审稿。ICLR 官方数据的评分按公开审稿 ID 关联正文，镜像数据按同一论坛内可唯一对应的匿名别名关联。对于有 OpenReview 记录、原快照缺少评分的论文，点击「查看公开审稿」可以按篇阅读。ICML 2025 和 2026 的原快照缺少评分。站点按公开审稿记录 ID 补入总体推荐分，用于列表、均分和分布图，两届的原始量表分别为 1–5 和 1–6。详情标出归档来源，可按原始审稿链接核对。NeurIPS 2025 主赛道与 Datasets and Benchmarks 采用 1–6 分，Position Paper Track 采用 1–10 分。年份页分别画图和筛选，单篇阅读页标明满分。已有评分沿用原快照，无法对应到具体评分的意见单独列出。

2026-12-04（UTC）的本地公开审稿正文统计如下。「已核对」含已有正文和查询时未见公开正文的论文。待核验数量另见[覆盖报告](library/review-coverage/editions.json)。

| 年份 | 本地论文 | 与来源核对的论文 | 有公开正文的论文 | 公开审稿条数 |
| --- | ---: | ---: | ---: | ---: |
| ICLR 2025 | 11,672 | 11,672 | 11,520 | 46,748 |
| ICLR 2026 | 19,814 | 19,814 | 19,474 | 75,859 |
| ICLR 2027 | 42,762 | 42,762 | 40,777 | 126,400 |
| ICML 2025 | 3,526 | 3,518 | 3,518 | 13,471 |
| ICML 2026 | 6,870 | 6,796 | 6,796 | 26,125 |
| NeurIPS 2025 | 6,326 | 6,228 | 6,228 | 24,992 |
| NeurIPS 2026 | 9,136 | 7,896 | 7,896 | 24,706 |

ICLR 2026 的 340 条无正文记录为 223 篇初筛拒稿、117 篇撤稿。ICLR 2027 的 1,985 条无正文记录为 1,678 篇初筛拒稿、307 篇撤稿。这些记录在本地快照也无公开评分。

12 月 1 日按论坛 ID 和匿名别名复核 ICLR 2027 的 31 篇评分与正文条数不同的论文，从 Twice-Told Critiques 的固定版本补回 1 条公开审稿。该条归档正文评分为 1，11 月 29 日镜像评分为 2，详情保留各自的值。以 11 月 29 日镜像计，补录后有 29 条评分暂缺对应正文。改用 12 月 1 日镜像后，74 条评分暂缺对应正文，另有 1 条正文暂缺对应评分。同一论坛还有 2 条评分使用相同匿名别名，两条正文均可在「其他公开审稿意见」阅读。复核了归档的 SHA-256 和全部 42,790 个论坛，未能为这 75 个有匹配缺口或歧义的论坛补到新的对应正文。[逐条来源](library/review-coverage/iclr-2027-twicetold.json)

12 月 2 日用新版评分核对本地公开正文，补录前有 81 条评分缺对应正文。随后从 potentialpaper 的公开归档补入 80 条，逐条核对论坛、主会赛道、匿名别名、审稿记录 ID 和 CC BY 4.0 授权。仍有 1 条评分缺正文，另有 2 条评分使用相同匿名别名，1 条历史正文缺当前快照对应评分。无法对应到具体评分的正文在「其他公开审稿意见」中单独展示。[补录前记录](library/review-coverage/iclr-2027-twicetold.json) · [逐条补录依据](library/review-coverage/iclr-2027-potentialpaper.json) · [公开归档](https://potentialpaper.com/v/iclr/2027)

12 月 3 日快照新增 3 条评分。三条对应的公开审稿正文已从 potentialpaper 补入，另有 1 条历史评分仍缺正文。 [逐条补录依据](library/review-coverage/iclr-2027-potentialpaper.json)

12 月 3 日 08:12 UTC 的上游更新保持论文 ID 与评分条数一致，18 篇的审稿总评分发生变化，20 篇由审稿中转为撤稿。复查后仍有 1 条评分缺对应正文。 [新版镜像](https://github.com/papercopilot/paperlists/commit/e18831d739d0fd5ea56fe0e5eec6d6e0698c8e04) · [逐条补录依据](library/review-coverage/iclr-2027-potentialpaper.json)

12 月 3 日 16:12 UTC 的上游更新保持论文 ID 与评分条数一致。重新核对公开正文归档后，仍有 1 条历史评分缺对应正文。[新版镜像](https://github.com/papercopilot/paperlists/commit/398ee1088401eb52f24069e2293cb64e13889c91) · [核对记录](library/review-coverage/iclr-2027-potentialpaper.json)

12 月 4 日 00:18 UTC 的镜像维持原有论文 ID 和评分条数，复查后仍有 1 条历史评分缺对应正文。 [新版镜像](https://github.com/papercopilot/paperlists/commit/638671e1d3573eb67a6bcef88816d61a8e7c2eea)

更新 Paper Copilot 评分快照后，可运行 `python -m scripts.import_iclr_2027_review_gaps` 补查已有公开正文的论文。该命令只查找当前快照中缺对应正文且匿名别名唯一的评分，保留已缓存的正文和评分。使用 `--captures` 可从保存的归档响应重放。补入的正文逐条显示归档链接和归档日期。

有公开审稿政策的年份页在「数据来源与收录范围」显示已收录正文的论文数、待核验数量、本地统计日期和最新正文缓存日期，受邀期刊展示单列。展开后按已部署的论文快照读取本地审稿库，库有新写入时重新统计。NeurIPS 2025 和 2026 也按赛道展示，每个赛道以该赛道的本地论文数为分母。运行 `python scripts/review_coverage.py --write` 可更新库中的覆盖报告，下一次构建会把它写入离线快照。

`python scripts/review_coverage.py --prepare-index` 为本地审稿库准备每篇论文的状态和正文条数。审稿写入与索引在同一事务内更新。逐篇 JSON 的统计索引保存在本地原始数据目录，服务重启后可复用，旧文件被替换或增删时会自动更新。尚未建立索引的旧库可直接统计正文。

NeurIPS 2025 的收录数含 34 篇受邀期刊展示（JMLR 14 篇、《Annals of Statistics》20 篇），这部分单列，不计入主赛道录取数或会议审稿缺口。[官方海报日程](https://neurips.cc/static/virtual/data/neurips-2025-orals-posters.json)

ICLR 2025 使用 2026-05-08 发布的公开 OpenReview Notes 归档，按 forum ID、投稿邀请、审稿邀请及内容可见性核对。ICML、NeurIPS 2025 采用 PRISM 的公开会议审稿文件，保留原始 note ID。稳定的 OpenReview forum ID 可关联修改过题名的同一篇投稿，详情会显示归档题名。覆盖报告记录来源、归档 SHA-256、未覆盖数量。[ICLR 归档](https://github.com/qhjqhj00/iclr-openreview-reviews/releases/tag/v1.0) · [PRISM 固定版本](https://huggingface.co/datasets/thanhkt/prism-data/tree/24418063b8d614a47e0713fffd4edafc2238adad) · [本地覆盖报告](library/review-coverage/)

ICML 2025 的 73 篇立场论文已按论坛 ID 与正式论文集核对。ICML 2026 使用 11 月 10 日发布的主赛道论坛归档，另从公开原始记录补入 213 篇录取立场论文以及 242 篇选择公开的拒稿。ICML 2026 的 6,870 条记录包括正式论文集中的 6,552 篇、仅见于官方海报日程的 2 篇、公开拒稿 242 篇和受邀期刊展示 74 篇。已出版论文的 PDF 链接已按 PMLR 第 306 卷核对。ICML 2025 剩余 8 条为受邀期刊展示。[ICML 2025 论文集](https://proceedings.mlr.press/v267/) · [ICML 2026 正式论文集](https://proceedings.mlr.press/v306/) · [ICML 2026 主赛道归档](https://huggingface.co/datasets/IlyaGusev/twicetold/blob/ea182f9e6518266b665ee16f9a9da2ba1d8ab41d/raw/icml2026_raw.jsonl) · [公开论坛固定版本](https://huggingface.co/datasets/latkes/ai-research-index-iclr-openreview/tree/4c9e09931a7814d7500630ffd064b74f1c01bcf3/raw)

12 月 3 日按 OpenReview 论坛 ID 和 PMLR 题名或出版链接核对 ICML 2025／2026 的全部 3,330／6,552 篇正式论文。两届分别更新 471／964 条正式署名和 34／195 个正式题名。ICML 2025 的 3,240 个 PDF 入口改用 PMLR 正式版本。旧题名仍可搜索，原有论坛、评级和展示标签继续与同一论文关联。逐篇依据和论文集目录的 SHA-256 保存在 `library/icml/` 各年份的 `program-authors.jsonl` 与 `program-titles.jsonl`。 [PMLR 第 267 卷](https://proceedings.mlr.press/v267/) · [PMLR 第 306 卷](https://proceedings.mlr.press/v306/)

NeurIPS 2025 新核实了 Datasets and Benchmarks 的 2,328 条审稿、Position 的 286 条审稿，以及另外 4 篇公开主赛道拒稿的 16 条审稿。目前仍缺少 64 篇 Creative AI 论文的审稿正文。Creative AI 的官方征稿说明采用单盲审稿，逐篇意见是否公开仍待核实。该赛道已有 25 篇关联 OpenReview 讨论入口，其中 6 个新入口按参会作者团队的论文列表、作者项目页或 OpenReview 稿件核对。这 6 个论坛和 Creative AI 赛道名称在 ResearchArcade 中均未命中。另补入 6 个作者预印本入口，署名以正式论文集为准。逐篇证据保存在 `library/paper-links/neurips-2025.json`。[NeurIPS 2025 正式论文集](https://proceedings.neurips.cc/paper_files/paper/2025) · [Creative AI 征稿说明](https://neurips.cc/Conferences/2025/CallForCreativeAI) · [Google Research 参会论文](https://research.google/conferences-and-events/google-at-neurips-2025/#creative-ai-track) · [Sony 参会论文](https://www.sony.com/en/SonyInfo/technology/Conference/NeurIPS2025/) · [ResearchArcade](https://huggingface.co/datasets/ulab-ai/ResearchArcade-openreview-reviews/tree/179a53618432789fc26d235fa85cd69a889f5934)

2026-11-28 在 ResearchArcade 公开归档找到了主赛道剩余的 9 条正式审稿。海报 `uih8cWS3JF` 有 4 条，公开拒稿 `FSf9h6t152` 有 5 条。逐条核对会议组、论坛 ID、审稿 note ID、匿名别名、推荐分和置信度。归档中的决定记录不计入审稿。Twice-Told Critiques 的 NeurIPS 文件也命中相同的 9 个审稿 ID，另外抽查了当时已知论坛编号的 19 篇 Creative AI 论文，均未命中。海报论文的同题 workshop 记录仍以独立论坛收录。[ResearchArcade 固定版本](https://huggingface.co/datasets/ulab-ai/ResearchArcade-openreview-reviews/tree/179a53618432789fc26d235fa85cd69a889f5934) · [导入来源和校验值](library/review-coverage/neurips-2025-researcharcade.json) · [Twice-Told 固定版本](https://huggingface.co/datasets/IlyaGusev/twicetold/blob/ea182f9e6518266b665ee16f9a9da2ba1d8ab41d/final/reviews/NeurIPS.parquet)

NeurIPS 2026 本地共收录 9,136 条，其中 26 条属于 Creative AI 独立赛道，另有 2 条评估与数据集赛道的历史记录。12 月 2 日 08:15 UTC 版结构化日程按 OpenReview 论坛编号去重后，主赛道有 7,893 篇、Evaluations and Datasets 有 970 篇、Position 有 137 篇。曾列入官方日程或单篇页、现未出现在结构化日程中的 3 篇主赛道论文仍保留在库中，并另保留 1 条仅见于镜像的主赛道记录。受邀期刊展示 88 篇和 MLRC 复现展示 16 篇分别统计。其中 1 条期刊邀请的场次待核实。[官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json)

评估与数据集赛道在 11 月 27 日的官方日程中有 970 篇。另保留两条历史记录：OTel 的 arXiv v2 由作者标注获 Spotlight，曾见于早期日程镜像，新版预印本删去了录取说明且署名有变化；*When the Most Disruptive Messages Are Safe to Prune in Aggregate* 见于 11 月 16 日的 Paper Copilot 镜像，标注为 Poster。两条均未出现在 11 月 27 日的日程，当前录取状态与展示场次待核实。参会机构报告的 971 篇录取与日程快照的差异原因也仍待核实。[OTel 作者版本](https://arxiv.org/abs/2610.07766v2) · [早期日程索引](https://github.com/mohammadi-hadi/neurips/blob/main/data/labels/gone_from_program.json) · [Paper Copilot 固定版本](https://raw.githubusercontent.com/papercopilot/paperlists/54e24b262a44214af4698e569eccab99f4f7ec87/nips/nips2026.json)

Creative AI 2026 收录 Lacuna 公开索引的 23 条记录，另补入官方日程中的 Windchime。已逐篇核对 Passing 和 Windchime 的官方署名、摘要和 Poster 场次，详情提供 arXiv 入口。Windchime 的作者稿注明其为艺术作品，并同时链接官方日程和 OpenReview 论坛。其余记录的官方署名、展示场次和公开审稿仍待核实。[悉尼官方日程](https://neurips.cc/virtual/2026/loc/sydney/events/creative-ai-2026) · [Passing 官方详情](https://neurips.cc/virtual/2026/loc/sydney/160631) · [Windchime 官方详情](https://neurips.cc/virtual/2026/loc/sydney/160685) · [Windchime 作者稿](https://arxiv.org/abs/2611.26759v1) · [OpenReview 官方赛道](https://openreview.net/group?id=NeurIPS.cc%2F2026%2FCreative_AI_Track)

24 条 Creative AI 记录的赛道标签均可打开逐篇来源。Passing 和 Windchime 直达官方海报页，21 条按题名和 OpenReview 论坛 ID 对应 Lacuna 条目，In a Grove, Again 链接到注明赛道的作者项目。会议作者栏和展示场次仍以官方公开资料为准。[Lacuna 赛道索引](https://lacuna.tiptreesystems.com/venue/neurips-creative-ai-track-2026/2026) · [In a Grove, Again 作者项目](https://github.com/tsuzzy/In_a_Grove#citation)

按 2026 年官方征稿说明，Creative AI 本届独立展示，录取论文和作品保留 OpenReview 阅读入口，主会论文集不收录此赛道。公开审稿覆盖继续按该赛道单列。 [Creative AI 2026 官方征稿说明](https://neurips.cc/Conferences/2026/CallForCreativeAI)

Whispers 和 LaughLoop 的作者项目页明确链接到本地记录对应的 OpenReview 论坛。PaintCopilot 的作者公开说明和预印本题名、方法与收录记录对应，详情提供单独标注的作者版本入口。作者项目页与预印本作为阅读链接，会议作者栏继续以正式来源为准。[Whispers 项目页](https://research.pickford.ai/whispers/) · [LaughLoop 项目页](https://research.pickford.ai/laughloop/) · [PaintCopilot 作者说明](https://kruegert.github.io/about.html) · [PaintCopilot 预印本](https://arxiv.org/abs/2605.20941v2)

另补入七个阅读入口。Effort 和 Symbiotic Traces 由作者项目页回链对应的 OpenReview 论坛；In a Grove, Again 由作者仓库的完整题名、NeurIPS 赛道引用及对应方法核对。COrigami、Smell with Genji、Incentives Shape How Humans Co-Create with Generative AI 和 Getting Motif-ated 的 arXiv 版本按题名和摘要核对，采用与本站摘要对应的版本。[逐篇来源](library/paper-links/neurips-2026.json)

11 月 29 日复核悉尼 Creative AI 日程。官方列出 12 月 8–9 日的四场作品展示和四场讨论，现场日程的会场及讨论嘉宾信息已经公开，逐篇对应关系仍待核实。Playing the Plot 的作者论文目录链接到对应论坛和 PDF，Rope Flow Music 的作者项目页确认了作品和赛道。Shaping AI’s Beliefs Before It Generates 与 Activation Steering the Nan-Shan in Typhoon 已关联注明 NeurIPS Creative AI 录用的作者预印本。[官方日程](https://neurips.cc/virtual/2026/loc/sydney/events/creative-ai-2026) · [逐篇来源](library/paper-links/neurips-2026.json)

12 月 1 日复核悉尼四场展示及四场讨论的详情页，未见可逐篇关联的正式作品名单。新增 Cadence 的作者论文目录、Magic Quill 的 SANE 官方同题展示和 Fabula 关联论文三个阅读入口。 [Cadence 作者目录](https://lydiaychen.com/research2/#cadence-music-responsive-stage-lighting-in-concert-video-generation) · [SANE 2026 官方日程](https://www.saneworkshop.org/sane2026/) · [Fabula 作者稿](https://arxiv.org/abs/2606.14411v2)

另补入四个 Creative AI 阅读入口。Windchime 和 The Sound of Reasoning 的作者作品页回链相同论坛，Passing 的机构页链接官方展示并列出第二场的时间，FilmArena 是作品 Everyone’s a Director 摘要中指明的投票平台。[Windchime 作者作品页](https://grashopr-888.github.io/current-projects/projects/windchime/) · [The Sound of Reasoning 作者作品页](https://shanmu.zip/#sound-of-reasoning) · [Passing 作者机构会前资料](https://www.sony.com/en/SonyInfo/technology/Conference/NeurIPS2026/#:~:text=Passing%3A%20An%20Endless%20Journey) · [FilmArena](https://filmarena.ai/)

逐篇核对论坛 ID 后，11 月 29 日从结构化日程和单篇海报页合计核实的 7,896 篇主赛道论文均已有审稿正文，共 24,706 条。另有 1 条仅见于镜像的记录 *Policy Regret Minimization in Partially Observable Markov Games*（`1VKGfiEOgk`），仍待核验公开审稿。评估与数据集赛道规定录取论文的审稿公开，本地尚未取得该赛道 970 篇日程论文、2 条历史记录或立场论文赛道 137 篇的正文。11 月 27 日复核 potentialpaper 公开归档，两个赛道各抽查 2 篇，加上该镜像记录，均未找到对应投稿记录。11 月 28 日检查了 Paper Copilot 当前镜像中评估与数据集赛道的 697 条及立场论文赛道的 59 条，评分列均为空。potentialpaper 会议级评分接口当日仅收录主赛道。[Paper Copilot 评估与数据集列表](https://papercopilot.com/paper-list/neurips-paper-list/neurips-2026-paper-list-evaluations-datasets-track/) · [Paper Copilot 立场论文列表](https://papercopilot.com/paper-list/neurips-paper-list/neurips-2026-paper-list-position-track/) · [OpenReview 论坛](https://openreview.net/forum?id=1VKGfiEOgk) · [归档抽查样例](https://potentialpaper.com/api/v1/pages/openreview%3A08X5C49LWf/submissions) · [评估与数据集赛道审稿指南](https://neurips.cc/Conferences/2026/EvaluationsDatasetsReviewerGuidelines) · [各届本地覆盖数](library/review-coverage/editions.json)

12 月 1 日复查评估与数据集及立场论文各一个已知论坛。OpenReview 的公开 notes 请求返回 HTTP 403，未能核验这两个样本的评审。另查到的公开 ReviewArena 归档在 NeurIPS 部分仅覆盖到 2025 年。[ReviewArena 数据说明](https://huggingface.co/datasets/P0u4a/paper_reviews#coverage)

12 月 3 日复核时，评估与数据集赛道的公开 notes 请求返回限流，浏览器仍进入验证页。potentialpaper 的三个评估与数据集样本与一个立场论文样本均未返回投稿记录；同次抽查的主赛道样本有三条审稿。站内「数据来源与收录范围」逐赛道列出官方公开政策、已收录数和尚无核验结果的数量。 [评估与数据集审稿政策](https://neurips.cc/Conferences/2026/EvaluationsDatasetsReviewerGuidelines) · [OpenReview 赛道入口](https://openreview.net/group?id=NeurIPS.cc/2026/Evaluations_and_Datasets_Track) · [主赛道公开归档](https://potentialpaper.com/v/neurips/2026)

NeurIPS 2025 的 Poster 筛选覆盖 5,703 篇，包括官方日程的 5,639 篇和 Creative AI 正式论文集的 64 篇。Creative AI 研究论文按赛道说明采用海报形式，逐篇展位尚未核实。12 月 2 日再次刷新 NeurIPS 2026 结构化日程，主赛道名单新增 3 篇并移出 3 篇，总数仍为 7,893 篇。移出的 3 篇均在官方单篇页显示场次和展位。Poster 筛选合计 9,001 条，包括结构化日程的 8,996 条、单篇页确认的 3 条和 Creative AI 的 2 条。Poster 筛选随结构化日程更新，原始论文及审稿继续可读。同一论文可同时标为 Poster 与 Oral 或 Spotlight。期刊邀请和复现展示单独统计。[2025 官方日程](https://neurips.cc/static/virtual/data/neurips-2025-orals-posters.json) · [2025 Creative AI 赛道说明](https://neurips.cc/Conferences/2025/CallForCreativeAI) · [2025 Creative AI 正式论文集](https://proceedings.neurips.cc/paper_files/paper/2025) · [2026 官方日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [恢复展位的单篇页](https://neurips.cc/virtual/2026/poster/152512)

刷新 NeurIPS 官方日程时将上一版原始响应按 SHA-256 保存在 `library/neurips/<year>/raw/versions/`。各赛道日程数随结构化日程同步更新，会议录取和投稿统计保留各自的来源口径。

NeurIPS 2026 的单篇海报补查按页面地址复用同一次核对结果。用 12 月 3 日版日程和本地记录重放，需查询的页面从 536 次降到 383 次，验证后的标签及待核验列表一致。

NeurIPS 2025 已关联三赛道正式论文集的全部 5,823 篇，包括主赛道 5,286 篇、Datasets and Benchmarks 497 篇和 Position 40 篇。原先指向 OpenReview 投稿稿件的 5,774 个 PDF 入口已换为正式出版版，审稿论坛仍可访问。主赛道的 5,286 是论文集收录数。大会公布的 5,290 是录取数。Creative AI 的 64 篇使用独立论文集。运行 `python -m scripts.sync_neurips_proceedings_links --verify-unmatched` 可重新核对。 [三赛道论文集](https://proceedings.neurips.cc/paper_files/paper/2025/vol38-main-conference) · [Creative AI 论文集](https://proceedings.neurips.cc/paper_files/paper/2025) · [官方录取统计](https://media.neurips.cc/Conferences/NeurIPS2025/press/NeurIPS2025-Fact_Sheet.pdf)

按官方结构化日程为 NeurIPS 2025 的 4,604 篇论文补入 6,478 个资源入口，包括 2,870 张海报、1,488 份幻灯片和 2,120 个日程列出的外部资料链接。其中 1,874 篇可同时打开外部资料和大会展示材料。按 OpenReview 论坛编号、题名及逐篇场次核对，保留已有正式论文入口。运行 `python -m scripts.sync_neurips_program --year 2025 --refresh` 可复核。 [官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2025-orals-posters.json) · [官网海报页](https://neurips.cc/virtual/2025/poster/136220) · [官网幻灯片](https://neurips.cc/media/neurips-2025/Slides/119898.pdf)

12 月 2 日 14:06 UTC 取回的结构化日程列出 7,895 篇主赛道论文，其中 112 篇 Oral 和 291 篇 Spotlight。评估与数据集及立场论文赛道仍分别为 970 篇和 137 篇。三篇此前只在单篇页核实的主赛道论文重新出现。另有一篇退出结构化列表，但其巴黎海报页仍列出展位 P145，口头报告页仍列出独立场次，两个标签均保留。 [结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [海报详情](https://neurips.cc/virtual/2026/loc/paris/poster/153300) · [口头报告详情](https://neurips.cc/virtual/2026/loc/paris/oral/153301)

同批将官方日程列出的 3,178 个资源链接补到对应论文详情，逐条按 OpenReview 论坛与题名核对，沿用已有人工核实链接。Creative AI 的 Don Qui-CoPilot 和 Exploring Textual Guidance 另提供同题 Workshop 页面及相关作者预印本。OTel 补入作者项目仓库，会议状态沿用原记录。复查公开审稿归档的评估与数据集、立场论文及 Creative AI 样本，暂未取得新的审稿正文。 [Don Qui-CoPilot Workshop](https://aintheself.github.io/papers.html) · [Video-Robin 作者稿](https://arxiv.org/abs/2604.17656v2) · [OTel 作者仓库](https://github.com/farbodtavakkoli/OTel)

12 月 2 日 15:52 UTC 的官方结构化日程列出 113 篇主赛道 Oral。巴黎场 *Unifying Goal-Conditioned RL and Unsupervised Skill Learning via Control-Maximization* 已重新列入。*Natural Synthesis* 从结构化日程移出，其单篇页也未列场次，本站保留论文和审稿，当前 Poster 标签按日程更新。其余两赛道共 970 和 137 篇。此次从日程补入 405 个公开幻灯片、1,710 个公开海报和 2 个项目资源入口。逐篇核对论坛 ID、题名与场次编号，已有资源沿用原链接。重放本地快照可运行 `python scripts/sync_neurips_program.py --year 2026`。[官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [巴黎场口头报告](https://neurips.cc/virtual/2026/loc/paris/oral/153301) · [Natural Synthesis 单篇页](https://neurips.cc/virtual/2026/poster/152164)

12 月 2 日 19:24 UTC 的 NeurIPS 2026 官方结构化日程仍列出 7,895 篇主赛道论文，含 113 篇 Oral 和 290 篇 Spotlight。Natural Synthesis 重新列入海报日程。UniReFP 已移出结构化日程，其单篇页仍可访问，但未列展位。本站更新展示筛选并保留两篇的论文与已有审稿。此次新增 13 个官方海报、1 个官方幻灯片和 4 个日程所列资源链接。[官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [Natural Synthesis](https://neurips.cc/virtual/2026/poster/152164) · [UniReFP](https://neurips.cc/virtual/2026/poster/149011)

12 月 2 日 22:58 UTC 的结构化日程列出 7,894 篇主赛道论文，含 113 篇 Oral、291 篇 Spotlight。UniReFP 重新列入 Poster 和 Spotlight，另有两篇移出结构化海报日程，论文和已取得的审稿仍可查阅。此次补入 11 个官方海报、2 个幻灯片和 3 个日程资源。另按正式题名及全体公开署名核对，NeurIPS 2026 和 ACCV 2026 分别补入 31 个和 2 个固定版 arXiv 链接。ACCV 的 RECAL-Bench 另补作者项目入口。 [NeurIPS 官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [ACCV 官方日程](https://accv2026.org/conference-program/) · [RECAL-Bench 作者项目](https://lownish23csz0010.github.io/recal-bench/)

12 月 3 日 00:32 UTC 的新版日程列出 7,895 篇主赛道论文，含 113 篇 Oral、291 篇 Spotlight。两篇主赛道论文重新列入海报日程，一篇移出。三篇各有 3 条已收录的公开审稿。新增 6 个官方海报和 1 个日程资源入口。日程同步命令使用机器已配置的网络设置。 [官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json)

12 月 3 日 02:14 UTC 的官方日程重新列出 Test-Time Prompt-Agnostic Decomposition。Delta-Adapter 已移出结构化日程，其官方单篇页仍列出 12 月 9 日悉尼场次及 S3106 展板，因此保留 Poster 标签并链接该单篇页。立场论文日程的一条完全重复的海报记录按论坛编号去重，仍为 137 篇。本次新增 8 个官方海报、1 个官方幻灯片和 2 个日程资源入口。 [官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [Delta-Adapter 悉尼海报](https://neurips.cc/virtual/2026/loc/sydney/poster/153315) · [Test-Time Prompt-Agnostic Decomposition 悉尼海报](https://neurips.cc/virtual/2026/loc/sydney/poster/151200)

12 月 3 日再次同步 NeurIPS 2026。结构化日程列出主赛道 7,893 篇、Evaluations and Datasets 969 篇、立场论文 137 篇。四篇刚从结构化日程移出，但官方单篇页仍列场次和展板，按上一版日程的论坛与会场页面对应关系、题名和完整署名核对后保留海报标签。其中三篇属主赛道，一篇属 Evaluations and Datasets。此次补入 12 个官方海报、1 个官方幻灯片和 3 个其他资源入口。 [官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [评估与数据集赛道单篇海报](https://neurips.cc/virtual/2026/poster/139595)

12 月 3 日 05:33 UTC 的结构化日程恢复 3 篇主赛道和 1 篇 Evaluations and Datasets 论文，共有 8,996 篇研究论文列出海报场次与展位。另有 3 篇主赛道论文仍可从悉尼和亚特兰大的官方单篇页确认展位，加上 Creative AI 的 2 篇，Poster 筛选共收录 9,001 篇。本次补入 4 个官方海报文件入口。 [官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [悉尼 S1011](https://neurips.cc/virtual/2026/loc/sydney/poster/151855) · [亚特兰大 A613](https://neurips.cc/virtual/2026/loc/atlanta/poster/149222) · [亚特兰大 A1217](https://neurips.cc/virtual/2026/poster/153815)

12 月 3 日再次核对 NeurIPS 2026，结构化日程列出 7,894 篇主赛道论文、969 篇评估与数据集论文，以及 137 篇立场论文。三条从结构化日程移出的海报仍可在官方单篇页核实题名、场次和展位。同步脚本现在会自动核对这种变化，Poster 筛选仍收录 9,001 篇。本次补入 12 个官方海报和 2 个官方幻灯片入口。[结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [DialectLLM 海报](https://neurips.cc/virtual/2026/loc/sydney/poster/153135) · [STRABLE 海报](https://neurips.cc/virtual/2026/loc/sydney/poster/139430) · [SetCon 海报](https://neurips.cc/virtual/2026/loc/sydney/poster/150414)

12 月 3 日 09:07 UTC 版官方日程重新列出两篇主赛道论文，主赛道的结构化日程增至 7,896 篇。评估与数据集赛道的 EcoGym 仍可从官方单篇页核实悉尼海报展位 S4804。补入 3 张官方海报。公开 notes 接口返回 HTTP 429，已核对的公开归档样本仍无评估与数据集、立场论文和 Creative AI 的审稿正文。 [官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [EcoGym 海报](https://neurips.cc/virtual/2026/poster/139233) · [评估与数据集赛道审稿政策](https://neurips.cc/Conferences/2026/EvaluationsDatasetsReviewerGuidelines)

12 月 3 日 11:48 UTC 版的 NeurIPS 2026 结构化日程列出 7,892 篇主赛道论文。另有 4 篇移出结构化列表后仍可在官方单篇页核实时段及展板，加上此前核对的其他赛道及 Creative AI 展示，Poster 筛选仍为 9,001 篇。此次按官方日程补入 9 张海报、3 个幻灯片和 5 个论文资源入口。 [官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [单篇海报页示例](https://neurips.cc/virtual/2026/poster/152053)

12 月 3 日 15:27 UTC 版结构化日程按论坛 ID 去重后，主赛道 7,894 篇、Evaluations and Datasets 970 篇、Position 137 篇。Poster 筛选覆盖 9,001 篇，包括结构化日程的 8,997 篇研究论文、官方单篇页核实的 2 篇研究论文及 Creative AI 的 2 项展示。此前待复查的 152806 号海报恢复。此次新增 6 张官方海报、3 份幻灯片和 1 个日程资源入口。OpenReview 公开接口抽查仍返回 HTTP 403，非主赛道尚无公开审稿正文缓存。 [官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [恢复的海报页](https://neurips.cc/virtual/2026/poster/152806)

12 月 3 日 16:59 UTC 版结构化日程按论坛 ID 去重后列出 7,891 篇主赛道论文、970 篇评估与数据集论文和 137 篇立场论文。五篇未列于结构化日程的主赛道海报均可从官方单篇页核实场次与展位。计入这五篇及两项 Creative AI 展示后，Poster 筛选有 9,001 篇。本次补入 3 张官方海报和 1 份官方幻灯片。[官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [官方单篇海报页示例](https://neurips.cc/virtual/2026/poster/152458)

12 月 3 日 17:34 UTC 版结构化日程列出主赛道 7,892 篇、评估与数据集赛道 970 篇、立场论文赛道 137 篇。另从官方单篇页核对 4 项主赛道海报的题名、时段和展位。加上 Creative AI 的 2 项展示，Poster 筛选仍为 9,001 篇。新增 6 张官方海报和 1 份幻灯片入口。[官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [单篇场次示例](https://neurips.cc/virtual/2026/poster/149893) · [官方幻灯片](https://neurips.cc/media/neurips-2026/Slides/149584.pdf)

12 月 3 日 18:23 UTC 版结构化日程列出主赛道 7,895 篇，另有 1 篇主赛道论文在单篇官方页列出时段和展位。评估与数据集、立场论文及 Creative AI 的展示计数相同，Poster 筛选仍覆盖 9,001 篇。论文详情新增 4 张官方海报。[官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [单篇场次](https://neurips.cc/virtual/2026/poster/153604) · [新增海报示例](https://neurips.cc/media/PosterPDFs/NeurIPS%202026/154497.png)

12 月 3 日 19:16 UTC 核对 NeurIPS 2026 官方日程。结构化日程列出主赛道 7,894 篇、评估与数据集赛道 970 篇、立场论文赛道 137 篇。另有两篇主赛道论文可从官方单篇页核实时段和展板。加上 Creative AI 的两项展示，Poster 筛选仍覆盖 9,001 篇。新增一份官方幻灯片与一张官方海报。两条非主赛道的 OpenReview 公开正文样本请求均返回 HTTP 403。[结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [主赛道场次](https://neurips.cc/virtual/2026/poster/154051) · [官方幻灯片](https://neurips.cc/media/neurips-2026/Slides/155304.pdf) · [官方海报](https://neurips.cc/media/PosterPDFs/NeurIPS%202026/153086.png)

12 月 3 日 20:16 UTC 复核时，结构化日程列出主赛道 7,894 篇、评估与数据集赛道 969 篇、立场论文赛道 137 篇。两篇主赛道论文和一篇评估与数据集论文的场次与展板由官方单篇页核实，Poster 筛选仍覆盖 9,001 篇。论文详情新增两张官方海报、两份幻灯片和两个官方日程列出的资源入口。 [结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [主赛道海报一](https://neurips.cc/virtual/2026/poster/149713) · [主赛道海报二](https://neurips.cc/virtual/2026/poster/151677) · [评估与数据集海报](https://neurips.cc/virtual/2026/poster/139141)

12 月 3 日 22:23 UTC 复核组委会新版日程。结构化日程列出主赛道 7,895 篇、评估与数据集赛道 970 篇、立场论文赛道 137 篇。8,998 篇研究论文有场次及展位，另有 1 篇从官方单篇页核实，加上 2 项 Creative AI 展示，Poster 筛选共 9,001 篇。新增 5 张官方海报、1 份幻灯片和 2 个日程资源入口。此前 21:51 UTC 取得的版本保存在原始来源档案。 [结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [单篇海报页](https://neurips.cc/virtual/2026/poster/148696)

NeurIPS 2026 的 2,044 篇论文现在可以同时打开原有关联资源和大会展示材料。按官方场次、OpenReview 论坛编号和题名逐篇核对，补入 1,240 张海报和 804 份幻灯片。采集时按论文与材料 URL 去重。 [NeurIPS 2026 官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json)

12 月 3 日 23:12 UTC 版结构化日程新增 6 张可直接打开的官方海报，其中 4 篇已有项目或代码入口。Flash-SD-KDE 的场次和展位由官方单篇页面核实。主赛道、评估与数据集及立场论文赛道在结构化日程中仍分别为 7,895、970 和 137 篇，Poster 筛选共 9,001 篇。 [官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [DualKV 官方海报](https://neurips.cc/media/PosterPDFs/NeurIPS%202026/148696.png) · [Flash-SD-KDE 官方场次](https://neurips.cc/virtual/2026/poster/151863)

12 月 4 日 00:12 UTC 版结构化日程恢复此前由单篇页面核实的主赛道展位，列出主赛道 7,896 篇、评估与数据集赛道 970 篇、立场论文赛道 137 篇。三轨共 8,999 篇列有海报场次和展位，加上 Creative AI 的 2 项官方展示，Poster 筛选仍覆盖 9,001 篇。Orbis 2 的详情新增官方海报入口，保留作者项目。 [官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [Orbis 2 官方海报](https://neurips.cc/virtual/2026/poster/151694)

12 月 4 日 01:12 UTC 版结构化日程移出 CVTA 和 CEO-Bench。两篇的官方单篇页仍列有时段和展位，Poster 筛选继续包含这两篇，总计 9,001 篇。Learning in Causal Markov Games 更新至悉尼第 6 场海报、展位 S1815。另为 4 篇论文同步 3 张官方海报和 2 个外部资料入口。 [官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [CVTA 官方场次](https://neurips.cc/virtual/2026/poster/152025) · [CEO-Bench 官方场次](https://neurips.cc/virtual/2026/poster/139585) · [悉尼展位](https://neurips.cc/virtual/2026/poster/152310)

12 月 4 日 02:14 UTC 版结构化日程恢复 CVTA 和 CEO-Bench，列出主赛道 7,896 篇、评估与数据集赛道 969 篇、立场论文赛道 137 篇。另有一篇评估与数据集论文在单篇官方页核实展位，加上 2 项 Creative AI 展示，Poster 筛选仍为 9,001 篇。Mixture-of-Top-k Attention 与 When Credit Turns Against Tools 分别改至悉尼第 1 场 S4820 和第 4 场 S2715。新增 8 张官方海报。From the Sphere to the Hill 的展示题名清理了日程中的排版换行符，保留其原始写法与投稿题名供检索。 [官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [评估与数据集海报](https://neurips.cc/virtual/2026/poster/138974) · [From the Sphere to the Hill 官方海报](https://neurips.cc/media/PosterPDFs/NeurIPS%202026/155758.png)

同样清理了 NeurIPS 2025 的 Understanding Softmax Attention Layers 与 ICLR 2027 的 What Best-of-N Hides 的题名排版换行符。单篇页使用清理后的题名，两种写法均可检索，公式内的换行指令保留。[NeurIPS 正式论文集](https://proceedings.neurips.cc/paper_files/paper/2025/hash/2cf63608d264a3c65e68e3cff860c152-Abstract-Conference.html) · [ICLR 投稿入口](https://openreview.net/forum?id=PfhSe4a0GY)

12 月 4 日按 BAIR 参会目录的 OpenReview 论坛编号和作者资料核对三篇 NeurIPS 2026 论文。GPT-Image-Edit-1M 链接作者仓库中解释 1M 子集与 1.5M 公开数据关系的段落。Arena-T2I Hard 和 MIRROR 增加固定版作者稿入口。Arena-T2I Hard 的作者稿题名也可搜索，MIRROR 的页面继续使用会议正式署名并提供官方海报。[BAIR 参会目录](https://bairblog.github.io/2026/12/04/bair-at-neurips-2026/) · [1M 子集说明](https://github.com/wyhlovecpp/GPT-Image-Edit#-license) · [Arena-T2I Hard 作者稿](https://arxiv.org/abs/2606.31711v2) · [MIRROR 共同第一作者目录](https://manic-cui.github.io/#publications)

12 月 4 日 03:12 UTC 版结构化日程列出主赛道 7,894 篇、评估与数据集赛道 970 篇、立场论文赛道 137 篇。GAMMA 与 A Graph Foundation Model for Unified Clustering 的海报时段和展位仍可从大会单篇页面核对，Poster 筛选维持 9,001 篇。SkillGen 改至悉尼第 6 场 S2404。另为四篇论文同步两张官方海报、一份官方幻灯片及三个日程列出的外部资源。[官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [GAMMA 官方展位](https://neurips.cc/virtual/2026/poster/155397) · [图聚类论文官方展位](https://neurips.cc/virtual/2026/poster/154668) · [SkillGen 官方场次](https://neurips.cc/virtual/2026/poster/148850)

12 月 4 日根据 Google Research 的悉尼参会目录及其链接的 OpenReview 编号补入 *nom nom: Metabolic Worldbuilding through Neural Cellular Automata*。参会目录列在 Creative AI 第 4 场。详情附互动作品，会议公开署名、论文摘要及审稿正文仍待核验。 [Google Research 参会目录](https://research.google/conferences-and-events/google-at-neurips-2026-sydney/#:~:text=nom%20nom%3A%20Metabolic%20Worldbuilding) · [互动作品](https://artsandculture.google.com/experiment/xin-liu-nom-nom/-wGAP_EYEvH37w)

按制作方公告补入影像作品 *AI's Silent Omissions: Redistributing Bodily Agency*，并链接 NeurIPS 悉尼 Creative AI Session 3A 及电子艺术节作品介绍。公告明确该作品的参会题名及场次，会议署名、逐篇论坛和稿件摘要仍待核实。电子艺术节的荣誉见作品介绍，单篇不标为 NeurIPS 奖项。 [制作方参会公告](https://prtimes.jp/main/html/rd/p/000000098.000038825.html) · [官方场次](https://neurips.cc/virtual/2026/loc/sydney/session/160454) · [电子艺术节作品介绍](https://ars.electronica.art/negotiatinghumanity/en/view/ais-silent-omissions-39938ddb450c805fa16bc26f87c6891d/)

12 月 4 日 04:15 UTC 版结构化日程列出主赛道 7,890 篇、评估与数据集赛道 969 篇、立场论文赛道 137 篇。另有 6 篇主赛道和 1 篇评估与数据集论文的展位已从官方单篇页核对，Poster 筛选保持 9,001 篇。三地会场的官方 Spotlight 名单共列 334 篇。结构化日程列 333 篇，另从悉尼会场名单按题名及海报编号核实 Point4D，保留 Spotlight 标签。为 13 篇论文同步 10 张官方海报、2 份官方幻灯片和 1 个日程列出的外部资源。 [官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [悉尼 Spotlight 名单](https://neurips.cc/virtual/2026/loc/sydney/events/spotlights-2026) · [Point4D 展位](https://neurips.cc/virtual/2026/poster/155736) · [StereoTales 展位](https://neurips.cc/virtual/2026/poster/139613)

NeurIPS 与 ICML 的 2025／2026 届共 **26,376 个 Oral、Spotlight 或 Poster 标签**可打开对应官方记录。同篇有口头和海报时，两个标签分别链接各自场次。NeurIPS 2025 在圣迭戈和墨西哥城均有口头场次的论文，标签优先打开主会场。6 篇立场论文的 Oral 标签连接大会列明其论文的两场专题讨论。ICML 的 Spotlight 指向官网标注该级别的海报页。可运行 `python scripts/sync_ml_presentation_links.py` 复核本地日程。 [NeurIPS 2025 日程](https://neurips.cc/virtual/2025/calendar) · [立场讨论一](https://neurips.cc/virtual/2025/panel/128225) · [立场讨论二](https://neurips.cc/virtual/2025/panel/128226) · [ICML 2025 日程](https://icml.cc/static/virtual/data/icml-2025-orals-posters.json) · [ICML 2026 日程](https://icml.cc/static/virtual/data/icml-2026-orals-posters.json)

12 月 4 日 05:13 UTC 版 NeurIPS 2026 结构化日程恢复 Point4D 的 Spotlight 记录。主赛道、评估与数据集、立场论文赛道分别列出 7,893、970、137 篇。海报筛选仍覆盖 9,001 篇，其中 3 篇主赛道论文通过官方单篇页核实展位。新增 6 张官方海报和 1 个日程所列资源。 [结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [Point4D 单篇日程](https://neurips.cc/virtual/2026/poster/155736)

NeurIPS 2025 Creative AI 正式论文集的 64 篇论文已按题名、完整署名及摘要关联四场官方海报日程。逐篇海报页列出的 OpenReview 论坛中，补入 39 个入口，另按官方海报修正 1 个此前从镜像关联的入口。同一篇有两个官方记录时采用此前已核实的论坛。公开 notes 接口抽查返回 HTTP 403，按论坛 ID 核对 Twice-Told Critiques 的 NeurIPS 固定归档亦无匹配。 [Creative AI 第一场官方日程](https://neurips.cc/virtual/2025/loc/san-diego/session/129139) · [逐篇核对依据](library/paper-links/neurips-2025.json) · [Twice-Told 固定归档](https://huggingface.co/datasets/IlyaGusev/twicetold/blob/ea182f9e6518266b665ee16f9a9da2ba1d8ab41d/final/reviews/NeurIPS.parquet)

12 月 4 日再按 OpenReview 论坛 ID 和规范化题名核对另一份固定版 NeurIPS 2025 审稿归档的 5,183 条元数据，64 篇 Creative AI 论文均未匹配。 [固定版归档](https://huggingface.co/datasets/Alina0796/neurips-2025-reviews/tree/416edf8ea2865d4228a5a3cbbaf1a5f31d61cd9e)

下载上述版本中的对应文件后，可重新导入本地。命令会校验发布文件摘要，保留时间较新的缓存结果。

```sh
python scripts/import_public_review_archive.py /path/to/iclr.tar.bz2
python scripts/import_public_review_archive.py --venue icml /path/to/ICML_2025.zip
python scripts/import_public_review_archive.py --venue neurips /path/to/NeurIPS_2025.zip
python scripts/import_public_review_archive.py --venue icml --year 2026 /path/to/icml2026_raw.jsonl
python scripts/sync_icml_2025_program.py
python scripts/sync_library.py --apply-local --venues icml --years 2025
python scripts/archive_ratings.py --year 2025
python scripts/archive_ratings.py --year 2026
python scripts/archive_ratings.py --venue neurips --year 2025
for track in icmlpos2025 icml2026 icmlpos2026 neurips2025 neuripsdb2025 neuripspos2025; do
  python scripts/import_track_reviews.py "$track" "/path/to/raw/$track.jsonl"
done
python scripts/sync_library.py --apply-local --venues icml neurips --years 2025 2026
python scripts/review_coverage.py --write
```

ICLR 2026、2027 的全量批次于 2026-11-15 从 OpenReview 公开接口采集，每批将公开 notes 和展示记录以事务写入 `iclr<year>/review_text.sqlite3`，逐篇 JSON 缓存继续可读。其他届别新增的缓存位于 `library/<venue>/<year>/raw/public_reviews/`。浏览论文时只加载评分；展开审稿后优先读取本地正文。已有正文立即可读。记录超过 7 天时，网站在后台通过官方公开接口检查更新，每次只更新一篇，同篇一小时内最多自动检查一次。空结果有效期为 24 小时，过期后再次展开会重新查询。点击「重新获取公开审稿」可立即检查更新。刷新失败时旧正文、原时间及来源仍可见。

逐篇接口支持 ICLR、ICML、NeurIPS 中具有可核对 OpenReview 论坛的论文。遇到官方限流会暂停请求。浏览器返回验证要求后，所有届别的自动请求暂停 15 分钟，本地已存评审继续可读。用户完成验证后可点击「重新获取公开审稿」主动重试。ACCV 2026 的官方指南要求审稿流程保密，尚未核实会后由会议统一公开审稿正文。[ACCV 2026 作者指南](https://accv2026.org/submissions/author-guidelines/)

```sh
python scripts/review_text.py --venue icml --year 2025 --paper-id wQvR1LHboD --refresh
python scripts/review_text.py --year 2027 --paper-id U1ObEVC4A7 --input /path/to/public-notes.json
python scripts/sync_review_text.py --year 2027 2026 --page-size 250
python scripts/sync_review_text.py --year 2027 2026 --status
python scripts/sync_review_text.py --venue neurips --year 2026 --page-size 100 --delay 2
python scripts/sync_review_text.py --venue neurips --year 2026 --track Evaluations_and_Datasets_Track --max-pages 1
python scripts/sync_review_text.py --venue neurips --year 2026 --track Position_Paper_Track --max-pages 1
python scripts/sync_review_text.py --venue icml --year 2026 --track Position_Paper_Track
```

批量同步按会议和 track 使用官方投稿分页，只处理公开论文的公开审稿。ICLR 的既有进度保存在 `.runtime/review-sync/<year>.json`，其他进度按会议、年份和 track 单独保存。`--max-pages N` 可分批暂停，重复执行会从上次完成的分页继续。`--refresh` 开始新一轮同步。官方限流、验证和登录失效都会记录为采集失败，供恢复后续传。

指定赛道时只缓存该赛道官方审稿邀请对应的公开评审。固定归档导入还会核对论坛对应的本地赛道，并使用该归档登记的评分量表。分页完成只表示对照过公开投稿名单，正文是否已取得由覆盖统计单列。12 月 3 日复查 NeurIPS 2026 评估与数据集、立场论文各一个论坛，OpenReview 公开 notes 请求均返回 403，potentialpaper 均未返回投稿记录。使用当前浏览器试跑两赛道均停在首批，立场论文赛道仍要求浏览器验证。[评估与数据集公开审稿政策](https://neurips.cc/Conferences/2026/EvaluationsDatasetsReviewerGuidelines)

NeurIPS 2026 主会已补入 7,896 篇论文的 24,706 条评分。`--scores-only` 从会议级接口批量补入评分，按 OpenReview 论文和审稿 ID 核对。已导入的评分与归档逐项一致时，补齐该条的原始审稿链接及 CC BY 4.0 授权。正文逐篇加载。网站上展开的审稿保存在本地，可供后续批量同步复用。安装 `requests` 时批量正文采集复用 HTTPS 连接。逐篇查询和批量脚本共用请求间隔，并遵循归档返回的限流时间。单篇网络重试用尽后继续处理后续论文，连续三篇遇到网络故障时暂停。正文批量同步每 25 篇保存一次。评分分布使用重新构建后的本地评分快照。[NeurIPS 2026 公开评审归档](https://potentialpaper.com/v/neurips/2026)

```sh
python scripts/import_neurips_2026_reviews.py --scores-only
python scripts/import_neurips_2026_reviews.py --limit 100
python scripts/sync_library.py --apply-local --venues neurips --years 2026
python scripts/review_coverage.py --write
python scripts/build_library.py --venues neurips --years 2026
```

ICASSP 2025 补入 IEEE ICASSPW 独立论文集的 64 篇论文。逐篇核对 IEEE 纸本目录与 Crossref 出版方登记的题名和 DOI，剔除封面、目录和索引等 5 条出版附页。会议页面的「Satellite Workshop」可筛选全部 64 篇，每个标签打开对应 DOI。正式署名取自出版方，64 篇均有按 DOI 和题名与 OpenAlex 核对的站内摘要。主会统计沿用 3,145 篇录取和 6,947 篇投稿的会后报告口径。运行 `python scripts/sync_icassp_2025_workshops.py` 可重建这批补充数据。[IEEE 论文集目录](https://www.proceedings.com/content/080/080468webtoc.pdf) · [IEEE 电子论文集](https://doi.org/10.1109/ICASSPW65056.2025)

ICASSP 2025 的 2,167 个 Poster 标签和 620 个 Oral 标签可打开官方日程所列的海报及幻灯片。其余 476 个 Poster、153 个 Oral 标签直达本站保存的官方场次条目，显示场次编号、印度当地时段和会场。按 IEEE 文献编号或唯一题名关联论文。若同一报告列有多个资料版本且无法确定版本，链接到日程条目。运行 `python scripts/sync_icassp_2025_posters.py` 可从本地日程快照复核，随后重建该年份页面。[ICASSP 2025 官方日程](https://icassp25.conflux.events/program) · [本站日程存档](http://localhost:8000/icassp/2025/program.html)

ICASSP 2026 首页显示 IEEE SPS 组委会访谈的各类录取约 4,800 篇、常规投稿约 11,200 篇。两项数据的统计范围不同。详情另列当地会务承办方报告的 4,750 篇录取，以及含期刊展示的公开名单 4,589 个编号。参会团队报告的 11,120 篇在详情单列。 [IEEE SPS 组委会访谈](https://signalprocessingsociety.org/our-story/news-updates/2026/06/meet-icassp-2026-organizers-ana-isabel-perez-neira-and-xavier-mestre) · [会务承办方会后报告](https://www.youtube.com/watch?v=K2qfb_JVn7w)

ICASSP 2026 的参会论文作者另转述大会公布 10,997 篇投稿和 4,384 篇录取，南加州大学参会报告给出约 40%。会议详情列出原始来源。ICASSP 和 ICIP 2026 的 IEEE SPS 开幕式公开目录均未列可核实的精确分母，官方总投稿数仍待核实。 [ICASSP 参会作者原文](https://www.linkedin.com/posts/margarita-geleta_icassp2026-icassp-research-activity-7458250021977706496-eUnK) · [USC 参会报告](https://viterbischool.usc.edu/news/2026/05/usc-icassp-2026/) · [ICASSP 开幕式目录](https://rc.signalprocessingsociety.org/conferences/icassp-2026/sps_con_icassp_mestre_050526) · [ICIP 开幕式目录](https://rc.signalprocessingsociety.org/conferences/icip-2026/sps_con_icip20_gotchev_091426)

ICASSP 2026 按 148 个口头场次和 385 个海报场次核对了 880 条 Oral 与 3,788 个海报展位。两个展位对应同一篇论文的重复出版记录，按论文去重后有 3,787 篇 Poster。其中 4,517 篇关联 IEEE 会议论文集，147 篇确认为期刊论文展示，3 条暂按官方日程收录。逐条核对记录保存在本地 `library/icassp/2026/raw/official-program.jsonl`，展示筛选的论文 ID 保存在 `library/presentations/other.json`。[官方日程](https://cmsworkshops.com/ICASSP2026/technical_program.php) · [期刊论文展示规则](https://2026.ieeeicassp.org/publishing-and-paper-presentation-options/)

12 月 4 日复核，4,668 项主会日程加上 66 项卫星工作坊展示，合计 4,734 项，与当地主办服务商公布的论文及期刊展示总数相同。编号 16174 与 16340 对应同一篇论文的两个海报展位，在站内合为一条，因此目录收录 4,733 条。承办方未公布逐项计数明细，官方总投稿数仍待核实。[官方技术日程](https://cmsworkshops.com/ICASSP2026/technical_program.php) · [海报 16174](https://cmsworkshops.com/ICASSP2026/view_paper.php?PaperNum=16174) · [海报 16340](https://cmsworkshops.com/ICASSP2026/view_paper.php?PaperNum=16340) · [会后统计](https://www.youtube.com/watch?v=K2qfb_JVn7w)

全部 880 项 Oral、3,787 项 Poster 和 147 项 Journal Presentation 的标签可直达官方单篇日程。同一篇重复出版记录以正式保留版本对应的展位为准。可运行 `python scripts/sync_icassp_2026_presentations.py` 从已核对的本地官方日程重建链接。 [官方单篇日程示例](https://cmsworkshops.com/ICASSP2026/view_paper.php?PaperNum=10353)

ICASSP 2026 的「卫星工作坊」筛选收录官方日程中的 66 条展示。64 篇已对应 IEEE 正式论文集，另外 2 条按日程收录，未取得正式出版记录。每条展示标签都链接到官方单篇日程。同一场工作坊的列表也能从其官方论文页查看。[官方工作坊总览](https://2026.ieeeicassp.org/satellite-workshops/) · [MuSiC-6GB 官方单篇日程](https://cmsworkshops.com/ICASSP2026/view_paper.php?PaperNum=18810)

ICASSP 2026 本地收录 4,733 条。12 月 3 日按正式题名和 DOI，将 5 篇受邀期刊展示的作者稿摘要更新为按出版 DOI 索引的摘要。现有 4,725 条提供站内摘要，4 条提供作者预印本摘要，1 条可在出版方阅读。其余 3 条目前仅能核实日程中的题名和作者。卫星工作坊的 Adaptive Beam Selection 作者预印本采用 CC BY 4.0，正式署名保留官方日程版本。[逐篇摘要来源](library/abstracts/icassp-2026.jsonl) · [出版方摘要](https://www.sciencedirect.com/science/article/abs/pii/S0165168425004517) · [作者预印本](https://arxiv.org/abs/2606.21713v1) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

ICASSP 2026 的 EEG-AAD 挑战赛两个赛道的前三名已对应 5 篇报告。跨受试者赛道依次为 Multi-Expert Voting、CSC-AADNet、Invincible，跨场次赛道依次为 Dynamic Prototype Learning、Sequential Geodesic Adaptation、CSC-AADNet。新补的跨场次第二名按正式论文、全体署名和榜单成绩 56.10% 核对，并添加作者代码。Invincible 的正式出版与摘要仍待核实。 [组委会榜单](https://fchest.github.io/icassp-aad/) · [官方海报场次](https://www.cmsworkshops.com/ICASSP2026/view_session.php?SessionID=1492) · [跨场次第二名作者代码](https://github.com/perceivelab/icassp2026-eeg-aad-challenge) · [Invincible 第一作者说明](https://www.linkedin.com/posts/keyan-vohra_icassp2026-ieee-research-activity-7465028397283491840-seRM)

### 公开审稿备份

Git 保存数据处理代码和覆盖报告，已下载的公开审稿正文保存在本地缓存。可用下列命令打包 SQLite 和早期逐篇 JSON，再恢复到一个新目录核对。恢复会校验各文件 SHA-256、SQLite 完整性及记录数。

```sh
python scripts/backup_reviews.py create .runtime/review-backups/public-reviews.tar.gz
python scripts/backup_reviews.py restore .runtime/review-backups/public-reviews.tar.gz /path/to/new-restore-directory
```

备份包含相对于仓库根目录的原路径。迁移时可将已验证的审稿缓存放到新仓库的对应路径。源论文和评分快照由各届数据同步命令另行生成。

## 当前数据

已更新至 Paper Copilot **2026-12-04 00:18 UTC** 公开镜像的 **42,762** 篇主会记录，保存标题、完整英文摘要、OpenReview 页面、PDF 链接以及 **126,400** 条逐审稿人评分。相较 12 月 3 日 16:12 UTC 版，14 篇的逐审稿评分记录有更新，4 篇从审稿中转为撤稿。

| 项目 | 数量 |
| --- | ---: |
| 主会镜像收录 | 42,762 |
| 有评分论文 | 40,777 |
| 无评分论文 | 1,985 |
| 审稿评分记录 | 126,400 |
| 标题或摘要缺失 | 0 |
| Active · 审稿中 | 33,285 |
| Withdraw · 撤稿 | 7,273 |
| Desk Reject · 直接拒稿 | 2,204 |

**ICLR 2027 使用原始 1–4 分尺度。** 2027 网站按实际出现的 **34 个精确均分**分别画柱。以评分总和/有效评分人数约分作为类别键，所有均分用两位小数标注（如 `2.33`、`2.00`），按数值从小到大等距展示。相同均分跨评分人数合并，显示舍入不影响计数或筛选。搜索、状态筛选和隐藏已读均保留完整均分轴，当前没有论文的均分显示零计数。缺失评分保持 `null`，不作为零分参与平均，无评分论文有独立入口。2026 也按该届原始评分尺度展示精确均分。

目前仍在审稿讨论阶段，`Active` 不是录用决定，评分可能更新。评分表保留 Rating、Confidence、Soundness、Presentation 和 **Informativeness**；2027 快照没有提供 Contribution，不显示虚构的数值。

2026-11-15 曾按 OpenReview 官方主会投稿邀请分页核对 42,790 个公开投稿 ID，与当天的镜像名单一致。结果保存在 `iclr2027/raw/review_sync/coverage.json`。新版镜像的 42,762 个论坛 ID 均在这份历史名单内，另有 28 条历史记录暂未出现在镜像中。差异原因和官方总投稿数仍待核实。网站在「数据来源与收录范围」并列标注两次计数，审稿覆盖数按当前论文名单计算。审稿详情请求同时核对页面版本和当前论文名单。

12 月 3 日按 OpenReview 论坛 ID 逐篇核对了这 28 条记录的第三方公开归档。28 页均可访问，其中 24 页列出合计 76 条历史审稿记录。旧论文链接会显示归档日期和直达入口。归档取自 11 月 24–25 日，当前评分图和审稿覆盖率继续按最新镜像计算。 [历史归档核对记录](library/review-coverage/iclr-2027-historical-forums.json)

源快照提交时间为 `2026-12-04T00:18:51Z`。已核对 Git LFS SHA-256、文件大小及逐篇导出的评分，镜像实际采集时间未知。 [Paper Copilot 提交 638671e](https://github.com/papercopilot/paperlists/commit/638671e1d3573eb67a6bcef88816d61a8e7c2eea) · [ICLR 2027 官方审稿指南](https://iclr.cc/Conferences/2027/ReviewerGuidelines)

## Daily Papers

首页的 Daily Papers 按日期浏览最近 90 天的本地论文，并可按来源筛选。在线出版日优先，随后采用明确到日的出版日期或标明为首次登记的 Crossref 记录日期。没有可核实日期的会议稿、出版通知及未来日期不列入。论文操作与待阅读及已读状态共用浏览器存储。服务启动后每 15 分钟检查一次，UTC 日期或本地快照变化时更新列表。可用 `python -m scripts.daily_papers` 立即刷新。上游论文仍由各届同步命令获取。[Crossref 日期口径](https://www.crossref.org/documentation/retrieve-metadata/rest-api/rest-api-filters/)

## 数据文件

| 文件 | 内容 |
| --- | --- |
| `iclr2027/papers.csv` | Excel 可直接打开的论文主表，UTF-8 BOM 编码 |
| `iclr2027/papers.jsonl` | 每行一篇论文，包含逐条审稿评分 |
| `iclr2027/reviews.csv` | 每行一位匿名审稿人的分值，通过 `paper_id` 关联论文 |
| `iclr2027/manifest.json` | 年份、尺度、来源、数量、缺失情况及文件校验和 |
| `iclr2027/validation.json` | 原始镜像到导出的全量核对结果 |
| `iclr2027/raw/papercopilot.json` | 原始公开镜像，210,744,598 字节 |
| `iclr2027/raw/papercopilot_source.json` | 固定版本、下载时间及 SHA-256 |

`id` 是 OpenReview forum ID；`paper_url` 是讨论页，`pdf_url` 是按 forum ID 构造的官方 PDF 地址，尚未逐篇验证可下载性。`ratings` 与 `reviews` 按位置对应，`rating_mean` 为非空总评分的算术平均。镜像没有提供 review note ID，因此 `review_id`、`review_url` 保持为空；匿名审稿人代号不代表真实身份。`retrieved_at` 是本地获取时间，不是评分修改时间。

**2026 数据独立保存在 `iclr2026/`，并在 `/iclr/2026/` 提供浏览。** 历史快照说明见 [iclr2026/README.md](iclr2026/README.md)。两个年份独立构建评分尺度、来源、详情与搜索库，并校验来源年份和评分范围。

### 论文快照备份

可将当前目录中的各届论文快照、ICLR 镜像及已发布快照引用的 Crossref 响应打包，保留重建站点和 Daily Papers 所需的数据。恢复时会检查文件清单及原始快照校验值，目标为新目录。

```sh
python scripts/backup_papers.py create .runtime/review-backups/paper-snapshots.tar.gz
python scripts/backup_papers.py restore .runtime/review-backups/paper-snapshots.tar.gz /path/to/new-restore-directory
```

恢复后的文件按原路径放进对应版本的仓库，即可用现有构建命令重建。公开审稿正文使用上面的独立备份。

对于恢复出的 ICLR 镜像，运行 `python scripts/sync_iclr.py --year 2027 --source papercopilot --output /path/to/new-restore-directory/iclr2027` 可直接从本地重新导出论文和评分。命令从快照清单恢复镜像来源并核对原始文件的 SHA-256。12 月 4 日从本地备份独立恢复了 218 个文件，并在没有网络请求的情况下复现了 ICLR 2027 的 JSONL、论文 CSV 和评分 CSV 校验值。

2026-12-01 在独立临时目录完成恢复演练，校验了 217 个论文快照与来源文件，以及 213 个审稿备份文件。论文备份对应 09:50 UTC 的目录，已从恢复结果确认 Pattern Recognition 的跨年迁移与 Hidden-Shot 的摘要及链接。审稿备份包含 7 个 SQLite 数据库和 98,714 条缓存记录，其中含已核对但无公开正文的记录。

2026-12-02 重新打包并在独立目录完整恢复后才替换上述两份备份。论文包的 217 个快照及来源文件与 13:12 UTC 的目录对应，覆盖 156,010 条记录。审稿包通过 213 个文件的校验，7 个 SQLite 数据库合计 98,714 条缓存记录。

同日论文包更新到 19:03 UTC 的目录，恢复验证覆盖 217 个快照及来源文件、156,075 条记录，并逐篇确认 64 篇 ICASSPW 摘要和新补录的 ICIP 期刊展示摘要可恢复。

当日最后一次更新覆盖 156,093 条记录，217 个文件均通过独立恢复校验。恢复后的 TPAMI 2026 快照包含本轮两条作者摘要更新。审稿包沿用上述版本。

2026-12-03 重新生成并独立恢复两份本地备份。论文包核对了 217 个文件及 156,065 条论文记录，包含 ICML 两届修订后的题名、署名和 PDF 入口，以及 TIP、TPAMI 2026 新补入的 PubMed 摘要。审稿包通过 213 个文件校验，其中 7 个 SQLite 数据库共 98,714 条缓存记录。

同日更新论文备份到 156,067 条记录，并在独立目录恢复核对 217 个文件。ICLR 2025 的正式 PDF 与原审稿论坛关联保存在恢复后的规范化论文中，ICLR 2026 的对应记录随仓库版本保存。

同日将论文备份更新至 16:12 UTC 的 ICLR 2027 镜像版本，恢复后复核全部 217 个文件和 156,067 条目录记录。ICLR 2027 的 42,762 个论坛、126,400 条评分和撤稿状态与发布的快照一致。

刷新 ACCV 官方来源后再次独立恢复 217 个文件，确认备份同时包含 ACCV 的 378 条记录、两份新来源响应，以及上述 ICLR 2027 快照。

12 月 3 日补齐 IJCV 正式卷期后再次生成并独立恢复论文备份。恢复校验覆盖 218 个文件、156,229 条论文记录和其中 97,539 条带关键词的记录，包含 IJCV 第 133 卷的 Crossref 原始响应。

同日合入新登记的期刊论文和 IEEE 作者关键词后，备份覆盖 156,249 条记录，其中 97,708 条有关键词。218 个文件均通过独立恢复，恢复数据中的三本 IEEE 期刊摘要计数与线上快照一致。

补齐下一批 IEEE 作者词后，备份中的关键词覆盖增至 97,976 篇。再次独立恢复全部 218 个文件，并核对本次更新的四届会议的作者词覆盖数。

12 月 3 日合入 CVPR、ICCV、ICASSP、ICIP 和 IEEE 期刊的作者关键词后，从新备份独立恢复并校验了 218 个文件。恢复后的目录有 156,249 条论文记录，其中 98,314 条有来源可核对的关键词。

同日 CVPR 两届的下一批补录将关键词覆盖增至 98,603 篇。新版备份再次在独立目录恢复了全部 218 个文件。

ICCV 2025 随后补入 133 篇作者关键词。独立恢复后的 218 个论文快照及来源文件覆盖 156,249 条记录，其中 98,736 条有来源可核对的关键词。

随后补入 ACM Multimedia 2026 的 6 个作者稿入口和 CVPR 2025 的 172 篇作者关键词，再次独立恢复全部 218 个文件。恢复后的 156,249 条记录中，98,908 条有来源可核对的关键词。

补入 CVPR 2026 Findings 的下一批作者关键词后再次独立恢复这 218 个文件。恢复目录共 156,249 条记录，其中 99,092 条有来源可核对的关键词。CVPR 2026 的 668 条作者关键词均与逐篇来源记录一致。

再补入 ICCV 2025 主会的 184 篇作者关键词后，独立恢复了全部 218 个文件。恢复目录共 156,249 条记录，其中 99,276 条有来源可核对的关键词。

CVPR 2026 Findings 本轮核对完成后，再次独立恢复全部 218 个文件，确认 156,249 条论文记录及其中 99,302 条带关键词的记录可恢复。

补入 WACV 2025 的下一批作者关键词后，独立恢复了全部 218 个文件，核对 156,249 条论文记录，其中 99,538 条带有可溯源的关键词。

更新 ACM Multimedia 2026 的资料入口后，再次独立恢复全部 218 个文件，确认可从论文快照恢复 S3Geo 的固定版 arXiv 链接。

补入 CVPR 2025 的 245 篇作者关键词后，再次独立恢复 218 个文件，核对 156,249 条论文记录及其中 99,783 条带来源的关键词记录。

补入 ICCV 2025 的下一批关键词后，再次独立恢复 218 个文件，核对了 156,249 条论文、100,026 条带关键词的记录以及 ICCV 2025 的全部题名别名。

本轮补入 WACV 2026 作者关键词和 BMVC 2026 的 ForestMamba 扩展资料后，重新恢复 218 个文件并核对。论文总数为 156,249，其中 100,281 条提供关键词。WACV 的 366 条关键词和题名变体均通过复核，ForestMamba 的正式论文及作者稿链接也可从快照恢复。

12 月 4 日加入 WACV 2025 的原始关键词后，再次核对恢复出的 218 个文件。恢复结果包含 156,249 篇论文，100,610 篇有关键词。WACV 2025 的 644 条关键词和已核实的题名变体均可恢复。

## 抓取、更新与运行

抓取和服务脚本使用 Python 3.10+ 标准库；网站构建使用已安装的 Data 仪表盘组件及 Node.js 24。首次构建单篇阅读器时会按 `tools/reader/package-lock.json` 安装依赖，也可先运行 `npm ci --prefix tools/reader`。以下命令在项目根目录执行。抓取器默认年份为 **2027**；网站构建默认同时生成 **2026 和 2027**。

优先尝试官方公开接口：

```bash
python scripts/sync_iclr.py --year 2027 --source openreview --no-env-proxy
```

官方抓取按 `ICLR.cc/2027/Conference/-/Submission` 分页获取全部状态。接口返回的投稿须明确标为公开，写入缓存和导出前按字段过滤访问受限的内容，并从 `directReplies` 提取公开的 `Official_Review` 评分。遇到未标为公开的投稿，本轮同步停止并保留上一版快照。分页缓存按年份和页大小保存于 `raw/openreview/`。`--refresh` 开启一轮新采集，遇到中断时去掉 `--refresh` 即可续跑，仅复用这轮已通过校验的页。只有唯一论文数与 API 报告总数一致时才标记官方公开范围核对成功。

官方受限时，显式获取镜像并全量核对：

```bash
python scripts/sync_iclr.py --year 2027 --source papercopilot --refresh --no-env-proxy
python scripts/validate_iclr.py iclr2027
python scripts/build_iclr_web.py
```

不加 `--refresh` 时使用已校验的本地镜像。`--no-env-proxy` 表示直接连接，网络需要系统代理时移除此参数。429 和临时服务器错误会有限重试，403 会记录后退出。

同步命令在同一输出目录只运行一次写入。新镜像和导出先写入临时目录，通过逐篇和逐条评分校验后才发布，清单最后替换。抓取或校验失败时可继续使用上一版镜像和导出，替换文件出错时会回滚。可单独运行校验命令复核现有快照。

默认构建两个年份和首页；之后只更新其中一年可运行 `python scripts/build_iclr_web.py --year 2027`（或 `2026`），另一年份仍保留。新工作目录先运行完整构建。每年拥有独立稳定的 artifact ID，2027 保留原 ID。构建插件位置变化时可通过 `--plugin-root` 指定安装目录。抓取器的 `--output` 可指定另一数据目录保存额外快照。

构建生成 `web/dist/index.html`、`catalog.json`、`iclr/<year>/` 和 `data/iclr/<year>/<snapshot-hash>/`。前者是会议/年份入口，年份目录是标准 Data 仪表盘，数据目录包含详情分片和只读搜索库。两个构建命令均从校验过的本地论文导出读取数据，在临时项目编译，仅替换目标年份；构建失败保留已上线页面，正常构建不修改 `web/src/data.json`。只有显式 `--prepare-only` 会写入编辑用首屏数据。

前台启动服务，Ctrl+C 停止：

```bash
python scripts/serve_paperreading.py --host 0.0.0.0 --port 8000
```

本次运行中的后台服务 PID 位于 `.runtime/paperreading.pid`，日志位于 `.runtime/paperreading.log`。只停止该服务：

```bash
kill "$(cat .runtime/paperreading.pid)"
```

服务仅提供 `web/dist/` 的公开文件及 `/api/search`、`/api/keywords`、`/api/wordcloud`、`/api/reviews`、`/api/review-coverage`，不暴露工作目录、原始镜像和 SQLite 文件。搜索严格按会议、年份和数据版本隔离；展开审稿时才会按需查询 OpenReview。更新网站数据后重建并刷新即可，修改服务脚本后须重启服务。

展开评价时，本地正文直接显示；七天后后台检查更新，空结果次日重新查询。批量更新使用 `python scripts/sync_review_text.py --year 2026 2027 --refresh`，或 `scripts/review_text.py --year YEAR --paper-id ID --refresh`。页面显示正文的实际采集时间，评分仍属于独立论文快照。

## 网站使用与验证

点击分布柱筛选对应论文，再次点击同一柱或“全部均分”取消选择。搜索标题和摘要、Keywords 模糊查询、投稿状态筛选会同时更新统计和列表。选择均分只限制列表，保留完整分布以供比较。列表支持均分升降序，每页 25 篇。点击标题可查看完整摘要、逐审稿人评分及论文链接。窄屏下，评分与状态排在论文内容下方，详情内的评分表和分布图可在各自容器内横向滚动。

```bash
python -m unittest discover -s tests -v
npm test
```

测试覆盖两个年份的全部 62,603 篇论文及逐条评分对照、精简首屏与详情的完整性、首屏体积限制、评分边界、0 分与缺失值、筛选分页、全部原始关键词与搜索索引的逐条对照、关键词部分词/多词匹配、组合搜索、按页读取和年份隔离及 HTTP 缓存。浏览器和 HTTP 核验记录保存在忽略目录 `.runtime/`，与论文数据分开。

## 多会议、期刊与 Workshop（2025–2027）

ICLR 2025／2026、ICML 2025／2026、NeurIPS 2025 和 IJCAI 2025／2026 的 39 个获奖标签补入对应公告。ICLR 按公开论坛 ID 区分发表后调整的题名。ICML 2025 跳转到官方 awards 页的逐篇条目，NeurIPS 2025 跳转到会议 Fact Sheet 的获奖与亚军名单。 [ICLR 2025 获奖公告](https://blog.iclr.cc/2025/04/22/announcing-the-outstanding-paper-awards-at-iclr-2025/) · [ICML 2025 获奖页](https://icml.cc/virtual/2025/awards_detail) · [NeurIPS 获奖名单](https://media.neurips.cc/Conferences/NeurIPS2025/press/NeurIPS2025-Fact_Sheet.pdf#page=6) · [IJCAI 2026 大会报道](https://2026.ijcai.org/press/)

ICLR 2026 按论坛 ID 核对官方结构化日程，确认 223 篇有时段的口头报告和 5,311 篇有时段与展板的已录取海报。详情标签直接链接对应场次。另有 7 篇海报可打开站内历史日程存档，查看当时公布的展板和时段。沿用 224 篇 Oral 的录取分类，其中 1 篇可打开作者团队的报告条目，具体场次待核实。运行 `python scripts/sync_iclr_2026_posters.py --refresh` 可刷新官方来源，后续重新构建 ICLR 2026 页面。 [官方结构化日程](https://iclr.cc/static/virtual/data/iclr-2026-orals-posters.json)

12 月 3 日逐篇核对了其余 33 篇的会议论文页。详情可直接打开这些页面；展板及展示时间仍待核实，Poster 场次筛选继续包含 5,318 篇。已有的 19 个官方海报或幻灯片入口继续可用。 [会议论文页示例](https://iclr.cc/virtual/2026/poster/10011933)

ICLR 2025 的 3,703 篇正式论文均关联官方海报页面，其中 3,678 篇的日程有时段和展板号。213 篇 Oral 的标签直达报告场次，380 篇 Spotlight 的标签可打开官网对应论文。两条撤稿记录保留原状态。可运行 `python scripts/sync_iclr_2025_posters.py --refresh` 刷新并核对来源。 [官方结构化日程](https://iclr.cc/static/virtual/data/iclr-2025-orals-posters.json)

12 月 3 日按正式论文集补入 ICLR 2025 和 2026 的 3,607 与 5,230 条 PDF 关联。优先核对题名和完整作者名单。若有中间名或拼法变化，只关联在该届两份目录中题名均唯一且多数署名一致的论文。每条保存目录 SHA-256、匹配规则和正式论文页。论文详情的 PDF 直达正式论文集，历史评分和审稿意见仍按 OpenReview 论坛 ID 读取。可运行 `python -m scripts.sync_iclr_proceedings_links --refresh` 复查，随后同步 ICLR 2025 本地快照并构建对应年份。 [ICLR 2025 正式论文集](https://proceedings.iclr.cc/paper_files/paper/2025) · [ICLR 2026 正式论文集](https://proceedings.iclr.cc/paper_files/paper/2026)

同日复核两届余下 198 个入口。196 条按两边唯一题名、正式页面登记的 PDF 和规范化摘要核对，摘要文本相似度至少为 95%。另两条分别按正式 PDF 首页，以及正式题名、署名和作者项目中的 OpenReview 论坛链接核对。两届 3,703 与 5,351 篇录取论文均已关联独立的正式 PDF。可用 `python -m scripts.sync_iclr_proceedings_links --verify-unmatched` 核对剩余唯一题名。 [2025 正式论文首页](https://proceedings.iclr.cc/paper_files/paper/2025/file/4f7b1f51ef415f09e171f632172284ff-Paper-Conference.pdf#page=1) · [2026 作者项目与会议引用](https://github.com/Peter-Blohm/logic_diffusion#citation)

ICLR 2025／2026 和 ICML 2025／2026 的论文详情可同时打开外部资料和官方展示材料，有幻灯片时优先显示。按正式论坛 ID、官方海报页及题名关联。口头报告使用临时编号时，按同赛道关联的海报确认正式论坛 ID 和论文入口。ICML 受邀期刊展示按官方日程或出版链接与题名核对。逐篇证据保存在 `library/paper-links/`。运行 `python scripts/sync_ml_resources.py --refresh` 后重新构建相应届次即可更新。 [ICLR 2025 官方资料](https://iclr.cc/Downloads/2025) · [ICLR 2026 官方资料](https://iclr.cc/Downloads/2026) · [ICML 2025 官方资料](https://icml.cc/Downloads/2025) · [ICML 2026 官方资料](https://icml.cc/Downloads/2026)

按四届官方日程补入 6,936 个外部资料入口，ICLR 2025／2026 分别为 1,689／2,231 个，ICML 2025／2026 分别为 759／2,257 个。其中 5,459 篇同时提供外部资料和幻灯片或海报。已采用正式论文入口的旧记录也能按展示场次找到原资料，核对前后未丢失此前可打开的展示材料。 [ICLR 2025 官方日程数据](https://iclr.cc/static/virtual/data/iclr-2025-orals-posters.json) · [ICLR 2026 官方日程数据](https://iclr.cc/static/virtual/data/iclr-2026-orals-posters.json) · [ICML 2025 官方日程数据](https://icml.cc/static/virtual/data/icml-2025-orals-posters.json) · [ICML 2026 官方日程数据](https://icml.cc/static/virtual/data/icml-2026-orals-posters.json)

`scripts/paper_venues.py` 维护 24 个来源：ICLR、CVPR、ICCV、ECCV、NeurIPS、ICML、AAAI、IJCAI、WACV、BMVC、ACCV、ACM MM、ICIP、ICASSP、SIGGRAPH；TPAMI、IJCV、TIP、TCSVT、TMM、TCI、Pattern Recognition；NTIRE、AIM。首页提供每个来源的三个年份入口，区分已采集记录、单双年不举办和公开数据暂未取得。

SIGGRAPH 位于 TPAMI 后、ICCV 前，提供 2025–2027 年入口。收录范围为 SIGGRAPH 正式出版的 Technical Papers。遇到仅有日程简介的条目会标明来源。下载记录及原始响应保存在本地 `library/siggraph/<year>/`，可用 `python scripts/sync_library.py --venues siggraph` 更新，再运行 `python scripts/build_library.py --venues siggraph` 构建并更新首页。

SIGGRAPH 2026 已逐 DOI 核对 Conference Papers 195 篇和 TOG 45(4) 132 篇。309 篇安排在洛杉矶口头报告，另 18 篇安排在 12 月 1–4 日 SIGGRAPH Asia 2026 吉隆坡口头报告。按主办方延期政策，论文保留原出版届次，页面提供两个报告场次的筛选。吉隆坡场的 18 篇均按题名和完整署名核对至逐篇官方日程，展开论文即可查看报告时间和会场。[延期政策](https://www.siggraph.org/siggraph-events/conferences/deferred-paper-presentation/) · [吉隆坡官方日程](https://sa2026.conference-schedule.org/search-program/)

SIGGRAPH 2026 新增 96 篇论文的 arXiv 作者稿入口，包括 68 篇 Conference Papers 和 28 篇 TOG。先按出版 DOI 找候选，再用 arXiv 原页核对题名、署名及版本。作者稿与正式 DOI 同时展示。[arXiv 关联示例](https://arxiv.org/abs/2602.22960v2)

2026-12-03 重新枚举 ACM 的出版登记，核对 SIGGRAPH 2025 的 174 篇 Conference Papers 和 132 篇 TOG 论文，以及 2026 年的 195 篇 Conference Papers 和 132 篇 TOG 论文。TOG 45(4) 的编者按单独排除。只有本地两轨 DOI 集合与核对记录完全一致，网页才显示官方出版覆盖已核实。2026 年 293 篇论文的日程分类移至论文详情的「官方日程主题」。另从固定版作者稿补入 SIGGRAPH 2026 的 4 篇和 TIP 2026 的 7 篇原始关键词。缺少作者关键词的论文使用标题和摘要提取词云主题。 [逐轨核对记录](library/presentations/siggraph-publication-coverage.json)

同日按出版 DOI 核对 SIGGRAPH 2026 的 327 篇题名与作者顺序，修正 30 条署名及 5 个题名。旧题名仍可搜索，展示分类和论文 ID 沿用官方日程，177 个已核实的 arXiv 入口继续可用。 [出版元数据核对记录](library/presentations/siggraph-publication-coverage.json) · [作者稿关联记录](library/paper-links/siggraph-2026.json)

SIGGRAPH 2025 的 306 篇记录已与 ACM 正式出版记录逐篇关联，包含 Conference Papers 174 篇和 TOG 44(4) 132 篇。逐篇链接与公开署名记录在 `library/paper-links/siggraph-*.json`，PDF 链接使用 ACM 在 Crossref 登记的正式出版版本，arXiv 链接经过出版 DOI 或题名与署名核对。两届 Best Paper 和 Honorable Mention 按官方获奖名单标注，来源响应保存在本地 `library/raw/siggraph-publications/`。[SIGGRAPH 2025 获奖名单](https://blog.siggraph.org/2025/06/siggraph-2025-technical-papers-awards-best-papers-honorable-mentions-and-test-of-time.html/) · [SIGGRAPH 2026 获奖名单](https://blog.siggraph.org/2026/05/siggraph-2026-technical-papers-awards-best-papers-honorable-mentions-and-test-of-time.html/)

两届共 633 个口头报告标签已按报告编号、场次和题名核对至逐篇官方日程。2025 年改用主办方公开档案，2026 年的 18 篇延期报告直达 SIGGRAPH Asia 场次。29 个获奖标签可定位至官方公告的对应条目。Hybrid Tours 的完整题名按 ACM 的 DOI 登记修正，原题名仍可搜索。[2025 官方日程档案](https://s2025schedule.siggraph.org/search-program/) · [2026 官方日程](https://s2026.conference-schedule.org/search-program/) · [ACM 出版记录](https://doi.org/10.1145/3731423)

```bash
# 首次采集或继续未完成的来源；已有原始响应会经校验后复用。
python scripts/sync_library.py
python scripts/build_library.py

# 更新某个来源：重新请求源索引及公开记录，再增量重建。
python scripts/sync_library.py --venues cvpr tip --years 2026 2027 --refresh-sources
python scripts/build_library.py --venues cvpr tip --years 2026 2027

# 只用本地已核实的日程、摘要、出版链接和非论文条目清单更新已有快照。
python scripts/sync_library.py --apply-local

# 只用本地响应重新解析（例如修复解析器或补充摘要关联）。
python scripts/sync_library.py --venues tip --years 2025 2026 --refresh

# 仅补现有论文的公开关键词，保留论文记录与评分。
python scripts/sync_library.py --venues ijcai ijcv eccv --years 2025 2026 --keywords-only
python scripts/build_library.py --venues ijcai ijcv eccv --years 2025 2026
```

原始响应、URL、采集时间和 SHA256 位于 `library/<venue>/<year>/raw/`；规范化论文为 `papers.jsonl`，字段覆盖、错误和来源清单位于同目录 `manifest.json`。`library/catalog.json` 保存全部年份的覆盖汇总及清单校验值。大体积原始数据和可重建的逐篇文件留在本地仓库目录，由 `.gitignore` 排除；不会因构建清理。ICLR 2026/2027 继续使用原有 `iclr2026/`、`iclr2027/` 及审稿正文缓存。

论文同步在更新目录后重新统计离线审稿覆盖数。`--catalog-only` 也会同步修正这两份汇总。公开元数据请求遇到直连 DNS 解析失败时，会按机器现有代理配置重试并遵守代理排除列表。HTTP 权限错误和限流仍按原规则处理。

来源依次使用公开镜像、官方论文集／录用名单及出版机构登记的 Crossref 元数据，逐来源标注覆盖情况。会议记录按会议届次归档，期刊通常按 Crossref 的 `published/issued` 年归档。IJCV 另按正式卷期补录首发早于本站收录范围的缺失 DOI。期刊缺失摘要可经已发表 DOI 与 OpenAlex 精确关联；作者保留出版机构正式公开名单，不从预印本推断。镜像中的逐人评分可视化为精确均分，不把录用状态、综合评分或缺失值伪造成审稿人评分。新来源尚未提供的审稿正文明确显示缺失；不声称会议或期刊没有审稿。

12 月 3 日核对 IJCV 第 133 卷的 420 条正式卷期登记，将此前缺失的 162 条 DOI 补入 2025 年。补录含 154 篇有摘要的论文，其中 150 篇有 Springer 原始关键词，另有 8 条更正或编辑说明，其官方论文页没有摘要。补录同时保存在线首发和卷期日期，既有 DOI 沿用原归档。IJCV 2025 现收录 446 条，包含第 133 卷全部 420 条。IJCV 2026 正式卷期的 540 条 DOI 均已在库内。同期复核了 TPAMI、TIP、TMM、TCSVT、TCI 和 Pattern Recognition 的 2025 年卷期，未见新的论文缺口。 [Crossref 第 133 卷登记](https://api.crossref.org/journals/0920-5691/works?filter=from-print-pub-date%3A2025-01-01%2Cuntil-print-pub-date%3A2025-12-31%2Ctype%3Ajournal-article&rows=1000) · [Springer 论文正式卷期示例](https://link.springer.com/article/10.1007/s11263-024-02260-y)

上述 IJCV 记录为 9 位关注作者新增 14 条已核实关联。逐条以 Springer 正式署名、发表时的机构和作者公开档案核对身份。 [StyleAdapter 正式署名](https://link.springer.com/article/10.1007/s11263-024-02253-x#author-information) · [LaVie 正式署名](https://link.springer.com/article/10.1007/s11263-024-02295-1#author-information)


Crossref 期刊同步会核对分页返回的唯一 DOI 数量。刷新同一来源时会保留此前的响应内容，已发布快照继续按清单中的 SHA-256 读取原版本。

2026-12-02（UTC）核对期刊新增登记，TPAMI 2026 增至 1,363 条，TIP 2026 增至 870 条。其中 5 篇按题名和完整署名关联了固定版本的作者预印本，读者可打开外部摘要。Pattern Recognition 另有 4 篇从 2026 年提前出版记录转入 2027 年卷期，两年分别收录 2,591 和 696 条。 [Crossref 期刊登记](https://api.crossref.org/journals/0031-3203/works?filter=from-pub-date%3A2027-01-01%2Cuntil-pub-date%3A2027-12-31%2Ctype%3Ajournal-article&rows=1000) · [作者预印本示例](https://arxiv.org/abs/2608.29137v1)

处理期刊发表年份变更时，刷新新年份，再运行 `python -m scripts.reconcile_journal_years --venue pr --from-year 2026 --to-year 2027`，随后构建两年页面。旧年份先刷新时，暂时从当年查询中消失的已出版论文仍可阅读，新入库论文照常发布。网站在数据来源中标明待核对的篇数，备份保留核对所需的原始登记版本。迁移要求两届快照的 DOI、题名和完整署名相符，且 Crossref 的新出版登记时间晚于原登记。摘要、PDF、关键词或已显示的相关资源尚未迁入时，保留两条记录供核对。已确认迁移的记录沿用论文 ID，旧书签与阅读状态归入新年份。

12 月 3 日重新核对已登记的正式卷期，补入 TPAMI 2026、TIP 2026、TCSVT 2026 各 4、4、10 篇，以及 Pattern Recognition 2026 的 2 篇。Pattern Recognition 另有 2 篇由 2026 年提前出版转入 2027 年卷期，保留原论文 ID、阅读状态和摘要入口。IJCV、TMM 与 TCI 在已核对的 2026 年正式卷期中没有新的待补 DOI。 [TPAMI 出版登记](https://api.crossref.org/works/10.1109/TPAMI.2026.3760225) · [Pattern Recognition 卷期变更示例](https://api.crossref.org/works/10.1016/j.patcog.2026.115405)

同日按 IEEE 文章编号、出版 DOI 和题名为 TPAMI、TIP、TCSVT 分别补入 4、5、10 篇的正式摘要和作者关键词。覆盖当日新入库的 18 篇 IEEE 期刊论文，以及此前仅有作者稿摘要的 1 篇 TIP 论文。 [TPAMI 官方摘要](https://ieeexplore.ieee.org/abstract/document/11825529) · [TIP 官方摘要](https://ieeexplore.ieee.org/abstract/document/11822090) · [TCSVT 官方摘要](https://ieeexplore.ieee.org/abstract/document/11825559)

随后为 TPAMI 2026 的一篇图域适配论文补入固定 arXiv 摘要入口。Chat-Edit-3D++ 的作者稿采用 CC BY 4.0，摘要已补入站内并标注出处。两篇的正式署名仍采用出版登记。 [图域适配作者稿](https://arxiv.org/abs/2611.40711v1) · [Chat-Edit-3D++ 作者稿](https://arxiv.org/abs/2608.29137v1) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

北京时间 12 月 3 日，从已核实的固定版 arXiv 作者稿补入 ICIP 2026 的 137 篇、TPAMI 2026 的 23 篇和 ICASSP 2026 的 30 篇的 Keywords 或 Index Terms。论文详情链接到逐篇作者稿，已有出版方关键词优先。安装 `beautifulsoup4` 后，运行 `python -m scripts.collect_arxiv_keywords --editions icip/2026` 可继续核对已关联的稿件，随后用 `python scripts/sync_library.py --apply-local --venues icip --years 2026` 合入快照。采集按 arXiv 公布的 15 秒爬取间隔逐篇进行，遇到 HTTP 429 停止。 [关键词示例](https://arxiv.org/html/2612.01327v1) · [arXiv 爬取规则](https://arxiv.org/robots.txt)

缺失摘要按出版 DOI 和题名核对，每条保留来源链接。运行 `python scripts/abstract_pr.py --editions pr/2026` 可核对大学论文库和公开存档。`python scripts/abstract_semantic_scholar.py --venues pr --years 2025 2026 2027 --exact-doi` 只批查本地缺摘要的 DOI，并缓存每批响应。随后运行 `python scripts/sync_library.py --apply-local` 将补录内容合入论文库。

arXiv 元数据刷新会重新核对自动按题名和作者匹配的记录。已经通过出版 DOI、作者项目页或其他证据独立核实的预印本保留原始关联。11 月 28 日的 Cornell 快照 v314 未为 ACCV 2026 或 Pattern Recognition 2025–2027 补入新摘要。

12 月 3 日按正式题名和全体公开署名，为《Pattern Recognition》2027 卷期的 MCSP 和 AGPO 补入 arXiv 固定版摘要。详情将其标为作者稿，并保留出版 DOI。此次复查 arXiv 近期相关分类的 1,128 条记录，ACCV 2026 唯一命中缺正式摘要的记录是此前已收录的 RECAL-Bench 作者稿。CVF 主会论文集入口仍返回 404。 [MCSP 作者稿](https://arxiv.org/abs/2612.02959v1) · [AGPO 作者稿](https://arxiv.org/abs/2612.02955v1) · [ACCV 论文集发布安排](https://accv2026.org/submissions/author-guidelines/)

从作者 PDF 提取摘要需要 Poppler 的 `pdftotext`。缺少该工具时，多来源批处理会继续核对其他来源，并报告 PDF 步骤未执行。

自动补查读取目录记录的快照路径，并跳过已核实的勘误、撤除通知、社论和编者按。2026 年 12 月 3 日对照线上读取索引和 156,067 条本地记录，152,762 条有站内正式摘要，70 条单独展示作者稿摘要，2,943 条提供外部摘要入口。49 条出版通知和编辑文章未提供摘要。其余 243 条缺少可读摘要，其中 ACCV 2026 有 211 条，ICIP 2026 有 16 条。Pattern Recognition 2025–2027 缺少三种摘要入口的 19 条均为已核实的出版通知。

同日按线上 47 个单篇阅读索引重新核对。156,249 条记录中，152,935 条有站内正式摘要，70 条有站内作者稿摘要，2,944 条提供外部摘要入口，57 条为无摘要的出版通知。其余 243 条缺少摘要和外部摘要入口。Pattern Recognition 三个年份的 2,973 条无站内正式摘要记录中，2,929 条有外部摘要入口，25 条有站内作者稿摘要，19 条为出版通知。

12 月 4 日复核全部 47 份规范化快照，仍有 243 条研究记录缺可读摘要。除 ACCV 2026 的 211 条外，ICIP 2026 有 16 条、NTIRE 两届共 7 条、ICASSP 2026 有 3 条、AAAI 2026 和 AIM 2025 各 2 条、ICCV 2025 和 ICIP 2025 各 1 条。

12 月 3 日从 PubMed 公开接口按正式 DOI 与题名核对并导入 TIP 2026 的 8 条和 TPAMI 2026 的 7 条出版摘要。其中 8 篇原先没有可读摘要，6 篇原有外部摘要入口，1 篇原来显示作者稿摘要。TPAMI 2026 的 1,361 条研究记录均可站内阅读摘要，另有 2 条出版通知。TIP 2026 的 870 条记录均有可读摘要，其中 1 条仍使用作者稿。[TIP 来源记录](library/abstracts/tip-2026.jsonl) · [TPAMI 来源记录](library/abstracts/tpami-2026.jsonl)

期刊详情中的 OpenAlex 摘要附该论文的索引记录。早期快照已记录 OpenAlex 来源但缺少逐篇链接时，由本地出版 DOI 生成入口。摘要文本仍取自本地快照。[OpenAlex DOI 查询说明](https://help.openalex.org/data/works/dois/)

Pattern Recognition 2025 和 2026 分别补入 2 条和 5 条 Figshare 公开存档摘要。按出版记录核对题名与完整署名，使用存档记录的 DOI 或 PDF 首页核对稿件。原始元数据和核对记录保存在 `library/raw/pr-figshare-abstracts.jsonl`。

格里菲斯大学与蒙斯大学的公开存档累计补入 7 条摘要，其中 3 条通过格里菲斯大学 118 条期刊记录的逐篇 DOI 和题名核对补入 2026 年快照。来源记录见 `library/raw/pr-university-abstracts.jsonl`。同步时将期刊标题中遗留的 MathML 转为可读的上下标，并保留普通字符写法供搜索。

Pattern Recognition 2026 另从英国开放大学的开放元数据补入 1 条摘要。出版 DOI 由该校作者稿核实，存档元数据的题名和完整署名与本地出版记录一致。[开放大学存档](https://oro.open.ac.uk/109854/9/MADSC_accepted_ORO.pdf)

Pattern Recognition 2026 从智利安第斯大学机构库补入 1 篇摘要，已核对出版 DOI 和题名。2026、2027 年分别补入 15 篇和 1 篇作者预印本摘要。遇到版本题名或署名变化时，逐篇核对出版记录、共同作者和两版共同的方法或项目。网页单独标注预印本来源，作者仍取正式出版记录。核对依据见 `library/raw/pr-linked-version-audit.jsonl`。[安第斯大学机构库](https://investigadores.uandes.cl/en/publications/sparse-feature-selection-via-lsubpsub-quasi-norm-second-order-con/) · [arXiv API](https://info.arxiv.org/help/api/index.html)

11 月 29 日复查 Pattern Recognition 三年的缺摘要 DOI。OpenAlex 和 OpenAIRE 未补入新文本。另核对 3 篇 arXiv 作者稿并单独展示摘要，正式署名继续采用出版记录。2025 年两篇论文补充作者公开 PDF 或大学机构摘要入口。逐篇核验见本地 `library/raw/pr-linked-version-audit.jsonl`。[DMIO 作者稿](https://arxiv.org/abs/2404.09051v1) · [标签分布学习作者版本说明](https://chuyi.org/) · [UIC 作者公开 PDF](https://www.cs.uic.edu/~tangw/files/2025_PR_ZhimingZou.pdf) · [石溪大学机构存档](https://researchconnect.stonybrook.edu/en/publications/a-novel-6dof-pose-estimation-method-using-transformer-fusion/)

Pattern Recognition 2025–2027 有 6 篇新增正式关键词，来自出版方、机构知识库或 NASA SciX 的同 DOI 记录。原词及来源保存在 `library/keywords/pr-*.jsonl`。动画线稿着色论文另提供同题同署名的 SSRN 作者稿入口。STARNet、PIM-Net 和 STCO 的作者代码单独标注。[SSRN 作者稿](https://doi.org/10.2139/ssrn.4774826) · [SciX 出版记录](https://scixplorer.org/abs/2025PatRe.16711745H/abstract)

12 月 1 日补入两条站内摘要。山西大学公开 PDF 按出版 DOI、题名和全体署名核对，EPA-Net 的项目页按出版文章编号、题名和全体署名核对。另补入 8 篇论文的正式关键词及 4 个作者代码入口。 [山西大学公开 PDF](https://cicip.sxu.edu.cn/docs/2025-03/f566d0844aed4b3393e06a3ca667fd32.pdf) · [EPA-Net 作者项目](https://github.com/xglllll/EPA-Net)

两篇光场超分辨率论文的作者仓库已按出版方回链、文章编号和署名核对。LF-DGT 同步出版方关键词，电池射线检测论文同步香港理工大学机构库关键词，并将摘要阅读入口更新为该机构的同 DOI 记录。[LF-DGT](https://github.com/YigengLiao/LF-DGT) · [AFA-LFSR](https://github.com/haozhang25/AFA-LFSR) · [香港理工大学机构记录](https://research.polyu.edu.hk/en/publications/a-segment-anything-model-adaptation-framework-for-battery-visual-/)

12 月 1 日再从两份作者公开 PDF 和一份大学存档 PDF 补入 3 篇 2026 年论文的摘要与 Keywords，逐篇核对出版 DOI、完整题名和全体作者。ICA_CLIP 补充出版页列出的作者代码与数据入口。 [作者 PDF](https://happyisac.github.io/PersonHomePage/paper/PR_2026_LiuXin.pdf) · [DCSVAE 作者 PDF](https://www.xoveexu.com/file/paper/25-06-PR-DCSVAE.pdf) · [云南师范大学存档](https://ein.ynnu.edu.cn/__local/9/D0/F7/79A81D0A251A07415204389633C_BB4DBE54_3E0D7AF.pdf#page=111) · [ICA_CLIP 出版页](https://www.sciencedirect.com/science/article/pii/S0031320326014305)

Pattern Recognition 2025 的 UPT-Flow、UniRTL 和 2026 的 OFVFusion 从作者项目固定版本补入摘要，详情标注为作者项目页摘要。三篇以及 DFDAN 均提供作者代码入口。关联依据为 Crossref 出版 DOI、题名和作者，以及项目指向的同一 DOI 或出版文章编号。[UPT-Flow](https://github.com/NJUPT-IPR-XuLintao/UPT-Flow) · [UniRTL](https://github.com/Liamzh0331/Unismot) · [OFVFusion](https://github.com/Sunny-OpenLab/OFVFusion) · [DFDAN](https://github.com/Supereeeee/DFDAN)

Pattern Recognition 2027 的 PIT 按期刊、文章编号、完整题名和署名核对作者项目，补入固定版本的项目摘要和代码入口。另补入一份以 DOI 核对的卡迪夫大学作者稿存档，以及 Diff-magnifier 的出版关键词和出版页链接的作者仓库。[PIT 作者项目固定版本](https://github.com/WYPetuous/PIT/blob/9735b68b8d90436a3127ad155470fe12748bd938/README.md) · [卡迪夫大学存档](https://orca.cardiff.ac.uk/id/eprint/190391/) · [Diff-magnifier 出版记录](https://www.sciencedirect.com/science/article/abs/pii/S003132032600614X)

11 月 29 日重新核对 Pattern Recognition 2027 的 Crossref 结果。返回的 677 条登记中有 5 条为编委会名单，论文库保留其余 672 条，论文记录与刷新前一致。[Crossref 期刊登记](https://api.crossref.org/journals/0031-3203/works?filter=from-pub-date%3A2027-01-01%2Cuntil-pub-date%3A2027-12-31%2Ctype%3Ajournal-article&rows=1000)

12 月 1 日，Crossref 2027 年登记增至 684 条。排除 5 条编委会名单后收录 679 条。新增的 7 条中，6 条来自之前归在 2026 年的提前出版记录，1 条首次收录。六条沿用论文 ID，旧年份书签可跳转，阅读状态随记录迁移。Hidden-Shot 保留站内摘要及固定 arXiv 版本。[Crossref 期刊登记](https://api.crossref.org/journals/0031-3203/works?filter=from-pub-date%3A2027-01-01%2Cuntil-pub-date%3A2027-12-31%2Ctype%3Ajournal-article&rows=1000)

12 月 2 日刷新 Crossref 出版目录后，Pattern Recognition 2026 增至 2,596 条，2027 增至 688 条（693 条登记中排除 5 条编委会名单）。另补入 9 篇站内摘要，来自 4 条大学公开目录记录、2 份作者公开 PDF、2 个固定版 arXiv 作者稿和 1 条 Crossref 收录的 SSRN 摘要。作者稿注明来源，出版题名和作者沿用期刊登记。4 篇补入原始 Keywords，另补入 3 个作者代码入口和 1 个演示。 [Crossref 期刊登记](https://api.crossref.org/journals/0031-3203/works?filter=from-pub-date%3A2027-01-01%2Cuntil-pub-date%3A2027-12-31%2Ctype%3Ajournal-article&rows=1000) · [CityUHK 机构记录](https://scholars.cityu.edu.hk/en/publications/2145d7fc-f7cd-4095-b226-ad1439741646) · [作者公开 PDF](https://taixiangjiang.github.io/paper/2026/degradation-accordant-plug-play-tensor-recovery.pdf) · [SSRN 预印本登记](https://api.crossref.org/works/10.2139/ssrn.6802462)

北京时间 12 月 3 日复查，Pattern Recognition 2027 年的 697 条出版登记中有 5 条编委会名单，论文库收录其余 692 条。此次增加的 4 篇原归在 2026 年提前出版记录，现已分配到 2027 年 5 月卷期。论文 ID 保留，旧年份书签可跳转。2026 年同期新收录 3 篇，移出前述 4 篇后共有 2,595 篇。 [Crossref 期刊登记](https://api.crossref.org/journals/0031-3203/works?filter=from-pub-date%3A2027-01-01%2Cuntil-pub-date%3A2027-12-31%2Ctype%3Ajournal-article&rows=1000)

12 月 2 日再按 DOI、完整题名和署名从西澳大学补入 2 篇 Pattern Recognition 2026 的摘要和关键词。修正机构论文页地址截断时遗漏尾部连字符的问题。CLOVER 另补入出版页列出的作者代码入口。[HAViG 机构记录](https://research-repository.uwa.edu.au/en/publications/havig-hierarchical-adaptive-visual-grounding-framework-for-video-/) · [Auto-Feedback 机构记录](https://research-repository.uwa.edu.au/en/publications/auto-feedback-semantic-interface-learning-for-text-based-person-r/) · [CLOVER 出版记录](https://www.sciencedirect.com/science/article/pii/S0031320325016462)

12 月 2 日补入 15 篇 Pattern Recognition 论文的正式 Keywords，按题名、出版 DOI 和出版方文章编号核对。同步补入两条机构摘要入口，分别来自 Ajou 大学 AlphaMiners 实验室的公开论文 PDF 和杜伦大学的接受稿存档。DiffDark 与 PET-Mamba 添加出版页指向的作者代码，并保存固定版本及校验值。 [AlphaMiners 论文目录](https://alphaminers.ai/journal-publications/) · [杜伦大学存档](https://durham-repository.worktribe.com/output/5079568/uncertainty-aware-calibrated-3d-human-motion-forecasting-with-latent-conformal-prediction) · [DiffDark 发表页](https://www.sciencedirect.com/science/article/pii/S0031320325004741) · [PET-Mamba 发表页](https://www.sciencedirect.com/science/article/abs/pii/S0031320326016663)

12 月 3 日刷新《Pattern Recognition》，2026 年新增 CLaFT-Match 至 2,592 篇。2027 卷期的 701 条 Crossref 登记排除 5 条编委会名单后，仍为 696 篇。GasSeg 补入作者仓库固定版本中的摘要、原始关键词及代码和数据入口，按出版 DOI、题名及完整署名核对。另按出版 DOI 和题名为 2026 和 2027 年的 6 篇论文补入出版方列出的关键词。 FaceEditor 的代码入口按卡迪夫大学接受稿和作者仓库核对。 [Crossref 卷期登记](https://api.crossref.org/journals/0031-3203/works?filter=from-pub-date%3A2027-01-01%2Cuntil-pub-date%3A2027-12-31%2Ctype%3Ajournal-article&rows=1000) · [GasSeg 作者仓库固定版本](https://github.com/FisherYuuri/GasSeg/blob/cf52d5bb025d5ca8b6daa0e29a33b56909bc072f/README.md#citation) · [REPAIR 出版记录](https://www.sciencedirect.com/science/article/pii/S0031320326021527) · [FaceEditor 作者仓库](https://github.com/Zlin0530/FaceEditor)

12 月 3 日再次核对 Crossref，GLFormer 和 Frequency-guided adaptive computation 两篇由 2026 年提前出版移入 2027 年 5 月第 185 卷。保留论文 ID、旧书签跳转和阅读状态。2026 年现有 2,590 条，2027 年现有 698 条。后者增加了 arXiv v2 的作者稿摘要和 4 个作者关键词，按题名和全体署名关联，出版 DOI 继续提供。 [GLFormer 出版登记](https://api.crossref.org/works/10.1016/j.patcog.2026.115410) · [超分辨率论文出版登记](https://api.crossref.org/works/10.1016/j.patcog.2026.115412) · [固定版作者稿](https://arxiv.org/abs/2505.06975v2)

Pattern Recognition 的已核实记录在论文详情和单篇阅读页提供独立的 arXiv 入口。候选先由 OpenAlex 的出版 DOI 和题名关联，再用固定的 arXiv 元数据核对版本。arXiv 未登记出版 DOI 时要求题名与完整作者名单均匹配。出版方的开放 PDF 另按 Crossref 登记的文章编号核对。逐篇链接记录在 `library/paper-links/pr-*.json`，原始 OpenAlex 响应位于 `library/raw/pr-openalex/`。[arXiv 元数据版本 313](https://www.kaggle.com/datasets/Cornell-University/arxiv/versions/313)

12 月 4 日为 Pattern Recognition 的 AGPO 和 MCSP 补入固定版本作者稿所列的项目页。两篇作者稿的题名和完整署名已按期刊 DOI 核对。MCSP 项目页使用早期题名和署名，入口单独标明。[AGPO 作者稿](https://arxiv.org/abs/2612.02955v1) · [MCSP 作者稿](https://arxiv.org/abs/2612.02959v1)

随后从这两篇作者稿的 Keywords 栏补入 10 个原始主题词。站内词云、关键词查询和单篇详情均可使用，详情注明作者稿来源。关键词采集命令现在也能读取只有已核实作者稿摘要入口的论文。[AGPO 作者稿正文](https://arxiv.org/html/2612.02955v1) · [MCSP 作者稿正文](https://arxiv.org/html/2612.02959v1)

12 月 4 日复核出版登记，异源图像变化检测论文 `10.1016/j.patcog.2026.115422` 从 2026 年提前出版记录转入 2027 年 5 月第 185 卷。论文 ID、阅读状态和出版社摘要入口随记录迁移。两年现分别收录 2,589 和 701 篇。[Crossref 出版登记](https://api.crossref.org/works/10.1016/j.patcog.2026.115422)

TPAMI、IJCV、TIP、TMM、TCSVT 和 TCI 的 2025–2026 年论文已补入 2,247 个 arXiv 阅读入口。运行 `python -m scripts.sync_journal_arxiv_links --venues tpami ijcv tip tmm tcsvt tci --years 2025 2026` 可复查。先按正式出版 DOI 从 OpenAlex 取候选，再以 arXiv 版本元数据核对。arXiv 未登记出版 DOI 时要求同题、完整作者匹配且发表信息无冲突。链接固定至已核实的版本，证据保存在 `library/paper-links/`。同步时给 `python scripts/sync_library.py --apply-local` 和 `python scripts/build_library.py` 传相同的会议或期刊及年份参数。论文正式作者仍采用出版记录。[OpenAlex 字段说明](https://help.openalex.org/data/works/attributes/) · [arXiv API](https://info.arxiv.org/help/api/user-manual.html)

12 月 3 日补入《Pattern Recognition》两篇论文的作者资源。DyGC 仓库由出版页指向，已公开实现。FMaMIL 项目列出正式 DOI 和完整作者名单，目前仅有 README，页面标注代码待发布。 [DyGC 出版页](https://www.sciencedirect.com/science/article/abs/pii/S0031320326011349) · [FMaMIL 作者项目](https://github.com/chenghangbei0702/FMaMIL)

IJCV 的更正通知、客座社论和编者按，以及 TPAMI 的社论，依据出版方记录显示各自的类型。详情页会注明出版页面未列摘要的记录。用 `python scripts/verify_ijcv_notices.py` 可离线复核 IJCV 的原始页面、DOI 和条目类型。

TIP 2026 的 PatchTraj 增加固定版本的 arXiv 摘要入口。期刊版题名有变化，在早期稿的五位作者之后增列 Bo Du。HomeFit-MD 可打开第一作者讨论该数据集的博士论文记录。另两篇缺摘要的论文补入作者目录，目录列有完整署名，正式摘要仍待公开来源。 [PatchTraj 作者稿](https://arxiv.org/abs/2507.19119v3) · [HomeFit-MD 博士论文记录](https://orca.cardiff.ac.uk/id/eprint/189711/) · [点云配准作者目录](https://guijiejie.github.io/publications.html) · [聚类论文作者目录](https://shizhehu.github.io/Selected-Journal-Papers)

BMVC 2025 的 276 篇论文使用正式论文集逐篇公开的作者名单。按主会逐日日程核对了 244 篇海报和 31 篇口头报告，并按官网标注 Best Paper、Best Poster 和 Best Presentation。第 705 号仅见于可选海报名单，口头报告时段与海报参与情况待核实。[正式论文集](https://bmvc2025.bmva.org/proceedings/conference-proceedings/) · [官方日程](https://bmvc2025.bmva.org/programme/programme/) · [官网获奖名单](https://bmvc2025.bmva.org/)

BMVC 2026 首页采用 BMVA 历年统计的 404 篇录取和 1,448 篇投稿。主会逐日日程列出 25 篇口头报告和 379 篇海报，按论文编号核对共 404 篇。大会录取页正文写 406 篇，逐篇录取名单与正式论文集均列出相同的 405 个编号，已全部收录。第 37 号论文列在两份名单中，展示场次尚未核实。三个数字差异的原因尚无公开说明。[BMVA 历年统计](https://www.bmva.org/bmvc/statistics/) · [大会录取名单](https://bmvc2026.bmva.org/programme/accepted_papers/) · [正式论文集](https://bmvc2026.bmva.org/proceedings/) · [官方日程](https://bmvc2026.bmva.org/programme/programme/)

BMVC 2026 的 ForestMamba 获 Lloyds Banking Group Award for Sustainability Research。按大会与赞助方颁发的证书、正式论文编号及七位作者核对。奖项标签直达证书，详情也可打开固定版 arXiv 与作者代码。 [获奖证书](https://thanhhff.github.io/assets/pdf/award/2026_11_BMVC.pdf) · [BMVA 正式论文](https://bmvc2026.bmva.org/proceedings/papers/paper_00225/) · [作者稿](https://arxiv.org/abs/2606.01549v2)

ACCV 2026 的官方录取名单有 378 篇，已全部收录。暂定日程列出其中 373 篇，另外 5 篇已有官方题名和作者，展示场次、摘要及 PDF 待核实。15 篇的录取题名与日程题名有出入，已按官方完整署名核对，两种题名均可搜索。已有 127 篇收录可核对来源的站内摘要，其中 93 篇来自 arXiv 作者稿。另有 36 篇作者稿摘要和 1 篇外部相关报告摘要，余 214 篇暂缺可核实的摘要入口。12 月 1 日补入四篇作者稿。前三篇按题名、全体作者及稿件中的会议年份核对，TopoDiSE 按题名和完整公开署名核对，单独标为作者预印本。CVF 论文集开放后，运行 `python scripts/abstract_backfill.py --editions accv/2026 --sources programs`，按题名（含已核实的题名变体）和全体作者补齐正式摘要及 PDF，再运行 `python scripts/sync_library.py --apply-local --venues accv --years 2026` 合入本地。[官方录取名单](https://accv2026.org/accepted-papers/) · [官方日程](https://accv2026.org/conference-program/) · [论文集发布说明](https://accv2026.org/submissions/author-guidelines/) · [MFilter 作者稿](https://arxiv.org/abs/2611.37076v1) · [CrossDD 作者稿](https://arxiv.org/abs/2611.39264v1) · [轨迹预测作者稿](https://arxiv.org/abs/2611.41838v1) · [TopoDiSE 作者稿](https://arxiv.org/abs/2611.38109v1)

EviGraph 添加作者实验室发布的 MIRU 2026 日语报告摘要入口。两版的全体署名一致，按证据图与长视频问答方法核对。 [作者实验室报告](https://sites.google.com/nitech.jp/tamaki-lab/%E7%99%BA%E8%A1%A8%E8%AB%96%E6%96%87#:~:text=Frame%20Selection%20for%20Long%2DVideo%20QA%20Data) · [ACCV 作者项目](https://github.com/Ning-D/EviGraph)

12 月 2 日刷新 ACCV 2026 暂定日程，378 篇录取和 373 篇已安排展示的总数不变。论文详情加入 373 个场次直达入口，包含最新调整的 P2-57、P2-113 和 P3-50。 [ACCV 官方日程](https://accv2026.org/conference-program/)

12 月 1 日复核，官方 CVF 论文集入口仍返回 404。新增五条配套资源，包含 MTV 和 MFE-MIL 的作者代码、GTASA 数据集、Compressed Structural Tokens 的作者模型集合，以及 EviGraph 的作者机构论文记录。逐篇依据保存在 `library/paper-links/accv-2026.json`。 另新增 1 条清华大学（新竹）公开作者目录链接，题名和署名与官方口头报告名单一致。 [作者目录](https://www.ee.nthu.edu.tw/cwlin/pub.htm)[CVF 论文集发布安排](https://accv2026.org/submissions/author-guidelines/) · [MTV 作者代码](https://github.com/Becomebright/MTV) · [GTASA 数据集](https://huggingface.co/datasets/nnc-001/gtasa-01)

12 月 2 日从 arXiv 近期发布核实并补入 4 篇 ACCV 2026 作者稿摘要。3 篇作者稿注明当届录用或出版，RECAL-Bench 单独标注为作者预印本。匹配会检查已核实的日程题名与录取题名，并核对全体作者。另新增 6 条 WACV 2027 和 1 条 ICIP 2026 固定版阅读链接。[ACCV 录取名单](https://accv2026.org/accepted-papers/) · [WACV 录取名单](https://wacv.thecvf.com/Conferences/2027/AcceptedPapers) · [ICIP 作者稿](https://arxiv.org/abs/2612.01327v1)

12 月 2 日另补入 YCB-Ev SD 的早期作者稿摘要和作者数据集。作者稿将 Paul Julius Kühn 写作 Julius Kühn，按论文首页的 ORCID 核对，页面采用会议正式署名。另为 DART、SAGA、FlowDPS-TR 等 11 篇论文补上作者代码、项目页或作者论文目录。逐篇来源保存在 `library/paper-links/accv-2026.json`。[ACCV 官方日程](https://accv2026.org/conference-program/#poster-2:~:text=P2-48) · [YCB-Ev SD 作者稿](https://arxiv.org/abs/2511.11344v1) · [作者数据集](https://huggingface.co/datasets/paroj/ycbev_sd)

12 月 2 日再次核对 CVF 入口，正式论文集仍未上线。按本地 ICLR 2026 历史快照与 ACCV 正式署名核对了两份早期公开投稿摘要，详情单列稿件版本。DGS 的题名和署名与作者代码库一致。Nuclei Discovery 的早期稿题名有变化，按题名中的双曲多尺度表征、密度比分析和亚型特异细胞核发现，以及全体署名与名古屋工大成果目录核对。另为 BindTrack 和 SHEAR 补上 KITTI 官方评测和作者团队目录入口。[DGS 作者代码](https://github.com/liyuxuan-github/DGS) · [名古屋工大成果记录](https://pure.nitech.ac.jp/ja/publications/foundation-model-based-hyperbolic-multi-scale-representation-lear/) · [KITTI 评测](https://www.cvlibs.net/datasets/kitti/eval_tracking_detail.php?result=c6a2b4df7ff9ce298bd27305b7cc34d3401bcc37)

ACCV 2026 再补入 5 个作者资料入口。Robust Local Optimization 和 Chain-of-Prompts 提供作者项目页，DiffGround 与 MSO-Diff 的仓库标注为暂未发布代码。VDRShadow 的作者机构公告使用先前题名，已按五位作者和官方日程中的题名变体关联。该记录的摘要仍待公开。[Robust Local Optimization 作者项目](https://localoptimizationdoneright.github.io/) · [Chain-of-Prompts 作者项目](https://shjo-april.github.io/Chain-of-Prompts/) · [VDRShadow 作者机构公告](https://www.meiji.ac.jp/cip/english/news/2026/g7jb3t0000000b6c.html)

12 月 3 日按论文首页题名与全部署名补入 PhysGA 和 TAOSV 的摘要、原始关键词及上海交大作者实验室托管的 PDF。两条记录均保存 PDF 的 SHA-256。另为 MACRO、MomentumDiff、Learning Across Layers and Time、NOLA-IR 补入作者仓库，MomentumDiff 标为简化版复现代码。378 篇中仍有 212 篇暂缺可核实的摘要。 [上海交大实验室论文目录](https://cvl.sjtu.edu.cn/publications/paper) · [官方日程](https://accv2026.org/conference-program/) · [逐篇资源关联](library/paper-links/accv-2026.json)

12 月 3 日再查，CVF 论文集仍返回 404。按 212 条缺少可读摘要的记录及已知旧题名核对 DataCite 的 arXiv 登记，本次未匹配到新的作者稿。逐篇核实另补入一条作者目录的摘要入口和三条作者或院校的论文目录入口，剩 211 条暂缺摘要。另用 ACCV 2024 官方论文集的首、中、末三篇实测了现有摘要和 PDF 导入流程。 [CVF 往届论文集](https://openaccess.thecvf.com/ACCV2024?day=all) · [北海道大学录取说明](https://www-lmd.ist.hokudai.ac.jp/news/23831/) · [中研院论文目录](https://homepage.citi.sinica.edu.tw/pages/pullpull/publications_en.html)

12 月 3 日 17:32 UTC 刷新 ACCV 官方录取名单和日程，378 条记录的题名、署名和场次逐条核对一致。站内有 129 条摘要、36 条单独标注的作者稿摘要和 2 条外部摘要入口，仍有 211 条待补。[官方录取名单](https://accv2026.org/accepted-papers/) · [官方日程](https://accv2026.org/conference-program/)

按官方日程题名及完整署名，为 VERTAG 补入作者发布的代码、方法介绍与评测资源入口，为 Borrowed Realism 补入第一作者的录取说明。两篇的正式摘要仍待公开。 [VERTAG 作者仓库](https://github.com/spaces-lalala/VERTAG) · [ACCV 官方日程](https://accv2026.org/conference-program/)

12 月 4 日核对 arXiv 近期发布的 236 条视觉、多媒体、图形学与图像处理记录。Feature-Mesh 的题名、四位作者及 ACCV 2026 录取信息均与官方日程对应，详情增加固定版作者稿摘要。该届 378 篇现有 129 条站内摘要、37 条单独标注的作者稿摘要和 2 条外部摘要入口，余下 210 条待补。另按会议题名和全体署名为 BMVC 2026 的 1 篇、WACV 2027 的 2 篇及 NeurIPS 2026 的 6 篇补入固定 arXiv 版本。当天查询 ACCV 2026 和 WACV 2027 的 CVF 正式论文集入口仍返回 404。 [Feature-Mesh 作者稿](https://arxiv.org/abs/2612.04966v1) · [BMVC 作者稿示例](https://arxiv.org/abs/2612.05275v1) · [WACV 作者稿示例](https://arxiv.org/abs/2612.05238v1) · [NeurIPS 作者稿示例](https://arxiv.org/abs/2612.04905v1)

Feature-Mesh 的四个作者关键词按固定版 PDF 首页逐项核对。该 PDF 用间隔点分开完整词组，词云和搜索按原词组收录。ACCV 2026 现有 88 篇带作者关键词。 [作者稿 PDF](https://arxiv.org/pdf/2612.04966v1#page=1)

12 月 4 日从 arXiv 最新公告的 1,061 个去重稿件中，为 NeurIPS 2026 的 14 篇、AAAI 2026 和 WACV 2026 的各 1 篇补入固定版本链接。逐篇与正式论文或官方日程核对题名和全部署名。ACCV 2026 的摘要缺口本批未匹配到新稿件。 [NeurIPS 示例](https://arxiv.org/abs/2612.05591v1) · [AAAI 示例](https://arxiv.org/abs/2612.04943v1) · [WACV 示例](https://arxiv.org/abs/2512.06840v2)

ACCV 全量同步时同时读取录取名单和日程。日程变动会更新展示类型，已有论文 ID 继续有效。论文暂时从日程移除时，按录取记录、题名和全体作者核对后保留已有 OpenReview 链接。已核实的旧日程题名可用于重新关联 CVF 摘要及 PDF。遇到名单缺失或与日程无法逐篇对应时，保留上次可用的快照。

12 月 4 日 05:14 UTC 版 WACV 2027 官方日程仍列出 1,069 篇。逐篇核对正式题名和署名后，为 PREEMPT 补入官方日程列出的项目页，保留原有固定版作者稿。 [官方单篇日程](https://wacv.thecvf.com/virtual/2027/poster/1905)

12 月 1 日再核对 ACCV 2026 和 WACV 2027 的公开来源，两届 CVF 论文集入口仍未上线，WACV 官方日程仍有 1,069 篇。补入 CrossDD 和 PRISM 的固定 arXiv 入口。PRISM 的预印本把正式日程中的 Nitin Patel 写作 Nitin Singh Patel，题名、内容和其他作者一致。Will It Render? 的 arXiv 版多列一位作者，SoccerNet 2026 报告的预印本有几位作者的姓名写法不同，两篇均单独标注作者稿。DuoMamba 补入作者团队成果目录，摘要仍待公开来源。[CrossDD](https://arxiv.org/abs/2611.39264v1) · [PRISM 官方日程](https://wacv.thecvf.com/virtual/2027/poster/1709) · [PRISM 作者稿](https://arxiv.org/abs/2611.39900v1) · [Will It Render? 作者稿](https://arxiv.org/abs/2611.40949v1) · [SoccerNet 作者目录](https://jyrao.github.io/publication/2026-07-08-soccernet-2026-challenges-results) · [DuoMamba 作者团队目录](https://suanlab.com/publication/#:~:text=DuoMamba)

补入 GARF-IR 的作者研究介绍，以及 Motion-Aware Temporal Alignment 的作者实验室论文记录。两篇的摘要仍待正式来源。另按作者实验室目录和项目页核对 9 篇图像复原、去噪和超分论文的代码及项目链接，覆盖 CVPR、ICCV、ECCV、AAAI 和 ICLR。[ACCV 官方日程](https://accv2026.org/conference-program/) · [GARF-IR 作者介绍](https://www.linkedin.com/posts/muhammad-ali-iqbal-phd-b32a55121_accv2026-computervision-artificialintelligence-activity-7508910956970668032-eKNC) · [汉阳大学 VILAB 论文目录](https://sites.google.com/view/lliger9/publication)

CVPR 2025 和 WACV 2025 的本地记录按正式论文页 URL 与 CVF 主会论文集逐篇核对，分别覆盖 2,871 和 929 篇。同步时以 CVF 索引修正 PDF 链接并保留原论文 ID。详情页同时标注组委会手册的录取决定数。[CVPR 2025 论文集](https://openaccess.thecvf.com/CVPR2025?day=all) · [WACV 2025 论文集](https://openaccess.thecvf.com/WACV2025?day=all)

12 月 3 日逐篇核对 CVPR 2025 的 IEEE 出版登记和 CVF 论文集。2,881 条登记中有 2,871 篇研究论文和 10 条卷首及卷末材料。本地论文全部可对应。按正式 PDF 首页更正 3 个题名，保留旧题名供搜索。另有 1 篇的 IEEE 登记缺署名，本站沿用 CVF 的完整署名。4 篇的 DOI 和逐篇核对依据已补入本地。[IEEE 出版登记](https://api.crossref.org/works?filter=prefix%3A10.1109%2Ccontainer-title%3A2025%20IEEE%2FCVF%20Conference%20on%20Computer%20Vision%20and%20Pattern%20Recognition%20%28CVPR%29%2Ctype%3Aproceedings-article&rows=0) · [逐篇依据](library/publications/cvpr-2025.jsonl)

12 月 2 日从视觉会议公开日程补入 2,304 个资源入口。CVPR 2025／2026 分别补入 789／19 个，ICCV 2025 补入 688 个，ECCV 2026 补入 697 个，WACV 2026／2027 分别补入 97／14 个。按题名、已核实的题名别名及完整署名与本地论文关联，逐篇日程页作为核对依据保存在资源数据中。CVPR 2026 的公开文件返回首批 200 条日程记录，下一页请求返回 403。运行 `python -m scripts.sync_vision_resources --refresh` 可复查。 [CVPR 2025 日程](https://cvpr.thecvf.com/static/virtual/data/cvpr-2025-orals-posters.json) · [CVPR 2026 日程](https://cvpr.thecvf.com/static/virtual/data/cvpr-2026-orals-posters.json) · [ICCV 2025 日程](https://iccv.thecvf.com/static/virtual/data/iccv-2025-orals-posters.json) · [ECCV 2026 日程](https://eccv.ecva.net/static/virtual/data/eccv-2026-orals-posters.json) · [WACV 2026 日程](https://wacv.thecvf.com/static/virtual/data/wacv-2026-orals-posters.json) · [WACV 2027 日程](https://wacv.thecvf.com/static/virtual/data/wacv-2027-orals-posters.json)

CVPR 2026 从 11 月 26 日存档的公开海报日程补入 3,119 个材料入口，其中有 178 个幻灯片 PDF 和 2,941 个海报图片。按日程编号、题名和完整作者名单关联已核实的主会海报，优先显示原有项目或代码入口，其次显示幻灯片，最后用海报补充。论文详情区分正式论文 PDF 与展示材料。安装 `beautifulsoup4` 后，可以运行 `python -m scripts.sync_vision_resources --editions cvpr/2026` 重放已保存的公开日程。[官方海报日程](https://cvpr.thecvf.com/Conferences/2026/Schedule?type=Poster)

12 月 2 日另从结构化官方日程为 CVPR 2025、ICCV 2025、ECCV 2026 和 WACV 2026 的论文详情分别补入 1,505、1,346、1,747 和 403 个展示材料入口，共 4,757 个海报和 244 个幻灯片。按题名与完整署名匹配论文，材料路径须对应同一公开场次。已有资源的论文保留原关联。可运行 `python -m scripts.sync_vision_resources --editions cvpr/2025 iccv/2025 eccv/2026 wacv/2026` 重放。[CVPR 日程](https://cvpr.thecvf.com/static/virtual/data/cvpr-2025-orals-posters.json) · [ICCV 日程](https://iccv.thecvf.com/static/virtual/data/iccv-2025-orals-posters.json) · [ECCV 日程](https://eccv.ecva.net/static/virtual/data/eccv-2026-orals-posters.json) · [WACV 日程](https://wacv.thecvf.com/static/virtual/data/wacv-2026-orals-posters.json)

12 月 3 日起，视觉会议论文详情可以同时显示项目或代码与官方展示材料。CVPR、ICCV、ECCV 和 WACV 的六个年份页共补入 2,243 个此前因已有其他资源而未显示的入口，包括 1,682 张海报和 561 份幻灯片。逐条按官方场次、题名和完整署名核对，优先显示同场的幻灯片。WACV 2027 的 LSA-PAST 可同时打开原项目和新发布的海报。 [WACV 官方日程](https://wacv.thecvf.com/static/virtual/data/wacv-2027-orals-posters.json) · [LSA-PAST 官方海报](https://wacv.thecvf.com/media/PosterPDFs/WACV%202027/1984.png)

WACV 2026 的四项主会论文奖已按 CVF 官方颁奖录像逐篇核实。应用和算法赛道各有一篇最佳论文和一篇最佳学生论文，论文标签可打开对应的录像时间点。大会公布有 13 篇候选。本站按作者或机构公告与 CVF 正式论文逐篇核实并标注 10 篇候选，另单列获奖标签。会上还颁发了 WACV 2016 论文的时间检验奖，归属原发表届次。[官方颁奖录像](https://www.youtube.com/watch?v=AiPd9G0ItiA&t=1080s) · [逐篇候选来源](library/presentations/vision.json)

CVPR 2025 和 2026 的主会六场海报分别核对 2,871 篇和 4,068 篇，均可按 Poster 筛选。2026 年有 42 个日程题名与出版题名不同，按完整署名或官方海报页面的 CVF 论文链接核对。列表显示出版题名，搜索也匹配这 42 个日程题名。逐篇对应关系保存在 `library/cvpr/2026/program-titles.jsonl`。Findings 单独举办，海报计数采用主会日程口径。[CVPR 2025 官方日程](https://cvpr.thecvf.com/Conferences/2025/AcceptedPapers) · [CVPR 2026 官方日程](https://cvpr.thecvf.com/Conferences/2026/Schedule?type=Poster)

12 月 3 日复核 CVPR 2026，当前 CVF 总目录列出 4,042 篇，三个分日目录的篇数合计同为 4,042。早期 4,070 篇的论文集存档与站内主会记录逐篇对应 4,068 篇，其中 FLOW 的早期出版题名和正式署名已补入。另两条原论文页当前返回 404，本站保留为历史收录。按完整题名及署名关联了大会手册中的海报日程，详情可打开 Structural-Semantic Perception 的展板 631 和 OVSegDT 的展板 88。OVSegDT 还可阅读 CVF 补充材料和与完整署名一致的 arXiv 作者稿。 [展板 631](https://media.eventhosts.cc/Conferences/CVPR2026/CVPR_main_conf_2026_15.pdf#page=109) · [展板 88](https://media.eventhosts.cc/Conferences/CVPR2026/CVPR_main_conf_2026_15.pdf#page=37) ·[CVF 当前目录](https://openaccess.thecvf.com/CVPR2026?day=all) · [固定版本存档](https://huggingface.co/datasets/ai-conferences/CVPR2026/tree/6f2770890162605c4e59258825bf3034604bef39) · [补录依据](library/publications/cvpr-2026.jsonl)

CVPR 2026 主会手册概览写 578 篇 Highlight。逐篇复核六场海报，包括题名缩写和跨页续行，扣除六处图例后有 576 个论文标记，与站内 Highlight 筛选逐条一致。官网 Highlight 名单只列其中 575 篇。手册概览多出的两篇尚无可对应的逐篇记录。[手册概览](https://media.eventhosts.cc/Conferences/CVPR2026/CVPR_main_conf_2026_15.pdf#page=3) · [手册逐篇日程](https://media.eventhosts.cc/Conferences/CVPR2026/CVPR_main_conf_2026_15.pdf#page=20) · [官网 Highlight 名单](https://cvpr.thecvf.com/virtual/2026/events/Highlights2026)

CVPR 2025／2026、ICCV 2025、ECCV 2026 和 WACV 2025／2026／2027 的 17,281 个展示标签可打开官方来源。其中有 15,303 个 Poster、616 个 Oral、1,227 个 Highlight 和 135 个 Spotlight。同篇论文可有多个标签。CVPR 2026 用官网日程的逐篇锚点，WACV 2025 的 929 个海报与 203 个口头报告用节目册页码，WACV 2027 链接到录取论文页，逐篇场次尚待公布。可用 `python scripts/sync_vision_presentations.py` 和 `python scripts/sync_wacv_2025_presentations.py` 复核。 [CVPR 2026 官方日程](https://cvpr.thecvf.com/Conferences/2026/Schedule?type=Poster) · [WACV 2025 官方节目册](https://wacv2025.thecvf.com/wp-content/uploads/2025/02/WACV-2025-Program.pdf) · [WACV 2027 官方录取名单](https://wacv.thecvf.com/Conferences/2027/AcceptedPapers)

BMVC 2025／2026、ACCV 2026 和 IJCAI 2025／2026 的 Oral 与 Poster 标签也已连接到官方日程，合计 5,476 个链接。BMVC 用官方论文编号核对，题名有变化时另核对完整署名。ACCV 用 OpenReview 论坛 ID 区分同一篇论文的口头与海报时段。IJCAI 2025 核对蒙特利尔、广州和博士生分论坛三套日程，IJCAI 2026 用正式 DOI 核对。运行 `python scripts/sync_conference_schedule_links.py` 可复核。 [BMVC 2025 日程](https://bmvc2025.bmva.org/programme/programme/) · [BMVC 2026 日程](https://bmvc2026.bmva.org/programme/programme/) · [ACCV 2026 日程](https://accv2026.org/conference-program/) · [IJCAI 2025 展示说明](https://2025.ijcai.org/author-presentation-requirements/) · [IJCAI 2026 论文与时段](https://2026.ijcai.org/accepted-papers/)

ACM MM 2025 的 752 个 Oral 标签直达官网日程所指定的 Whova 单篇报告页面，按正式论文题名或已核实的日程题名关联。范围覆盖大会三天的现场研究论文报告，远程视频、场次讨论和工作坊单列。 [ACM MM 2025 官方议程](https://acmmm2025.org/acm-mm25-conference-agends/) · [公开逐篇日程](https://whova.com/embedded/event/sa54pNCpHUFy1OTIEiEzceQu5kPuSm3dYlEnqAJdV4o%3D/?utc_source=ems)

CVPR 2026 另收录 CVF Findings 独立论文集的 941 篇，均有官方摘要、作者、论文页和 PDF 链接，可按 Findings 状态筛选。主会录取统计采用组委会公布的 4,089／16,092。RVLF 在 CVF 目录中的论文页返回 404，本站已按官方页面的题名、完整署名和页码关联至可用版本，PDF 沿用目录中可用的链接。[Findings 官方目录](https://openaccess.thecvf.com/CVPR2026_findings?day=all) · [RVLF 正式论文页](https://openaccess.thecvf.com/content/CVPR2026F/html/Rao_FVLF_A_Reinforcing_Vision-Language_Framework_for_Gloss-Free_Sign_Language_Translation_CVPRF_2026_paper.html)

CVPR 2026 的 74 个 Award Candidate 标签按主会手册口头报告清单的奖杯标记核对，点击可跳到该论文在 PDF 中的页码。一篇论文出现在多页时，链接使用首次标注的页码。[CVPR 2026 主会手册](https://media.eventhosts.cc/Conferences/CVPR2026/CVPR_main_conf_2026_15.pdf)

12 月 3 日将 CVPR 2026 Findings 的 941 篇本地论文与 IEEE 登记的 941 篇研究论文逐篇核对，按题名和署名匹配，页码、题名或署名有版本差异时采用 CVF 论文页的信息。IEEE 卷登记中另有 5 项封面、目录和索引等材料。DenDiff 有机构的获奖与署名记录，暂未在这 941 项出版登记中找到对应条目。[CVF Findings 目录](https://openaccess.thecvf.com/CVPR2026_findings?day=all) · [IEEE 出版登记](https://api.crossref.org/works?rows=1000&select=DOI%2Ctitle%2Cpage%2Ccontainer-title%2Cauthor&filter=prefix%3A10.1109%2Ccontainer-title%3A2026+IEEE%2FCVF+Conference+on+Computer+Vision+and+Pattern+Recognition-+FINDINGS+Track+%28CVPRF%29%2Ctype%3Aproceedings-article) · [DenDiff 机构记录](https://researchportal.hkust.edu.hk/en/publications/dendiff-density-guided-diffusion-for-quantity-aware-image-synthes/) · [港科大获奖公告](https://amc.hkust.edu.hk/news/prof-harry-yangs-team-receives-cvpr-2026-compute-transparency-champion-award)

CVPR 2025 和 ICCV 2025 的 14 个、13 个 Award Candidate 标签直达正式节目册中带奖杯标记的页面。两届候选总数与颁奖投影片一致。ECCV 2026 的 10 个候选标签打开大会账号发布的候选名单。CVPR 2025／2026、ICCV 2025、BMVC 2025 和 WACV 2025 的 23 个获奖标签也补入逐篇证据，来源为大会颁奖公告、颁奖投影片或 PAMI-TC 通讯。 [CVPR 2025 节目册](https://media.eventhosts.cc/Conferences/CVPR2025/CVPR_main_conf_2025.pdf) · [ICCV 2025 节目册](https://media.eventhosts.cc/Conferences/ICCV2025/iccv25_main_program.pdf) · [ECCV 2026 候选名单](https://bsky.app/profile/eccv.bsky.social/post/3mv5nc3ds7c27) · [WACV 2025 获奖名单](https://drzhang.org/news/PAMI_TC_2025-3/#:~:text=Congratulations%20to%20the%20authors%20of%20the%20following%20award%20winning%20papers%20at%20WACV%202025)

WACV 2025 的五场海报与 929 篇 CVF 正式论文逐篇核对，包含现场和线上展示。海报标签按论文 ID 去重，口头报告可以同时标为 Oral 和 Poster。程序册第五场第 152 号的 CRAFT 副标题与署名冲突，以完整署名对应的 CVF 正式论文为准。[官方程序册](https://wacv2025.thecvf.com/wp-content/uploads/2025/02/WACV-2025-Program.pdf) · [第 152 号对应论文](https://openaccess.thecvf.com/content/WACV2025/html/Karunanayake_CRAFT_Class_Ranking_Aware_Fine-Tuning_for_Enhanced_Out-of-Distribution_Detection_WACV_2025_paper.html)

CVPR 2026 的计算报告项目按 CVF 正式论文集和逐篇获奖公告核实 40 篇论文，含主会和 Findings。9 篇获 Compute Gold Star、31 篇获 Compute Transparency Champion、2 篇获 Efficient CVPR Badge，部分论文获多个奖。12 月 3 日补入 Count What Repeats、ViterbiPlanNet 等 10 篇，详情的奖项标签可打开逐篇证据。CVPR 开幕投影片列出三类奖项总数分别为 18、172 和 26。[CVPR 评奖规则](https://cvpr.thecvf.com/Conferences/2026/ComputeReporting) · [开幕投影片](https://hirokatsukataoka.net/temp/presen/260611CVPR2026Report_FinalizedVer.pdf#page=24)

CVPR 2025、CVPR 2026、ICCV 2025 和 ECCV 2026 分别补入 2,114、2,753、1,951 和 1,473 个 arXiv 链接。由公开 arXiv 快照按题名和完整作者名单匹配，排除出版 DOI 或会议信息冲突、以及无法确认唯一匹配的候选。逐篇链接及匹配字段保存在 `library/paper-links/`。11 月 29 日复查，CVPR 2026 的 26 条官方日程记录所链接的 CVF 论文页均返回 404。其中 19 篇已有 arXiv 入口，新增的 3 篇按日程编号、署名和摘要核实。[arXiv 元数据版本 313](https://www.kaggle.com/datasets/Cornell-University/arxiv/versions/313) · [CVPR 2026 论文集](https://openaccess.thecvf.com/CVPR2026?day=all)

CVPR 2026 的 26 条 CVF 失效记录中，另有 6 条可从详情打开可核实的替代来源：AutoDebias 的 arXiv 作者稿，FVBench 的作者仓库，BRDG 和 CA-ReID 的项目页，以及 RECS4R 和 SAM2Text 的作者机构介绍。页面区分这些入口的类型。[AutoDebias 作者稿](https://arxiv.org/abs/2508.00445v2) · [逐篇关联](library/paper-links/cvpr-2026.json) 12 月 1 日又从官方会场核实 13 张海报及 3 个项目入口。26 条记录均有可访问的替代材料，其中会场海报标为海报。 [官方会场海报示例](https://cvpr.thecvf.com/virtual/2026/poster/39669)

12 月 3 日为 AsymLoc 和 CA-ReID 补入 Amazon Science 公开托管的论文 PDF。按首页题名与署名核对，保存 PDF 的 SHA-256 及机构来源。按大会手册修正 FVBench 和 CA-ReID 各一处作者姓名。SAM2Text 的详情链接到作者发布的 STS-SynthV 数据集说明。FVBench 的仓库截至核对时仅有 README 和许可证，详情标为代码和数据待发布。26 条记录中有 21 条可打开已核实的全文版本，其余 5 条仍提供日程、项目页或海报等材料。 [AsymLoc 机构页面](https://www.amazon.science/publications/asymloc-towards-asymmetric-feature-matching-for-efficient-visual-localization) · [CA-ReID 机构页面](https://www.amazon.science/publications/composite-attribute-person-re-identification-via-pose-guided-disentanglement) · [SAM2Text 数据集说明](https://github.com/insuper-zhang/SAM2Text#download)

WACV 2027 本地保留 1,075 篇记录，其中 408 篇可直接打开 arXiv。12 月 1 日再从 arXiv 公开 API 补入 14 个固定版本，按正式题名及全体作者核对。12 月 1 日逐篇核对官方录取名单与结构化日程，1,069 篇均为 Poster。日程标注第一轮 107 篇，第二轮 962 篇，后者含修订重投和新投稿。61 篇的作者拼写、顺序或姓名全称以官方录取名单为准，保留原记录 ID。补入日程列出的 49 个可访问项目页或代码仓库，以及通过这些链接核实的 9 个 arXiv 版本。TMAL 的题名按官方日程更新，旧题名仍可用于搜索。其余 6 篇的旧论文页在 12 月 1 日复查时仍返回 404，保留此前收录的题名、署名和摘要，录取及展示状态待核实。15 篇已按官方页面更新题名，旧题名仍可搜索。VideoSketcher 的 arXiv 链接按摘要和全体署名核对，署名 Alex Schwing 和 Alexander Schwing 对应同一人。 另一条历史记录的作者稿按同题、共有作者和摘要内容核对。该版本另列两位作者，站内保留旧官方日程署名。ACCV 2026 新增 108 个 arXiv 入口，ICASSP 2025、2026 分别新增 1,010 和 1,382 个，ICIP 2025、2026 分别新增 128 和 148 个。按出版 DOI，或按题名与完整公开署名核对。新链接保存在 `library/paper-links/`。[WACV 2027 官方录用名单](https://wacv.thecvf.com/Conferences/2027/AcceptedPapers) · [虚拟会场论文目录](https://wacv.thecvf.com/static/virtual/data/wacv-2027-orals-posters.json) · [VideoSketcher 作者稿](https://arxiv.org/abs/2602.15819v2) · [同题作者稿的 v1](https://arxiv.org/abs/2608.29705v1) · [arXiv 元数据版本 313](https://www.kaggle.com/datasets/Cornell-University/arxiv/versions/313)

12 月 3 日重新核对 WACV 2027 的 1,069 条官方日程记录。MINER 的日程和作者稿均指向同一个项目页，该页核对时访问超时。详情补入可访问的 Microsoft Research 论文页，按题名、三位作者和 arXiv 编号核对。[官方海报页](https://wacv.thecvf.com/virtual/2027/poster/2103) · [作者机构论文页](https://www.microsoft.com/en-us/research/publication/miner-modeling-inter-and-intra-person-variance-for-reidentification/)

12 月 4 日逐条核对 WACV 2027 官方录取名单列出的 68 个项目入口。补入 Follow My Eyes 的项目页和固定版作者稿，恢复已重新可访问的 MINER 项目页。两篇按官方录取题名和完整署名对应，MINER 的 Microsoft Research 论文页继续保存在核对记录中。 [官方录取名单](https://wacv.thecvf.com/Conferences/2027/AcceptedPapers) · [MINER 项目](https://oronnir.github.io/MINER/)

12 月 1 日再核对 arXiv 元数据。ACCV 2026 的 MFilter 新增固定版本入口，题名和作者名单与官方日程匹配。WACV 2027 补入 9 个单独标注的作者稿入口，包括 SCCV-6D、MADJEPA 和 Rain Beyond Streaks。逐篇核对了题名、摘要内容、主要署名及作者稿所列会议年份，详情沿用官方日程的作者和摘要。[MFilter 作者稿](https://arxiv.org/abs/2611.37076v1) · [SCCV-6D 作者稿](https://arxiv.org/abs/2611.25819v1) · [MADJEPA 作者稿](https://arxiv.org/abs/2611.25194v2) · [WACV 官方日程](https://wacv.thecvf.com/virtual/2027)

12 月 3 日核对 WACV 2027 的 1,069 条官方日程，新增 PRIMED、VoD-3DGS 和 Generative Surrogates 的项目入口。按题名及完整署名关联，当届 CVF 正式论文集仍未上线。 [WACV 官方录取名单](https://wacv.thecvf.com/Conferences/2027/AcceptedPapers)

WACV 2027 论文集上线后，运行 `python scripts/sync_library.py --venues wacv --years 2027 --refresh-sources` 从 CVF 更新。正式论文按当前或已核实的旧日程题名与完整署名唯一对应时，沿用论文 ID，保留书签、阅读状态和已核实的项目及代码入口。列表展示出版题名，日程题名仍可搜索。正式摘要缺失时，继续展示已有的日程摘要及其来源。匹配到正式论文的历史记录会移除已失效的日程链接。[WACV 官方发布安排](https://wacv.thecvf.com/Conferences/2027/AuthorGuides)

WACV 2027 的历史记录 Sparse Groundings 已关联 ICML 2026 Mechanistic Interpretability 工作坊官方海报。按相同题名、共同作者和摘要内容核对两版。工作坊版另列一位作者。论文详情保留 WACV 历史记录的署名和待核实状态。[工作坊官方海报](https://mechinterpworkshop.com/posters/virtual/#:~:text=Sparse%20Groundings) · [作者主页](https://pipeparodi.com/)

12 月 4 日为 WACV 2027 的 EDMTracker 补入 arXiv v1 全文入口。题名、两位作者及会议信息已和录取目录及作者项目页核对。作者稿把第一作者写为 Dipon Kumar Ghosh，站内署名采用官方日程的 Dipon Ghosh。[官方录取名单](https://wacv.thecvf.com/Conferences/2027/AcceptedPapers#:~:text=EDMTracker) · [作者稿](https://arxiv.org/abs/2612.03628v1)

点云 DCS-Net 的历史记录已关联作者主页列出的 arXiv v4。两版的第一作者、方法名称和摘要内容对应，题名和共同作者名单不同。站内详情单独标注作者稿，并保留旧日程署名和待核实状态。[arXiv v4](https://arxiv.org/abs/2402.02088v4) · [第一作者论文目录](https://gentlefress.github.io/publications/)

12 月 2 日复核三条缺少直接论文链接的 WACV 2027 历史记录。Sparse Groundings 和点云 DCS-Net 可从详情打开上述相关版本。RefractFoam 暂未找到可核实的论文或作者稿入口。

NeurIPS 2026 的 137 篇立场论文中，49 篇已关联 arXiv 版本。新增三篇按完整署名和论文内容复核，其中一篇的 arXiv 页面标记为 ICLR 2026 DL4Code 工作坊版，另一篇是使用不同题名的早期医疗 AI 作者稿。会议摘要、署名、论坛及审稿仍对应 NeurIPS 场次。逐篇依据保存在 `library/paper-links/neurips-2026.json`。[工作坊作者稿](https://arxiv.org/abs/2608.13566v1) · [早期医疗 AI 作者稿](https://arxiv.org/abs/2509.17334v1) · [额外审稿分配作者稿](https://arxiv.org/abs/2602.06078v1)

12 月 2 日为 NeurIPS 2026 主赛道补入 3,827 个固定版本的 arXiv 入口。候选按论坛 ID 与会议记录关联，逐条核对 arXiv 在 DataCite 登记的题名、全体作者和版本，排除出版信息冲突及多篇共用的候选。正式会议的论文与审稿入口各自保留。可用 `python -m scripts.sync_neurips_arxiv_links /path/to/neurips-2026.parquet` 复核。 [候选目录固定版本](https://huggingface.co/datasets/ai-conferences/NeurIPS2026/tree/a8c99e29cf57820539485e02b6e2f91127d616ed/data) · [arXiv DOI 登记示例](https://api.datacite.org/dois/10.48550/arxiv.2605.29761)

12 月 3 日对 NeurIPS 2026 评估与数据集及立场论文赛道的 1,053 篇尚无作者稿入口的论文查询 arXiv 出版登记。按正式题名或旧题名、全体作者及登记版本逐篇核对，排除同一作者稿被多篇论文共用或已有其他出版归属的候选。评估与数据集赛道新增 453 个固定版 arXiv 入口，立场论文新增 1 个。PRISM 补入作者的数据集入口，卡片列出同一 OpenReview 论坛和代码仓库。 [DataCite 登记示例](https://api.datacite.org/dois/10.48550/arxiv.2611.09240) · [PRISM 作者数据集](https://huggingface.co/datasets/NeurIPS-2026-PRISM/PRISM-Dataset/blob/c677726c1daeb94c0344be3677fd6ea17a788fea/README.md)

12 月 4 日从 arXiv 的近期公开目录和 DataCite 版本登记，为 14 个会议或期刊年份新增 44 个固定版作者稿入口。逐篇核对题名和全体署名，检查出版 DOI、会议年份及跨届归属。ICASSP 2026 视频上色基准保留 IEEE 正式版，并补入同一 DOI 对应的作者稿和四个原始关键词。CVPR Findings 的 Rethinking Compact 也核对了 IEEE DOI。期刊稿件核对支持 TPAMI 和 T-PAMI 两种简称。 [ICASSP 作者稿](https://arxiv.org/abs/2612.02608v1) · [IEEE 原始关键词](https://ieeexplore.ieee.org/abstract/document/11461527/keywords) · [CVPR Findings 作者稿](https://arxiv.org/abs/2612.00333v1) · [TPAMI 作者稿](https://arxiv.org/abs/2611.36853v1)

同日按 NeurIPS 2026 本地正式日程、Apple 参会论文目录及逐篇作者页面，为 7 篇论文补入固定版 arXiv 入口。用 DataCite 核对题名、作者机构列出的全体署名、版本和摘要，并保留原会议署名。*Do Multimodal Models Imagine Electric Sheep?* 另附作者代码。逐篇关联依据和原始响应的 SHA-256 保存在论文链接补充记录中。 [Apple 参会论文](https://machinelearning.apple.com/updates/apple-at-neurips-2026) · [作者代码来源](https://machinelearning.apple.com/research/multimodal-models-imagine-sheep) · [DataCite 版本示例](https://api.datacite.org/dois/10.48550/arxiv.2611.16126)

再按 arXiv 当日索引和公开复现项目索引补入 5 个固定版本，涉及 ICML、NeurIPS 和 WACV 2026。逐篇核对已收录的会议论文、作者与 DataCite 版本登记。会名和年份连写时同样核对届次。 [Reflex 正式论文集](https://proceedings.mlr.press/v306/guo26l.html) · [Reflex 固定版作者稿](https://arxiv.org/abs/2607.14695v2) · [复现项目固定索引](https://huggingface.co/datasets/Neurips-2026-MLIntern-Repro/papers/tree/8187c351d8201824c2e606d9fb8e299b4709a98c)

12 月 4 日为 NeurIPS 2026 的 Beyond Pixel-wise Supervision 补入 arXiv v1，并将 MemStream 的入口更新至标注本届会议的 v2。两篇按题名、全体署名和作者项目关联，前者的 Xiao Xiang Zhu 与会场登记的 Xiaoxiang Zhu 经学校档案及作者单位核对。 [分割论文作者稿](https://arxiv.org/html/2612.04084v1) · [慕尼黑工大作者档案](https://www.professoren.tum.de/en/zhu-xiaoxiang) · [MemStream 作者项目](https://vatsalag99.github.io/memstream/) · [MemStream v2](https://arxiv.org/abs/2602.18434v2)

12 月 4 日另为 NeurIPS 2026 的 6 篇论文补入固定版本的 arXiv 入口，其中 4 篇属主赛道，2 篇属评估与数据集赛道。逐篇核对题名、官方场次、完整署名及稿件中的会议或项目链接。EpiStream、NavOCR、ENACT、STRIDE 和 VESPER 的姓名写法差异保留在核对记录中，站内沿用会议公开的署名。VESPER 亦可打开作者项目和数据集入口。 [NeurIPS 官方日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [ENACT 作者稿 v2](https://arxiv.org/abs/2612.02234v2) · [VESPER 作者项目](https://ryohachiuma.github.io/VESPER/)

NeurIPS 2026 的 5 篇受邀 Annals of Statistics 论文增设 arXiv 入口。按正式记录的题名和完整署名核对 arXiv 版本，详情页同时保留期刊 DOI 入口。主赛道有 1 篇论文的镜像展示标签由 Spotlight 更正为 Oral。[官方期刊展示名单](https://blog.neurips.cc/2026/10/15/announcing-the-neurips-2026-journal-track/) · [官方口头报告页](https://neurips.cc/virtual/2026/poster/155443) · [逐篇核对记录](library/paper-links/neurips-2026.json)

另补入两条期刊展示的阅读入口。Privacy Guarantees 按出版 DOI 的正式名单更正署名顺序，并关联 arXiv v3。Spectral Asymptotics 保留正式 DOI，另提供官方日程链接的作者稿 PDF，已核对 PDF 首页的题名与全体作者。[Privacy Guarantees 作者版](https://arxiv.org/abs/2403.07772v3) · [Spectral Asymptotics 官方展示页](https://neurips.cc/virtual/2026/poster/156640)

NeurIPS 2025 和 2026 的 34、87 个已安排场次的 Journal Presentation 标签直达官方逐篇海报页。2026 年另 1 篇在正式邀请名单中，标签定位到该论文的邀请条目，场次仍待核实。[2025 官方日程](https://neurips.cc/static/virtual/data/neurips-2025-orals-posters.json) · [2026 官方邀请名单](https://blog.neurips.cc/2026/10/15/announcing-the-neurips-2026-journal-track/)

ICCV 2025 的 2,701 篇主会正式论文已与 CVF 论文集逐篇核对。另有 1 条镜像记录和 Findings 工作坊论文集的 31 篇正式论文单列，后者可按 Findings 状态筛选。NeurIPS 2025、2026 的研究赛道按官方日程链接、题名及 OpenReview 论坛 ID 核对 PDF 入口。[ICCV 2025 主会论文集](https://openaccess.thecvf.com/ICCV2025?day=all) · [ICCV 2025 Findings 工作坊论文集](https://openaccess.thecvf.com/ICCV2025_workshops/Findings) · [NeurIPS 2025 日程数据](https://neurips.cc/static/virtual/data/neurips-2025-orals-posters.json) · [NeurIPS 2026 日程数据](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json)

12 月 3 日按题名、署名及页码将 ICCV 2025 的 2,701 篇主会论文对应到 IEEE 的出版 DOI，另外的 8 条出版登记是卷首和卷末材料。详情展开和单篇阅读页均提供「出版 DOI」，原有 CVF 页面、PDF 和正式署名照常使用。手工核对了 DAViD 的登记题名附带脚注和 ImageGem 的登记页码不一致。运行 `python -m scripts.sync_iccv_publication_dois` 可从本地来源复核，再用 `python scripts/build_library.py --venues iccv --years 2025` 重建。[IEEE 出版登记](https://api.crossref.org/works?rows=0&filter=prefix%3A10.1109%2Ccontainer-title%3A2025%20IEEE%2FCVF%20International%20Conference%20on%20Computer%20Vision%20%28ICCV%29%2Ctype%3Aproceedings-article) · [逐篇对应记录](library/publications/iccv-2025-dois.jsonl)

同日按 CVF 目录与 IEEE 出版登记核对了 CVPR 2025 主会的 2,871 篇和 CVPR 2026 Findings 的 941 篇。逐篇保留匹配依据和 CVF 页码，分别排除 10 条及 5 条卷首卷末材料。SmartCLIP 的第二作者姓名按 IEEE 正式署名修正为 Lingjing Kong。运行 `python -m scripts.sync_cvf_publication_dois --edition cvpr-2025` 或改用 `cvpr-2026` 可复核对应届次。其他届次的详情页也会展示本地记录中已有的出版 DOI。论文主链接已直达该 DOI 时，页面只显示一次。[CVPR 2025 CVF 目录](https://openaccess.thecvf.com/CVPR2025?day=all) · [CVPR 2026 Findings IEEE 目录](https://ieeexplore.ieee.org/xpl/conhome/11697600/proceeding) · [SmartCLIP 正式作者名单](https://ieeexplore.ieee.org/abstract/document/11093029/authors)

同法关联了 WACV 2025 主会 929 篇、WACV 2026 主会 831 篇、ICCV 2025 Findings 工作坊 31 篇、NTIRE 2025 工作坊 68 篇、AIM 2025 工作坊 23 篇。对于两个版本页码相差固定页数的论文，按同卷中题名与完整署名已经一致的条目验证页码差，再核对候选论文。NTIRE 2025 的四篇挑战报告按 IEEE 出版登记补全署名，CVF PDF 和日程链接继续可用。NTIRE 2026 的 IEEE 工作坊 DOI 暂未核实。[WACV 2025 论文集](https://openaccess.thecvf.com/WACV2025?day=all) · [WACV 2026 IEEE 目录](https://ieeexplore.ieee.org/xpl/conhome/11491838/proceeding) · [ICCV Findings 论文集](https://openaccess.thecvf.com/ICCV2025_workshops/Findings) · [NTIRE 2025 论文集](https://openaccess.thecvf.com/CVPR2025_workshops/NTIRE) · [AIM 2025 论文集](https://openaccess.thecvf.com/ICCV2025_workshops/AIM)

ECCV 2026 的 2,834 条官方录取记录已与 Springer 78 卷正式论文集逐篇关联，另补收 1 篇只见于出版目录的论文。详情并列提供正式章节与现有会议 PDF 链接，正式出版时修订的题名可用于搜索。一篇论文的章节页只提供摘要首句，详情采用会议日程的完整摘要。逐篇关联保存在 `library/paper-links/eccv-2026.json`，新增论文保存在 `library/publications/eccv-2026.jsonl`。首页按官方录取名单显示 2,834 / 10,473。[ECCV 官方录取名单](https://eccv.ecva.net/Conferences/2026/AcceptedPapers) · [ECCV 官方论文集目录](https://eccv.ecva.net/Conferences/2026)

12 月 1 日为 ECCV 2026 补入 2 个固定 arXiv 版本和 6 个作者资源入口。SpaMEM 的数据集 v1.0 明确引用 Springer 章节 DOI。URHead 的 arXiv 作者名单采用 Ju Hong Yoon，Springer 名单采用 Ju Yoon。按题名、其余署名及摘要核对，作者栏保留出版署名。[SpaMEM 数据集 v1.0](https://huggingface.co/datasets/mill-ct-liao/SpaMEM/tree/v1.0) · [URHead 作者项目页](https://lseonghak.github.io/website/project/urhead/)

ECCV 2026 的 2,834 篇海报按官方展示编号与录取名单逐篇对应。ACCV 2026 的暂定日程列出三场海报，共 373 篇，含 36 篇口头报告。两届可在「奖项与展示」中筛选 Poster。[ECCV 官方日程数据](https://eccv.ecva.net/static/virtual/data/eccv-2026-orals-posters.json) · [ACCV 官方日程](https://accv2026.org/conference-program/)

ECCV 2026 的 Best Paper 和 Best Paper Honorable Mention 按官方奖项页核实，分别有 1 篇和 2 篇。三篇均有逐篇获奖来源及作者资源入口。Poppy 的 arXiv v1 使用较早题名，按作者项目页的两个论文入口及完整署名对应 Springer 正式版。[ECCV 官方奖项页](https://eccv.ecva.net/virtual/2026/awards_detail) · [Poppy 作者项目页](https://irnkim.github.io/poppy/)

IJCAI 的关键词取自官方论文详情的 Keywords 字段，保留完整的分级名称，供关键词搜索和词云共用。

12 月 1 日以公开会场日程和论坛编号核对 NeurIPS 2026 作者，修正 19 条可确认的姓名写法。ACCV 2026 逐篇核对 378 条官方录取记录，更新 SOFA 的第一作者写法。作者覆盖范围沿用会议正式公开记录。 [NeurIPS 官方结构化日程](https://neurips.cc/static/virtual/data/neurips-2026-orals-posters.json) · [ACCV 2026 官方日程](https://accv2026.org/conference-program/)

AAAI 2025 和 2026 的 Poster 标签按大会官网发布的 PDF 日程核对。2025 年的 2,210 行含 3 行重复，去重后收录 2,207 条，其中 2,198 条已关联正式出版。2026 年收录 4,650 条，其中 4,644 条已关联正式出版。其余 15 条标为「仅日程收录」，题名与署名链接到具体 PDF 页，独立出版状态待核实，主技术赛道录取统计沿用原口径。M2PA 的 ACL Findings 版本、GazeLink 的 ISEF 摘要等作为独立来源链接。运行 `python scripts/sync_aaai_posters.py --year 2025` 或 `--year 2026` 可复核，提取 PDF 表格需要 PyMuPDF。[AAAI 2025 海报日程](https://aaai.org/conference/aaai/aaai-25/main-technical-track/) · [AAAI 2026 海报日程](https://aaai.org/conference/aaai/aaai-26/aaai-26-know-before-you-go/#poster-board-display-locations) · [逐篇核对记录](library/presentations/aaai-poster-matches.jsonl)

两届共有 6,857 条 Poster 标签直达官方 PDF 对应页。AAAI 2026 的 PDF 无表格边框，按表头与展板号定位每行，再核对题名和署名。重复的日程行仅保留一个站内入口。

AAAI 2025 的 693 个 Oral 标签均可打开对应日程或专题来源。AAAI 2026 的 1,218 个 Oral 标签也均有来源。按公开署名和报告内容核对日程中的截断题名与早期题名。新进教师专题优先打开官网对应报告标题或线上会场单篇页，一篇链接到论文集 New Faculty Highlights 专题目录。2026 年 Senior Member 专题的 13 条链接直达 Underline 单篇报告，按出版 DOI 核对。另 1 条链接至作者公开的报告稿，5 条按题名与署名链接正式论文集的专题目录页。AAAI 专题征稿确认该赛道为口头报告，目录页对应的现场时段待核实。The Shepherd Test 的 Underline 页面另提供海报。[AAAI 2025 主赛道口头报告日程](https://aaai.org/wp-content/uploads/2025/02/AAAI-25-Main-Track-Oral-Talks-Schedule-2.22.pdf) · [AAAI 2026 主赛道口头报告日程](https://aaai.org/wp-content/uploads/2026/01/Main-track-oral-talks.pdf) · [AAAI 2026 新进教师专题](https://aaai.org/conference/aaai/aaai-26/new-faculty-highlights-program/) · [AAAI 线上会场说明](https://aaai.org/conference/aaai/aaai-26/content-on-underline-io/) · [Senior Member 报告规则](https://aaai.org/conference/aaai/aaai-26/senior-member-call/) · [正式论文集专题目录](https://www.proceedings.com/content/084/084896webtoc.pdf#page=8) · [The Shepherd Test 线上会场](https://underline.io/lecture/138748-the-shepherd-test-how-will-super-intelligent-agents-balance-care-and-control-in-asymmetric-relationshipsquestion)

AAAI 2025 另补入三条可直接阅读的摘要入口，分别来自官方线上会场的单篇停车场占用海报、同题同作者的 ISEF 项目档案，以及美国联邦政府应急准备论文的固定版本 arXiv 作者稿。会议署名和展示状态沿用 AAAI 日程。M2PA 可从摘要栏打开 ACL Findings 发表版。该版本增列 Xintong Wang、未列 Donghong Liu，本站作者栏仍使用 AAAI 日程署名。[AAAI 单篇海报摘要](https://underline.io/events/473/posters/19643/poster/112692-small-things-brought-together-a-weak-labeling-approach-for-quantifying-parking-lot-occupancy-at-high-frequency-without-detecting-individual-cars?tab=abstract) · [ISEF 项目摘要](https://abstracts.societyforscience.org/Home/FullAbstract?ProjectId=25181) · [arXiv 作者稿](https://arxiv.org/abs/2407.17347v1) · [ACL Findings 相关版本](https://aclanthology.org/2025.findings-acl.1191/)

12 月 2 日为 6 条仅见于 AAAI 海报日程的记录补入摘要来源。StegaVision 的完整摘要取自标注 AAAI-25 Student Abstract 的 CC BY 4.0 作者稿。其他 5 条提供逐篇摘要入口，含两条 AAAI 线上会场摘要、两条 ISEF 项目摘要以及 Deep Radon Prior 的期刊版摘要。作者栏继续使用 AAAI 官方日程署名。[StegaVision 作者稿](https://arxiv.org/abs/2411.05838v1) · [线上本科生海报会场](https://underline.io/events/473/posters/19638) · [Deep Radon Prior 期刊版](https://pubmed.ncbi.nlm.nih.gov/40056836/)

AAAI 2026 的 *The Crossroads of AI Social Decision* 补入 SSRN 公开作者稿摘要，按 Crossref 登记核对完整题名和两位作者。加州大学数字图书馆也提供可读摘要。*Integrity* 补入同题、同作者的 ISEF 2025 项目摘要入口。*MACE-RL* 的摘要取自以 CC BY 4.0 公开的 Zenodo 作者稿，稿件增列 Shubh Saxena，署名栏沿用 AAAI 日程。[SSRN 稿件登记](https://api.crossref.org/works/10.2139/ssrn.7311198) · [加州大学数字图书馆](https://repositories.cdlib.org/uc/item/76b263jz) · [ISEF 摘要](https://abstracts.societyforscience.org/Home/FullAbstract?ProjectId=26565) · [Zenodo 作者版本](https://zenodo.org/records/20679827)

12 月 4 日为 AAAI 2026 学生海报 TransPatch 补入 IIT Roorkee 作者团队论文目录。按大会海报日程第 6 页核对同题及五位作者，作者个人目录也确认了会议和赛道。独立摘要及出版状态仍待核实。[大会海报日程](https://aaai.org/2026-student-abstracts-and-posters-program-posters/#page=6) · [作者团队论文目录](https://dsgiitr.in/members/agampandey/#:~:text=TransPatch)

AAAI 2025 的演示奖、学生摘要奖、博士生论坛海报奖，以及 AAAI 2026 的最佳演示、演示亚军和学生摘要奖按官方名单标注。两届的 30 个获奖标签均链接到官网对应条目，学生摘要和博士生论坛按获奖报告人的署名核对。论文可同时保留展示与奖项标签。[AAAI 2025 获奖名单](https://aaai.org/about-aaai/aaai-awards/aaai-25-paper-awards/) · [AAAI 2026 获奖名单](https://aaai.org/about-aaai/aaai-awards/aaai-conference-paper-awards-and-recognition/)

AAAI 已将一篇 2025 论文的出版题名标注为撤回，Crossref 同一 DOI 也记录了撤回事件。站内显示「已撤回（出版后）」，历史海报标签和论文入口保留。[Crossref 出版记录](https://api.crossref.org/works/10.1609/aaai.v39i8.32924)

ICIP 2025 的 28 场官方海报日程共 338 条展示记录，均可在「奖项与展示」中筛选 Poster。其中新补入的 18 条为 IEEE 期刊论文的会议展示，已核对日程题名、作者与出版 DOI，并补入逐篇摘要和官方日程链接。期刊展示独立于主会常规论文录取统计。[ICIP 2025 技术日程](https://cmsworkshops.com/ICIP2025/technical_program.php)

ICIP 2025 的 **174 个 Oral、36 个 Spotlight、338 个 Poster 和 28 个期刊展示标签**均可打开主办方的逐篇日程。Spotlight 口头报告可同时按两个标签筛选。本次新增 1 篇正式发表于 IEEE Open Journal of Signal Processing 的会议口头展示，补入经 DOI 核实的开放摘要，主会录取统计沿用原口径。3 个日程题名有截断、拼写或冠词差异，已核对完整作者名单。运行 `python scripts/sync_icip_2025_presentations.py` 可从公开资料重建。 [官方技术日程](https://cmsworkshops.com/ICIP2025/technical_program.php) · [新增展示详情](https://cmsworkshops.com/ICIP2025/view_paper.php?PaperNum=2974) · [期刊 DOI](https://doi.org/10.1109/OJSP.2025.3571679)

ICIP 2025 另收录 IEEE ICIPW 独立论文集的 131 篇文章。IEEE 在 Crossref 登记 138 条，剔除封面、目录和作者索引等 7 条资料。摘要按出版 DOI 和题名与 OpenAlex 逐篇核对。工作坊可在「奖项与展示」中筛选，主会录取统计沿用普通论文赛道口径。[IEEE 工作坊出版登记](https://api.crossref.org/works?filter=prefix%3A10.1109%2Ccontainer-title%3A2025+IEEE+International+Conference+on+Image+Processing+Workshops+%28ICIPW%29%2Ctype%3Aproceedings-article&rows=250)

ICIP 2026 的 HydroImaging 工作坊页面列出 12 项具名报告。会议逐日日程中的第 4355 和 4362 号报告与工作坊日程的编号和完整署名一致，题名存在拼写差异。现已各合并为一个条目，保留官方摘要、两版题名、两份日程入口及旧链接跳转。正式出版状态按逐篇出版记录核对。[HydroImaging 官方日程](https://hydroimaging.github.io/#schedule) · [第 4355 号报告](https://2026.ieeeicip.org/ieee-icip-2026-daily-program/#paper-4355) · [第 4362 号报告](https://2026.ieeeicip.org/ieee-icip-2026-daily-program/#paper-4362)

12 月 2 日从 ICIP 官方逐日日程新增 117 条卫星工作坊研究报告及摘要，按报告编号去重并保留正式公开署名。另为 19 条已有记录补入日程摘要，其中 16 条此前没有可读摘要。录取统计沿用常规与特别场次口径。运行 `python -m scripts.sync_icip_workshops` 可补入新日程记录，`python scripts/abstract_backfill.py --editions icip/2026 --sources programs` 可复查已有条目的摘要。[ICIP 官方逐日日程](https://2026.ieeeicip.org/ieee-icip-2026-daily-program/)

ICIP 2026 的 Satellite Workshop 筛选已覆盖站内全部 143 项工作坊报告。573 项 Poster、119 项 Oral、77 项 Spotlight、18 项 Top 3% 和 28 项期刊展示的标签直达官方日程。另两项期刊展示保留录取名单和正式出版链接。LBDL II 的 4332 号报告可打开作者公开的工作坊稿，按会议报告编号、题名和署名核对。 [ICIP 官方逐日日程](https://2026.ieeeicip.org/ieee-icip-2026-daily-program/) · [作者公开工作坊稿](https://zenodo.org/records/21336890)

12 月 1 日再补入三篇工作坊摘要。HydroImaging 的两篇按编号、题名和作者核对至固定版本的 arXiv 作者稿，时间分辨成像的第 4128 号报告补入 Heriot-Watt 大学知识库摘要。三份作者稿均标注 CC BY 4.0。HydroImaging 第 3956 号报告可另打开纽卡斯尔大学论文记录，摘要和全文仍待公开。 [HydroImaging 官方日程](https://hydroimaging.github.io/#schedule) · [野火检测作者稿](https://arxiv.org/abs/2606.10174v3) · [Hydro-Dataset 作者稿](https://arxiv.org/abs/2611.10992v1) · [Heriot-Watt 大学知识库](https://researchportal.hw.ac.uk/en/publications/generative-point-cloud-priors-for-deblurring-and-super-resolution/) · [纽卡斯尔大学论文记录](https://eprints.ncl.ac.uk/312762)

ICIP 2026 另有四项工作坊报告的公开摘要保存在作者或机构页面。列表和详情直接显示外部摘要入口，覆盖统计将这四条单列。没有出版 DOI 的条目按本地记录 ID、官方日程入口、题名和作者名单核对。 [Strathprints 两项报告](https://strathprints.strath.ac.uk/97419/) · [中央大学 IRIS Lab](https://irislab.cau.ac.kr/2026/06/27/workshop-icipw26.html) · [Xi Zhang 的论文目录](https://xzhang9308.github.io/publications/#zhu2026prunewithconfidence)

12 月 3 日从 ICIP 官方逐日日程补入 Coding for Machines 工作坊第 4337 号报告的摘要及场次入口。两份官方日程分别使用 Operation 和 Operations，按已核实的题名变体与九位作者关联到原记录。 [ICIP 第 4337 号报告](https://2026.ieeeicip.org/ieee-icip-2026-daily-program/#paper-4337)

ICIP 2026 一页摘要录取名单中的 TV 去噪参数选择报告补入 Hossein Javidnia 的相关 IEEE Signal Processing Letters 论文入口。期刊题名、作者和 DOI 按出版登记与作者仓库核对。会议报告的正式摘要仍待核实。[期刊论文](https://doi.org/10.1109/LSP.2026.3709728) · [作者代码说明](https://github.com/hosseinjavidnia/ra-mc-sure-denoising)

ICIP 2026 再补入 15 项口头报告，来自 X-ray and Electron Microscopy、Coding for Machines、Many Lenses, One World 和 Time-Resolved Computational Imaging 工作坊。15 项均有公开作者名单，2 项提供固定版本的 arXiv 摘要及链接。按工作坊颁奖公告核实 Coding for Machines 的最佳论文和亚军，各 1 篇。最佳论文的完整署名 Wei Tse Cheng、Ying Liu 已按获奖证书补齐。 另补入 Coding for Machines 日程中的 Conv2D 开销估算报告，署名按慕尼黑工大论文目录核对，两个来源的单复数题名均可搜索。根据波士顿大学的获奖公告补入 Time-Resolved Computational Imaging 的一项最佳论文，署名按公告列出，正式出版顺序待核实。工作坊报告单列，正式出版状态以 IEEE 逐篇记录为准。[显微成像议程](https://events.aimicroscopy.org/icip-2026/#:~:text=Program) · [Coding for Machines 议程与获奖证书](https://www.ieeecfm.org/#:~:text=Best%20Paper%20Winner) · [Many Lenses, One World 作者机构记录](https://irislab.cau.ac.kr/2026/06/27/workshop-icipw26.html) · [时间分辨成像议程](https://alumni.media.mit.edu/~ayush/ToF2026/#schedule) · [波士顿大学获奖公告](https://www.bu.edu/eng/2026/10/30/professor-vivek-goyal-wins-best-paper-award-for-quantile-sensing/)

12 月 3 日按逐篇 DOI 和题名复核了 ICIP 2026 的 16 条摘要。8 条改用与 IEEE Xplore 正式摘要一致的官方日程文本，其中 1 条修复了误收的致谢。覆盖文件记录了原文本的 SHA-256 和逐篇出版页。另将 *Towards Local Rate Control in Neural Video Compression* 的论文入口更新到明确标注 ICIPW 2026 的作者稿 v2，并补入该版本的 4 个作者关键词。站内摘要保留原有 CC BY 4.0 版本及其来源链接。 [修正后的官方摘要](https://2026.ieeeicip.org/ieee-icip-2026-daily-program/#paper-1612) · [IEEE Xplore 记录](https://ieeexplore.ieee.org/abstract/document/11630030) · [工作坊作者稿 v2](https://arxiv.org/abs/2601.14240v2)

ICIP 2026 的公开录取名单涵盖已完成终稿提交并移交 IEEE 版权的 649 篇常规及特别场次论文。整体录取数和总投稿数待核实。常规及特别场次标注 119 篇 Oral、515 篇 Poster、49 篇 Spotlight 和 18 篇 Top 3%。18 篇 Top 3% 同时标有 Spotlight，另有 15 篇的展示场次待核实。录取名单补入的 14 篇中，已有 2 篇提供经同题及作者核对的稿件摘要。SCONE 的摘要和三个关键词来自作者公开 PDF，代码入口也已收录。作者和录取状态沿用会议名单，展示场次与出版 DOI 仍待核实。[名单发布公告](https://2026.ieeeicip.org/2026/06/08/accepted-regular-and-special-session-papers-announced-ieee-icip-2026/) · [官方逐日日程](https://2026.ieeeicip.org/ieee-icip-2026-daily-program/) · [SCONE 作者仓库](https://github.com/azureecho111/SCONE)

ICIP 2026 的最佳学生论文和最佳产业论文各核实 1 篇，另有 2 篇最佳产业论文奖入围。按大会公告及作者或机构资料对应 IEEE 正式出版记录，标签可打开逐篇来源。首页显示公开录取名单的 649 篇，详情列出参会机构 KDDI 报告的约 650 篇录取、论文作者 Wataru Ikeda 披露的 38.6% 录取率。作者未列统计范围或分母，大会精确录取数和总投稿数待核实。[大会获奖公告的公开转发](https://fr.linkedin.com/in/prashant-ghimire-8579b6188) · [产业奖获奖作者](https://sf219.github.io/) · [KDDI 参会报告](https://www.kddi-research.jp/topics/2026/091801.html) · [论文作者主页](https://wataru823.github.io/showcase-en.html#:~:text=Acceptance%2038.6%25) · [三菱电机作者公告](https://vincentcorlay1.wordpress.com/)

最佳论文和最佳在研论文的标签分别直达获奖团队所在机构及颁奖赞助方的公告。EMFA-KD 的 ICIP 录取记录补入作者公开的方法介绍。相同题名与署名也出现在 ACCV 2026 暂定日程，两个记录各自保留官方来源。ICIP 记录的摘要、场次与出版 DOI 仍待核实。[IIT Bombay 获奖公告](https://www.minds.iitb.ac.in/news-details/best-paper-award-at-ieee-icip-2026) · [最佳在研论文颁奖方](https://visy.fi/news/visy-at-icip-2026-a-week-for-the-global-imaging-community-in-tampere/) · [作者方法介绍](https://www.linkedin.com/posts/dr-deepak-ranjan-nayak-3a62a53b_vaprlab-mnitjaipur-deeplearning-activity-7455991469687033857-h-gw) · [ACCV 日程](https://accv2026.org/conference-program/#:~:text=P1%2D111)

12 月 3 日逐条复核，ICIP 2026 的本地 635 个主会出版 DOI 与 IEEE 在 Crossref 登记的论文集一致。IEEE SPS 会后报道未公布总投稿数。公开录取名单中仍有 14 篇未关联该论文集的 DOI。 12 月 1 日在作者目录中核对到 Text-Centric Dual-Layer Attention 的题名、全体作者和会议年份，详情补入该目录入口。作者页的 PDF 按钮尚无链接，暂缺摘要。 [作者目录](https://huichen3313.github.io/)[IEEE 论文集登记记录](https://api.crossref.org/works?filter=prefix%3A10.1109%2Ccontainer-title%3A2026+IEEE+International+Conference+on+Image+Processing+%28ICIP%29%2Ctype%3Aproceedings-article&rows=1000&select=DOI%2Ctitle)

ICASSP 2025／2026 和 ICIP 2025 的 17 个获奖标签按正式题名和公开署名关联至大会公布的逐篇条目。ICIP 2026 的两篇仅见于期刊展示录取名单的论文可从标签打开对应名单条目，展示时段待核实。 [ICASSP 2025 获奖公告](https://www.linkedin.com/posts/ieeeicassp_congratulations-to-the-icassp-2025-best-activity-7316447897581936641-__1T) · [ICASSP 2026 获奖公告](https://www.linkedin.com/posts/ieeeicassp_ieee-ieeesps-icassp2026-activity-7459581262651969536-IhVb) · [ICIP 2025 获奖公告](https://www.linkedin.com/posts/ieeeicip_congratulations-to-the-icip-2025-best-activity-7374146976449335297-6hXz) · [ICIP 2026 期刊展示名单](https://2026.ieeeicip.org/list-of-accepted-one-page-abstracts-and-journal-papers/)

ICIP 2026 的 Show & Tell 最佳演示（4518）和两项入围（4513、4526）已按奖项赞助方公告与官方日程核对。4518 和 4513 补入演示记录，署名取官方日程中相互关联的同题报告。4526 沿用关联海报 4380 的书签。演示标签区分获奖和入围，两条新增演示单独统计。[官方日程](https://2026.ieeeicip.org/ieee-icip-2026-daily-program/) · [奖项赞助方公告](https://kr.linkedin.com/company/merl#:~:text=Best%20Show%20%26%20Tell%20Demo%20Award)

「Show & Tell」可筛选全部 30 项官方演示。按日程链接关联到已有论文，标签可打开对应演示场次。「Grand Challenge」收录 17 项含题名、作者和摘要的报告，其中 Urban Elements ReID 6 项、XLPSR 5 项、ClearSAR 4 项、JPEG Trust Watermarking Benchmark 2 项。报告和演示按日程入库，常规及特别场次的录取统计沿用原口径。[ICIP 官方日程](https://2026.ieeeicip.org/ieee-icip-2026-daily-program/) · [挑战赛](https://2026.ieeeicip.org/grand-challenges/)

「Challenge Winner」可筛选已核实的三项第一名。KETI 的 JPEG Trust Watermarking 报告（4004）和 DENSO IT Lab 团队的 Urban Elements ReID 报告（4060）按参赛机构公告与官方日程核对。ClearSAR Track 1 的 AIC-IBH 报告（4313）按 ESA Φ-lab Challenges 公告和作者说明核对。ClearSAR 第二名（3976）按巴利阿里群岛大学公告中的题名及作者核对。第三名 Capybara 对应 Quan Cap 的 4116 号报告。官方榜单与报告摘要均列 0.5119 mAP，逐篇标签可打开第三名所在榜单。 [ESA 官方榜单](https://platform-challenges.philab.esa.int/clear-sar/leaderboard) · [4116 号官方日程](https://2026.ieeeicip.org/ieee-icip-2026-daily-program/#paper-4116)[KETI 获奖公告](https://keti.re.kr/dept/press.php?at=view&idx=148358) · [DENSO IT Lab 获奖公告](https://d-itlab.co.jp/en/news/#:~:text=Urban%20Elements%20ReID%20Challenge%202026) · [ESA Φ-lab Challenges 公告的公开转发](https://it.linkedin.com/in/elena-chiricallo#:~:text=AIC-IBH%20from%20Egypt) · [ClearSAR 冠军作者说明的公开转发](https://eg.linkedin.com/in/seifeldin-elkerdany-6b0520296#:~:text=AIC-IBH%20from%20the%20Applied%20Innovation%20Center) · [ClearSAR 亚军参赛机构公告](https://diari.uib.es/w/un-investigador-de-la-uib-obte-el-segon-lloc-en-un-repte-de-l-esa-sobre-intel-ligencia-artificial-i-observacio-de-la-terra-1?p_l_back_url=%2Fhemeroteca%3Fcategory%3D42701732%26category%3D42701736%26category%3D42701740%26category%3D77588678%26delta%3D20&p_l_back_url_title=Hemeroteca)

ICIP 2026 另收录 30 篇期刊论文展示和 62 条一页摘要。其中 28 篇期刊论文在日程中标为 Spotlight，58 条一页摘要排入 Poster，重复的 Show & Tell 展示合并到原记录。这两类单独标注，常规及特别场次录取名单仍按 649 篇展示。[官方名单](https://2026.ieeeicip.org/list-of-accepted-one-page-abstracts-and-journal-papers/) · [官方逐日日程](https://2026.ieeeicip.org/ieee-icip-2026-daily-program/)

ICIP 2026 的 30 篇期刊展示均已关联出版 DOI。其中 28 篇按官方日程的 IEEE Xplore 文章编号及题名核对出版登记，4 篇从同 DOI 的站内期刊记录补入已核实的 arXiv 入口。详情可分别打开期刊论文和会议日程。[官方逐日日程](https://2026.ieeeicip.org/ieee-icip-2026-daily-program/) · [IEEE 出版登记示例](https://api.crossref.org/works/10.1109/tip.2026.3653202)

截至 2026-11-28，635 篇已关联出版 DOI 的常规及特别场次论文均有站内摘要。另 14 篇按录取名单收录，其中 1 篇有单独标注的作者预印本摘要。62 条一页摘要中有 58 条提供站内正文，30 篇期刊展示均有摘要。剩余 17 条的标题和署名可在官方名单核对，完整会议资料由 IEEE 通过 Guidebook 向已注册参会者提供。[作者预印本](https://arxiv.org/abs/2608.17662v1) · [完整会议资料公告](https://2026.ieeeicip.org/2026/09/23/full-icip-2026-program-with-pdfs-available-via-guidebook-ieee-icip-2026/)

ACM Multimedia 2025、2026 的获奖论文可在「奖项与展示」中筛选。Best Paper、Outstanding Paper 等标签依据各届官网公布的奖项，按论文题名及作者核对。2025 年的 23 个获奖标签均链接到官网对应条目，其中最佳论文公告的 Afordance 拼写按正式出版题名及完整署名核对。[2025 获奖名单](https://acmmm2025.org/awards/) · [2026 获奖名单](https://2026.acmmm.org/site/awards.html)

按 ACM 正式题名、出版 DOI 和全体署名核对 ACM Multimedia 2025 的 SeqVLM 与固定作者稿，修正摘要中被误识别为邮件地址的 Acc@0.25，并补入 arXiv 入口。 [ACM 正式记录](https://doi.org/10.1145/3746027.3754985) · [作者稿](https://arxiv.org/abs/2508.20758v1)

按 ACM 出版方登记的原始标题标记，修复 2025 年 24 篇、2026 年 25 篇论文的上下标与断行，例如 BLM₁、AR²O Painter。旧题名和普通数字写法仍可搜索。ICASSP 2026 的 SEAF 按官方日程将作者更正为 Peizhuang Cong，原 DOI 保持有效。 [BLM₁ 出版登记](https://api.crossref.org/works/10.1145/3767308.3836215) · [AR²O Painter 出版登记](https://api.crossref.org/works/10.1145/3746027.3756143) · [ICASSP 官方署名](https://www.cmsworkshops.com/ICASSP2026/view_paper.php?PaperNum=12708&bare=1)

ACM Multimedia 2026 的 17 个 Best Paper、75 个 Outstanding Paper 和 1 个 Best Open Source Software 标签可定位到官方获奖表的对应论文。逐篇核对题名和完整署名，姓名倒序或省略中间名的条目按名单复核。[ACM Multimedia 2026 获奖表](https://2026.acmmm.org/site/awards.html)

ACM Multimedia 2026 可筛选全部 1,779 项有编号的海报与 174 项口头报告，标签直达官方场次。海报含主赛道 1,703 项、数据集赛道 50 项、BNI 25 项和复现赛道 1 项。同一篇论文有两种展示时同时显示。优先按题名和完整署名关联，题名或署名不同的条目以官方日程摘要和出版摘要复核。两条日程只列题名的海报按正式论文集中的唯一同题记录关联。可运行 `python scripts/sync_acmmm_2026_presentations.py --refresh` 更新。 [官方技术日程](https://2026.acmmm.org/site/technical-programme.html) · [正式节目册](https://2026.acmmm.org/site/ACMMM2026_Full_Programme.pdf)

NTIRE 2025 的 Oral 筛选收录 14 项具名报告，其中 *Efficient Video Quality Enhancement via Look-up Tables* 和 *SPAN-F* 的题名、报告者和时间来自官方日程，出版状态待核实。两项只计入展示，详情可打开组委会赛报中的 Maqic 和 XiaomiMM 方案。SPAN-F 的署名按日程和赛报附录更正为 Pan Pan。 SPAN-F 另链接作者仓库的口头报告记录，视频会议增强报告链接组委会颁发给两位报告者的挑战赛荣誉提名证书。ReSyn 海报链接列出完整作者的项目页，可从该页打开代码。 [作者仓库](https://github.com/hongyuanyu/SPAN#readme) · [官方证书](https://www.cvlai.net/ntire/2025/NTIRE2025awards_certificates.pdf#page=35) · [ReSyn 项目页](https://yuzhend.github.io/ReSyn.github.io/)[NTIRE 2025 官方日程](https://cvlai.net/ntire/2025/#schedule) · [XiaomiMM 公开名单](https://arxiv.org/html/2504.10686#A1.SSx3)

NTIRE 2025、NTIRE 2026、AIM 2025 的 80、89、42 个口头报告与海报标签可定位到主办方日程的对应条目。同一篇论文同时有报告和海报时，两个标签分别定位。日程使用简称或挑战题名的条目以论文题名、报告主题和可辨认的编号核对。[NTIRE 2025](https://cvlai.net/ntire/2025/#schedule) · [NTIRE 2026](https://cvlai.net/ntire/2026/#schedule) · [AIM 2025](https://www.cvlai.net/aim/2025/#schedule)

NTIRE 2025 补入三个挑战赛标签。按官方赛报排行榜和团队附录，DSCLoRA、SPAN-F 分别获高效超分挑战综合排名第一和第二；按证书及口头报告日程，*Efficient Video Quality Enhancement via Look-up Tables* 的团队获视频会议质量增强挑战荣誉提名。 [综合排名](https://openaccess.thecvf.com/content/CVPR2025W/NTIRE/papers/Ren_The_Tenth_NTIRE_2025_Efficient_Super-Resolution_Challenge_Report_CVPRW_2025_paper.pdf#page=5) · [团队附录](https://openaccess.thecvf.com/content/CVPR2025W/NTIRE/papers/Ren_The_Tenth_NTIRE_2025_Efficient_Super-Resolution_Challenge_Report_CVPRW_2025_paper.pdf#page=39) · [荣誉提名证书](https://www.cvlai.net/ntire/2025/NTIRE2025awards_certificates.pdf#page=35)

NTIRE 2026 可在「奖项与展示」筛选 13 篇现场口头挑战报告和 76 项海报。海报中 69 篇有 CVF 正式论文，另 7 项已核实海报场次，出版信息待确认。海报 203-2 和 268-2 分别按正式赛报中的 PairRPN-Judge 与 YuFans 方案及队员名单补齐作者。[官方日程](https://cvlai.net/ntire/2026/#schedule) · [CVF 论文集](https://openaccess.thecvf.com/CVPR2026_workshops/NTIRE) · [逐篇证据](library/paper-links/ntire-2026.json)
海报 201-1、259-2 和 260-1 的署名按 CVF 官方赛报及补充材料的 INTSIG、AIT 和 FengFans 队伍名单核对，共补齐 3 条记录。海报 202-2 的正式署名仍待核实。

NTIRE 2026 的 195-2、203-2、260-1、268-2 海报可打开正式挑战报告中的对应团队章节。按官方日程编号、队员名单和方法核对，各海报的独立摘要及出版状态仍待核实。 [散景渲染赛报](https://arxiv.org/html/2605.05510v1#S7.SS3) · [红外超分辨率赛报](https://arxiv.org/html/2604.21312v1#S4.SS3)

NTIRE 2026 的奖项筛选新增 20 条论文或海报记录上的 22 项挑战赛获奖标签。按组委会证书的具体赛道及获奖人，与 CVF 正式论文或主办方赛报核对。WaveletSR 在两个赛道分别获第一、第三，保留两个标签。海报和单篇阅读页的奖项标签直接链接对应证书页。[组委会证书](https://cvlai.net/ntire/2026/NTIRE2026awards_certificates.pdf)

海报 195-2 的详情已链接 CVF 官方挑战报告第 7.3 节。报告的参考文献 [85] 列出海报原题和两位作者，站内仍保留官方海报日程作为原始记录。[官方挑战报告](https://openaccess.thecvf.com/content/CVPR2026W/NTIRE/papers/Seizinger_The_First_Controllable_Bokeh_Rendering_Challenge_at_NTIRE_2026_CVPRW_2026_paper.pdf#page=6)

复核 NTIRE 2026 赛报第 4.4 节，将海报 268-2 的链接标签更正为 YuFans。ICASSP 2026 第 18819 号卫星工作坊报告另提供同一团队的 EUSIPCO 2025 相关论文入口，报告摘要仍待公开。 [NTIRE 赛报第 4.4 节](https://arxiv.org/html/2604.10532v1#S4.SS4) · [ICASSP 官方场次](https://cmsworkshops.com/ICASSP2026/view_session.php?SessionID=1540) · [EUSIPCO 正式论文](https://eurasip.org/Proceedings/Eusipco/Eusipco2025/pdfs/0001273.pdf#page=1)

AIM 2025 的 CVF 论文集收录 23 篇，均列入官方海报日程，其中 19 篇有展板号、11 篇同时有口头报告。另收录 AIM 50、51、54、56 四项与 Mobile AI 联合的挑战报告。四项均有官方口头报告和海报场次，站内展示日程所列姓名。AIM 50 与 AIM 54 在站内展示同一挑战的正式报告摘要。两篇报告发布于 CVPR 2025 Mobile AI Workshop，详情链接到 CVF 可查看正式题名和完整署名。AIM 51 与 AIM 56 的正式出版及摘要待核实。 12 月 1 日核对，Mobile AI 2025 官网所链的移动端去噪与扩散赛页面均已显示 2026 年，本站保留 AIM 2025 日程的原记录。 [Mobile AI 2025 挑战目录](https://ai-benchmark.com/workshops/mai/2025/)海报 AIM 15 的旧题名 *Self-Controlled Diffusion for Denoising in Scientific Imaging* 可搜索到正式发表的 DIFFRACT，论文详情也提供 arXiv 入口。[官方日程](https://cvlai.net/aim/2025/#schedule) · [CVF 论文集](https://openaccess.thecvf.com/ICCV2025_workshops/AIM) · [arXiv 版本记录](https://arxiv.org/abs/2504.16951)

AIM 51 补入 2025 年的官方去噪挑战入口，保留 ICCV 2025 AIM 工作坊日程。正式报告摘要仍待核实。[2025 年比赛平台](https://codalab.lisn.upsaclay.fr/competitions/21559)

AIM 56 的详情已链接 Mobile AI 2025 官方挑战目录中的 Efficient Stable Diffusion。NTIRE 2026 海报 202-2 的详情已链接主办方公开的同主题挑战。两处链接提供赛事资料，报告与海报的独立摘要仍待核实。 [Mobile AI 2025 官方目录](https://ai-benchmark.com/workshops/mai/2025/#:~:text=Efficient%20Stable%20Diffusion) · [NTIRE 官方比赛页面](https://www.codabench.org/competitions/13105/)

AIM 2025 的逆色调映射第 1 名和高帧率去模糊第 1 赛道第 3 名，已按组委会证书上的参赛者与 CVF 论文记载的方案和成绩核对。奖项标签直达证书页。另补入 BITM、LMLT 的作者代码，以及 ReBaIR、DIFFRACT 的作者机构项目页。[逆色调映射证书](https://cvlai.net/aim/2025/AIM2025awards_certificates.pdf#page=27) · [高帧率去模糊证书](https://cvlai.net/aim/2025/AIM2025awards_certificates.pdf#page=18)

ACM Multimedia 的 PDF 入口使用出版方在 Crossref 登记的正式版本链接，按 DOI 逐篇关联。`--apply-local` 也会从此前缓存的 Crossref 响应补入已核实的 PDF 链接。[ACM Digital Library 开放获取说明](https://libraries.acm.org/binaries/content/assets/libraries/acmo/tbi-an-acm-digital-library-flyer-a4-mar25.pdf)

ACM Multimedia 2026 有 77 篇缺少直达出版 PDF 的论文提供 arXiv 入口。先按出版 DOI 查找候选，再逐篇核对 arXiv 的题名及完整署名。论文详情保留 ACM 出版 DOI，作者稿版本及匹配依据存于 `library/paper-links/acmmm-2026.json`。[arXiv 关联示例](https://arxiv.org/abs/2608.05967v1)

12 月 3 日检查 ACM Multimedia 2026 的 55 篇日程收录论文，为其中 13 篇补入官方日程摘要中列出的代码或项目入口，另补入 GVE 的作者项目页。每条保存场次及原始日程校验值。6 篇论文的固定版 arXiv 作者稿已按官方日程的题名和完整署名核对。后续 Crossref 补登正式论文时，题名和完整署名都一致的记录沿用原有 ID，保留已读、待读和书签。 [官方日程](https://2026.acmmm.org/site/technical-programme.html) · [GVE 作者项目](https://gzn00417.github.io/GVE/) · [固定版作者稿](https://arxiv.org/abs/2510.27571v1)

同日再为 ACM Multimedia 2026 的六篇日程论文补入可读资料。S3Geo 的固定版 arXiv 按题名及完整署名核对。TranSpace 可从作者项目页打开论文稿与补充材料，Vidformer 可查看作者实验室的项目文档，OGPO 和 Garment Inertial Denoiser 可打开作者代码，MotifArchive 可查看作者所在实验室的研究介绍。TranSpace 和 Vidformer 的作者页面给出了 DOI，Crossref 尚未查到对应登记。 [S3Geo 作者稿](https://arxiv.org/abs/2610.11608v1) · [TranSpace 作者项目](https://codeshim.github.io/transpace/) · [Vidformer 作者文档](https://ixlab.github.io/vidformer/docs/) · [MotifArchive 实验室报道](https://ipiu.xidian.edu.cn/info/1097/3427.htm#:~:text=MotifArchive)

IJCV 和 ECCV 2026 优先使用 Springer 论文页展示的 Keywords 列表。IJCV 按发表 DOI 关联。ECCV 按官方出版目录、论文标题和第一作者核对章节。首位作者的姓名或排序有差异时，还需核对摘要和两份名单中的同一位作者。ECCV 章节缺少关键词时，可运行 `python scripts/collect_eccv_keywords.py`，从会议官网关联的公开 PDF 检查题名、第一作者和明确标注的 Keywords，再用 `python scripts/sync_library.py --apply-local --venues eccv --years 2026` 合入快照。逐篇来源保存在 `keywords_source` 或 `keywords_url`。词云仍可从标题和摘要为其余论文提取主题。

已保存逐篇关键词来源的记录，在展开详情和单篇阅读页提供「关键词来源」链接。链接指向核对过的出版方页面或作者稿。

IEEE Xplore 的关键词补查按出版 DOI、文章编号和题名核对，只收录页面中标为 Author Keywords 的字段。运行 `python -m scripts.collect_ieee_keywords --editions tcsvt/2026 tpami/2026 icassp/2026 --limit 35` 可分批补查。`--limit` 限制每届的新增请求数，已保存的响应可直接复用。采集后运行对应届次的 `sync_library.py --apply-local` 和 `build_library.py` 更新网页。[IEEE 关键词字段说明](https://xplorestaging.ieee.org/Xplorehelp/ieee-xplore-training/working-with-documents)

若 IEEE 的题名与已收录题名不同，采集器在核对同一 DOI、文章编号和完整署名顺序后，会保留 IEEE 题名作为搜索别名。别名和原始页面的 SHA-256 存入届次的 `program-titles.jsonl`。网页沿用原有显示题名。

12 月 3 日从 IEEE Xplore 为 TCSVT 2026 的 44 篇、TPAMI 2026 的 36 篇及 ICASSP 2026 的 36 篇补入作者关键词，共 116 篇。各条保存 DOI、文章编号、关键词页面与原始响应 SHA-256。三个年份页现有 44、59、66 篇带来源的关键词。 [IEEE Xplore 关键词示例](https://ieeexplore.ieee.org/abstract/document/11187310/keywords)

CVPR 2025 主会和 CVPR 2026 Findings 分两批核对，累计分别补入 71 篇和 82 篇作者关键词。第二批分别新增 46 篇和 53 篇。关键词已加入搜索和词云。 [CVPR 2025 IEEE 关键词示例](https://ieeexplore.ieee.org/abstract/document/11092762/keywords) · [CVPR 2026 Findings IEEE 关键词示例](https://ieeexplore.ieee.org/abstract/document/11697898/keywords)

12 月 3 日再从 IEEE Xplore 核实 CVPR 2025 主会 32 篇、CVPR 2026 Findings 38 篇及 ICCV 2025 的 28 篇论文（主会 26 篇、Findings 2 篇）的作者关键词。三届分别累计收录 103、120 和 28 篇，新增词均可在 Keywords 搜索和主题词云中使用。 [CVPR 2025 示例](https://ieeexplore.ieee.org/abstract/document/11092413/keywords) · [CVPR 2026 Findings 示例](https://ieeexplore.ieee.org/abstract/document/11697661/keywords) · [ICCV 2025 示例](https://ieeexplore.ieee.org/abstract/document/11444012/keywords)

下一批补入 CVPR 2025 主会 37 篇、CVPR 2026 Findings 35 篇及 ICCV 2025 的 40 篇论文（主会 39 篇、Findings 1 篇）的作者关键词，累计分别为 140、155 和 68 篇。ICCV 另有 4 篇的 IEEE 题名经 DOI、出版记录和完整署名核对后加入搜索别名，其中 2 篇凭此关联补入原始关键词。 [CVPR 2025 示例](https://ieeexplore.ieee.org/abstract/document/11094308/keywords) · [CVPR 2026 Findings 示例](https://ieeexplore.ieee.org/abstract/document/11697796/keywords) · [ICCV 题名核对记录](library/iccv/2025/program-titles.jsonl)

12 月 3 日继续补入 CVPR 2025 主会 30 篇、CVPR 2026 Findings 37 篇、ICCV 2025 主会 36 篇，并首次补入 WACV 2025 主会 40 篇。四届的原始关键词覆盖数分别增至 170、192、104 和 40 篇。 [CVPR 2025 示例](https://ieeexplore.ieee.org/abstract/document/11092406/keywords) · [ICCV 2025 示例](https://ieeexplore.ieee.org/abstract/document/11443310/keywords) · [WACV 2025 示例](https://ieeexplore.ieee.org/abstract/document/10943980/keywords)

同日从 PubMed 的公开记录核对 DOI 和题名，为 Pattern Recognition 2025／2026 补入 3／11 篇、TCI 2025／2026 补入 4／8 篇、TCSVT 2026 补入 1 篇、TMM 2026 补入 2 篇作者关键词。逐篇保存 PMID、出版 DOI、PubMed 原文链接和批次响应 SHA-256。 [PubMed 关键词说明](https://pubmed.ncbi.nlm.nih.gov/help/#other-term-ot) · [TCI 示例](https://pubmed.ncbi.nlm.nih.gov/43022688/) · [Pattern Recognition 示例](https://pubmed.ncbi.nlm.nih.gov/42893336/)

另一批 IEEE 补入 CVPR 2025 主会 37 篇、CVPR 2026 Findings 40 篇、ICCV 2025 的 40 篇及 WACV 2026 主会 45 篇，覆盖数分别为 207、232、144 和 45 篇。ICCV 两篇的 IEEE 题名在核对文章编号、DOI 和完整署名后成为可搜索的别名。[ICCV 题名核对记录](library/iccv/2025/program-titles.jsonl)

12 月 3 日再从 IEEE Xplore 补入 150 篇论文的作者关键词，分别来自 CVPR 2025 主会 33 篇、CVPR 2026 Findings 36 篇、ICCV 2025 主会 42 篇和 WACV 2025 主会 39 篇。ICCV 与 WACV 各新增一个经 DOI、文章编号和完整署名核对的可搜索题名。 [CVPR Findings 词条示例](https://ieeexplore.ieee.org/abstract/document/11698322/keywords) · [WACV 词条示例](https://ieeexplore.ieee.org/abstract/document/10943501/keywords)

同日再补入 CVPR 2025 主会 68 篇、CVPR 2026 Findings 68 篇、ICCV 2025 主会 66 篇和 WACV 2026 主会 66 篇的作者关键词。IEEE 将多项作者词用分号合成一项时，采集器逐词展开。用 `--limit 0` 重读已有页面，补回当中 10 篇此前遗漏的词组。 [CVPR 作者词示例](https://ieeexplore.ieee.org/abstract/document/11094819/keywords) · [ICCV 作者词示例](https://ieeexplore.ieee.org/abstract/document/11443324/keywords)

ICASSP 和 ICIP 的受邀期刊展示可用 `python -m scripts.collect_ieee_keywords --journal-presentations --editions icassp/2026 icip/2025 icip/2026 --limit 20` 补查作者关键词。有 IEEE 论文页时直接使用其文章编号，只有 DOI 时按 Crossref 出版登记核对题名及 IEEE 入口。12 月 3 日复核了 201 条展示记录，按正式出版署名补全 ICASSP 2026 的 9 条和 ICIP 2026 的 13 条作者名单。另把两篇已核实作者稿的关键词关联至其 TIP 和 TCI 原始发表记录。 [TIP 正式出版记录](https://doi.org/10.1109/TIP.2026.3653202) · [TCI 正式出版记录](https://doi.org/10.1109/TCI.2026.3673616)

同日从 IEEE Xplore 为 TMM 2026 补入 80 篇论文的作者关键词，连同已有的 PubMed 记录共覆盖 82 篇。ICASSP 2025 首批核实 77 篇作者关键词。

12 月 4 日复核已有的 IEEE 出版页面存档，补入 TIP 2025 的 8 篇、TIP 2026 的 3 篇、TCI 2026 的 1 篇和 TMM 2026 的 3 篇作者关键词。逐篇核对 DOI、文章编号、题名与原始响应，独立恢复备份后确认库内已有 101,532 篇带关键词的记录。 [TIP 作者关键词示例](https://ieeexplore.ieee.org/abstract/document/11008823/keywords)

另外补入 CVPR 2025 主会 54 篇及 ICCV 2025 主会 61 篇的作者关键词。ICIP 2025、ICIP 2026 与 ICASSP 2026 各有 20 条期刊展示补入 IEEE 作者关键词，ICASSP 2026 的另外 4 条来自 Springer 和 Elsevier 的正式论文页。期刊展示的 DOI 批次保留固定次序，继续补录时可复用已核实的 Crossref 响应。 [Springer 词条示例](https://link.springer.com/article/10.1186/s13636-025-00414-5#keywords) · [Elsevier 词条示例](https://www.sciencedirect.com/science/article/pii/S0165168425005365)

12 月 3 日再从 IEEE Xplore 核实 CVPR 2025 主会 141 篇和 CVPR 2026 Findings 148 篇论文的作者关键词，两届分别累计 503 篇和 484 篇。每条关键词均核对出版 DOI、IEEE 文章编号和题名。 [CVPR 2026 Findings 示例](https://ieeexplore.ieee.org/abstract/document/11698261/keywords)

同批核实 ICCV 2025 主会 133 篇作者关键词，该届累计 446 篇。 [ICCV 2025 关键词示例](https://ieeexplore.ieee.org/abstract/document/11444949/keywords)

随后为 CVPR 2025 主会再核实 172 篇作者关键词，该届累计 675 篇。 [IEEE Xplore 关键词示例](https://ieeexplore.ieee.org/abstract/document/11092385/keywords)

从 IEEE Xplore 再核实 CVPR 2025 主会 245 篇作者关键词，该届累计 920 篇。逐条核对 IEEE 文章编号、出版 DOI、原始关键词以及站内搜索索引。 [IEEE Xplore 关键词示例](https://ieeexplore.ieee.org/abstract/document/11092817/keywords)

12 月 4 日再从 IEEE Xplore 补入 CVPR 2025 主会 331 篇原始关键词，累计 1,251 篇。逐条核对出版 DOI、文章编号、来源校验值和网站展示。重新恢复了论文备份中的 218 个文件，其中 100,941 篇有原始关键词。 [EventSplat 的 IEEE 关键词](https://ieeexplore.ieee.org/abstract/document/11094323/keywords)

同日再核实 CVPR 2025 主会 326 篇作者关键词，累计 1,577 篇。新增记录逐条与 IEEE 原始响应核对，已用于关键词检索和主题词云。 [IEEE 作者关键词示例](https://ieeexplore.ieee.org/abstract/document/11095014/keywords)

12 月 4 日核对完 CVPR 2025 主会的 2,871 篇 IEEE 出版记录。最后一批新增 424 篇作者关键词，累计 2,001 篇。逐篇核对论文题名、DOI、IEEE 文章编号和关键词原文。其余 870 篇的出版元数据没有作者关键词，词云从题名和摘要提取主题。 [VideoGigaGAN 作者关键词](https://ieeexplore.ieee.org/abstract/document/11092792/keywords) · [DarkIR 作者关键词](https://ieeexplore.ieee.org/abstract/document/11093119/keywords)

CVPR 2026 Findings 再核实 184 篇作者关键词，该赛道 941 篇论文中已有 668 篇附作者关键词。CVPR 2026 主会的词云继续从题名和摘要提取主题。 [IEEE Xplore 关键词示例](https://ieeexplore.ieee.org/abstract/document/11698263/keywords)

ICCV 2025 主会再核实 184 篇作者关键词，该届累计 630 篇。CoTracker3 和 FinMMR 的 IEEE 题名与完整署名、出版 DOI、CVF 论文入口逐项核对，两个出版题名也可搜索。 [IEEE Xplore 关键词示例](https://ieeexplore.ieee.org/abstract/document/11444747/keywords) · [CoTracker3 出版记录](https://doi.org/10.1109/iccv51701.2025.00568) · [FinMMR 出版记录](https://doi.org/10.1109/iccv51701.2025.00311)

再从 IEEE Xplore 核实 ICCV 2025 的 243 篇作者关键词，该届累计 873 篇。按论文 DOI、文章编号和完整署名核实 7 个 IEEE 题名变体，均可与原 CVF 题名分别检索到同一论文。 [Beyond the Frame 出版登记](https://doi.org/10.1109/iccv51701.2025.01330) · [Urban Scene Rendering 出版登记](https://doi.org/10.1109/iccv51701.2025.02698)

12 月 4 日再补入 ICCV 2025 的 322 篇原始关键词和 4 个出版题名变体，累计 1,195 篇有原始关键词。四个新题名在原会议题名旁保留为可搜索变体。另核对了两个 IEEE 元数据题名有误的记录，出版页未提供作者关键词。论文备份的 218 个文件已独立恢复检查，其中 101,264 篇有关键词。 [去雾论文的 IEEE 关键词](https://ieeexplore.ieee.org/abstract/document/11444816/keywords) · [BézierGS 的 IEEE 关键词](https://ieeexplore.ieee.org/abstract/document/11445334/keywords)

同日再核实 ICCV 2025 的 330 篇作者关键词及 5 个 IEEE 出版题名变体，累计 1,525 篇有作者关键词。新增关键词可用于检索和词云，两种题名均可搜索。独立恢复论文备份的 218 个文件后，核对到 156,249 条论文，其中 102,188 条带关键词。 [AutoOcc 作者关键词](https://ieeexplore.ieee.org/abstract/document/11445202/keywords) · [SceneMI 出版题名](https://ieeexplore.ieee.org/document/11444917)

12 月 4 日核完 ICCV 2025 本地可定位到 IEEE 文章编号的 2,732 条出版记录。最后一批补入 392 篇作者关键词及 5 个可搜索的出版题名变体，累计 1,917 篇有原始关键词。另有 815 篇的 IEEE 记录未列作者关键词，1 篇仅见于历史镜像的记录未关联 IEEE 文章编号。新增关键词逐条核对 DOI、IEEE 文章编号、题名与来源校验值。[SCFlow 作者关键词](https://ieeexplore.ieee.org/abstract/document/11445899/keywords) · [Unified Visual Generation 出版登记](https://doi.org/10.1109/iccv51701.2025.01806)

独立恢复本轮备份的 218 个文件后，核对到 156,249 条论文，其中 103,006 条带原始关键词。

12 月 4 日核对首批 500 篇 TPAMI 2025 的 IEEE 出版页面，补入 497 篇作者关键词及 4 个可搜索的出版题名变体。另有 3 篇的页面未列作者关键词，278 篇待查。新增记录逐条核对 DOI、IEEE 文章编号、题名和原始关键词。[NVDS+ 出版页](https://doi.org/10.1109/tpami.2024.3476387) · [Laser 作者关键词](https://ieeexplore.ieee.org/abstract/document/10857592/keywords)

同日核对 TPAMI 2026 首批 500 个 IEEE 页面请求，核实 497 篇作者关键词，该届累计 560 篇。另有 2 篇的页面未列作者关键词。待查的 805 篇含 1 篇此次返回 HTTP 502 的记录。一条 IEEE 题名变体已作为搜索别名保存。新增词条逐篇核对 DOI、IEEE 文章编号、题名和来源 SHA-256。[HAT 作者关键词](https://ieeexplore.ieee.org/abstract/document/11224443/keywords) · [RAW 视频复原作者关键词](https://ieeexplore.ieee.org/abstract/document/11661575/keywords)

12 月 4 日完成 TPAMI 2025 本地 778 条出版记录的逐篇核对。最后 278 次请求补入 277 篇作者关键词。该届共 774 篇有作者关键词，4 篇的出版页面未列作者关键词。按论文 DOI、署名和作者仓库核对后，恢复 Gauging-δ 题名中缺失的 δ，保留已索引的旧写法。[Burst Image Restoration and Enhancement 作者关键词](https://ieeexplore.ieee.org/abstract/document/10409532/keywords) · [MB-TaylorFormer V2 作者关键词](https://ieeexplore.ieee.org/abstract/document/10962317/keywords) · [Gauging-δ 作者仓库](https://github.com/design-zeng/Gauging-delta)

12 月 4 日从 IEEE Xplore 再核实 TPAMI 2026 的 664 篇和 TCI 2025 的 14 篇作者关键词。两届分别累计 1,224 篇和 18 篇带作者关键词。TPAMI 本批已复核 667 个出版页面，有 3 篇的页面未提供作者关键词，另外 140 个页面待查；TCI 2025 另有 110 个待查。两批均因响应传输中断提前结束，后续采集可从现有缓存续跑。公开元数据下载遇到响应截断时会在原连接方式上重试一次，只写入完整响应。 [IEEE 作者关键词示例](https://ieeexplore.ieee.org/abstract/document/11774959/keywords)

12 月 4 日完成 TPAMI 2026 当前 1,367 条出版记录的作者关键词核对，补入 140 条，累计 1,364 条。其余三条（两则编者说明和一篇研究论文）的 IEEE 记录未提供可用的作者关键词。 [IEEE 作者关键词示例](https://ieeexplore.ieee.org/abstract/document/11342300/keywords)

12 月 4 日补完 TIP 2025 剩余 614 个 IEEE 出版页面的核对，按 DOI、文章编号、题名和来源 SHA-256 新增 613 篇作者关键词。该年 622 条出版记录中，621 条有作者关键词。另 1 条为勘误，IEEE 页面未列作者关键词。新增词已进入搜索和词云。 [Personalized Restoration 作者关键词](https://ieeexplore.ieee.org/abstract/document/11078782/keywords) · [勘误出版页](https://ieeexplore.ieee.org/abstract/document/10949651)

12 月 4 日从 IEEE Xplore 补入 TIP 2026 的 528 篇作者关键词。逐篇核对出版 DOI、文章编号、题名和原始响应的 SHA-256 后，该届 874 条记录中有 544 条带作者关键词。其余 330 条仍待核对。 [IEEE 作者关键词示例](https://ieeexplore.ieee.org/abstract/document/11435248/keywords)

同日完成 TIP 2026 余下 330 条的 IEEE Xplore 核对。当前 874 篇均有出版方公布的作者关键词，已同步到论文详情、搜索与词云。 [本批 IEEE 作者关键词示例](https://ieeexplore.ieee.org/abstract/document/11433536/keywords)

12 月 4 日复核 TCI 2025 余下 110 篇的 IEEE 文章编号、出版 DOI、题名与原始响应，全部补入作者关键词。当前收录的 128 篇均可按作者关键词搜索。 [IEEE 作者关键词示例](https://ieeexplore.ieee.org/abstract/document/10978052/keywords)

从 IEEE Xplore 为 WACV 2026 再核实 255 篇作者关键词，该届累计 366 篇。PointSt3R、Conditional Fréchet Distance、VLMs Guided Interpretable Decision Making 和 DuPLUS 的 IEEE 题名经 DOI、文章编号和完整署名核对后加入搜索。 [PointSt3R 出版登记](https://doi.org/10.1109/wacv61042.2026.00717) · [DuPLUS 作者关键词](https://ieeexplore.ieee.org/abstract/document/11492698/keywords)

12 月 4 日补查 WACV 2026 其余 465 篇的 IEEE 页面，新增 253 篇作者关键词，该届 831 篇中有 619 篇提供作者关键词。212 篇的出版页面未提供该字段，词云从题名和摘要提取这些论文的主题。另核实 3 个可搜索的 IEEE 题名变体。独立恢复备份的 218 个文件后，核对到 156,249 篇论文，其中 101,517 篇有关键词。 [FlowMorph 作者关键词](https://ieeexplore.ieee.org/abstract/document/11492152/keywords)

CVPR 2026 Findings 已核查 941 篇对应的 IEEE 页面，最终有 694 篇收录作者关键词。另有一篇的 CVF 和 IEEE 版本页码一致，IEEE 与 Crossref 均列出 CVF 署名中的前四位作者。站内补入其 IEEE 关键词和可搜索题名，作者列表沿用 CVF 正式论文集。 [CVF Findings 论文集](https://openaccess.thecvf.com/CVPR2026F?day=all) · [IEEE 出版记录](https://doi.org/10.1109/cvprf71909.2026.00200)

WACV 2025 主会再核实 236 篇作者关键词，累计 315 篇。另按 IEEE 的 DOI、完整署名和文章编号核对 J-Invariant Volume Shuffle 的出版题名，两个题名均可搜索。 [IEEE Xplore 关键词示例](https://ieeexplore.ieee.org/abstract/document/10944024/keywords)

12 月 4 日再补入 329 篇作者关键词和 6 个已核实的出版题名变体，WACV 2025 主会累计 644 篇有作者关键词。AnonyNoise 正文沿用 CVF 论文与 PDF 入口，IEEE DOI 指向补充材料，在详情中单独标注。 [CVF 正文](https://openaccess.thecvf.com/content/WACV2025/html/Bendig_AnonyNoise_Anonymizing_Event_Data_with_Smart_Noise_to_Outsmart_Re-Identification_WACV_2025_paper.html) · [IEEE 补充材料](https://doi.org/10.1109/wacv61041.2025.00312)

按 CVF 论文入口、IEEE DOI 和作者名单复核后，为 CVPR 2025 主会和 CVPR 2026 Findings 各补入 21 条可搜索的出版题名。OmniPSD 按 IEEE 和作者稿修正显示题名，保留 CVF 的 OminPSD 写法作为别名，并提供固定版作者稿入口。更新题名后可用 `--limit 0` 从已保存的 IEEE 页面重新核对关键词。 [IEEE 出版登记](https://doi.org/10.1109/cvprf71909.2026.00405) · [OmniPSD 作者稿](https://arxiv.org/abs/2512.09247v1)

2026-11-27 核对了 ECCV 2026 收录的 2,835 篇记录。其中 2,374 篇有来源可查的关键词，另外 461 篇的 Springer 章节快照均未列出关键词栏。按会议 PDF 可检索的文本复核了其中 237 篇，232 篇未命中 “Keywords”，另外 5 篇只在正文中提到该词。剩余 224 篇中，223 篇未能检索 PDF，1 篇只有出版页入口。这些记录继续使用题名和摘要生成词云主题。[出版页示例](https://link.springer.com/chapter/10.1007/978-3-032-37211-6_10) · [正文提及关键词的 PDF 示例](https://media.eventhosts.cc/Conferences/ECCV2026/pdfs/9008.pdf)

PDF 开头不足以解析前两页时，可加 `--complete` 抓取并验证大小不超过 32 MiB 的完整官方 PDF。完整模式也会读取正文，用同一篇论文中的拼写还原换行拆开的关键词。
临时连接中断会重试一次。日志记录未核实的论文编号，使用 `--id` 可逐篇复核。

已可用的数据刷新失败或意外返回空列表时，保留上一份论文和清单；失败详情保存在该年份的 `refresh-error.json`，下次成功刷新后清除。未逐篇核实 track 的会议论文集不宣称全部属于主会。

只刷新期刊、ACCV 或 ICLR 2026/2027 的本地索引时无需请求 Paper Copilot 的 GitHub 索引。混合刷新时，镜像索引故障后仍可更新独立来源。若某届已使用镜像且本次无可用镜像记录，会保留上一份快照及其评分。

期刊刷新时，如同一 DOI 和题名的记录暂时缺少摘要，保留已有正文和来源。Pattern Recognition 卷期重新核对后，论文 `10.1016/j.patcog.2026.115395` 归入 2027 年，原入口跳转到新年份，已读和待读状态随记录转移。[Crossref 出版登记](https://api.crossref.org/works/10.1016/j.patcog.2026.115395)

构建器在独立临时项目中使用规范 Data 编译器，按届发布，保留服务端口和其他来源。新页面保留上一版页面使用的首屏快照，正在加载的旧页面仍能取得数据。重建会检查发布清单中的必需文件。发现摘要分片或搜索索引缺失时，即使来源未变也会补齐。不可用年份展示原因及官方链接。标题、摘要和审稿正文使用本地 KaTeX 渲染行内及独立公式。正文中的粗体、斜体、下划线、上下标和 HTTP(S) 链接按行内样式呈现，支持嵌套。无法解析的公式显示原文。

12 月 2 日按 Crossref 的 IEEE 出版登记刷新 TMM 2026，由 1,564 条增至 1,594 条。新录入论文均有摘要，原记录沿用原 ID。Optimal Brain Connection 的正式题名由 Towards 改为 Toward，按相同 DOI 和完整署名保留旧摘要与搜索别名，并补入 arXiv 作者稿及代码。PSUID 详情也提供作者代码入口。[TMM 出版登记](https://api.crossref.org/journals/1520-9210/works?filter=from-pub-date%3A2026-01-01%2Cuntil-pub-date%3A2026-12-31%2Ctype%3Ajournal-article&rows=0) · [Optimal Brain Connection 作者稿](https://arxiv.org/abs/2508.05521v1) · [PSUID 作者仓库](https://github.com/liux520/PSUID)

同批为 CVPR、ICLR、TPAMI、TCSVT、ECCV 和 Pattern Recognition 的 10 篇图像复原及相关论文核对作者仓库。SLER-IR 的仓库目前列出发布计划，详情标注代码待发布。ICIP 2026 压缩计算报告的相关入口已直达慕尼黑工大单篇书目及 BibTeX。[作者论文目录](https://chaoren88.github.io/) · [SLER-IR 作者仓库](https://github.com/PSR666/SLER-IR) · [慕尼黑工大存档](https://mediatum.ub.tum.de/1857357)

12 月 2 日复核出版方在 Crossref 登记的正式年份，TPAMI、TIP、TCI、IJCV 和 TCSVT 的六个年份快照合计增加 151 条收录记录。TPAMI 有 43 篇改归 2026 年，按 DOI 和完整署名迁移；旧书签跳转到正式年份，并保留 43 篇已有摘要、20 个已核实的 arXiv 入口及作者跟踪日期。目录、审稿人名单等刊务记录未计入收录。[DyCrowd 正式出版登记](https://api.crossref.org/works/10.1109/tpami.2025.3600465) · [逐条迁移记录](library/presentations/excluded-publication-records.jsonl)

同时补入 IJCV 2026 的 10 篇 Springer 摘要、TPAMI 2026 的 5 篇以及 TIP 2026 的 1 篇 OpenAIRE 摘要。IJCV 2026 的 514 条记录中，6 条为无摘要的出版通知。TPAMI 2026 的 7 篇、TIP 2026 的 2 篇及 TCSVT 2026 的 9 篇研究条目仍缺可核实的摘要来源。[逐届覆盖](library/catalog.json)

IEEE 出版登记的标题有时用 HTML 标签和换行标记缩写、上标和下标。同步时保留符号并复原单词，旧标题和普通数字写法可继续搜索。12 月 2 日用各届清单中已核验的 Crossref 原始响应修正 12 个年份页面的 113 个标题。StarVid 里的 SynTactic 拼法按出版页核对后单独记录。[H₂OT 出版登记](https://api.crossref.org/works/10.1109/tpami.2025.3608284) · [StarVid 出版页](https://doi.org/10.1109/tmm.2026.3668668)

12 月 2 日通过 PubMed 的公开 E-utilities 按出版 DOI 和题名补入 TPAMI 2026 的 7 篇正式摘要及 TIP 2026 的 1 篇。TIP 的另一篇使用核对完整署名的固定 arXiv 作者稿，FuseAgent 使用本站已保存的 ICLR 2026 公开投稿版，详情注明期刊版增列一位作者。两篇均单独标明作者稿来源。TPAMI 和 TIP 2026 的研究条目现均可在站内阅读正式摘要或作者稿摘要，TCSVT 2026 仍有 8 篇缺可读摘要。可用 `python scripts/abstract_backfill.py --sources pubmed --editions tpami/2026 tip/2026 tcsvt/2026` 复查。[OmniIR 正式摘要](https://pubmed.ncbi.nlm.nih.gov/43117853/) · [TIP 作者稿](https://arxiv.org/abs/2506.19893v2) · [FuseAgent 公开投稿](https://openreview.net/forum?id=FUiOZXchu5)

12 月 2 日从 IEEE Xplore 补入 TCSVT 2026 的 9 篇正式摘要。按 Crossref 出版 DOI 对应 IEEE 文章编号，再核对 DOI 和题名。本地 1,675 条记录中，有 1,674 条可在站内读到摘要，另 1 条是无摘要的编者按。PalmDPL 和 FuseAgent 的作者版本仍可从详情打开。[PalmDPL 正式摘要](https://ieeexplore.ieee.org/abstract/document/11820872) · [PalmDPL 作者稿](https://cetinkayakoc.net/docs/j106.pdf#page=4) · [FuseAgent 正式摘要](https://ieeexplore.ieee.org/abstract/document/11816451) · [FuseAgent 公开投稿](https://openreview.net/forum?id=FUiOZXchu5)

同批核对 5 个固定 arXiv 版本，LoRetta 另附作者代码。正式题名和署名沿用出版登记，作者版本和少量姓名拼写差异记录于 `library/paper-links/`。[LoRetta 作者稿](https://arxiv.org/abs/2608.04106v1) · [作者代码](https://github.com/yusiwei77-star/LoRetta)

## 首页与作者跟踪

首页以紧凑卡片提供 24 个来源的入口，支持类型、年份及来源名称筛选；手机端自动改为单列。`/authors/` 支持按作者浏览，并按论文标题、年份、来源、身份核实状态和未读筛选。关注名单中的新作者默认关注，浏览器保留已读记录和已有作者的关注选择。

作者页打开时等待读者点选，直接访问带有 `?author=` 的链接会打开对应档案。直接拖动作者条目即可调整顺序，拖到窗口上沿或下沿时页面会自动滚动。键盘操作时，聚焦作者后按 Alt 加上或下方向键。作者顺序随关注和已读状态一起保存在当前浏览器。

NeurIPS 2026 的 RipBench 已按正式日程、固定版作者稿与维尔茨堡大学实验室档案归入 Radu Timofte。作者跟踪共 983 条已核实关联、411 条待核实。论文详情标明作者项目的数据集与代码仍待发布。 [正式日程](https://neurips.cc/virtual/2026/poster/139371) · [作者单位](https://arxiv.org/html/2611.15574v1) · [项目发布状态](https://ripbench.ai/)

`library/authors/watchlist.json` 保存作者档案、姓名别名及论文目录来源。每位作者的 JSON 保存公开论文证据、获取时间和响应校验值，`index.json` 保存关联记录及首次收录时间。原始响应缓存于 `library/authors/raw/`。

“已核实”要求本地会议或出版方公开署名与作者、团队或合作者公开目录及项目中的完整题名同时匹配。仅姓名匹配的记录显示为“同名待核实”，默认不展示。已确认属于其他同名作者的记录从对应关注作者的候选中移除，核验依据按届次和论文 ID 保存。年份、署名及投稿状态均沿用本地正式来源，跟踪覆盖已收录并提供公开署名的记录。同一作品的多个年份或来源保留为独立记录。

12 月 1 日以完整题名和 DOI 检查出版方登记，并将作者 ORCID 与作者本人或机构公开档案中的单位或同 DOI 成果交叉核对。共确认 20 条作者关联，移除 78 条已确认属于同名作者的候选。逐篇依据写入对应作者档案，含所用出版快照的 SHA-256。少数缺 ORCID 的论文按正式署名和作者成果目录或正式论文的单位核对。[港科广朱磊主页](https://sites.google.com/site/indexlzhu/home) · [张宇伦的 ETH 机构档案](https://www.research-collection.ethz.ch/entities/person/efec3814-ec64-4e5f-bc06-56bb5d79b7d8) · [张磊的港理工机构档案](https://research.polyu.edu.hk/en/persons/lei-zhang-2/)

12 月 2 日再确认 19 条作者关联，排除 55 条同名候选。逐篇按正式题名、DOI 和作者 ORCID 对照已有核实成果，并用同名研究者本人书目核对了张凯的部分候选。论文页继续使用会议和出版方公开的署名。[刘笑宏的出版署名](https://doi.org/10.1145/3746027.3758239) · [Tian Ye 作者主页](https://owen718.github.io/) · [另一位 Kai Zhang 的论文目录](https://drogozhang.github.io/publications/)

同日按 NeurIPS 2026 日程的新题名和完整署名，将 LucidNFT 关联到费崧、Tian Ye 和朱磊。EditMGT 的作者项目和 CVPR 论文集均列出港科大（广州）的 Tian Ye，同题同署名的 ICLR 2026 公开投稿沿用原决定。另排除费崧的 4 条同名候选，逐篇证据保存在作者档案。[LucidNFT 作者项目](https://w2genai-lab.github.io/LucidNFT/) · [EditMGT 作者项目](https://github.com/weichow23/editmgt) · [中科院软件所成果公告](https://www.iscas.cas.cn/xwdt2016/kyjz2016/202601/t20260115_8108660.html)

12 月 3 日按正式署名、作者主页、项目和机构出版记录核实 26 条作者关联，涉及 12 位关注作者。作者跟踪共有 900 条已核实关联，648 条继续待核实。PhotoAgent 的 ICLR 2026 投稿和 ICML 2026 Spotlight 分别显示原有状态。Lvmin Zhang、Fanghua Yu、林心淇、Jingyun Liang 和岳宗胜在当前快照中的同名候选已核实完毕。 [PhotoAgent 正式论文集](https://proceedings.mlr.press/v306/yao26r.html) · [Lvmin Zhang 作者目录](https://lvminzhang.com/) · [UHR-ASR 出版记录](https://ieeexplore.ieee.org/document/11690961/) · [SeedVR2 作者项目](https://github.com/IceClear/SeedVR2)

王鑫涛的论文依据其个人主页与合作者项目中的作者主页链接、单位或合作名单，核对正式会议的完整题名和公开署名。已确认属于复旦同名作者的记录及来源也保存在 `library/authors/xintao-wang.json`。自动刷新会保留带逐篇核验链接的记录。[王鑫涛个人主页](https://xinntao.github.io/) · [ShotStream 作者项目](https://luo0207.github.io/ShotStream/) · [同名作者核对示例](https://empgseed-seed.github.io/)

12 月 3 日再次复核港科大（广州）的三位关注作者，新增 6 条已核实关联，移除 20 条已确认属于同名作者的候选。朱磊补入 PosterReward、Static-to-Dynamic、SynerDetect 等论文。Tian Ye 的扩散模型数据集压缩工作在 CVPR 2026 的正式论文和 ICLR 2026 的撤回投稿各保留一条。作者跟踪合计 906 条已核实关联，622 条仍待核实。 [PosterReward 作者项目](https://github.com/MeiGen-AI/PosterReward) · [朱磊团队目录](https://sites.google.com/site/indexlzhu/publication-list) · [SynerDetect 正式论文](https://ojs.aaai.org/index.php/AAAI/article/download/37568/41530#page=1) · [Tian Ye 署名稿](https://arxiv.org/html/2507.05914v2)

12 月 3 日按正式论文题名及 DOI 对照新南威尔士大学同名作者的成果目录，核实宋飏的 14 条同名候选并从其跟踪页移除。宋飏的 4 条已核实关联均保留，其候选减至 45 条。所有关注作者合计还有 608 条候选。 [UNSW 作者目录](https://www.unsw.edu.au/staff/yang-song) · [宋飏个人主页](https://yang-song.net/)

12 月 3 日按正式论文首页、赛报组织者名单与出版方登记复核张磊、张凯和左旺孟的跟踪记录。新增 22 条已核实关联，移除 74 条同名候选，全部关注作者合计 928 条已核实、512 条待核实。VideoITG 的 CVPR 正式论文与 ICLR 撤回投稿分别保留原状态。 [VideoITG 作者项目](https://nvlabs.github.io/VideoITG/) · [RAIM 赛报及署名](https://openaccess.thecvf.com/content/CVPR2025W/NTIRE/papers/Liang_NTIRE_2025_the_2nd_Restore_Any_Image_Model_RAIM_in_CVPRW_2025_paper.pdf#page=7) · [张凯个人主页](https://cszn.github.io/) · [左旺孟机构档案](https://homepage.hit.edu.cn/wangmengzuo?lang=zh)

12 月 3 日再按正式论文首页、出版方登记与作者院校档案复核张磊和张凯。新增 4 条已核实关联，排除 29 条同名候选，全部关注作者合计 932 条已核实、479 条待核实。张凯新增 AAAI 2025 的低光增强、ICCV 2025 的 STAR 和 ICIP 2026 的 A²SR。张磊新增 ICLR 2026 的公开撤回投稿，沿用该投稿状态。[AAAI 正式署名](https://ojs.aaai.org/index.php/AAAI/article/download/32617/34772#page=1) · [STAR 正式署名](https://openaccess.thecvf.com/content/ICCV2025/papers/Xie_STAR_Spatial-Temporal_Augmentation_with_Text-to-Video_Models_for_Real-World_Video_Super-Resolution_ICCV_2025_paper.pdf#page=1) · [A²SR 出版登记](https://api.crossref.org/works/10.1109/icip61757.2026.11630461) · [港理工张磊论文目录](https://www4.comp.polyu.edu.hk/~cslzhang/papers.htm)

同日按出版方列出的署名和单位、官方日程及作者项目复核董超、王鑫涛、王利民、左旺孟和 Radu Timofte 的 20 条关联。作者跟踪合计 952 条已核实、459 条待核实。[PartCHOI 正式出版页](https://link.springer.com/chapter/10.1007/978-3-032-37350-2_5) · [Any2Caption 正式出版页](https://link.springer.com/article/10.1007/s11263-026-03121-6) · [Any2Caption 作者项目](https://sqwu.top/Any2Cap/) · [Deblur4DGS 正式署名](https://ojs.aaai.org/index.php/AAAI/article/download/38047/42009#page=1) · [ICIP 官方日程](https://cmsworkshops.com/ICIP2025/view_paper.php?PaperNum=2705)

同日继续按大学机构档案关联的 ORCID、会议或出版方正式署名与单位核对。本次关联林达华、张宇伦和左旺孟的 19 条记录，排除 5 条同名候选。Hi-Mamba 和 SEAgent 的公开 ICLR 撤回记录与其正式出版或会议海报分别展示。作者跟踪共 971 条已核实、435 条待核实。[林达华机构档案](https://research.cuhk.edu.hk/en/persons/dahua-lin/) · [SEAgent 官方日程](https://icml.cc/virtual/2026/poster/65711) · [Freqformer 正式署名](https://link.springer.com/chapter/10.1007/978-3-032-37083-9_4) · [LocalEdit 官方日程](https://www.cmsworkshops.com/ICASSP2026/view_paper.php?PaperNum=8425&bare=1)

按正式 DOI、题名及两位同名作者的 ORCID 记录，排除港理工张磊跟踪中的 ChatTime、Manta 与 Generalizable Sensor-Based Activity Recognition。作者跟踪共 971 条已核实、432 条待核实。[ChatTime 作者记录](https://pub.orcid.org/v3.0/0009-0005-3429-6692/work/206374573) · [Manta 作者记录](https://pub.orcid.org/v3.0/0000-0001-8749-7459/work/202787798) · [活动识别作者记录](https://pub.orcid.org/v3.0/0000-0001-8749-7459/work/202787797)

按会议公开署名和作者项目核实顾津锦的 PromptSR，以及王鑫涛的 EvoSearch 与 VideoSearch Reasoner。VideoSearch Reasoner 的 ICML 正式出版版题名为 VR-Thinker，两处记录各自展示原有决定和署名。ICML 正式题名更新后，刘笑宏的 PRISM 也已与作者目录相连。作者跟踪共 975 条已核实、428 条待核实。[PromptSR 作者项目](https://github.com/zhengchen1999/PromptSR) · [EvoSearch 作者项目](https://tinnerhrhe.github.io/evosearch/) · [VR-Thinker 正式论文集](https://proceedings.mlr.press/v306/wang26ep.html)

按 AAAI 正式 DOI、题名、署名与作者单位核实左旺孟的 7 篇论文，包括 RefSTAR、DreamPhysics 和 VideoElevator。同时从港理工张磊及宋飏的跟踪结果排除 9 条已确认的同名记录。作者跟踪共 982 条已核实、412 条待核实。 [RefSTAR 正式论文](https://ojs.aaai.org/index.php/AAAI/article/download/38194/42156#page=1) · [DreamPhysics 会议版](https://www.cs.cityu.edu.hk/~rynson/papers/aaai25a.pdf#page=1) · [四川大学作者档案](https://ai.scu.edu.cn/info/1237/1185.htm) · [IDEA 作者档案](https://www.idea.edu.cn/lei-zhang-2)

12 月 3 日按正式署名、作者稿单位及项目记录再核实 20 条关联，涉及董超、顾津锦、王鑫涛、张宇伦、周尚辰、Chen Change Loy 及 Radu Timofte。NTIRE 四倍超分报告按正式补充材料核实董超的先进院单位。ObjectClear 的 ICLR 公开撤回记录采用五人署名，CVPR 正式版采用四人署名。作者跟踪共 1,003 条已核实、391 条待核实。 [NTIRE 正式补充材料](https://openaccess.thecvf.com/content/CVPR2026W/NTIRE/supplemental/Chen_The_Fourth_Challenge_CVPRW_2026_supplemental.pdf#page=18) · [ObjectClear 固定版作者稿](https://arxiv.org/html/2505.22636v1) · [ICML 正式论文集](https://proceedings.mlr.press/v267/burchi25a.html)

同日按正式论文首页、出版 DOI 与作者机构档案新增 4 条已核实关联，排除 25 条同名候选。Tian Ye 新增两篇 AAAI 论文及 TPAMI 的 CoRe²，港理工张磊新增 AAAI 的 SyncNoise。作者跟踪合计 1,007 条已核实、362 条待核实。 [AAAI 去雾论文署名](https://ojs.aaai.org/index.php/AAAI/article/download/32862/35017#page=1) · [CoRe² 出版记录](https://scholars.hkbu.edu.hk/en/publications/improved-and-accelerated-text-to-image-generation-with-collect-re/) · [SyncNoise 正式署名](https://ojs.aaai.org/index.php/AAAI/article/download/32519/34674#page=1)

同日又从 ICML 正式论文、作者团队材料与不同届次的公开署名中核实 8 条关联，排除 25 条同名候选，合计 1,015 条已核实、329 条待核实。QuantDemoire 和 VideoEval 的各届记录沿用各自的署名和决定。InfVSR 与 LUVE 的详情已加入按正式题名和全体署名核对的固定 arXiv 版本。 [InfVSR 正式论文](https://proceedings.mlr.press/v306/zhang26dm.html) · [LUVE 正式论文](https://proceedings.mlr.press/v306/zhao26d.html) · [QuantDemoire 作者稿](https://arxiv.org/abs/2510.04066v3) · [VideoEval 团队项目](https://github.com/MCG-NJU/VideoEval)

12 月 3 日按正式论文首页、公开署名和机构档案，核实张宇伦、左旺孟、刘笑宏、Tian Ye 和林达华的 27 条论文关联，排除 4 条同名候选。作者跟踪共 1,042 条已核实、298 条待核实。张宇伦的 19 条包括 3 项 NTIRE 组委会报告；VividFace 保留 ICLR 撤回状态。MinerU2.5-Pro 采用 NeurIPS 日程题名，林达华的上海人工智能实验室署名通过固定作者稿及 ORCID 记录核实。 [Grounding-IQA 作者项目](https://zheng-chen.cn/Grounding-IQA/) · [LoViC 正式论文](https://openaccess.thecvf.com/content/CVPR2026F/papers/Jiang_LoViC_Efficient_Long_Video_Generation_with_Context_Compression_CVPRF_2026_paper.pdf#page=1) · [Tian Ye 正式署名](https://openaccess.thecvf.com/content/ICCV2025/papers/Xu_Bringing_RNNs_Back_to_Efficient_Open-Ended_Video_Understanding_ICCV_2025_paper.pdf#page=1) · [林达华 ORCID](https://orcid.org/0000-0002-8865-7896)

同日又核实南京大学张凯的 6 条关联，并从张凯、香港理工大学张磊、港科广 Tian Ye 和宋飏的跟踪档案移除 31 条同名候选。逐篇保留正式署名、单位和核验来源。MFSR 沿用会议的撤稿状态。 [南京大学张凯档案](https://njusz.nju.edu.cn/4e/74/c53016a675444/page.htm) · [ICLR 正式论文首页](https://proceedings.iclr.cc/paper_files/paper/2026/file/93c359aee19c98479ec144ae221ac368-Paper-Conference.pdf#page=1) · [卡内基梅隆大学同名作者学位论文](https://ml.cmu.edu/research/phd-dissertation-pdfs/tye2_phd_ml_2025.pdf#page=1)

NeurIPS 2025 正式论文首页确认张宇伦、刘笑宏和左旺孟的 8 条关联。按正式署名、单位及机构或作者档案排除 12 条同名候选。作者跟踪共 1,056 条已核实、241 条待核实。 [PMQ-VE 正式署名](https://proceedings.neurips.cc/paper_files/paper/2025/file/bcfdaf04b54a69f47623c973c864ee8d-Paper-Conference.pdf#page=1) · [刘笑宏机构档案](https://jhc.sjtu.edu.cn/~xiaohongliu/) · [哥伦比亚大学实验室](https://www.vagelos.columbia.edu/departments-centers/ophthalmology/research/research-labs/thakoor-lab) · [复旦大学同名作者论文目录](https://kay21s.github.io/)

同日核实张宇伦和刘笑宏的另外 4 条关联，并从港科广朱磊的候选中移除 1 篇由南昌大学朱雷署名的 ECCV 论文。3 条 ICLR 记录继续显示原有拒稿、撤回状态。作者跟踪共 1,060 条已核实、236 条待核实。 [张宇伦机构论文目录](https://cs.sjtu.edu.cn/jiaoshiml/zhangyulun.html) · [AnimateQR 正式署名](https://papers.neurips.cc/paper_files/paper/2025/file/0524ee0a5f7b9f68eebe0b1740479491-Paper-Conference.pdf#page=1) · [ECCV 正式出版记录](https://link.springer.com/chapter/10.1007/978-3-032-37393-9_15)

按正式论文的作者单位、机构档案及改题前后的署名再核实 19 条关联，排除 12 条同名候选，合计 1,079 条已核实、205 条待核实。NTIRE 2025 的三个挑战报告按官方赛报与日程核实组织者身份。ICLR 初稿在其他会议改题发表时，作者跟踪同时保留早期投稿及其原有决定。 [NTIRE 2025 官方日程](https://cvlai.net/ntire/2025/) · [OmniBal 正式论文](https://proceedings.mlr.press/v267/yao25d.html) · [华东师大同名作者档案](https://faculty.ecnu.edu.cn/_s16/zk2/main.psp)

同日继续按出版 DOI、正式署名、单位和 ORCID 核实左旺孟、刘笑宏的 6 条关联，并排除 Tian Ye、朱磊、宋飏和港理工张磊的 15 条同名候选。27 位关注作者合计 1,085 条已核实、184 条待核实。 [ICASSP 官方日程](https://cmsworkshops.com/ICASSP2026/view_paper.php?PaperNum=10103&bare=1) · [Q-Eval+ 出版登记](https://api.crossref.org/works/10.1109/tpami.2026.3751387) · [ACM 出版署名与 ORCID](https://api.crossref.org/works/10.1145/3767308.3836215) · [西北工业大学同名作者档案](https://sites.google.com/site/leizhanghyperspectral/home)

按会议公开署名、正式出版单位及作者团队资料再核实 4 条历史关联，涉及王鑫涛、朱磊和 Tian Ye。另排除 14 条可区分的同名候选，合计 1,089 条已核实、166 条待核实。改题发表的工作保留 ICLR 公开投稿的题名、署名和原决定。 [S2-UniSeg 正式署名](https://ojs.aaai.org/index.php/AAAI/article/download/38105/42067#page=1) · [SAMTok 正式署名](https://openaccess.thecvf.com/content/CVPR2026/papers/Zhou_SAMTok_Representing_Any_Mask_with_Two_Words_CVPR_2026_paper.pdf#page=1) · [ProAct 正式署名](https://raw.githubusercontent.com/mlresearch/v306/main/assets/zhu26bj/zhu26bj.pdf#page=1) · [FlowFace 正式出版页](https://link.springer.com/chapter/10.1007/978-3-032-37132-4_31)

按公开署名、作者单位及团队资料又核实 6 条关联，并从南大张凯、港理工张磊和上海交大刘笑宏的跟踪页排除 13 条同名记录。合计 1,095 条已核实、147 条待核实。Dog-IQA 与 LLM-IQA 的两条公开投稿沿用各自题名和决定。 [MeshLRM 作者项目](https://sarahweiii.github.io/meshlrm/) · [Solving Football 正式署名](https://proceedings.iclr.cc/paper_files/paper/2026/file/0df745d55f0c45ffc3d408a27cb1785f-Paper-Conference.pdf#page=1) · [Dog-IQA 作者稿](https://arxiv.org/html/2410.02505v1)

按会议公开署名、作者单位和团队资料核实林达华、王利民和左旺孟的 18 条候选，合计 1,113 条已核实、129 条待核实。DreamLite 的详情和作者搜索采用 Springer 正式章节的八人名单，继续保留大会日程入口。 [DreamLite 正式论文集](https://link.springer.com/chapter/10.1007/978-3-032-37174-4_13) · [PermaVid 作者项目](https://ys-imtech.github.io/projects/PermaVid/) · [SID 作者稿](https://arxiv.org/html/2509.24910v1)

按正式日程、公开署名和单位复核宋飏的 12 条候选。将 LocDiffusion 的 ICLR 公开投稿与已核实的 NeurIPS 正式版本关联，并排除 11 条同名记录。宋飏现有 5 条已核实、10 条待核实，全部关注作者合计 1,114 条已核实、117 条待核实。 [NeurIPS 正式署名](https://proceedings.neurips.cc/paper_files/paper/2025/file/011864a6ed5c1e1c8f580f2578985109-Paper-Conference.pdf#page=1) · [UNSW 参会公告](https://www.unsw.edu.au/news/2026/11/cse-researchers-present-46-papers-at-neurips-2026)

逐篇核对公开投稿的论坛编号、题名、完整署名和作者账户，并用已核实的正式论文或机构资料确认账户归属。ICLR 2025 采用固定版公开投稿归档，核实 12 条；ICLR 2026 采用会后公开快照，核实 23 条。另据正式论文和作者单位排除 4 条同名候选。27 位关注作者合计 1,149 条已核实、78 条待核实。 [ICLR 2025 公开投稿归档](https://github.com/berenslab/iclr-dataset/blob/e1fc67e1553d20d3b60bb58000fe6a6e1a4d3063/data/iclr26v1.parquet) · [ICLR 2026 固定快照](https://github.com/papercopilot/paperlists/blob/c1972ecffe42c402c3b840052d65a9d2159df6ae/iclr/iclr2026.json) · [ICLR 2026 公开署名政策](https://iclr.cc/Conferences/2026/AuthorGuide)

按逐篇署名、单位和作者账户，排除张凯 14 条、张磊 7 条和朱磊 1 条同名候选。会议正式论文、早期公开投稿和作者稿分别保留各自的题名与署名。27 位关注作者合计 1,149 条已核实、56 条待核实。 [PhyX 作者项目](https://phyx-bench.github.io/) · [EDCO 的 ICML 正式版](https://proceedings.mlr.press/v306/pang26e.html) · [IDEA 研究院同名作者档案](https://www.idea.edu.cn/lei-zhang-2)

按会议正式论文的署名单位和 ICLR 公开投稿账户复核，排除张磊 9 条、张凯 1 条、宋飏 2 条同名候选。27 位关注作者合计 1,149 条已核实、44 条待核实。[ICLR 正式论文](https://proceedings.iclr.cc/paper_files/paper/2025/file/7b5ae891000049b91b3b62de596b1560-Paper-Conference.pdf#page=1) · [MegaFlow 作者稿](https://arxiv.org/html/2601.07526v1) · [RipSeg 团队和署名单位](https://arxiv.org/html/2508.13401v2#S3.T2)

按期刊正式 DOI 和署名，以及作者单位与 ORCID 核实左旺孟的两篇 Pattern Recognition 论文和 Radu Timofte 的一篇论文。另按公开投稿账户、论文署名单位及期刊登记的姓和名，排除 13 条同名候选。27 位关注作者合计 1,152 条已核实、28 条待核实。[左旺孟论文的机构记录](https://scholars.hkbu.edu.hk/en/publications/spatially-adaptive-pyramid-feature-fusion-for-scale-aware-crowd-c/) · [Radu Timofte 的出版记录](https://doi.org/10.1016/j.patcog.2026.115363) · [UC San Diego 作者稿](https://arxiv.org/html/2601.13880v1)

按 NeurIPS 2026 官方日程的论坛编号、完整署名和公开作者编号，核实左旺孟的 RoboExo、南大张凯的 Rectified Flow Transformers 论文和林达华的 Self-Calibrated GUI Reward Model。再按 NeurIPS 和 WACV 官方作者资料及单位排除 5 条同名候选。27 位关注作者合计 1,155 条已核实、20 条待核实。[RoboExo 官方海报](https://neurips.cc/virtual/2026/poster/154097) · [张凯的官方海报](https://neurips.cc/virtual/2026/poster/152751) · [林达华的官方海报](https://neurips.cc/virtual/2026/poster/153048) · [WACV 官方日程](https://wacv.thecvf.com/virtual/2027/poster/2105)

按 NeurIPS 和 ICML 正式日程、期刊作者简介、ICLR 公开账户及固定版作者稿，排除 7 条同名候选。Hopformer 和 Federated Graph Neural Networks 的 ICLR 2026 详情增设作者稿入口，投稿状态和署名沿用各自的 ICLR 记录。27 位关注作者合计 1,155 条已核实、13 条待核实。[ICML 官方日程](https://icml.cc/virtual/2026/poster/63841) · [Hopformer 作者稿](https://arxiv.org/abs/2607.22299v1) · [Federated Graph Neural Networks 作者稿](https://arxiv.org/abs/2605.26243v1)

按 DOI、完整署名和作者单位排除 4 条 Pattern Recognition 同名记录，按 ICLR 的已公开投稿账户和固定版署名来源排除 2 条同名记录。27 位关注作者合计 1,155 条已核实、7 条待核实。论文详情保留原公开署名。[期刊出版登记示例](https://api.crossref.org/works/10.1016/j.patcog.2026.114901) · [ICLR 2025 公开投稿归档](https://github.com/berenslab/iclr-dataset/blob/e1fc67e1553d20d3b60bb58000fe6a6e1a4d3063/data/iclr26v1.parquet) · [IACR 作者稿](https://eprint.iacr.org/2025/1306)

继续核对 ICLR 公开投稿的论坛、题名、完整署名和作者账户，排除 5 条使用其他账户的同名记录。剩余 2 条题名与公开署名已核对，作者身份待确认。STEP 的 ICLR 撤回投稿现可打开后续 ICML 2026 正式论文，两个版本分别保留自身的题名、署名与状态。[ICLR 2026 固定快照](https://github.com/papercopilot/paperlists/blob/c1972ecffe42c402c3b840052d65a9d2159df6ae/iclr/iclr2026.json) · [STEP 的 ICML 正式版](https://proceedings.mlr.press/v306/zong26b.html)

12 月 4 日按 CVF 正式论文的署名、DBLP 的同论文作者归档及港理工机构档案，排除 SpiralDiff 的同名候选。27 位关注作者共 1,169 条已核实关联，只剩 ACCV 2026 的一条候选待核对。 [SpiralDiff 正式论文](https://openaccess.thecvf.com/content/CVPR2026/papers/Yue_SpiralDiff_Spiral_Diffusion_with_LoRA_for_RGB-to-RAW_Conversion_Across_Cameras_CVPR_2026_paper.pdf#page=1) · [同名作者档案](https://dblp.org/pid/97/8704-177.html) · [港理工作者档案](https://research.polyu.edu.hk/en/persons/lei-zhang-2/)

```bash
# 论文库重建会同步更新作者索引；仅刷新首页及本地作者关联：
python scripts/build_library.py --portal-only

# 重新获取个人及团队的公开论文目录，再更新首页和跟踪索引：
python scripts/author_tracking.py --refresh-profiles
```

作者目录抓取失败或解析为空时保留上一份有效证据。该功能按构建更新，不创建定时任务，也不发送外部通知。

待阅读支持自定义分组。可在年份页、单篇阅读页、Daily Papers 和作者跟踪里点击论文的「分组」直接加入。每篇待阅读论文可加入多个分组。在「待阅读」页可以查看各组、重命名、移出论文或删除分组。删除分组后，论文仍保留在待阅读列表。分组和阅读状态保存在同一浏览器中。

筛选或翻页移走论文卡片时，打开的分组菜单会随之关闭。在其他标签页更新阅读或分组状态后，重新打开菜单即可看到最新分组。

### 首页录取与投稿统计口径

`library/conference-statistics.json` 保存每届会议的核实数字、统计口径、来源和核实日期。缺少官方总投稿数时，首页显示带“收录”标记的本地论文数，详情页的数据来源栏注明收录范围。录取优先使用已核实数字，其次使用标为“本地”的录取记录数。评审结果待定时显示“待定”。只有同口径的录取和投稿数都已核实时才计算录取率。更新官方投稿数后，重新构建对应的会议与年份以同步首页和详情页。

AAAI 2027 主技术赛道暂按作者公开转述的通知统计显示 **5,545 篇录取、42,024 篇全文送审，送审录取率 13.19%**。RWTH Aachen 的录取团队公告亦公布相同数字。主页标明「作者披露」，详情列出统计来源与大会通知日程。正式逐篇录取名单仍待会议发布。 [RWTH Aachen 录取团队公告](https://moves.rwth-aachen.de/news/2026-12-01-paper-accepted-at-aaai-27/) · [作者 Akshay Vyas](https://akshay25vyas.github.io/#publications) · [作者 Tanjim Ahmed](https://bd.linkedin.com/in/tanjim-ahmed-6a6456279) · [AAAI 官方通知日程](https://aaai.org/conference/aaai/aaai-27/main-technical-track-call/)

12 月 3 日，Crossref 的 AAAI 出版目录仍无 2027 年论文。组委会要求录取论文于 12 月 14 日提交定稿，正式论文由 AAAI Digital Library 发布。 [AAAI 官方出版安排](https://aaai.org/conference/aaai/aaai-27/paper-publication-and-conference-attendance/)

ICML 2025 的官方 Fact Sheet 公布主会录取 3,260 篇、录取率约 27%；RIKEN AIP 公告明确分母为 12,107 篇，计算为 26.93%。本地论文目录还收录立场论文、同意公开的拒稿及受邀期刊论文。首页主赛道录取率使用会议统计，论文页显示本地收录范围。

ACM MM 2026 首页采用 ACM 数字图书馆的 1,703 篇录取与 7,220 篇投稿，按该分母计算为 23.59%。详情页同时列出会议历史统计的 7,103 篇送审及对应的 23.98%。AAAI 2025 的 12,957 篇标为「送审」，AAAI 2026 的 23,680 篇标为参会机构报告的有效投稿。AAAI 2026 的正式论文集前言另记载主技术赛道初始投稿近 29,000 篇。大会 AI 评审试点报告列出 22,977 篇进入完整评审阶段的主技术赛道论文，详情并列两种口径。[AAAI 评审试点报告](https://arxiv.org/html/2604.13940v1#S1)[ACM 数字图书馆](https://doi.org/10.1145/3767308.3836624) · [ACM MM 历年统计](https://acmmm.org/index.html) · [AAAI 正式论文集前言](https://ojs.aaai.org/index.php/AAAI/issue/view/713)
