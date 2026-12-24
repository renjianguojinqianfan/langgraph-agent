# 安全基线（威胁模型 / 密钥面 / 暴露面 / 危险动作）

> **状态**：现役（2026-10-24 建立）。适用范围：本机单用户运行、源码在公开 GitHub、**不打包分发**。
> 相关决策：[ADR 0008](adr/0008-single-loop-plan-build-modes.md)（单 loop / 模式）、
> [ADR 0009](adr/0009-minimal-agent-chapter.md)（最简 agent；密钥面修订）、
> [ADR 0010](adr/0010-launch-dir-workspace-and-model-profiles.md)（日常形态；明文 Key 决策）。
> 实现事实以代码与 `README.md`「这不是安全边界」为准；本文只写**规则与处置**。

## 1. 威胁模型（先读这段）

- **部署形态**：`qianfan` 单后台；默认只监听 `127.0.0.1`；Host 只认 `127.0.0.1` / `localhost` / `::1`；
  CORS 只放本机 origin；**默认无登录**。源码公开在 GitHub，**不发 PyPI / npm / 二进制**。
- **不是权限边界**：同机其他进程、以及你浏览器里的任意网页都能把请求打到本机端口；
  `shell` / `write` 工具以**运行账号权限**执行。具体绕过手段不在本文展开；运行边界与
  操作者处置见 `README.md`「这不是安全边界」与 §4。
- **风险排序**（本机 + 不分发的前提）：① 本机凭证与身份暴露面；② 依赖漏洞里**可达**的那些；
  ③ 公开仓库里的路径 / 用户名 / 一次性工作稿泄露。下游用户与包发布 credential 风险为 0。

## 2. 密钥面（明文、决策、轮换）

- **来源优先级**：界面粘贴（`~/.qianfan/credentials.json`，仓库外，**明文**）→ 配置里写的
  环境变量名（如 `LLM_API_KEY` / `DASHSCOPE_API_KEY`，只读启动时继承的那份）。
  `.env` 的 `llm_api_key` 保持**留空**；不进仓库、日志、trace、SSE；接口只回 `key_set` /
  `key_source`（已设 / 未设 + 来源），不回 Key 本身。
- **明文落盘的决策**：ADR 0010 决策 8 与 dsh / pi / opencode 是同类取舍，不做系统钥匙串。
  已知风险：同账号进程可读；本仓 `shell` 工具也能读（ADR 0009 修订如实写）。
  缓解手段是运行隔离（§4）与轮换（下条），不是假装文件读不到。
- **轮换 / 泄露处置**：① 去供应商控制台**吊销并换新 Key**；② 界面重粘（或换环境变量）；
  ③ 检查 `data/logs/`、`data/traces/` 与 `data/changes/` 是否曾出现明文（正常应被 redact 成
  `[redacted]`；变更 sidecar 存的是被 `write`/`edit` 与 shell 捕获触达文件的原始字节（`oversized`
  降级条目不存内容），**不参与 redact**，要按文件内容本身判断）；④ 若已进过 git 历史或公开途径，**按已泄露处理**（历史不可撤回），直接轮换。
- **变更 sidecar（#343、#400）**：`data/changes/<task_id>/<round>/` 可能含文件原文（含密钥 / 凭据）。
  与 `data/` 其他运行态一样**只留在本地、不入库、不打包**；任务删除与启动对账负责清理；
  排查泄露时把它和 `data/logs/`、`data/traces/` 一起检查。
- **子进程环境**：`shell` 工具与 MCP stdio 子进程都不继承完整父环境，只拿白名单里的变量
  （`backend/utils/sandbox.py`），因此**环境变量里导出的** LLM / 云 Key 与执行器标记不会
  进入子进程。MCP 侧另由 mcp SDK 合并它自己文档化的默认安全清单
  （`DEFAULT_INHERITED_ENV_VARS`，不含凭证），测试把两者并集钉成「只拿到这些」。
  这挡的是「继承」，不是读文件：同账号子进程仍可读明文落盘的 Key（见上两条）与 Linux 的
  `/proc/$PPID/environ`。Windows 上传给 npm / npx 的 `APPDATA` / `LOCALAPPDATA` 也可能让
  MCP server 定位到含私有 registry 凭证的 `npmrc`；这不改变「非安全边界」的定位。
  第三方 MCP server 需要额外变量（含代理 / 私有 registry / CA）时，只能在
  `mcp_servers[].env` 里显式声明，这是唯一通道（#254）。
- **出站请求（模型发现，#243 P2-2 D-34 / #352）**：两条发现路径。已保存 Provider 的
  `POST /api/providers/{id}/models/discover` 只对该 Provider **自己配置的** `base_url` 发一次
  `GET <base_url>/models`，带该 Provider 的 Key；未保存草稿的 `POST /api/providers/discover`
  用请求体里的地址与表单 Key（留空回退环境变量，两者都没有时不发 `Authorization`），不接收
  Provider ID、不写任何状态。两者都拒绝重定向（不把请求带离配置的主机）、10s 级超时
  （httpx 每操作 + body 阶段墙钟）、1 MB 响应上限、错误文本脱敏、响应不落库。它们**不新增
  SSRF 面**：地址本来就由用户配置，且服务只监听回环；同一调用者也能直接配一个任意
  `base_url` 让任务请求打过去。属本机单用户前提下可接受的暴露面，不是安全边界。
- **禁止**：Key 写进 `.env`（提交）/ 代码 / 文档 / 截图 / issue；测试只用假 Key（如 `sk-test`）；
  提交前依赖 GitHub secret scanning（公开仓库免费）。

## 3. 仓库暴露面（本机路径 / 用户名 / 主机名）

公开仓库里的 Markdown、截图、验证证据都按**公开信息**处理。硬规则：

- 不得出现**真实用户名 / 家目录 / 个人笔记路径 / 本机绝对路径**、主机名、内网地址、一次性工作稿内容；
  占位符形态按下一条的清单写（`C:\Users\<user>` 是**合规示例**，不是违例，别把它读成禁止形态）。
- 文档一律用占位符：`<repo-root>` / `<workspace>` / `<tmp>` / `<knowledge-base>` / `<user>` /
  `<git-root>` / `<python-install>` / `<personal-notes>`（后三个为 #262 补：Git 安装根 /
  独立 Python 安装根 / 个人笔记库根；门禁的放行清单与本行逐字一致）。
  `.pre-commit-config.yaml` 等配置用**仓库相对路径**，不写本机绝对路径。
- **机械门（#262）**：`python scripts/check_no_machine_paths.py` 可独立运行，也由
  `no-machine-paths` 提交钩子与离线套件调用；扫描全部 tracked Markdown、`docs/` 下验证证据
  （.json / .txt）、tracked `lessons/`（含 HTML）与 `.pre-commit-config.yaml` 自身，命中
  「绝对路径且机器特有」即红。放行面是
  **确切清单**而非形态猜测：① 首个占位符之前的机器特有段全是通用根，`C:\Users\<user>` 放行，
  用户名写真实值、占位符只跟在后面的形态照样红（PR #283 返工实证的绕过形态，由
  `backend/tests/test_no_machine_paths.py` 的表驱动红绿矩阵锁定）；`..` 段与「占位符/省略号 +
  真实尾巴」两类洗白形态同样红；② 四个系统根（Windows / Program Files /
  Program Files (x86) / ProgramData，按带空格完整前缀切分，git-bash `/c/Windows` 同形态）；
  ③ 孤行省略号（`C:\...`，后面不能再跟东西），所以新写的真实路径（另一个盘符检出目录、另一个用户名的主目录）照样红。
  该测试还断言扫描面的**成员结构**（根 Markdown / docs / retros / lessons / 证据各有一名成员在面内，代码不在面内），并对全仓 docs 面跑一次零发现（CI 随离线套件强制执行）；AGENTS.md 触发行与扫描面的一致性由**人工保持**：门禁脚本自身是权威，测试不解析自然语言触发行（那会是脆弱的第二真相源）。
  代码不在扫描面：路径边界测试本来就要内嵌绝对路径输入（如临时目录下的文件）。
- **与「历史快照不改」的边界**：暴露面清理优先于快照冻结。`docs/archive/` 只做占位符替换、
  不改语义（2026-10-24 已做一轮；规则出处见 `docs/agents/workflow.md` 步 5）。
- 验证证据（`docs/assets/verification/`）落库前必须脱敏：用户名、用户配置目录、本机绝对路径
  改成占位符（2026-10-24 已对 10 个 JSON 与 `qianfan-ui.png` 做了一轮）。
- 历史验证截图保留当时的临时目录路径（`<tmp>` 形态、无用户名/主机名）；新截图要求任务目录
  不含用户名，或先脱敏再提交。
- `commit` 作者名 / 邮箱是公开且不可改的元数据（除非重写历史）；在意的话把本机 git
  `user.email` 换成 GitHub noreply（只对**新提交**生效）。
- **历史提交不会被清理覆盖**：本节的脱敏只改 HEAD；旧提交里的路径 / 用户名仍在公开
  git 历史中。要彻底移除得重写历史（`git filter-repo` + 强推），属破坏性操作，需单独确认。
- `.env` / `data/` / `frontend/dist/` / `~/.qianfan/` / `.agents/handoffs|temp/` 都是本地态
  （已 gitignore）；不要 `git add -f`。

## 4. 运行边界与操作者 checklist

运行边界（`shell` 的真实权限、默认无登录、trace 非审计日志）以 `README.md`「这不是安全边界」
与 §1 为准，本文不复述。操作者只做三件事：

- **隔离**：不可信任务（陌生网页 / 仓库 / 外部 MCP server）在容器、虚拟机或专用低权账户
  里跑；不要用带敏感凭据的账户跑不可信内容。
- **收口**：服务只留回环（默认 `127.0.0.1`），端口不做转发 / 内网暴露。`host` 非回环（如 `0.0.0.0`）
  在启动期直接拒绝（#259），所以「临时对外暴露」只能走受控端口转发；真要做时按序：
  ① 开 `auth_enabled=true` 并换掉占位 token，空 / 占位会**拒绝启动**，启动日志明示认证状态
  （#254 / #271，`TokenIssuer` 构造亦 fail-closed）；② 浏览器原生例外端点只有
  `GET /api/tasks/{id}/events`（EventSource 不能设 header）与
  `GET /api/tasks/{id}/files/download`（`<a href>` 导航不能设 header）接受 `?token=`，
  其余端点一律只认 `Authorization: Bearer`（带 `?token=` 也是 401，#271 D-46；`GET /health` 公开，就绪探针不认证）；
  ③ uvicorn access log 已装脱敏 filter，query 里的 `token=...` 输出为 `token=***`，
  按参数名解码后判定：URL 编码形态（`%74oken=...`）与大小写变体同样打码，其它 query
  参数与编码逐字节保留（#271 D-47 / 返工 H1）；④ 仍按 `README`「这不是安全边界」理解：
  同机进程可直接打 API。
- **兜底**：危险动作规则表是最后一道机械闸，不是完整防护；删条目 = 放行该类动作，加规则按
  `.env.example` 的格式（正则对每个入参文本叶子做不区分大小写搜索，不跨叶子拼接）。
  规则漏掉的场景靠上面的隔离兜底，而不是把本文读成安全承诺。

## 5. 危险动作规则表（现役起步集）

- 机制：`Settings.policy_rules`（JSON 数组）+ `backend/core/agent/policy.py` 的钩子；
  命中即拒，`{block, reason}` 回给模型。**空表 = 不拦**；写坏规则 warning 后作废；
  规则名命不中任何已挂载工具时启动期点名。
- `.env.example` 随附一组保守起步规则（本地 `.env` 已启用同一组）：
  破坏性文件 / OS 命令、重写 git 历史、读凭据（含 `.env` / `~/.qianfan` / ssh）、
  下载即执行、账户 / 服务 / 持久化、反弹 shell、写 `.env` 与 `.git/hooks`。
- 起步集是**可调基线**，不是完整清单：按自己的任务面删减；规则故意写得窄（避免挡正常操作），
  漏掉的场景优先靠运行隔离兜底。
- 已知边界（2026-10-24 评审复核，故意不追的取舍）：
  - `shutdown` / `reboot`、Linux 账户命令（`useradd` / `usermod` / `userdel` / `groupadd` /
    `groupdel`）与 `systemctl` 的 `enable|disable|mask|unmask`（允许 `--user` 一类前置旗标）
    只锚**命令位**（行首或 `;`、`&`、`|`、换行之后）；`timeout 10 shutdown`、`xargs shutdown`、
    绝对路径调用会漏拦，换来 `cat logs/shutdown.log` / `grep -rn reboot docs/` 不误伤。
    `format` / `diskpart` / `mkfs` / `bcdedit` 保持宽匹配：宁可误伤 `grep -rn bcdedit docs/`，
    也不漏磁盘 / 启动项命令。
  - `.env` 家族拦 `.env` 与 `.env.<后缀>`（后缀可多段，如 `.env.production.local`），放行
    `.env.example` / `.env.sample` / `.env.template`；引号包裹 / 括号收尾等没有空白或 shell
    元字符边界的写法可能漏拦。
  - 下载即执行拦 `| bash|sh|zsh`（含 `sudo` 前缀）；`| env bash` / `| python`、
    `sudo -u … bash` 不在表内。
  - `git restore` / `git commit --amend` 这类历史或工作树重写未覆盖。
  - 更一般的漏拦仍是环境变量拼接，以及 argv 被拆成多段（后者的机制见 `.env.example` 的
    pattern 说明）。

## 6. 依赖与已知 CVE（已修复）

- **fastapi 0.162.0 + starlette 1.10.0**（`requirements.txt` 钉 `fastapi>=0.162,<0.163`、
  `starlette>=1.3.1,<2`）：2026 同批 starlette CVE 已由上游修复。CVE-2026-48818
  （Windows `StaticFiles` UNC → SSRF / NTLM 凭证泄露，GHSA-wqp7-x3pw-xc5r）的修复点是
  在 `lookup_path` 里**先拒前导分隔符**、再调 `os.path.realpath`，修复线 1.1.0；
  下限取 1.3.1 是为覆盖同批其余条目（CVE-2026-48817
  [GHSA-x746-7m8f-x49c](https://github.com/advisories/GHSA-x746-7m8f-x49c)、CVE-2026-48710
  [GHSA-86qp-5c8j-p5mr](https://github.com/advisories/GHSA-86qp-5c8j-p5mr)、CVE-2026-54282
  [GHSA-jp82-jpqv-5vv3](https://github.com/advisories/GHSA-jp82-jpqv-5vv3)、CVE-2026-54283
  [GHSA-82w8-qh3p-5jfq](https://github.com/advisories/GHSA-82w8-qh3p-5jfq)
  等，修复线均不高于 1.3.1）。2026-10-25 用 GitHub Advisory 数据库复核。
  本仓原有的 `SafeStaticFiles` 缓解已删除，`backend/main.py` 直接用上游类；
  `backend/tests/test_static_guard.py` 断言该上游契约（含「前导分隔符路径不得触发
  `realpath`」、NUL 在解析阶段被拒）与 Windows 嵌套 `assets\app.js` 仍可服务。
- **LangGraph Store namespace 校验（Dependabot alert #16，
  [GHSA-6hmw-9432-67qq](https://github.com/advisories/GHSA-6hmw-9432-67qq) /
  CVE-2026-115883）**：本仓不使用 Store，可达性低；两钉已抬到
  `langgraph-checkpoint==4.3.0` / `langgraph-checkpoint-sqlite==3.1.2`，包含上游修复
  （上游 #9217），2026-10-25 抬版（#204）。
- 与本仓功能面无关、仍按不可达处理：mcp 的 StreamableHTTP 服务端 CVE 本仓不启用该服务端。
- 依赖没有 lock / constraints：安装随 PyPI 浮动。建议开 Dependabot alerts + 定期
  `pip-audit` / `npm audit`（2026-10-24 用 OSV 对装好的 100 个 Python 包与 78 个 npm 包做过全量扫描）。
  前端 React 18 / Vite 8 当前无 advisory；RSC 类漏洞不适用于 Vite SPA。

## 7. 本机运行边界（明确不保证的东西）

- `127.0.0.1` + `TrustedHostMiddleware`（挡 DNS rebinding）+ CORS 白名单：**减少暴露面**，
  不挡同机进程或浏览器发出的简单请求。
- 默认无鉴权：`auth_enabled=false` 时鉴权依赖本身关闭，token 仍是占位符；这不是权限边界。
- 停止 / 超时只回收本仓建立的进程树；`setsid` 等自行脱管的进程不受管；trace 不是防篡改审计日志。
- UNC / 设备路径守卫是**字符串判据**：工作区内的 junction / symlink 指向 UNC 时，`resolve()`
  仍可能先联网（随后被包含性判断拒绝，越界读不会成功）。这条既有边界不在 #254 的修复范围。

## 8. 变更记录

- 2026-10-24：建立本文件；`qianfan-ui.png` 脱敏（用户配置目录 → `<workspace>`）；10 个验证
  JSON 里的用户名 / 用户目录 / 本机绝对路径换成占位符；文档与 pre-commit 的本机绝对路径清理；
  `.env.example` 增加危险动作起步集；新增 `backend/api/static_guard.py`（CVE-2026-48818 缓解）。
- 2026-10-24（复审）：§4 精简为操作者 checklist，删除与 README 重复的越界描述；运行边界
  统一指向 `README.md`「这不是安全边界」，本文不展开任何绕过手段。
- 2026-10-24（评审返工）：`SafeStaticFiles` 改为拒**前导分隔符 / 盘符 / NUL**（原「任何反斜杠」
  在 Windows 上会把 `assets\app.js` 这类正常嵌套路径全部 404，白屏级回归）；补 mount 级回归测试。
  规则起步集补 `rm --recursive`、`.env` 多段后缀（`.env.local` / `.env.production.local`）、
  `| sudo bash`、Linux 账户 / `systemctl` 持久化，`shutdown` / `reboot`、账户 / 服务命令改为
  命令位锚定消误伤；§5 记录已知边界。
- 2026-10-25：升级 `fastapi 0.162.0` / `starlette 1.10.0`（`starlette` 显式钉 `>=1.3.1,<2`，
  `sse-starlette` 同步抬到 3.5.x），§6 从「缓解」改为「已修复」；删除
  `backend/api/static_guard.py` 与 `main.py` 的特殊挂载，回归测试改为断言上游
  `StaticFiles` 契约。新增传递依赖：`opentelemetry-api`、`annotated-doc`。
- 2026-10-25（A2）：`langgraph-checkpoint 4.2.0→4.3.0`、`langgraph-checkpoint-sqlite
  3.1.1→3.1.2`（`langgraph` 行不动），§6 的 LangGraph Store 条目改为已修复；
- 2026-10-31（#254，slice 1）：MCP stdio 子进程不再继承完整父环境，改为白名单
  （`MCP_ENV_ALLOWLIST`，含 npm / npx 需要的路径类变量）；`mcp_servers[].env` 仍是显式
  扩展通道。§2 增「子进程环境」条目，`.env.example` 与 README 同步。
- 2026-10-31（#254，slice 2）：`GET /tasks/{id}/trace` 先校验 `task_id` 是单一安全
  文件名（非法 → 400，不触达文件系统；任务不存在 → 404），不再把原始路径段拼进 trace
  文件路径（Windows 反斜杠曾是路径穿越）；`resolve_in_workspace` 改为先拒绝 UNC / 设备 /
  NUL 路径再 `resolve()`（此前 `(root / rel).resolve()` 会先拨 SMB），API preview / download
  与文件工具共用该入口；测试同时纳入 Windows 冒烟清单。§7 记录 junction / symlink 指向
  UNC 的既有限制。文档：`docs/architecture.md` 的 `/trace` 行。
  旧 checkpoint 库读回与 resume / serde 回归证据见 #204 关联 PR。
- 2026-10-31（#254，slice 3）：`auth_enabled=true` 且 `auth_token` 为空 / 空白 / 占位
  （`changeme`，大小写与前后空白不敏感）时**拒绝启动**（此前空串会绕过占位检查，issuer
  回退到公开的 `changeme` 密钥，`/auth/token` 甚至接受空密码）；启动日志（info 级）明示
  当前认证状态。默认 `auth_enabled=false` 的本地演示语义不变（§4 收口条目）。
  守卫只挂在进程入口 `backend.main`；新增入口需同样调用 `ensure_startup_auth_configured`。
- 2026-11-08（#271，auth 收尾）：`TokenIssuer` 构造 fail-closed（空 / 占位 `changeme`
  直接抛，不再回退公开密钥）；`main` 只在 `auth_enabled=true` 时构造、关闭置 None，`cli`
  入口复用同一 `ensure_startup_auth_configured`。`verify_token` 拆两档：REST 仅
  `Authorization: Bearer`；`?token=` 只允许 `GET /api/tasks/{id}/events` 与
  `GET /api/tasks/{id}/files/download`（锚定路径匹配，非前缀），其余端点忽略查询 token。
  `uvicorn.access` 日志在 `backend.main` import 时装幂等 filter，query 的 `token=...`
  输出为 `token=***`（其它查询参数保留）。§4 checklist 记录例外端点与脱敏。
- 2026-11-07（#243 P2-2 A2）：模型发现接口 `POST /api/providers/{id}/models/discover` 的
  出站面口径列入 §2（只打 Provider 自己配置的 base_url、带其 Key、拒重定向、超时/大小上限、
  错误脱敏、响应不落库）；本机单用户 / 回环部署下**不视为新增 SSRF 面**。
- 2026-11-18（#333 S7）：模型调用以 `llm_call` 写入同任务 trace（不新增存储/端点）。请求副本
  去掉认证头与 `api_key` / `token` 等敏感查询参数、对已知 Key 做 `[redacted]`、超过 128 KiB
  标 `truncated`；响应与错误完整保留，`usage` 只取实际返回值。trace 因此会含提示词、工具输出
  与模型回复副本（与既有任务内容同级的本机明文，见 §1/§7）；SSE 只发 `call_id` / `status` /
  摘要 / `(task_id, call_id)` 指针，不广播请求或响应。写入失败不改变模型结果，只记 WARNING。
- 2026-11-25（#351 / #352）：所有模型请求与模型发现统一发送 `User-Agent: qianfan/0.1.0`；
  `opencode.ai` / `www.opencode.ai` 目标额外带每次调用的 `x-opencode-session`（不含 Key /
  本机信息）。新增只读草稿发现 `POST /api/providers/discover`：表单 Key 优先、留空回退环境
  变量、两者都没有时不发 `Authorization`，不落库、不回显 Key；出站限制与已保存 Provider 的
  发现共用同一实现。§2 出站条目与 `docs/architecture.md` 的 REST / 模型配置面同步。
- 2026-12-24（#400）：Changes 捕获面从 `write`/`edit` 扩到实际执行的 shell（单次调用前后快照、忽略目录
  剪枝、缺失 before / 超大 / 读失败统一 `oversized` 降级）。sidecar 存储目录、只读认证 API、不返回绝对路径、
  任务删除 / 启动对账清理均不变；不新增端点、SSE 事件或 API 字段，§1 变更 sidecar 条目措辞同步。
