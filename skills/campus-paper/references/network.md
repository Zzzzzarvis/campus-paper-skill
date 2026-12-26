# 网络设置和恢复

默认支持 Windows 和 macOS 的 Clash Verge Rev，使用 Mihomo 内核。当前订阅需有独立的 JavaScript 扩展脚本，入口为 `function main(config, profileName)` 或 `function main(config)`。保留原脚本，先调用它再插入本工具的规则、组和监听器。原订阅和其他订阅不改写。独立 Mihomo 的 YAML 模式会重写配置文件，运行时注释与格式可能变化，restore 按原始字节恢复。

## 启动顺序

- `CP plan` 只读取活动配置和本地控制器，显示工作模式、TUN 状态、候选数及安装记录。若没有独立扩展脚本，进入 Clash Verge Rev 的订阅页，在当前订阅上打开扩展脚本编辑器，保存默认 main 函数。保留已有逻辑。便携版可设置 `CAMPUS_VERGE_DIR` 指向含 profiles.yaml 的实际数据目录。
- 需要规则模式。检查 macOS 的 `scutil --proxy` 或 Windows 当前用户的系统代理配置，也可看客户端的系统代理或 TUN 状态。浏览器代理插件、系统 PAC、外部 VPN 和进程单独设置的 HTTP(S) 代理都可能改变路径。使用者授权后才调整相关开关。优先保留已有有效接管方式。
- `CP apply` 只对当前配置生效。首次安装会热重载内核。默认按现有 AI 选择、可用性及延迟挑选名称含美国或加拿大标记的真实节点，单次最多探测 5 个。可用 `--node "完整节点名"` 指定带地区标记的候选。查询 Cloudflare 的 HTTPS trace 时只读取 loc 字段，向 api.openai.com 建立 TLS 连接，并用控制器核对连接链。额外的 trace 分流仅对本工具的专用入口生效。不会提交 GPT 消息、凭据或论文内容。
- `CP check` 检查当前规则顺序、选择、出口和 doi.org 的连接。可用 `--host link.springer.com` 改为其他实际论文主机。主机需支持 HTTPS。专用入口和默认 HTTP 或 mixed 端口均检查。当内核只有 SOCKS 端口时只检查专用入口。
- `CP observe --host chatgpt.com --seconds 30` 可在开启新会话时观察真实流量。也可换成指定的论文域名。观察期间不运行对同域名的主动探测。没有活动连接只能说明未观测到。旧连接可能沿用旧路径，请在用户方便时重建相关连接，保留正在工作的会话。
- 新增专用站点可执行 `CP apply --campus-domain journals.example.edu --host journals.example.edu`。可多次传 --campus-domain。输入实测主机名，勿填顶级后缀、临时下载链接或公共云存储根域。切换订阅、连接网络、更新节点后重新检查。已有脚本、端口或配置发生冲突时先排查，避免重复套用。

## 实际作用范围

- 优先级覆盖 OpenAI、ChatGPT、oaiusercontent、oaistatic 等服务域名，包括 API、登录、文件和 WebSocket。匹配的域名无论从哪个应用发起都走专属北美组。能识别进程时，ChatGPT 和 Codex 的主进程规则补充处理其余流量。专用组只保留一个核实过的节点和 REJECT，切换订阅、节点失效或重载后若选到 REJECT，请重跑 apply。
- 常见出版社、专用附件域名、DOI、中文数据库及所添加学校域名优先于通用分流。脚本下载和独立 Chrome 使用绑定 127.0.0.1 的专用 mixed 入口，在 GPT 规则和出口检查之后用 IN-NAME 将剩余请求交给 DIRECT。日常 Chrome 使用既有系统代理或 TUN 以及域名规则。
- 域名列表在 `scripts/routing.py`。浏览器的共享第三方域名无法单靠域名判断来自哪个标签页。未进入 Mihomo、已有长连接、未来新增域名和被代理插件另行转发的流量无法由这份规则保证。出口地区依据探测时 Cloudflare 所见，代理供应商可能按目的地改变出口。不要声称已验证每个请求。DIRECT 仍遵循系统的真实路由。

## 本机配置和失败恢复

- 原生 Mihomo 可将 `CAMPUS_CONFIG` 指向该内核实际使用的 YAML。此选项高于 Clash Verge 自动发现。只应由用户明确指定，避免指向第三方客户端生成的临时文件。支持本机 Unix socket、Windows 命名管道和 loopback HTTP。控制地址可通过 `CAMPUS_CONTROLLER=127.0.0.1:端口` 覆盖。若需 `CAMPUS_SECRET`，由用户在本地设置。不要上传配置、导出环境变量、打印完整控制器响应或将密钥发到聊天中。
- 如果系统代理未指向对应实例，先处理接管方式。拒绝连接、401 或 403 时核对控制器、端口或本地密钥。无候选时检查是否有真实 US/CA 节点，勿用其他地区或 DIRECT 冒充。证书校验、出口检测或 DIRECT 核验失败时保留原设置，处理网络原因后再试。
- 每份活动配置的恢复记录保存在用户目录 `.campus-paper/profiles/`。包含原配置或脚本，按敏感文件保管。失败时自动尝试回滚。使用 `CP restore` 在相同配置下撤销。若外部编辑导致校验不一致，先保留用户修改，比较备份后手动合并。不要把所有配置还原到旧版本。若内核失联，重新载入原订阅，再重试恢复。卸载前先恢复每个曾配置过的订阅。
