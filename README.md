# Watchpost（哨塔）

> 一个自包含的状态页（源代码开放，非商业许可）：探针、事件工单、公告、维护窗口、邮件通知、管理后台，一条 `docker compose up -d` 跑起来。
>
> **v0.8.0 用户级节点权限**：管理员可在「用户」页为成员指定可管理哪些节点。被授权的维护人员只能看到并操作分配节点（调整顺序、慢阈值、删除等），不能新增或操作其他节点；只读成员被分配的节点仅在概览只读显示。旧版未限制的维护人员保持全部节点权限，可逐个收窄；新成员默认未分配。后端读取/写入接口强制校验，不只是隐藏界面；公开状态页仍对所有访客公开。详见 [用户节点权限](docs/NODE_PERMISSIONS.md)。
>
> **v0.7.0 记录保留 90 天 · 自动清理**：探针原始结果/条件明细/状态事件/聚合、自建每日可用率归档（补足 Gatus 仅约30天 uptime 的限制）、自定义节点每日记录均保留90天；已恢复超过90天的工单记录也由后台自动清理。超期清理由 collector 每轮与 status-api 后台线程自动执行，**没有手动清理按钮或接口**；未恢复工单、公告/维护/用户/设置等业务数据不自动删除。详见 [90天记录保留与自动清理](docs/RETENTION.md)。
>
> **v0.6.0 全新安装零默认节点**：不再预置「状态页入口 / 业务接口 / 探针引擎」等自检探针或演示站点；新部署启动后就是干净的「暂无监控节点」，由你自行添加真实监控目标。Gatus 要求至少一个 endpoint，因此默认配置仅保留一个 `enabled: false` 的内部占位项（不探测、不写库、不出现在任何页面/API）。空状态的原生页面、后台概览与节点页均不再误报「全部正常」或一直显示加载中。
>
> **v0.5.3 更新流程复测**：修复 worker 启动参数后的维护更新，仅递增版本号，用于再次验证后台「系统更新」的确认、备份、快进合并、重启与健康校验流程；无业务、数据或认证变更。
>
> **v0.5.2 更新执行器修复**：修复 v0.5.1 在后台点击确认后任务停在「排队中」的问题（worker 命令行 `--old`/`--from` 参数不一致）；worker 的标准错误现写入 `logs/update-worker.log`，启动后立即异常退出的任务会直接标记失败而不再挂在排队中。备份、只允许 fast-forward、健康校验与合并后失败自动回滚的机制不变；无数据/认证结构变更。详见 [docs/UPDATE.md](docs/UPDATE.md)。
>
> **v0.5.1 维护更新**：递增版本号，用于验证后台「系统更新」的远端检测、确认自动更新、重启与健康校验流程；无数据、认证或业务行为变更。
>
> **v0.5.0 系统更新**：后台侧栏底部固定新增「系统更新」（仅管理员）。页面展示作者/仓库所有人、AI 辅助制作声明与仓库/作者博客链接；自动检测 GitHub `main` 更新并提示，管理员确认后自动备份→快进合并→重启→健康校验，失败自动回滚（Windows 原生 git 部署；Docker 镜像部署检测后提示手动 `docker compose pull && docker compose up -d`）。详见 [系统更新](docs/UPDATE.md)。
>
> **v0.4.0 令牌 App 绑定**：每次登录改为「用户名 + 密码 + 已绑定令牌 App 的 6 位 TOTP 动态码」。首次/重置时用令牌工具或管理员生成一次性 5 位**绑定邀请码**，在后台扫码把 Google Authenticator、Microsoft Authenticator、1Password 等标准令牌 App 绑定到账号；动态码每 30 秒本地生成、一次一用防重放，服务器不再签发日常登录令牌。详见 [docs/AUTH.md](docs/AUTH.md)。
>
> **v0.3.0 判定规则升级**：探测分为正常 / 慢响应 / 降级 / 不可用；自动工单分「重大 / 严重 / 一般」。不可用先开严重工单，持续达到 `CRITICAL_MIN_SEC` 才升级重大并补发一次升级通知；可连通但硬条件失败单独按降级处理；恢复带连续成功迟滞；慢响应不再阻塞高优先级工单；自定义节点也参与可用性告警。详见 [判定分类与触发条件](docs/RULES.md)。
>
> **v0.2.0 认证重建**（历史，已被 v0.4 取代登录令牌部分）：强密码策略、成员首次绑定、邮箱验证与密码重置、每小时管理员提醒、响应式 HTML 邮件模板保留。

## 文档导航

| 文档 | 什么时候看 |
|---|---|
| 本文件 | 第一次跑起来：快速开始、认证流程、配置项、上线检查 |
| [docs/AUTH.md](docs/AUTH.md) | v0.4 令牌 App TOTP 扫码绑定、邀请码、登录防重放、邮箱验证/重置、API 与旧数据迁移 |
| [docs/UPDATE.md](docs/UPDATE.md) | v0.5 系统更新页、更新检测、确认自动更新 worker、备份/回滚与容器手动升级边界 |
| [docs/RETENTION.md](docs/RETENTION.md) | v0.7 记录保留90天：自动清理哪些记录、每日归档、触发周期、无手动清理、容量与测试 |
| [docs/NODE_PERMISSIONS.md](docs/NODE_PERMISSIONS.md) | v0.8 用户级节点权限：角色/分配范围、后端读写强制、用户页配置弹窗、概览过滤、测试 |
| [docs/RULES.md](docs/RULES.md) | 健康分类（正常/慢响应/降级/不可用）、严重级别、触发/升级/恢复条件与调参 |
| [docs/USAGE.md](docs/USAGE.md) | **日常使用**：后台每个页面怎么用、前台看什么、备份升级 |
| [HANDOVER.md](HANDOVER.md) | 接手维护：文件地图、部署与回滚、运维命令、踩坑记录 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 想改架构：每个选择的理由、付出的代价、什么时候该换（认证章节以 AUTH 为准） |
| [SECURITY.md](SECURITY.md) | 上报漏洞、部署侧安全基线 |
| [LICENSE](LICENSE) / [NOTICE](NOTICE) | 授权范围与第三方组件许可证 |

## 架构

```text
浏览器 ──HTTPS──► Caddy ──┬─► 静态页（web/，含重建后的后台 web/admin/）
                          ├─► /api/incidents|announcements|maintenance|nodes|users|settings|notify|auth|health ─► status-api
                          └─► /api/v1/*   ─► Gatus（探针与历史）
                                            ▲
                  status-watcher（自动工单/通知/RSS）  status-collector（导出 status.json）
```

## 快速开始

```bash
cp .env.example .env      # 只改 ADMIN_TOKEN（随机 24 位以上，如 openssl rand -hex 24）
docker compose pull       # 拉取预构建镜像 ghcr.io/balareshe/watchpost-core
docker compose up -d
```

全新安装**没有任何启用的默认探针**：打开状态页会显示「暂无监控节点」，后台概览同样显示尚未添加节点。请按 [增加监控目标](docs/USAGE.md#43-加监控目标) 添加自己的站点或服务；仓库里的 Gatus 示例全部是注释，不会生效。

### 1. 首次绑定管理员（初始化邀请码 + 令牌 App 扫码）

打开 `https://<你的域名>/admin/`，全新实例显示「初始化管理员」。在服务器上生成 5 位一次性**绑定邀请码**：

```bash
docker compose exec status-api python token_tool.py bootstrap
```

1. 在页面第 1 步输入这 5 位邀请码和想用的管理员用户名 →「下一步：绑定令牌 App」。
2. 页面显示二维码与手动密钥；用手机上的 **Google Authenticator / Microsoft Authenticator / 1Password** 等支持 TOTP 的令牌 App 扫码添加（或手动输入密钥）。
3. 设置管理员密码（30–128 个字符，必须同时包含英文大写、英文小写和数字）+ 确认密码，并填入 App 当前显示的 **6 位动态码** →「完成绑定并进入后台」。

邀请码只是入场券（默认 30 分钟、一次性），不能用于日常登录。绑定成功后直接进入后台；管理员不强制验证邮箱，邮箱开启时未验证则首次提醒、此后每小时提醒一次。

### 2. 每次登录：令牌 App 动态码 + 密码双因素

打开登录页输入 **用户名 + 密码 + 令牌 App 当前显示的 6 位动态码**，三者缺一不可。动态码每 30 秒在手机上本地更新，不需要运行任何服务器命令；同一动态码只能成功使用一次（绑定时用掉的码也已被消费，后续登录请用新出现的码）。服务器允许约 ±30 秒时钟偏差，请保持手机时间自动同步。详见 [docs/AUTH.md](docs/AUTH.md)。

### 3. 创建成员、首次绑定与找回

管理员在后台「用户」页创建成员（用户名、角色、备注名），系统生成并只显示一次 5 位**绑定邀请码**。成员打开 `/admin/` →「首次绑定 / 重置令牌 App」→ 输入邀请码 → 用自己手机令牌 App 扫描二维码/输入手动密钥 → 设置自己的密码并提交 App 当前 6 位动态码（管理员不能代设密码或代绑 App，也看不到密钥）。

- 邮箱服务开启时：普通成员完成 App 绑定后，**还必须绑定并验证邮箱才能使用后台**，否则只停留在邮箱验证页。
- 遗失手机、删除令牌 App、需要换手机或邮箱未开启时忘记密码：服务器管理员运行 `docker compose exec status-api python token_tool.py reset <用户名>` 生成 5 位重置邀请码；成员在「首次绑定 / 重置令牌 App」用邀请码扫**新**二维码、设置新密码并填新 App 动态码。成功后旧密码、旧 App 绑定、旧会话与旧邀请全部失效。
- 邮箱开启且记得密码只是忘记密码：登录页「忘记密码？」走绑定邮箱验证码，只重置密码，**不会解绑原令牌 App**；之后仍要输入 App 当前动态码。
- 旧的 `token_tool.py login` 已弃用：不会再签发登录令牌，只提示直接使用令牌 App。

> v0.4 起后台没有默认密码、没有邮箱免密登录、没有服务器签发的日常登录令牌；`ADMIN_TOKEN` 是签发绑定/重置邀请与重置设备绑定的服务端根凭证，务必保密并定期轮换。从 v0.3 升级后旧管理员/成员需用一次 `reset` 邀请重新把令牌 App 绑定到账号。

## 组成

| 服务 | 作用 | 端口 |
|---|---|---|
| `caddy` | 唯一对外入口：HTTPS、静态页、API 反代、安全响应头 | 80 / 443 |
| `status-api` | 事件 / 公告 / 维护窗口 / 节点 / 用户 / 设置 / v0.4 令牌 App TOTP + 密码认证与邮箱验证码 | 内部 8099 |
| `status-watcher` | 失败重试→自动开单、慢响应记录、邮件通知、RSS、自定义节点探测 | 内部 |
| `status-collector` | 每 2 分钟把 Gatus 的 SQLite 导成 `web/data/status.json` | 内部 |
| `gatus` | 实际探测与历史存储（30 秒一次） | 内部 8080 |

数据都在命名卷里：`gatus-data`、`api-data`、`watcher-state`、`caddy-data`、`caddy-config`。

## 目录

```text
├── docker-compose.yml     编排（5 个服务）
├── .env.example           配置模板
├── caddy/Caddyfile        域名、反代、安全头
├── config/gatus/          探针配置（节点名称、URL、间隔）
├── server/app.py          API 服务 + 认证会话/邮箱验证/用户管理
├── server/health_rules.py watcher/collector 共用的探测分类、连续段与事件级别规则
├── server/auth_core.py    密码策略、scrypt、5 位绑定邀请摘要、RFC6238 TOTP 原语
├── server/mail_templates.py  响应式 HTML + 纯文本邮件模板
├── server/token_tool.py   本机绑定邀请工具（bootstrap/invite/reset；login 已弃用）
├── server/updater.py      更新检测（GitHub main vs 本地 git）、任务状态与启动
├── server/update_worker.py 独立自动更新 worker：备份/快进/重启/健康校验/回滚
├── server/watch.py        自动化工单 + 通知 + RSS
├── collector/collect.py   Gatus → status.json
├── web/                   状态页与后台构建产物
├── admin-app/             后台源码（Vue 3 + Vite）
└── tests/                 认证原语与邮件模板单元测试
```

## 常用操作

```bash
docker compose ps                      # 服务状态
docker compose logs -f status-watcher  # 看自动工单/通知日志
docker compose logs -f status-api      # 认证/邮件日志（不打印验证码明文）
docker compose restart status-api      # 改完后端代码后重启
docker compose down                    # 停止（保留数据卷）
docker compose down -v                 # 停止并删除数据（危险）
```

**改后台界面**（`admin-app/`）：

```bash
cd admin-app && npm ci && npm run build   # 产物输出到 web/admin/
python -m unittest discover -s tests       # 认证/邮件模板单元测试（仓库根执行）
```

**加/改探针节点**：编辑 `config/gatus/config.yaml`，然后 `docker compose restart gatus`。也可以在后台「节点」页添加自定义节点（不经过 Gatus，由 watcher 探测）。

## 配置项（.env）

| 变量 | 说明 |
|---|---|
| `ADMIN_TOKEN` | **必填**。服务令牌：watcher 调用 API、令牌工具签发令牌；随机 24 位以上 |
| `DOMAIN` / `PUBLIC_URL` | 对外域名与完整地址（通知链接、邮件里的后台地址） |
| `SMTP_HOST/PORT/USER/PASS/FROM/SECURE` | 邮件；也可在后台「通知」页配置（后台优先）。主机与账号都配置即视为邮箱服务已开启 |
| `MFA_ENROLL_TTL` / `MFA_ISSUER` | 令牌 App 扫码绑定待确认密钥有效期（默认600秒，不超过邀请码）；App 内发行方显示名（默认 Watchpost） |
| `INVITE_TOKEN_TTL` / `BOOTSTRAP_TOKEN_TTL` / `RESET_TOKEN_TTL` | 5 位一次性绑定/初始化/重置邀请码有效期秒，默认 3600 / 1800 / 1800 |
| `ADMIN_EMAILS` | 已废弃：仅兼容迁移旧部署时播种待绑定管理员，不再赋予登录权限 |
| `RETRY_TIMES` / `RETRY_GAP_SEC` | 失败重试次数与间隔，全失败才升红开单 |
| `FAIL_THRESHOLD` | 连续失败多少次才进入「重试 → 开单」流程，默认 1 |
| `DEGRADED_THRESHOLD` | 可连通但硬条件失败连续多少次开「严重」降级工单，默认 2 |
| `CRITICAL_MIN_SEC` | 不可用持续多少秒从「严重」升「重大」，默认 90；watcher 与 collector 共用 |
| `SLOW_MS` / `SLOW_STREAK` | 慢响应阈值与连续次数 |
| `RECOVER_THRESHOLD` | 连续成功多少次判定恢复 |

## 邮件通知与模板

- 事件通知、邮箱验证码、密码重置验证码、测试邮件全部使用新的 Watchpost 响应式 HTML 模板，并带纯文本替代版本（`multipart/alternative`）。
- 表格布局 + 内联样式 + 620px 媒体查询，兼容手机邮件客户端、网页邮箱与桌面 Outlook；不加载外部图片/字体/脚本。
- 事件通知只发给「启用 + 已完成绑定 + 已验证邮箱」的账号。
- 后台「通知」页可直接切换「桌面端 / 手机端」预览当前主题与正文的渲染效果，再保存/测试发送。

## 上线检查

```bash
sh deploy/verify.sh 你的域名
```

会检查：页面可达、敏感路径 404、匿名管理/令牌签发接口 401、旧邮箱验证码登录已返回 410、v0.2 认证策略字段、安全头、容器、`.env` 权限与 `ADMIN_TOKEN` 非默认值。判定规则/告警验收见 [docs/RULES.md](docs/RULES.md)。

## 安全说明（v0.2）

- 后台登录：**用户名 + 密码 + 已绑定令牌 App 的 6 位 TOTP 动态码**（SHA1/30 秒，RFC6238）。密码用 scrypt 独立加盐存储；TOTP 共享密钥只在扫码绑定时下发，永不通过用户/身份 API 或日志回显，校验成功持久化时间步拒绝同一码重放。
- 5 位随机码仅是一次性绑定/重置邀请（带服务端密钥 HMAC 摘要、短时、失败限流）；服务器不再签发日常登录令牌，`token_tool.py login` 已弃用。
- 登录/绑定失败限流：同用户名 15 分钟 5 次、同 IP 15 分钟 20 次；统一错误文案防枚举。重置邀请码成功即替换密码和 TOTP 密钥、踢掉全部旧会话并作废旧邀请。
- 会话 Cookie：`HttpOnly; Secure; SameSite=Lax`，7 天；停用/删除/重置密码立即撤销相关会话与未使用邀请。
- 普通成员在邮箱服务开启时必须验证邮箱后才能使用后台 API（服务端强制，不只是前端遮挡）；管理员豁免但每小时提醒一次。
- 邮箱验证码 6 位、10 分钟有效、错 5 次作废、60 秒冷却、每小时上限 5 次；只发到已验证邮箱用于重置密码，日志不打印验证码。
- 后台不再有默认密码、邮箱免密登录或公开初始化向导；`ADMIN_TOKEN` 是根凭证，请保密并在怀疑泄露时轮换（轮换会使全部未使用令牌失效）。
- 安全响应头：HSTS、nosniff、X-Frame-Options、CSP(frame-ancestors)、Referrer-Policy、Permissions-Policy。
- `/data/*`、`/config/*`、`/.env`、`/.git/*` 一律 404；`/api/users` 永不返回密码哈希/令牌摘要；自定义节点地址只对登录用户/服务令牌可见。
- 证书：默认 Caddy 自签（`tls internal`），Cloudflare 需设 `Full`；生产建议关闭 SSH 密码登录、给 `/admin` 与 `/api/auth` 加 WAF 速率限制、定期轮换 `ADMIN_TOKEN`。

## 数据备份与迁移

所有业务数据在命名卷里。导出/导入都在宿主机执行（`api-data` 含 `status-data.json` 与会话 `sessions.json`）：

```bash
docker run --rm -v watchpost_api-data:/d -v $PWD:/o alpine tar -C /d -czf /o/api-data.tgz .
docker run --rm -v watchpost_gatus-data:/d -v $PWD:/o alpine tar -C /d -czf /o/gatus-data.tgz .
docker run --rm -v watchpost_watcher-state:/d -v $PWD:/o alpine tar -C /d -czf /o/watcher-state.tgz .

docker compose down
docker volume create watchpost_api-data
docker run --rm -v watchpost_api-data:/d -v $PWD:/b alpine tar -C /d -xzf /b/api-data.tgz
docker compose pull && docker compose up -d
```

从 v0.1.x 升级：业务数据自动保留；旧账号迁移为待绑定，旧会话与邮箱验证码登录失效，请按 [docs/AUTH.md](docs/AUTH.md) 第 7 节完成管理员与成员重新绑定。

## 许可与版权

**Watchpost 非商业源代码许可协议 1.0**（`LICENSE`）：允许个人学习、研究与非营利内部自用部署；**禁止商业使用**；分发须保留版权声明与协议全文并署名 Watchpost；修改版需说明已经改动，不得暗示为原作者官方发布。这不是 OSI 认可的开源许可，需要商业授权请通过 issue 联系原作者。

Copyright (C) 2026 balareshe（摆烂人生）· <https://github.com/balareshe/watchpost>
