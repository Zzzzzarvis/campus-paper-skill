# Campus Paper · 校园论文下载

在 Windows 和 macOS 上，用 Codex 和已登录的 Chrome 下载学校订阅或开放获取的论文。可以给一个 DOI、一组题名，或一份 TXT、CSV、TSV、Excel 清单。工具会先检查 Clash 分流，随后按清单下载、核对 PDF 并记录未取得的原因。

**[下载独立 Skill 压缩包](https://github.com/Zzzzzarvis/campus-paper-skill/releases/latest) · [分流与恢复](skills/campus-paper/references/network.md) · [各站取件与核验](skills/campus-paper/references/downloads.md)**

## 安装

把下面这句话发给 Codex，安装后重启 Codex。

```text
请用 $skill-installer 安装 https://github.com/Zzzzzarvis/campus-paper-skill/tree/main/skills/campus-paper
```

也可以从发布页下载 `campus-paper-v1.0.0.zip`，将其中的 `campus-paper` 整个目录放入 `$CODEX_HOME/skills/`。默认安装位置如下。

| 系统 | 安装后应能找到的文件 |
| --- | --- |
| macOS | `~/.codex/skills/campus-paper/SKILL.md` |
| Windows | `%USERPROFILE%\.codex\skills\campus-paper\SKILL.md` |

准备 Python 3.10 或以上版本、正式版 Google Chrome、已连接的校园网和已运行的 Clash Verge Rev 或 Mihomo。首次执行会在用户目录下的 `.campus-paper` 创建独立的 Python 环境并安装[依赖](skills/campus-paper/scripts/requirements.txt)。使用日常 Chrome 需要让 Codex 能操作该浏览器。

## 首次取件

确认接受下面的分流范围后，在 Codex 新会话里发送这段话，换成自己的清单或 DOI。

```text
请用 $campus-paper 下载附件中的论文。我同意备份并配置当前 Clash 订阅的分流。
请先核验 GPT 使用美国或加拿大节点、论文使用校园网 DIRECT。
用我平时登录的 Chrome，已下载的跳过，验证页留给我。核验成功后只关本次打开的论文页，最后给我文件夹和缺件清单。
```

- Codex 先检查规则模式、系统代理或 TUN 接管情况和节点候选。当前配置已生效时复用。首次配置会备份并热重载当前配置，可能短暂影响已有连接。只安装 Skill 不会改变分流。
- 工具在本机专用入口探测候选，核对出口国家、到 OpenAI 的 TLS 连接和 Mihomo 连接链。通过后，ChatGPT、OpenAI、Codex 相关域名及可识别的客户端进程使用专组 `CampusPaper-NA`。正式组只含通过核验的一个节点和 REJECT，避免节点丢失后回落到其他地区或直连。
- 常见论文网站、兰大入口、用户指定的学校域名和论文专用入口使用 DIRECT。使用其他学校时请给 Codex 图书馆或机构登录域名。跨站跳转和 PDF 附件域名可单独观察和补充。学校是否订阅该文章仍需在原站确认。
- 同一订阅下其他应用命中这些域名时也会受影响。规则只管进入该 Mihomo 实例的新连接。已有长连接、浏览器共享的第三方服务、其他 VPN 和单独设置代理的进程可能需要另行核实。请勿仅凭节点名称判断路由。
- 缺少候选、节点出口不符或无法核实 DIRECT 时，工具停止取件并尝试撤销本次配置。需要登录、扫码或人机验证时，请在原网页自行处理。仅使用本人有权访问的资源，并遵守所在机构及数据库的使用要求。

## 文件和续传

默认目录为 `~/Downloads/CampusPapers/订阅全文`。可指定其他目录，下一次使用同一个目录即可复用 `downloads.json` 中已核验的文件。该文件记录 DOI、状态、文件名、页数和 SHA-256。前两页的 DOI 或题名、页数和尾页用于初筛，扫描件、作者稿、疑似截断及元数据冲突须人工确认。

TXT 每行一个 DOI。CSV、TSV、XLSX 的表头包含 `DOI` 或 `DOI_URL`，可加 `Title`、`题名` 或 `标题`。缺 DOI 的论文可先让 Codex 根据题名、作者、年份和期刊核对。

## 手动检查和撤销

打开安装后的 `campus-paper` 目录，在终端执行对应命令。分流会保留到主动撤销。卸载前请先在使用过的订阅上各执行一次恢复。

| 操作 | macOS | Windows PowerShell |
| --- | --- | --- |
| 只读查看当前配置 | `python3 campus.py plan` | `py -3 campus.py plan` |
| 配置或重选美加节点 | `python3 campus.py apply` | `py -3 campus.py apply` |
| 检查出版社实际路径 | `python3 campus.py check --host www.sciencedirect.com` | `py -3 campus.py check --host www.sciencedirect.com` |
| 只登记清单并查重 | `python3 campus.py queue --list papers.xlsx` | `py -3 campus.py queue --list papers.xlsx` |
| 查看本地台账 | `python3 campus.py status` | `py -3 campus.py status` |
| 恢复原配置 | `python3 campus.py restore` | `py -3 campus.py restore` |

日常 Chrome 由 Codex 操作。若接受独立的可见 Chrome 窗口，可执行 `campus.py ui` 或 `campus.py batch --list papers.xlsx`，命令前加上对应系统的 Python 启动器。独立窗口需要重新登录，默认每篇启动间隔 65 秒。

Clash Verge Rev 需使用当前订阅独有的扩展脚本。独立 Mihomo 请显式指定 `CAMPUS_CONFIG`。端口、控制器、订阅变更及故障处理见[网络配置说明](skills/campus-paper/references/network.md)。本机备份可能包含敏感信息，请勿上传到 GitHub 或聊天。

## 配置参考

[Clash Verge Rev 扩展配置](https://www.clashverge.dev/guide/extend.html) · [Mihomo 路由规则](https://wiki.metacubex.one/config/rules/) · [控制器 API](https://wiki.metacubex.one/api/) · [OpenAI 网络要求](https://help.openai.com/en/articles/9247338-network-recommendations-for-chatgpt-errors-on-web-and-apps)
