# 安全基线（威胁模型 / 密钥面 / 暴露面 / 危险动作）

> 现役。适用范围：本机单用户、源码公开、不打包分发。实现事实以代码与 [`README.md`](../README.md)「这不是安全边界」为准；本文写规则与处置。

## 1. 威胁模型（先读这段）

- `qianfan` 单后台默认只监听 `127.0.0.1`；Host 只认回环，CORS 只放本机 origin；默认无登录。
- **不是权限边界**：同机进程与浏览器网页都能请求本机端口；`shell` / `write` 以运行账号权限执行。
- 风险排序：本机凭证与身份暴露面、可达依赖漏洞、公开仓库里的路径 / 用户名 / 工作稿。
- 操作者处置见 §4；完整不保证项见 §7。

## 2. 密钥面（明文、决策、轮换）

- **来源优先级**：界面粘贴（仓库外 `~/.qianfan/credentials.json`，明文）→ 配置里的环境变量名。`.env` 的 `llm_api_key` 留空；Key 不进仓库、日志、trace、SSE，接口只回 `key_set` / `key_source`。
- **明文决策**：不用系统钥匙串。同账号进程与 `shell` 可读；缓解靠运行隔离与轮换，不假装文件读不到。
- **泄露处置**：先去供应商控制台吊销并换新，再重粘 / 换环境变量；检查 `data/logs/`、`data/traces/` 与 `data/changes/`。变更 sidecar 可能含原始文件字节、不参与 redact；已进 git 历史即按泄露处理。
- **变更 sidecar**：`data/changes/<task_id>/<round>/` 可能含密钥；只留本地、不入库、不打包，删除任务与启动对账负责清理。
- **子进程环境**：`shell` 与 MCP stdio 只继承白名单；额外变量走 `mcp_servers[].env`。这挡继承，不挡读文件；Windows 的 npm 配置目录也可能暴露私有 registry 凭证。见 `backend/utils/sandbox.py`。
- **模型发现**：只向用户配置的 Provider `base_url` 发一次 `/models` 请求，带该 Provider Key；草稿用表单 Key / 环境变量。拒重定向、限时、限制响应大小、错误脱敏、不落库。本机单用户回环部署下不视为新增 SSRF 面。
- **禁止**：Key 写进提交 / 代码 / 文档 / 截图 / issue；测试只用假 Key；依赖 GitHub secret scanning。

## 3. 仓库暴露面（本机路径 / 用户名 / 主机名）

公开仓库里的 Markdown、截图与验证证据都按公开信息处理。硬规则：

- 不得出现**真实用户名 / 家目录 / 个人笔记路径 / 本机绝对路径**、主机名、内网地址或一次性工作稿。
- 占位符只用：`<repo-root>` / `<workspace>` / `<tmp>` / `<knowledge-base>` / `<user>` / `<git-root>` / `<python-install>` / `<personal-notes>`。`C:\Users\<user>` 是合规示例，不是违例。
- 配置用仓库相对路径，不写本机绝对路径。
- 机械门：`python scripts/check_no_machine_paths.py`；pre-commit `no-machine-paths` 与离线套件调用同一脚本。脚本与 `backend/tests/test_no_machine_paths.py` 是放行清单权威，不在文档复制形态猜测规则。
- 扫描全部 tracked Markdown、`docs/` 下 JSON / TXT 证据、tracked `lessons/` 与 `.pre-commit-config.yaml`；代码不在扫描面。AGENTS.md 触发行由人工与脚本对齐。
- 暴露面清理优先于历史快照冻结：`docs/archive/` 只做占位符替换，不改语义。验证证据入库前脱敏；历史截图保留 `<tmp>` 形态，不含用户名 / 主机名。
- commit 作者信息是公开元数据；清理只改 HEAD，不清历史提交。重写历史 + 强推属破坏性操作，需单独确认。
- `.env` / `data/` / `frontend/dist/` / `~/.qianfan/` / `.agents/handoffs|temp/` 都是本地态，不 `git add -f`。

## 4. 运行边界与操作者 checklist

运行边界以 §1 与 README 为准，这里只写操作：

- **隔离**：不可信任务放容器、虚拟机或专用低权账户；不要用带敏感凭据的账户跑。
- **收口**：服务只留回环，不做端口转发 / 内网暴露。`host` 非回环拒启；`auth_enabled=true` 时换掉占位 token，空 / 占位同样拒启。REST 只认 `Authorization: Bearer`；`?token=` 只给 `GET /api/tasks/{id}/events` 与 `GET /api/tasks/{id}/files/download`。访问日志按参数名脱敏 token。机制测试见 `backend/tests/test_auth.py`、`test_local_only.py`。
- **兜底**：危险规则是最后机械闸，不是完整防护；规则格式见 `.env.example`，漏掉场景靠隔离。

## 5. 危险动作规则表（现役起步集）

- 机制：`Settings.policy_rules`（JSON 数组）+ `backend/core/agent/policy.py` 的钩子；
  命中即拒，`{block, reason}` 回给模型。**空表 = 不拦**；写坏规则 warning 后作废；
  规则名命不中任何已挂载工具时启动期点名。
- `.env.example` 随附一组保守起步规则（本地 `.env` 已启用同一组）：
  破坏性文件 / OS 命令、重写 git 历史、读凭据（含 `.env` / `~/.qianfan` / ssh）、
  下载即执行、账户 / 服务 / 持久化、反弹 shell、写 `.env` 与 `.git/hooks`。
- 起步集是**可调基线**，不是完整清单：按自己的任务面删减；规则故意写得窄（避免挡正常操作），
  漏掉的场景优先靠运行隔离兜底。
- 已知边界（故意不追的取舍）：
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
  - 更一般的漏拦仍是环境变量拼接，以及 argv 被拆成多段（机制见 `.env.example` 的 pattern 说明）。

## 6. 依赖与已知 CVE

依赖版本区间见 [`requirements.txt`](../requirements.txt)；当前没有 lock / constraints 文件，安装随 PyPI 浮动。建议人工运行 `pip-audit` / `npm audit`。fastapi / starlette 的上游 `StaticFiles` 行为由 `backend/tests/test_static_guard.py` 钉住。

## 7. 本机运行边界（明确不保证的东西）

- 回环 + TrustedHost + CORS 只减少暴露面，不挡同机进程或浏览器简单请求。
- 默认无鉴权；开启后也不是进程权限边界。
- 停止 / 超时只回收本仓建立的进程树；自行脱管进程不受管；trace 不是防篡改审计日志。
- UNC / 设备路径守卫是字符串判据；工作区内 junction / symlink 指向 UNC 时，`resolve()` 仍可能先联网，随后包含性判断拒绝越界读。
