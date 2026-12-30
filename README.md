# Watchpost（哨塔）

> 一个自包含的状态页（源代码开放，非商业许可）：探针、事件工单、公告、维护窗口、邮件通知、管理后台，一条 `docker compose up -d` 跑起来。
>
> **v0.3.0 判定规则升级**：探测分为正常 / 慢响应 / 降级 / 不可用；自动工单分「重大 / 严重 / 一般」。不可用先开严重工单，持续达到 `CRITICAL_MIN_SEC` 才升级重大并补发一次升级通知；可连通但硬条件失败单独按降级处理；恢复带连续成功迟滞；慢响应不再阻塞高优先级工单；自定义节点也参与可用性告警。详见 [判定分类与触发条件](docs/RULES.md)。
>
> **v0.2.0 认证重建**（保留）：后台为「5 位一次性令牌 + 密码」双因素登录；成员首次绑定、强密码策略、邮箱验证与密码重置、每小时管理员提醒、响应式 HTML 邮件模板均已上线，详见 [认证与安全设计](docs/AUTH.md)。

## 文档导航

| 文档 | 什么时候看 |
|---|---|
| 本文件 | 第一次跑起来：快速开始、认证流程、配置项、上线检查 |
| [docs/AUTH.md](docs/AUTH.md) | 令牌工具、登录/绑定/邮箱验证/重置密码全流程、API、安全与旧数据迁移 |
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

### 1. 首次绑定管理员（必须用令牌工具）

打开 `https://<你的域名>/admin/`，全新实例显示「初始化管理员」。在服务器上生成 5 位一次性绑定令牌：

```bash
docker compose exec status-api python token_tool.py bootstrap
```

把工具输出的 5 位令牌填进页面，设置管理员用户名和密码即完成首次绑定并**直接进入后台**。

- 密码：**30–128 个字符**，必须同时包含英文大写字母、英文小写字母和数字；另有确认密码与实时规则提示。
- 管理员**不强制验证邮箱**：可以先用后台；若邮箱服务已开启且管理员未验证邮箱，进入后台时提醒一次，此后每满 1 小时提醒一次（可点「稍后提醒」继续工作）。
- 邮箱服务未开启时全员不进行邮箱验证，也没有管理员提醒。

### 2. 每次登录：令牌 + 密码双因素

```bash
docker compose exec status-api python token_tool.py login <用户名>
```

在登录页输入 **用户名 + 密码 + 本次登录令牌**，三者缺一不可。登录令牌默认 5 分钟内有效、只能使用一次；再次登录要重新生成。令牌工具是服务器本机的命令行程序，详见 [docs/AUTH.md](docs/AUTH.md)。

### 3. 创建成员与首次绑定

管理员在后台「用户」页创建成员（用户名、角色、备注名），系统生成并只显示一次 5 位**绑定令牌**。成员打开 `/admin/` →「首次绑定 / 邀请令牌」→ 输入绑定令牌并设置自己的密码（管理员不能代设或查看）。

- 邮箱服务开启时：普通成员完成首次绑定后，**必须先绑定并验证邮箱才能使用后台**，否则只能停留在邮箱验证页。
- 以后每次登录同样要「用户名 + 密码 + 新的登录令牌」；管理员可在「用户」页为成员签发登录令牌，新令牌会立即使其旧令牌失效。
- 重置密码：邮箱开启时必须通过绑定邮箱验证码重置（在登录页「忘记密码？」）；邮箱未开启时不走邮箱验证，由管理员签发重置令牌后在「首次绑定 / 重置凭据」设置新密码。

> 不想用令牌工具？它不是可选组件：v0.2 起后台没有默认密码、没有邮箱验证码登录、没有安装向导后门；`ADMIN_TOKEN` 是签发令牌的服务端根凭证，务必保密并定期轮换。

## 组成

| 服务 | 作用 | 端口 |
|---|---|---|
| `caddy` | 唯一对外入口：HTTPS、静态页、API 反代、安全响应头 | 80 / 443 |
| `status-api` | 事件 / 公告 / 维护窗口 / 节点 / 用户 / 设置 / v0.2 认证与邮箱验证码 | 内部 8099 |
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
├── server/auth_core.py    密码策略、scrypt、5 位令牌摘要原语
├── server/mail_templates.py  响应式 HTML + 纯文本邮件模板
├── server/token_tool.py   本机令牌工具（bootstrap/login/invite/reset）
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
| `LOGIN_TOKEN_TTL` | 登录令牌有效期秒，默认 300 |
| `INVITE_TOKEN_TTL` / `BOOTSTRAP_TOKEN_TTL` / `RESET_TOKEN_TTL` | 绑定/初始化/重置令牌有效期秒，默认 3600 / 1800 / 1800 |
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

- 后台登录：**用户名 + 密码 + 5 位一次性令牌**。密码用 scrypt 独立加盐存储；令牌只存带服务端密钥的 HMAC 摘要，一次性、短时有效。
- 登录/绑定失败限流：同用户名 15 分钟 5 次、同 IP 15 分钟 20 次；统一错误文案防枚举。
- 会话 Cookie：`HttpOnly; Secure; SameSite=Lax`，7 天；停用/删除/重置密码立即撤销相关会话与未使用令牌。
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
