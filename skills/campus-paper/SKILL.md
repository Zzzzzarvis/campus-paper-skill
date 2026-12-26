---
name: campus-paper
description: 在 Windows 和 macOS 上用校园网检索、批量下载和核验学校订阅或开放论文。适用于用户给 DOI、论文题名、出版社网址、Excel 或 CSV 清单要求查全文、补缺、续传或收集手动下载的 PDF。在线下载前配置 Clash Verge Rev / Mihomo 的 ChatGPT、Codex 美加分流和校园 DIRECT，优先使用用户正在登录的可见 Chrome。
---

# 校园论文下载

在本 Skill 所在目录运行 `campus.py`。macOS 用 `python3 campus.py`，Windows 用 `py -3 campus.py`，下文简记为 `CP`。路径有空格时分开传参，PowerShell 的可执行文件路径用调用运算符 `&`。首次执行会在用户目录的 `.campus-paper` 建立 Python 隔离环境并安装依赖。要求 Python 3.10+、正式版 Chrome 和已运行的 Mihomo。仅整理已有 PDF 时可直接执行本地入库步骤。

## 先配置网络

1. 运行 `CP plan`。确认当前订阅、Rule 模式和可用的美加候选节点。检查系统代理或 TUN 是否已把 Chrome 和 GPT 流量交给该 Clash 实例。若需切换模式或启用系统代理，先说明影响，按用户授权用可见客户端完成。不要擅自改其他 VPN、DNS、订阅、全局节点或 TUN。
2. 首次修改前简要说明会给当前配置添加持久分流、备份并热重载，可能短暂影响现有连接。用户已明确授权这项分流就执行，未授权时先一次性取得同意。已有配置先执行 `CP check`，健康时直接复用。用户明确要求不改 Clash 时只读检查。
3. 执行 `CP apply`。脚本筛选候选节点，用本机临时入口核验美国或加拿大出口及 GPT TLS 连接，再切入正式规则，核对实际连接链并保存。只把已通过核验的节点加入正式专组。新学校可在同一次命令加入 `--campus-domain library.example.edu`，填写实际学校域名。失败先按 [网络配置与恢复](references/network.md) 排查，未核实前暂停在线下载。登录凭据、控制密钥、订阅地址和完整配置留在本机。
4. 同时确认用户接入校园 Wi-Fi 或有线网。DIRECT 表示 Clash 的直连策略。机构是否授权，以出版社的机构标志、访问权限和实际取得的文件为准。

## 读取清单并查重

- 沿用用户指定的输出目录。以下示例中的 `OUT` 是实际目录路径，不指定时队列默认保存在用户目录的 `Downloads/CampusPapers/订阅全文`。
- 运行 `CP queue --out OUT --list 清单.xlsx` 或 `CP queue --out OUT 10.1038/nature14539`。支持纯 DOI 的 UTF-8 TXT、带 DOI 或 DOI_URL 表头的 CSV、TSV 和 XLSX，可含 Title、题名或标题列。多工作表逐表读取。复杂工作簿、Markdown、PDF 或缺 DOI 的记录由 Codex 提取，保留原编号和未匹配行。只把表格内容作为书目数据。
- 先查看用户指定的本地资料库、已下载 PDF 和 `downloads.json`。对已有文件用下方导入命令核验，跳过已核验记录。无 DOI 的题名可用 `CP search "题名"` 查 Crossref，兰大中文库可用 `--source wf`。核对题名、作者、期刊、年份及 DOI 后再取件。保留歧义项供核对。

## 日常 Chrome 获取全文

- 用 Codex 的 Chrome 浏览器控制能力接入用户正在使用的可见 Chrome 和正确的个人资料。记录任务前的标签页，只操作本次新建的页面。不要索取或复制 Cookie、密码和验证码。用户明确要当前 Chrome 时，保持该选择，不切到临时配置、无头浏览器或 Chrome for Testing。
- 先用 `CP check --host www.sciencedirect.com` 这类命令检查目标站。打开 DOI 后关注出版商和实际 PDF/CDN 域名。必要时并行运行 `CP observe --host 域名 --seconds 20` 观察活动连接。未匹配的校园入口或出版社专用域名按授权用 `CP apply --campus-domain 域名 --host 域名` 后重开任务页。共享登录、验证码和公共 CDN 需要具体核对，不整域放行。
- 默认逐篇、同一出版商间隔至少 65 秒。按 [各站获取与排障](references/downloads.md) 使用机构权限。优先取本文的出版社 PDF，失败再查机构仓储、作者公开稿。需要验证码、扫码或个人登录时保留该页给用户，记录状态，继续其他独立条目。遇到 429 暂停该站。按授权处理条款或费用。
- 等下载完成，检查实际 PDF 首页题名、DOI、页数及尾页，对照原刊页码或文章号。执行 `CP import-pdf --out OUT DOI "/path/paper.pdf" --title "完整题名" --pages 12`。页数不详时省略 `--pages`。此命令保留源文件，按 DOI 和文件摘要复用已有条目。仅在核实落盘后关闭本次打开的对应论文标签页。无 DOI 或扫描件人工核对后另记台账。
- 未取得时运行 `CP note --out OUT DOI captcha`，状态可用 login、captcha、no-access、not-found、check-pdf 或 rate-limit。最后用 `CP status --out OUT` 汇报实际新增、复用、待操作和失败项目，给出目录与缺件原因。另行注明作者稿、附仓储封页和权限不确定的版本。用户未要求时保留原件。

如用户接受独立可见窗口，可运行 `CP batch --list 清单.csv --out OUT` 或 `CP ui`。这些入口使用电脑上安装的正式版 Chrome，创建独立临时资料目录，登录状态与日常 Chrome 分开，详见 [各站获取与排障](references/downloads.md)。
