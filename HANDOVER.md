# Watchpost 交接文档

> **v0.8.0 用户级节点权限**：`users[].managedNodes`（缺失/null=旧版全部节点；显式数组=仅这些节点ID；管理员始终全部）。后端 `/api/nodes` GET 对受限用户过滤、POST新增仅全部节点权限、PATCH/DELETE逐节点强制检查；节点删除自动清引用；`/api/auth/me`与public_user输出allNodes/managedNodeIds。前端用户页节点权限弹窗、节点页仅授权操作且隐藏新增、概览只过滤显示。公开前台保持公开。详见 [docs/NODE_PERMISSIONS.md](docs/NODE_PERMISSIONS.md)。
>
> **v0.7.0 记录保留 90 天自动清理**：Gatus 原始结果/条件/事件/uptime 超过90天由 collector 自动删除；新增 `watchpost_daily_uptime` 日归档补足 Gatus uptime 仅约30天，`status.json` 的 days/dayEndpoints 读归档；自定义节点每日记录 `state/nodes-history.json` 保留90天；status-api 后台每6小时清理已恢复超90天工单。**无任何手动清理按钮/API**；未恢复工单与业务配置不删。详见 [docs/RETENTION.md](docs/RETENTION.md)。
>
> **v0.6.0 零默认监控节点**：新安装与默认 Gatus 配置不再启用任何探针/演示目标（原本地自检「状态页入口/业务接口/探针引擎」全部移除）。Gatus 至少需要一个 endpoint 才能启动，故仅保留禁用的内部占位项 `__watchpost_internal_placeholder`；状态页/后台概览/节点页增加真实空状态。`tests/test_clean_install.py` 防回归。
>
> **v0.5.2 更新执行器修复**：v0.5.1 首次实测点击确认暴露启动参数不一致（后端传 `--from`，worker 只收 `--old`），子进程 argparse 退出且 stderr 被丢弃，任务停在 queued；代码/数据未动。v0.5.2 后端统一 `worker_command()` 传 `--old`、worker 接受 `--old/--from`、stdout/stderr 写入 `logs/update-worker.log`、立即异常退出直接标 error。备份、fast-forward、健康校验、合并后失败回滚不变。
>
> **v0.5.0 系统更新**：管理员侧栏底部固定「系统更新」页（作者信息/AI 辅助声明/仓库与博客链接/更新检测/确认后自动更新）。检测比较本地 git HEAD 与 GitHub main；确认后独立 worker 备份、fetch/ff-only merge、重启运行时并健康校验，失败回滚。自动应用仅 Windows 原生 git 部署；Docker 只检测并给出 `docker compose pull && docker compose up -d`。详见 [docs/UPDATE.md](docs/UPDATE.md)。
>
> **v0.4.0 认证变更**：日常登录第二因素改为绑定在成员手机令牌 App 上的标准 TOTP（Google/Microsoft Authenticator、1Password 等，6 位/SHA1/30 秒），扫码绑定、一次一用防重放；服务器不再签发登录令牌，5 位随机码只作一次性绑定/重置邀请。详见 [docs/AUTH.md](docs/AUTH.md)。
>
> **v0.2.0 重要变更**：后台认证已重建为「令牌 + 密码」双因素，新增首次绑定、成员激活、强制邮箱验证、密码重置和响应式 HTML 邮件模板。接手请先读 [docs/AUTH.md](docs/AUTH.md)；下文第 25–27 条关于旧安装向导与 v0.2/v0.3 服务器签发登录令牌的记录仅作历史参考，相关接口与向导已移除。

面向接手维护的人：项目是什么、文件在哪、怎么部署更新、出问题怎么查、以及我们踩过的坑。

> 私有部署信息（域名、服务器地址、账号、凭据位置）**不要写进这个文件**。
> 建一个 `HANDOVER.local.md`（已在 `.gitignore` 中）记录，或写进自己的密码管理器。

---

## 1. 项目是什么

一个自包含、可自托管的状态页：探测目标服务 → 展示状态 → 自动开单 → 邮件通知 → 后台管理。

```
浏览器 ──HTTPS──► Caddy ──┬─► 静态页（web/）
                          ├─► /api/{incidents,announcements,maintenance,nodes,users,settings,auth}
                          │        └─► status-api（Python 标准库 HTTP 服务）
                          └─► /api/v1/* ─► Gatus（探针与历史，SQLite）
                                              ▲
                     status-watcher（自动工单/通知/RSS/自定义节点探测）
                     status-collector（每 2 分钟导出 status.json）
```

设计取舍：

- **不依赖数据库服务**：业务数据是 JSON 文件，探针历史交给 Gatus 的 SQLite；
- **后端纯标准库**：不装任何 pip 包，镜像小、升级不容易坏；
- **前后端分离**：前台是原生 JS，后台是 Vue 3 + Vite 构建后的静态产物；
- **只做只读监控**：不提供重启服务、改数据、回滚部署等自动修复能力。

---

## 2. 仓库文件地图

| 路径 | 作用 | 改这里会影响 |
|---|---|---|
| `docker-compose.yml` | 生产编排（镜像模式，5 个服务） | 部署形态 |
| `docker-compose.dev.yml` | 本地调试覆盖（挂载源码 + 本地构建） | 只影响开发 |
| `Dockerfile` | 核心镜像（api / watcher / collector 共用） | 三个容器 |
| `.env.example` | 配置模板 | 新部署 |
| `server/app.py` | 业务 API + v0.2 认证接口（登录/绑定/邮箱验证/重置/令牌签发/用户管理） | 后台全功能 |
| `server/auth_core.py` | 密码策略、scrypt 哈希、5 位绑定邀请摘要、RFC6238 TOTP 生成校验/防重放、otpauth URI、邮箱校验 | 所有认证安全边界 |
| `server/health_rules.py` | watcher/collector 共用的探测四分类、连续段、恢复迟滞、事件级别（v0.3.0） | 所有告警判定与日历历史级别 |
| `server/mail_templates.py` | 响应式 HTML + 纯文本邮件模板（验证码/重置/事件/测试） | 所有外发邮件外观与转义 |
| `server/token_tool.py` | 本机绑定邀请工具 CLI（bootstrap/invite/reset/status；login 已弃用只提示），已 COPY 进镜像 `/app/` | 令牌 App 首绑与找回 |
| `server/updater.py` | 更新检测（GitHub API/回退 ls-remote）、30s 缓存、本机领先判断、任务状态读取、启动独立 worker | 系统更新页/API |
| `server/retention.py` | 90天自动保留：Gatus日归档/超期清理、已恢复工单清理、自定义节点日记录工具 | 记录保留 |
| `docs/RETENTION.md` | 保留范围/触发周期/为什么需日归档/容量/无手动清理/测试 | 记录保留维护 |
| `tests/test_retention.py` | 90天边界清理、归档增量覆盖、collector真实输出、工单清理、自定义节点历史5项 | CI backend |
| `docs/NODE_PERMISSIONS.md` | v0.8 用户级节点权限模型、后端强制矩阵、界面、测试 | 节点权限维护 |
| `tests/test_node_permissions.py` | 真实HTTP集成3项：读取/me范围、操作强制、分配/回收/删除清理/角色优先 | CI backend |
| `server/update_worker.py` | 自动更新 worker：备份→fetch→ff-only merge→重启运行时→健康校验→失败 reset --hard 回滚 | 自动应用 |
| `docs/UPDATE.md` | v0.5 系统更新入口/API/worker 阶段/备份回滚/边界/测试 | 系统更新维护 |
| `tests/test_updater.py` | 检测逻辑单测 + Windows 临时 git/裸远端/假健康服务真 worker 成功/回滚/远端推进集成测试 | CI backend |
| `tests/test_auth_core.py` | 认证原语、密码边界、邀请摘要、RFC6238 TOTP 向量/窗口/重放、otpauth URI、模板转义/响应式单测 | CI backend |
| `tests/test_health_rules.py` / `tests/test_watch_rules.py` | 分类/级别/collector SQLite 集成、假后端驱动真实 watcher.tick 状态机 | CI backend |
| `server/watch.py` | 后台任务：四分类→重试/降级/慢记录→开单与同单升级、升级通知、迟滞恢复、RSS、自定义节点探测 | 自动化行为 |
| `collector/collect.py` | 把 Gatus 的 SQLite 导成 `web/data/status.json` | 状态页数据 |
| `config/gatus/config.yaml` | 探针定义（名称、URL、间隔、条件） | 监控目标 |
| `caddy/Caddyfile` | 域名、反代、安全响应头、敏感路径 404 | 入口与安全 |
| `web/` | 状态页静态资源（`index.html`、`app.js`、`style.css`、详情页） | 前台展示 |
| `web/admin/` | 后台构建产物（**已提交，部署时不需要 Node**） | 后台界面 |
| `admin-app/` | 后台源码（Vue 3 + Vite） | 改完要 `npm run build` |
| `deploy/update.sh` | 一键更新：备份 → 拉代码 → 重建 → 验收 | 升级流程 |
| `deploy/verify.sh` | 验收检查：页面 / 敏感路径 / 鉴权 / 安全头 / 容器 / 密钥权限 | 上线自检 |
| `.github/workflows/ci.yml` | CI：Python 语法+冒烟、前端构建、compose 校验 | PR 质量 |
| `.github/workflows/release.yml` | 打 tag 自动构建镜像推 GHCR（amd64+arm64） | 镜像发布 |
| `docs/AUTH.md` | v0.2 认证/令牌工具/邮箱验证/重置/邮件模板/迁移完整规范 | 认证改造与运维 |
| `docs/RULES.md` | v0.3 健康分类、触发/升级/恢复条件矩阵、前端颜色映射、调参建议 | 告警与状态页判定 |
| `docs/ARCHITECTURE.md` | 设计决策与取舍（为什么不用数据库、为什么先重试再开单） | 架构理解 |
| `docs/USAGE.md` | 使用手册（首次登录、后台各页面、前台说明、备份升级） | 用户上手 |
| `VERSION` | 版本号，`/api/health` 与后台侧栏显示 | 版本标识 |
| `LICENSE` / `NOTICE` | 非商业许可 + 第三方组件许可证 | 授权 |

**数据文件不在仓库里**：`web/data/status.json`、`web/data/nodes.json` 由采集器/watcher 生成，已 gitignore。

---

## 3. 运行形态

| 服务 | 镜像 | 说明 |
|---|---|---|
| `caddy` | `caddy:2-alpine` | 唯一公网入口，80/443 |
| `status-api` | `ghcr.io/balareshe/watchpost-core` | 内部 8099 |
| `status-watcher` | 同上 | 无端口，只跑后台任务 |
| `status-collector` | 同上 | 无端口，`while true` 每 2 分钟导出 |
| `gatus` | `twinproduction/gatus` | 内部 8080 |

命名卷（`docker compose down` 不会删，`down -v` 会）：

```
watchpost_gatus-data     探针历史（SQLite，含 -wal）
watchpost_api-data       业务 JSON + 会话
watchpost_watcher-state  自定义节点采样
watchpost_caddy-data     证书
watchpost_caddy-config   Caddy 配置缓存
```

---

## 4. 部署

### 镜像方式（推荐）

```bash
cp .env.example .env      # 至少改 ADMIN_TOKEN（随机 24 位以上）
docker compose pull
docker compose up -d
# 首次绑定：生成 5 位一次性初始化邀请码，再到 /admin/ 扫码把令牌 App 绑定到管理员账号
docker compose exec status-api python token_tool.py bootstrap
# 日常登录不再运行工具：用令牌 App 当前 6 位 TOTP 动态码 + 用户名 + 密码
# 遗失手机/重置绑定并换密：docker compose exec status-api python token_tool.py reset <用户名>
sh deploy/verify.sh <域名>
```

固定版本：`.env` 里 `WATCHPOST_VERSION=0.1.0`；留空跟随 `latest`。

### 源码方式

```bash
tar -xzf watchpost-v0.1.0.tar.gz -C /opt/watchpost
cd /opt/watchpost && cp .env.example .env && docker compose up -d
```

### 本地开发

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build
# 改 server/*.py 后只需 docker compose restart status-api status-watcher
```

### HTTPS / 证书

- 默认 `tls internal`（Caddy 自签，浏览器报警，CDN 需设为 **Full** 而非 Full strict）
- 想用正规证书：换成 Cloudflare Origin 证书或 Let's Encrypt（DNS-01），把 CDN 改为 Full (strict)

---

## 5. 配置项（`.env`）

| 变量 | 必填 | 说明 |
|---|---|---|
| `ADMIN_TOKEN` | ✅ | 根服务令牌：watcher 调 API、令牌工具签发一次性令牌（HMAC 密钥也由它派生）；随机 24 位以上，泄露即轮换 |
| `ADMIN_EMAILS` | — | v0.2 起已废弃：仅空库迁移时播种待绑定管理员，不再赋予登录权限 |
| `INVITE_TOKEN_TTL` / `BOOTSTRAP_TOKEN_TTL` / `RESET_TOKEN_TTL` | — | 5 位一次性绑定/重置**邀请码**有效期秒，默认 3600 / 1800 / 1800（不再有登录令牌 TTL） |
| `MFA_ENROLL_TTL` / `MFA_ISSUER` | — | 令牌 App 扫码待确认密钥有效期（默认 600 秒且不超过邀请码）；App 内发行方名称（默认 Watchpost） |
| `SMTP_HOST` + `SMTP_USER` | — | 两者都可用即视为邮箱服务开启：普通成员强制验证邮箱、管理员每小时提醒；未开启则全员免邮箱验证 |
| `DOMAIN` / `PUBLIC_URL` | ✅ | 域名与完整地址（Caddy 模板变量 / 通知链接） |
| `WATCHPOST_VERSION` | — | 镜像版本，空则 `latest` |
| `SMTP_HOST/PORT/USER/PASS/FROM/SECURE` | — | 邮件；也可在后台「通知」页配置（后台优先） |
| `RETRY_TIMES` / `RETRY_GAP_SEC` | — | 失败重试次数与间隔，全失败才升红开单 |
| `FAIL_THRESHOLD` | — | 连续失败多少次才进入「重试 → 开单」流程，默认 1（一次失败就重试确认） |
| `DEGRADED_THRESHOLD` | — | 可连通但非可用性硬条件失败连续多少次开「严重」降级工单，默认 2 |
| `CRITICAL_MIN_SEC` | — | 不可用持续门槛秒；watcher 从严重升重大 + collector 历史级别共用，默认 90。compose 已同时传入 watcher/collector |
| `SLOW_MS` / `SLOW_STREAK` | — | 慢响应阈值（ms）与连续次数 |
| `RECOVER_THRESHOLD` | — | 连续成功多少次判定恢复 |
| `COLLECT_INTERVAL` / `INTERVAL_SEC` | — | 采集与 watcher 轮询间隔（秒） |

---

## 6. 更新与回滚

```bash
sh deploy/update.sh            # 备份数据 → git pull → compose up → 验收
sh deploy/update.sh v0.1.0     # 切到指定 tag
```

**镜像模式下的关键点**：镜像由打 tag 触发构建，光 `git pull` 不会更新容器里的代码。

```bash
git tag -a v0.1.1 -m "..." && git push origin v0.1.1   # 触发 Actions 构建
# 构建完成后：
docker compose pull && docker compose up -d
```

只改 `web/`、`config/`、`caddy/` 不需要重新构建镜像。

**回滚数据**：

```bash
docker run --rm -v watchpost_api-data:/d -v /root/dsh-backups:/b alpine \
  sh -c 'rm -rf /d/* && tar -C /d -xzf /b/api-data-<时间戳>.tgz'
```

---

## 7. 数据与备份

- 业务数据：`watchpost_api-data` → `/data/status-data.json`（事件/公告/维护/节点/用户/设置）
- 探针历史：`watchpost_gatus-data` → `/data/data.db`（**真正数据在 `data.db-wal`，主库只有几 KB**）
- 备份命令见 `deploy/update.sh`（每次更新前自动备份到 `/root/dsh-backups`）
- 迁移到新机器：导出各卷 → 新机器建同名卷 → 导入 → `docker compose up -d`

---

## 8. 运维命令速查

```bash
docker compose ps                                  # 状态
docker compose logs -f status-watcher              # 自动工单/通知
docker compose logs -f status-collector            # 数据导出
docker compose restart status-api                  # 改后端后重启（源码模式）
docker compose exec status-api sh                  # 进容器
curl -s https://<域名>/api/health                  # 版本与存活
sh deploy/verify.sh <域名>                         # 分组逐项验收
```

排障顺序：`/api/health` → 容器状态 → 对应服务日志 → `web/data/status.json` 是否有新数据 → Caddy 反代。

---

## 9. 踩坑记录（都是实际发生过的）

### Caddy

1. **`redir` 不能写在 `handle` 里**：`handle /admin { redir /admin/ 302 }` 会被当成「匹配器 + 目标」解析，结果是 **200 + 空响应体**（页面白屏）。必须写在站点层：`redir /admin /admin/ 302`。
2. **API 路由是白名单**：新增一个接口（如 `/api/users`）必须在 Caddyfile 里显式加 `handle`，否则会被 `/api/*` 兜给 Gatus 返回 404。
3. **`try_files {path} /index.html` 会把任意路径兜成 200 首页**：敏感路径看起来"存在"其实返回的是 HTML。必须显式 `respond 404`，同时**单独放行**前台真正要读的 `/data/status.json`、`/data/nodes.json`。
4. **`header` 指令用块写法**才能一次加多个安全头；`-Server` 可去掉 `Server: Caddy`。

### 缓存

5. **Cloudflare 会缓存 `.js` 和 `.json`**：只发 `Cache-Control: no-store` 不够，还要 `CDN-Cache-Control: no-store`；前端资源改完用 `?v=N` 版本号兜底。

### 前端

6. **`[hidden]` 会被 `display` 覆盖**：元素明明 `hidden` 却还显示，需要全局 `[hidden] { display: none !important; }`。
7. **构建产物要提交**：`web/admin/` 是 Vite 产物，部署机不装 Node，改后台必须本地/CI 构建后提交。

### Gatus / 采集

8. **`results` 数组是旧→新正序**：最新一条是 `results[len-1]`，取「最近 5 条」要 `slice(-5).reverse()`。
9. **Gatus 数据主要在 WAL**：`cp data.db` 只有 4 KB，必须连 `data.db-wal`、`data.db-shm` 一起拷。
10. **Gatus 时区是 UTC**：时间戳形如 `2026-11-12 11:31:07.189 +0000 UTC`，展示要转本地时区。
11. **采集器曾每 2 分钟全表读 `endpoint_results`**：已改为 `WHERE endpoint_id=? AND timestamp>=?`，并补 `(endpoint_id, timestamp)` 复合索引；`EXPLAIN QUERY PLAN` 可验证走索引。

### Docker / 编排

12. **容器内访问自己的公网域名会被 CDN 拦**（Cloudflare 403）：容器间调用一律用服务名（`http://status-api:8099`）。
13. **改 compose 项目名会改卷名前缀**：`status-page_*` → `watchpost_*`，旧容器还在用旧项目名；`docker compose down` 必须显式 `-p <旧项目名>` 才停得掉，否则报容器名冲突。
14. **只读挂载里不能再挂文件**：往 `./server:/app:ro` 里挂 `/app/VERSION` 会失败（read-only file system），版本文件要跟着源码目录走。
15. **打包要排除 `.git`**：不排除时包从 64 个文件涨到 345 个、体积翻 4 倍。

### 后端 / 鉴权

16. **鉴权前必须先读完请求体**：否则 401/403 时 body 留在 keep-alive 连接里，被当作下一个请求行解析，出现 `{"email":...}GET /api/users` → 501 的诡异错误。
17. **枚举防护**：验证码校验失败统一返回「验证码不正确或该邮箱无权限」，不区分邮箱是否存在。
18. **设置接口要把 SMTP 密码打码**，保存时忽略打码值，否则会把 `********` 写进配置。

### 前端脚本

19. **Windows 上的 shell 脚本会带 CRLF**：用 PowerShell 写出的 `.sh` 在 Linux 上执行报 `word unexpected`，需统一转 LF。
20. **PowerShell 双引号里 `\n` 不是换行**：往文件写 Markdown 时会写进字面量 `\n`。改文件内容优先用 Python/Node 脚本。

### 2026-11 修复（v0.1.1）

21. **每个带 body 的方法都要先读完请求体再鉴权**：POST 早就这么写了，PATCH 漏了，同样能复现 `{"..."}PATCH` → 501。新增带 body 的方法时别忘。
22. **`sessions.json` 的读-改-写要整体加锁**：只有文件级原子替换不够，两个并发登录会互相覆盖，表现为「刚登录就被踢」。
23. **慢响应工单别用标题文案当标识**：去重和自动关闭都靠 `is_slow_incident()`，后台一改模板就失效。现在写入 `kind: "slow"`，老数据仍按「silent + 标题」回退。
24. **dev 模式改 `collector/collect.py` 不生效**：镜像里执行的是 `/app/collect.py` 这份拷贝，只挂 `./collector` 没用；dev 覆盖已把 command 改成走挂载路径。

### 2026-11 新增（v0.1.2，历史记录；安装向导已被 v0.2.0 认证重建取代）

25. **首次安装向导**：不填 `ADMIN_EMAILS` 时没有账号可登录（历史设计缺陷）。现在 `/admin/` 会自动进安装页，令牌从日志取。见 README「快速开始」。
26. **安装接口必须默认关闭**：`GET /api/setup` 只报 `needed`；`POST` 需要一次性令牌、单 IP 限流、且 `users` 非空时永久拒绝，否则就是公网抢注后门。
27. **初始化令牌不能落盘**：只存内存、只打印日志，容器重启即失效；不要为了「方便」写进 `.env` 或返回给前端。
28. **代码级默认值要和 compose 默认值对齐**：`FAIL_THRESHOLD` 曾是 compose 写 1、`watch.py` 写 3，用 compose 跑没问题，`docker run` / 直接跑脚本就变成 3。改默认值时三处一起改：`.env.example`、`docker-compose.yml`、`os.environ.get(..., "N")`。
29. **新增 API 必须同时在 Caddyfile 里加白名单**：`/api/*` 的兜底是转发给 Gatus，不是给 API。v0.1.2 加了 `/api/setup` 却忘了改 Caddyfile，表现为 `Cannot GET /api/setup`（请求进了 Gatus），而直连容器 8099 一切正常——排查时先 `docker exec` 直连绕过 Caddy 定位。改完 `caddy validate` + `caddy reload` 热加载，不用重启容器。

---

### v0.2.0 认证重建与邮件模板（2026-12）

- 设计、状态机、API、迁移和安全取舍全部见 [docs/AUTH.md](docs/AUTH.md)，不要只改前端提示：普通成员的强制邮箱验证由 `_authorized()` 在服务端执行，返回 `403 code=EMAIL_REQUIRED`。
- 旧数据 `authSchema != 2` 启动时自动迁移：旧用户保留但 `state=pending_bind`、无密码、旧邮箱不计已验证；旧会话无 `uid` 丢弃；旧 `ADMIN_EMAILS` 不再能登录。bootstrap 会优先认领第一位待绑定管理员记录并允许设置新用户名/密码。
- 令牌工具在容器内直接可用（`docker compose exec status-api python token_tool.py ...`）；本机裸跑自动读仓库 `.env`。`/api/auth/tokens` 是唯一签发入口：CLI 用服务令牌可签 bootstrap/invite/login/reset；管理员会话不能签 bootstrap，邮箱开启时后台会话不能签 reset（CLI reset 是服务器级破窗）。
- 管理员邮箱提醒不是定时邮件/前端 localStorage：后端 `/api/auth/me` 用用户字段 `lastEmailReminderAt`（epoch 秒）判断满 3600 秒才置 `emailReminderDue=true`，前端首次进入+每分钟静默刷新并弹窗；验证成功清零。新 Schema 字段是 float，不要写 ISO 字符串。
- 邮件模板：`mail_templates._shell` 的 `%`-格式化正文时，样式表用 `_style_sheet()` 在格式化后通过占位符替换插入——CSS 里的 `100%` 不要直接塞进被 `%` 格式化的字符串。
- 邮件统一 `multipart/alternative`（纯文本 + HTML）。事件通知只发给已激活且 `emailVerified` 的账号。后台预览 `POST /api/settings/email-preview` 不保存、不发送。
- `resolve_smtp()` 修复：默认设置里的 `smtpPort=465` 不再盖掉环境变量 `SMTP_PORT`；只有后台确实保存了 SMTP 主机/账号时才采用后台端口/加密方式（本地 TLS SMTP 桩实测发现）。
- `save_settings()` 对 `notify.smtpPass` 为 `MASKED`、`None` 或空串时保留原密码，前端加载不再把掩码写回。
- 本机原生部署的 QA 注意：PowerShell 脚本参数不能命名 `-Db`（与 `-Debug` 前缀冲突）；这是 `watchpost-local` 运行时脚本的坑，不在仓库生产代码中。

### v0.3.0 判定分类与触发条件（2026-12）

- 单一规则源 `server/health_rules.py`；Dockerfile 把它 COPY 到 `/app/health_rules.py`，collector 在 `/app/collect.py` 可直接 import；本机裸跑时 `collector/collect.py` 会把 `../server` 插入 `sys.path`。新增规则必须同时改 watcher/collector 测试，别在两边复制 if。
- 探测四类：`healthy`/`slow`/`degraded`/`unavailable`。区分 degraded 与 unavailable 靠 Gatus `conditionResults`：可达（connected!=false 且 status>0）且失败 token 不含 `STATUS/CONNECTED/DNS_RCODE` 才是 degraded。Gatus API 的失败条件文本带实际值如 `[RESPONSE_TIME] (2500) < 2000`，DB 的条件文本不带值；规则只取方括号 token，二者都兼容。
- 级别：不可用开单时按异常段年龄直接给 `major`（<CRITICAL_MIN_SEC）或 `critical`（≥门槛）；打开后只有 `auto=true && kind=outage && severity=major` 的未恢复工单会被 watcher 升 critical 并发 `/api/notify kind=escalated`。degraded 永远是 major，不因时长升级。短时不可用/降级在状态页是橙色 major，红色只留给持续不可用的 critical；`down/warn` 旧别名只用于兼容输入。
- 历史 collector 改为读 `endpoint_results + endpoint_result_conditions` 给每个 Gatus UNHEALTHY 窗口定性；`endpoint_events` 保留做窗口起止。合并条件由 `inc.start <= last.end` 改成严格 `<`，首尾相接不再错误合并；窗口内出现任一 unavailable 合并后按 unavailable。结果超过 Gatus 保留条数时老事件无明细，回退 UNHEALTHY→unavailable、其他→degraded。不要恢复旧的「短 down 降 warn」逻辑。
- watcher 旧 bug：`active_for(name)` 把 silent slow 也当成占位工单，慢记录存在时服务真挂了不会开 critical；v0.3 分离 `open_avail_for`/`open_slow_for`，更高优先级出现就关闭旧 slow；慢恢复要求连续 RECOVER_THRESHOLD 次正常速度，可用性恢复允许慢但成功（先恢复可用，再由慢记录跟踪）。
- 自定义节点现在也进入可用性状态机（本地 samples 连续失败 + `confirm_failure(url)` 现场重试，开 outage/升级/恢复）；此前只会慢响应记录。自定义节点不产生 degraded（本地 probe 没有条件明细）。
- 新配置 `DEGRADED_THRESHOLD=2` 已加入 compose watcher env、.env.example、watch.py 默认值、本机 start-watchpost.ps1 白名单；`CRITICAL_MIN_SEC` 之前只传 collector，现在也传 watcher（漏传会导致 watcher 用默认90而环境变量改了不生效）。
- 通知新增 `kind=escalated`：`render_incident_mail()` 加 `[升级为重大]` 前缀，`mail_templates.incident_email(escalated=True)` 用「服务异常升级」 eyebrow/红强调；`/api/notify` 由 watcher 用服务令牌调用，API 创建非 silent 自动工单仍只负责首次通知，恢复仍不发。
- 前端：`web/app.js severityClass` 把 major 映射为橙色 `major`（critical/down 才红）；`failedProbeState()` 复制 token 规则给组件行显示降级橙点；`dayState` 优先级 red>orange>yellow；`index.html` 资源版本升 v=39；`web/style.css` 新增 `--major:#f97316` 及 cal/dot/sev-tag 类；`incident.html` 同步。后台 `api.js severityClass` major→major，Tickets 筛选拆分重大/严重，Tickets/TicketDetail scoped CSS 加 `.sev-tag.major`；改完必须 `npm run build` 并提交 web/admin（Windows Vite 输出 index.html CRLF，提交前转 LF）。
- 测试：`tests/test_health_rules.py`（含合成 Gatus SQLite 跑真实 collect.py）与 `tests/test_watch_rules.py`（内存假后端驱动真实 watch.tick）加入 unittest discover，总数 39；CI 会自动跑。

### v0.4.0 令牌 App（TOTP）绑定与登录（2026-12）

- `server/auth_core.py` 新增标准 TOTP：20字节随机 Base32密钥（32字符无填充）、HMAC-SHA1、6位、30秒。`totp_at(secret, for_time, digits=...)`、`verify_totp(secret, code, last_step=None, now=None, window=1)` 返回 `(ok, matched_step)`，只接受 matched_step > last_step（单调防重放）；`normalize_totp_code` 去空格只收6位数字。RFC6238 SHA1 官方向量（T=59→94287082 等）在 tests/test_auth_core.py。`totp_uri` 输出 `otpauth://totp/Watchpost%3A<user>?secret=...&issuer=...&algorithm=SHA1&digits=6&period=30`。
- 重要：原需求「5位随机码」与主流令牌 App 不兼容；v0.4 登录动态码为 App 标准6位，5位只保留给服务器签发的一次性绑定/重置邀请码（`TOKEN_PURPOSES=("bootstrap","invite","reset")`，`"login"` 明确报错/工具提示弃用）。不要再添加 login purpose 或服务器登录令牌。
- `AUTH_SCHEMA=3`。迁移清空 `authTokens/mfaEnrollments/sessions.json`，所有用户保留密码但 `mfaEnabled=false,totpSecret="",totpLastStep=null,totpBoundAt=null`。`is_active_user` 仍看 state active+passwordHash（供 CLI reset 给旧账号重绑）；`session_user`/登录还要求 `is_mfa_ready`。旧启用管理员存在时 bootstrapRequired=false，需 `token_tool.py reset admin` 后经 Bind 页重新绑定 App，不能重新 bootstrap。
- 两步绑定：`POST /api/auth/bootstrap/begin {token,username}` 和 `/api/auth/bind/begin {token}` 验证5位邀请但不消费，调用 `create_mfa_enrollment(data,purpose,token_record,user,username)` 生成 `mfaEnrollments` 待确认记录（随机secret、expiresAt=min(now+MFA_ENROLL_TTL, token.exp)）并返回 `enrollment_payload`（enrollmentId,mode,username,issuer,account,secret,formattedSecret,otpauthUri,digits6,period30）。同一 tokenId 重复 begin 会替换旧 enrollment。`/bootstrap/complete` 与 `/bind/complete` 接收 `{enrollmentId,password,totp}`：校验未过期、对应 token 仍活动、用户名占用/账号状态、密码策略、TOTP；成功才写正式 `totpSecret,mfaEnabled=true,totpLastStep=matched,totpBoundAt`，消费邀请删 enrollment。invite 自动建会话（kind invite）；reset 替换密码+密钥、删该用户所有 tokens/enrollments、drop sessions、不自动登录。旧单步 `/api/auth/bootstrap` `/api/auth/bind` 返回410。
- 登录 `POST /api/auth/login {username,password,totp}`（旧字段 token/code 兼容读取但只收6位TOTP）。未知账号或密码错先 dummy/scrypt；密码正确但未绑 App 返回409 code MFA_NOT_BOUND（不泄露给密码错者）；TOTP错或重放统一401并计入 login_blocked 用户名5/15min IP20/15min。成功在 LOCK 内把 lastStep 设为 matched_step 并保存，create_session。`totpLastStep` 持久化在数据文件，所以重启也不可重放旧码；绑定时用掉的码同一时间步/更早也不可用于登录，需等下一个30秒码。允许 ±1 步。
- `public_user/me_payload` 增加 mfaEnabled/totpBoundAt（me mfaEnabled），绝不返回 totpSecret 或 enrollment secret。`/api/auth/status` 返回 `enrollTtlSec` 与 `mfa:{type:"totp",algorithm:"SHA1",digits:6,period:30,issuer,window:1}`，不再有 loginTokenTtlSec。`/api/auth/tokens {"purpose":"login"}` 返回400。reset purpose 仍需 is_active_user；管理员会话在 smtp_on 时不能签 reset（CLI service 可破窗）。邮箱重置密码只换 passwordHash 不动 TOTP。
- 前端新增依赖 `qrcode@^1.5.4`（MIT，写入 package.json/lock/NOTICE），`admin-app/src/components/TotpEnroll.vue` 用 QRCode.toDataURL 渲染 otpauth URI，同显发行方/账号/TOTP参数/4位分组手动密钥/复制。重写 Setup.vue、Bind.vue 为两步：第1步邀请码(+用户名)调 begin，第2步显示二维码+密码+6位totp调 complete；旧码失效可返回第1步。Login.vue 改6位 `#login-totp` 提交 `{username,password,totp}`；Forget 文案说明邮箱只改密码不解绑App；Settings 展示 mfaEnabled/新规则；store session 加 mfaEnabled；Users.vue 去掉生成登录令牌，只保留 invite 和 smtp off 时 reset，状态区分待绑定/待绑定令牌App/正常，文案全面更新。style.css 新增 .totp-enroll/.totp-qr-box/.totp-info/.totp-kv/.totp-secret/.totp-code-input/.totp-apps 等，620px 下二维码纵向居中。构建产物 index--Fool_Fv.css + index-IJ_H6J6Y.js（v0.3 旧 assets 删除）；Windows Vite index CRLF 提交前转 LF。
- token_tool.py 更新为绑定邀请工具：bootstrap/invite/reset/status；保留 login 子命令只为打印弃用提示返回2；输出「绑定邀请码（5位）」并指导扫码+动态码。compose 移除 LOGIN_TOKEN_TTL，新增 MFA_ENROLL_TTL/MFA_ISSUER；.env.example/native start脚本同步。verify.sh 旧的 v0.2 策略检查仍能通过（tokenDigits5/password）；发布后建议扩展检查 mfa digits6。
- 测试：test_auth_core.py 原 TokenTests 第一个测试改 invite；新增 test_login_purpose_removed；TotpTests 5项含 RFC 8位/默认6位、密钥生成/格式化/otpauth URI、±窗口/重放/下步成功/错误码。全仓 unittest 45 项全绿（v0.3 39 + 新增 TOTP/邀请用途/流程测试 6）。
- 本机 v0.3→v0.4 升级需一次 CLI reset admin 后真实浏览器扫码绑定+登录验证；自动化测试用 auth_core.totp_at 模拟令牌 App 当前/下一步动态码。测试完应恢复 admin 到未绑定 mfa 状态或明确留出可绑定路径，不能把只存在测试脚本里的 secret 留在正式绑定。最终交付让用户自己扫码。

### v0.8.0 用户级节点权限（2026-12-31）

- 需求：「加一个用户功能，指定哪个用户可以管理哪个节点，并对该节点进行操作和显示」。口径：后台节点管理与概览显示按用户授权；公开状态页仍公开；事件/公告/维护等模块仍按原角色全局权限。当前可分配对象为 `data.nodes` 中节点（节点页/API的节点列表）。
- 数据/函数：`users[].managedNodes` 可选；缺失/null=旧版全部节点后向兼容；显式list=仅这些节点ID；新 `build_user` 默认显式[]未分配。`normalize_node_ids(value,valid_ids=None)`去重/最多500/指定valid拒绝不存在；`node_scope_for(user)`兼容原始user(managedNodes)与session/public快照(allNodes+managedNodeIds)，admin优先全部；`can_manage_node`. `public_user`与`me_payload`增加allNodes/managedNodeIds；`session_user`快照也带，每次请求回查用户最新记录即时生效。降级admin若无managedNodes默认写[]避免继承通配全部。
- 后端强制：GET /api/nodes匿名仍剥离url；服务/admin/旧版all见全部；受限登录用户仅见id在allowed的节点（URL可见给授权管理）。POST /api/nodes 在标准write鉴权后，node_actor在锁外取（避免session_user再取LOCK死锁），受限非admin返回403不能新增。PATCH /api/nodes/:id 锁内item找到后node_actor范围检查否则403；DELETE同样且删除成功后清理所有users显式managedNodes中该id。POST /api/users可带managedNodeIds验证；PATCH /api/users/:id managedNodeIds验证保存（仅admin）。服务令牌不受用户范围限制。注意node_scope_for需要识别session快照，首版测试发现flattened快照无raw managedNodes导致误当all，已修复并回归。
- 前端 store.js session加allNodes/managedNodeIds，applyMe/reset；hasAllNodes()、canManageNode(id)。Dashboard.vue非allNodes时用 `/api/nodes`返回的授权节点名集合过滤Gatus rows和custom live rows，统计只看可见，页头提示仅显示授权节点。Nodes.vue头部按范围文案、受限维护人员可对可见节点用现有上移/下移/慢阈值/删除操作但隐藏「添加节点」卡片并提示；viewer仍不能进节点页。Users.vue load并行users+nodes；列表每用户显示「可管理节点」：admin全部、旧版allNodes全部可收窄、显式显示node-chip名称、空未分配并区分viewer只读；按钮配置可管理/可见节点打开 modal 复选列表（名称/内置自定义/启用/ID，全选当前/清空/已选数量），保存PATCH managedNodeIds，不存在名称显示已不存在。新用户默认未分配提示管理员点击配置。role下拉说明更新。style.css新增node-scope-row/scope-label/node-chip/scope-edit/perm-card/perm-tools/perm-list/perm-option/perm-copy/perm-actions等。重建web/admin最终待记录。
- 测试新增tests/test_node_permissions.py 3项真实HTTP：临时DATA+sessions+随机端口启动server/app.py，用户admin/显式n1维护alice/旧版无字段维护bob/显式n2只读carol/默认[]维护dave。①匿名GET nodes无url，alice仅n1带url,bob全,carol仅n2,dave空,admin/服务全；me和users allNodes/ids正确；alice访问users403。②alice改n1成功、改n2/删n2/新增节点403；bob旧版可改n2；dave改/新增403；carol写403；admin新增节点、服务改新节点200。③分配n2立即生效me更新；未知id400原范围不变；删n1自动移出alice列表且再改404；bob可显式收窄；POST eve带managedNodeIds成功，非法400；alice升admin后全部权限恢复。全仓总69项。
- 文档/版本：新增docs/NODE_PERMISSIONS.md，README顶部/导航、USAGE节点与用户角色说明、HANDOVER本记录；版本0.8.0（VERSION/server.VERSION/admin package+lock/.env.example/本地watchpost\.env）。admin重新构建最终assets `web/admin/assets/index-iVKbe-XJ.css`（40.16kB）与 `index-B3cKydp6.js`（243.87kB），index.html规范化LF。全仓69项测试实测OK，py_compile/app.js/diff-check通过。
- 本机v0.8.0真实验收：临时备份data/sessions/state/generated后，用真实CLI reset+TOTP临时登录admin创建两个真实自定义节点（主站门户、支付 API）与维护人员nodeops，watcher真实生成两项live；Chrome159/CDP用管理员「用户」页确认nodeops初始仅显示主站门户chip，打开节点权限弹窗看到2项、仅主站门户勾选；UI勾选支付API保存→后端ops GET nodes立刻2项，再UI取消支付API保存→仅主站门户。切换nodeops会话：概览只显示主站门户/监控节点1/页头仅显示授权给你的节点，不含支付API；节点页只列主站门户、显示受限说明、有慢阈值/删除操作、无添加节点卡片；通过UI把授权节点慢阈值改750并成功reload显示慢阈值750ms。浏览器内实测ops GET /api/nodes仅[主站门户]，PATCH/DELETE未授权支付API→403、POST新增→403，me role=maintainer/allNodes=false/managedNodeIds=[n1]。仅有的3条浏览器403网络日志是脚本故意越权guards的预期响应，无JS异常；截图为真实状态但测试数据随后全部恢复。最终恢复原始data/sessions/state/generated并重启：health0.8.0、nodes0/users1、admin原mfaEnabled=true/sessions163字节、watcher nodes-history空、web nodes空、run仅pids.json。预览previews/node-permissions-admin-users.png、node-permissions-modal.png、node-permissions-ops-dashboard.png、node-permissions-ops-nodes.png保留。

### v0.7.0 记录保留90天与后台自动清理（2026-12-31）

- 需求：「加一个自动清理 保存90天记录 90天以后的自动清理后台，不可手动清理」。保留期固定90天（`server/retention.py::RETENTION_DAYS=90`），不新增任何手动清理的 UI、HTTP API 或 CLI。范围：监控历史（Gatus原始结果/条件明细/事件/小时uptime、自建每日归档、自定义节点每日记录）和业务中已恢复超90天工单；未恢复工单、缺恢复时间旧记录、公告/维护/用户/设置/节点配置、备份/更新记录均不删。
- Gatus v5.38.0源码事实：`endpoint_results/endpoint_events`按条数淘汰，旧配置2880/500只约24h；`endpoint_uptimes`硬编码约30天删除，不能配置90天。API默认每页50条与最大条数无关。故 `config/gatus/config.yaml` 将 `maximum-number-of-results: 260000`、`maximum-number-of-events: 260000` 仅作超过90天(30s=259200条)的缓冲，不把清理交给条数；真正删除按时间由后台。
- `server/retention.py`：
  * `sync_daily_archive(con,names,now)` 建同库 `watchpost_daily_uptime(endpoint_name,day,up,total PK)` 与 `watchpost_retention_meta`。首次(meta archive_last_sync不存在)完整回填原始结果；并把 `endpoint_uptimes` 里早于/等于原始最早本地日的旧历史补种（旧配置raw约24h而uptime约30d，避免升级丢原有日历史）；之后增量每轮至少从本地昨天00:00起覆盖UPSERT最近两天并补长期停机缺口，不重复累加。只归档不删。`read_daily_archive`返回days/dayEndpoints形状。
  * `cleanup_gatus(con,now)` 对每个endpoint：先删超期结果的conditions（子查询result ids），再删超期results、events(timestamp文本前缀比较UTC)、uptime(hour_unix_timestamp<cutoff epoch)；归档 `day < cutoff本地日` 删除。幂等，返回 counts。无VACUUM不保证文件缩小。Gatus连接自身会删uptime，但raw99天内由这里清。
  * `prune_old_incidents(data,now)` 只删status==resolved且`resolvedAt||updatedAt`可解析并早于now-90天的incidents；未恢复/无时间保留。`record_custom_sample/prune_custom_history/load_custom_history/save_custom_history` 管理 `nodes-history.json` 每日聚合。
- `collector/collect.py` import retention（Docker /app与native ../server路径兼容）；在构建probe_by_result/事件状态机之后、导出之前调用sync→cleanup→read_daily_archive；`days/dayEndpoints`改用归档不再读Gatus uptime。失败打retention warning不阻断导出；日志 `retention: archive=... removed=...`。自动触发=collector每120秒每轮；Docker status-collector循环/native collector-loop都不变。
- `server/watch.py` import retention；`NODES_HISTORY=STATE_DIR/nodes-history.json`。`sync_nodes`每探测一个启用自定义节点就`record_custom_sample`当天up/total，保存state后prune_custom_history(90天)并原子save；`nodes.json`每节点新增`daily`字段（前端不必须用）。原始采样数组仍只24h/最近50，避免JSON膨胀；节点删除后历史文件按90天自然消失。
- `server/app.py` import retention；`RETENTION_SWEEP_SEC=6*3600`；`retention_sweep_once()`在LOCK内load/prune/save并打印`[retention]...`，`retention_worker()`循环异常下一轮重试；main启动daemon线程。没有新增路由/按钮/CLI。`Dockerfile` COPY加retention.py，CI py_compile加retention.py。updater备份未含gatus DB（原本只config），80MB级保留数据不应每次备份；升级归档仍按UPDATE.md。
- 文档：新docs/RETENTION.md全面说明范围/触发/归档/容量/测试/无手动入口；README顶部v0.7.0+导航；USAGE更新节点历史与FAQ；版本0.7.0（VERSION/server.VERSION/admin package+lock/.env.example/本地watchpost\.env）。admin UI本次无改动无需重建。
- 测试新增tests/test_retention.py 5项（总66）：固定NOW合成Gatus表，清理91天前2结果+2conditions+1event+1old uptime+2daily行，保留89天/近期/31天仅uptime历史；第二次清理全0幂等；增量新增同日后归档up/total覆盖不重复；真实collect.py跑test_health_rules合成DB日志含retention且status.json days/dayEndpoints非空来自归档；工单只删已恢复超90天2条(自动/手工各一)，保留89天/未恢复/缺时间及其他集合；自定义节点91天行清、今日up=1total=2并文件roundtrip。
- 本机验证：更新runtime gatus config为260000/260000并重启v0.7.0（5进程正常、health version0.7.0）。collector每120秒日志 `retention: archive={'rows': 0, 'mode': 'full'} ...` 后转 `incremental`，Gatus净库已自动创建 `watchpost_daily_uptime` 空表与 `watchpost_retention_meta archive_last_sync`；status.json仍空days/series（零节点）。watcher已生成 `state/nodes-history.json={"nodes":{}}`。隔离临时status-api DATA（port18300）放入自动/手工旧记录：启动日志打印保留策略启动，i-old(91天前resolved)自动删除，i-keep(10天前resolved)/i-open(91天未恢复)与公告保留，健康接口正常；测试目录已清理。全仓66项测试通过。运行态不提供手动清理菜单/API/CLI。

### v0.6.0 全新安装零默认监控节点（2026-12-31）

- 需求：用户明确新搭建不需要「节点状态」里默认的 `状态页入口 / 业务接口 / 探针引擎` 等自检节点。仓库模板原先还有 `主站/应用/根域/静态资源/源站` 示例（虽为 example.com/保留IP，但会被 Gatus 启用并显示为异常）；本机 native 配置则有三个自检探针。
- Gatus v5.38.0 实测：`endpoints: []` 会 panic `configuration should contain at least one endpoint or suite`。不能简单清空。验证 `enabled: false` 的 endpoint 可通过配置校验且 watchdog 跳过：独立临时端口监听 `/health` 200、`/api/v1/endpoints/statuses` 返回 `[]`、按名字查 uptime 404、SQLite `endpoints` 表0行/results0/events0。因此 `config/gatus/config.yaml` 仅保留禁用的 `__watchpost_internal_placeholder`（url http://127.0.0.1:1/ interval1h conditions STATUS==200，enabled:false）作为 Gatus 配置占位；不探测、不入库、不显示。所有真实示例仅注释，不生效。
- 前端空状态：`admin-app/src/views/Dashboard.vue` 零节点当前状态显示「— / 尚未添加监控节点」不再绿色“全部正常”；`Nodes.vue` 增加 loaded ref，加载完零项显示「暂无监控节点…」而非永远“加载中…”（需重新构建web/admin）；公开 `web/app.js renderRows` 零行显示标题「暂无监控节点」、副标题「尚未添加任何监控节点」、列表 `.list-empty` 提示添加目标后展示实时状态/延迟/可用性，不再误报“一切运行正常”。`web/style.css` 新 `.list-empty`，`web/index.html` 资源 ?v=39→40 防缓存。
- 本机运行时：`watchpost-local/config/gatus/config.yaml` 移除三个启用自检端点，改为同一禁用占位项（保留本地 storage path/web port）。旧 Gatus DB 只含这些自检历史，无业务工单（data incidents0）；停栈后归档整个 `gatus-data` 到 `watchpost-local\update-backups\pre_v060-default-probes-gatus-data-*`（只归档不删除），让 Gatus 用干净 DB 重建。不要直接 rm 用户业务数据。运行后用 Gatus API `[]`、DB endpoints表0行、status-api `/api/nodes` 无内置默认、前台/后台空状态实测。
- 版本0.6.0：VERSION/server.VERSION/admin package+lock/.env.example/本地忽略的仓库.env WATCHPOST_VERSION。新增 tests/test_clean_install.py 3项：fresh配置仅禁用占位、无启用演示/自检名、空状态文案存在。全仓61项实测全过。
- **v0.5.3 实际重试补充故障（已在运行时修复）**：用户随后确实点了确认，修复后的 `--old` CLI 正常：update.log 记录 preparing→fetching→merging(v0.5.3)→restarting，git HEAD 到08e0752、备份完整。但 worker 调 stop-watchpost.ps1 后在 restarting 停住且无进程。根因：旧 stop 脚本对每个记录的 pid 都先杀其命令行匹配 watchpost 的直接子进程；worker 是 status-api 的子进程（DETACHED 只影响控制台/进程组，不改变 ParentProcessId），于是被误杀，当然无法 start/health收尾。修复本机运行时 stop-watchpost.ps1：只有 `$name -eq 'status-collector'` 才清理其 `collect.py` 子进程，绝不按宽泛 watchpost 匹配杀 status-api 子进程。旧任务 upd_2881f147c6b96354 归档 logs/update-state-failed-upd_2881f147c6b96354.json，栈用v0.6.0手动拉起。教训：进程内自更新需要外部守护/真正独立进程；跨父进程强杀时需以实际进程树验证，不能只看 DETACHED 标志。以后发新版本可真实重测成功路径，验证 stop→start→verifying→success。
- 本机清理实测：停栈后旧 gatus-data 归档到 `watchpost-local/update-backups/pre_v060-default-probes-gatus-data-20261231-192038`，旧 runtime gatus config 备份 `pre_v060-runtime-gatus-config-20261231-192038.yaml`。新 Gatus DB endpoints/results/events/uptimes 全0，`/api/v1/endpoints/statuses=[]`、`/api/nodes={"nodes":[]}`、status.json `days={},series={},incidents=[]`。真实Chrome159管理员临时绑定测试（后恢复原mfa/会话）：公开页标题「暂无监控节点」、列表空提示、390px无横向溢出；后台概览当前状态「—/尚未添加监控节点」，节点卡片「暂无节点」；节点页提示添加且不再加载中；JS/网络错误0；三个页面均不含旧默认名/内部占位名/误报正常。恢复原始data/sessions后health0.6.0、admin mfaEnabled=true、sessions163字节、runState不存在。截图previews/no-default-nodes-public.png、-admin-dashboard.png、-admin-nodes.png。

### v0.5.2 更新启动故障复盘（2026-12-31）

- 现象：本机 v0.5.0 点击确认更新到 v0.5.1 后 POST 202，`run/update-state.json` 停在 `phase:"queued"`、steps为空、无 `logs/update.log`、git仍c0dafb3、health仍0.5.0。没有发生合并，因此不存在需要回滚的代码；数据/会话正常。
- 根因：`updater.start_update()` 构造 `python -u update_worker.py ... --from <oldsha>`，但 `update_worker.py` argparse 定义的是 `--old`（内部args.old），无 `--from` 别名。子进程启动即 argparse error exit2；旧代码 stdout/stderr均DEVNULL，错误完全丢失；Popen本身成功返回所以初始job queued无人更新。原有集成测试直接实例化Worker(args)绕过了CLI解析，未覆盖后端→子进程命令契约。
- 修复：新增 `updater.worker_command()` 返回 `--old`，start_update使用；worker argparse `--old,--from` dest old 兼容。start_update将子进程 stdout/stderr追加到 `runtime/logs/update-worker.log`（父关闭自己句柄，子继承），Popen后等0.25s查poll；非0立即把job写 error/finishedAt/workerExitCode/workerLog并抛RuntimeError（API 409），不再永久queued；仍运行的worker继续自行写 update.log/update-state。
- 回归测试（tests/test_updater.py 现13项，总58）：后端命令必须含--old不含--from；parser接受--old与--from；模拟子进程exit2验证job=error、exitcode2、stderr进入update-worker.log；fast-forward成功集成改为调用真实update_worker.main() CLI而非直接Worker。全仓58测试通过。
- 发布/恢复注意：v0.5.1远端commit e95b15d是GitHub API直接更新main的提交，本机git fetch因网络reset失败；本地用 `git hash-object -t commit -w --stdin` 重建与远端完全相同的commit对象（GitHub API commit raw author/committer epoch1798714638 +0800，message末尾无换行），然后git reset --hard e95b15d使本地历史与远端对齐，再本地提交v0.5.2。git推送HTTPS不稳时可继续走GitHub Git Data API，但发送message要保留trailing newline、日期用本地committer真实值，API可能规范化导致SHA与本机不同；若不同需同样重建对象或另法同步本地HEAD，否则更新检测会误报/无法ff。
- 运行态：旧失败job upd_e9ea0e1df8c0a565只读诊断后归档到runtime/logs/update-state-failed-upd_e9ea0e1df8c0a565.json，清除run/update-state.json活动记录，重启本机服务加载v0.5.2。用户管理员绑定会话/业务数据保留。不要把它描述为自动回滚触发：自动回滚仅用于已经git merge之后失败（如新版本启动/健康校验失败），由worker reset --hard旧提交并重启；合并前失败（参数错误/网络/分叉/脏工作区）根本不改代码，无需回滚。

### v0.5.0 系统更新（2026-12-30）

- 新路由 `/api/system/update` GET（管理员）返回本地 git/远端 GitHub main/是否可更新/任务状态/项目作者信息；POST `/api/system/update/apply {confirm:true,target:sha}` 才启动。Caddy 必须白名单 `/api/system/*`（已同时加入仓库模板与本机运行时 Caddyfile），否则会落到 Gatus。Dockerfile 已 COPY updater.py/update_worker.py。
- updater.check_updates：GitHub API commits/main（失败回退只读 git ls-remote），30s缓存，refresh=1强制；远端==本地 up_to_date；本地 ahead（远端是HEAD祖先）local_ahead 不提示更新不降级；其它 update_available。工作区已跟踪文件 dirty 时 applySupported=false。Docker/非Windows runtime_mode→manual，仅提示 docker compose pull/up。`WATCHPOST_UPDATE_REPO` 可覆盖 slug（默认 balareshe/watchpost）；项目信息常量 PROJECT_INFO（作者/owner balareshe（摆烂人生），repo https://github.com/balareshe/watchpost，blog https://blog.umrc.cn）。
- start_update校验最新/原生/干净/无活动job(15min stale保护)/target40hex，先 write_job queued 到 `<runtime>/run/update-state.json`，再 Popen(sys.executable -u server/update_worker.py --repo/--runtime/--state/--target/--from/--target-version)。Windows creationflags DETACHED_PROCESS|CREATE_NEW_PROCESS_GROUP|CREATE_NO_WINDOW，stdio DEVNULL，独立于status-api存活。本机 start-watchpost.ps1 设置 `$env:WATCHPOST_RUNTIME_DIR=$Runtime`，repo sibling watchpost-local fallback。
- update_worker独立进程：步骤 phases preparing(备份 runtime/data/status-data.json必需、sessions.json、config/Caddyfile、config/gatus/config.yaml、repo/.env可选 + MANIFEST.json到 runtime/update-backups/<时间>-<job尾6>)→fetching(HEAD仍=from、tracked status干净、git fetch origin main、origin/main==target)→merging(merge-base --is-ancestor old target、git merge --ff-only target、HEAD==target、读VERSION)→restarting(pwsh -File runtime/scripts/stop-watchpost.ps1，睡1s，start-watchpost.ps1)→verifying(无代理urllib轮询 --health-url 默认 http://127.0.0.1:8099/api/health，ok且version==新VERSION，默认50s，可 --health-timeout / WATCHPOST_UPDATE_HEALTH_URL)→success写newVersion/newCommit/finishedAt。状态原子写，steps保留30，日志 runtime/logs/update.log。
- 失败：尚未merge→phase error不改代码不重启。已merge→rolling_back→尽量stop→git reset --hard old→start→health旧fromVersion→成功 rolled_back, rolledBack=true（保留error原错）；回滚也失败 error, rolledBack=false。注意 worker 自己不在 pids.json，stop脚本不会杀它；旧status-api父进程被杀后worker继续。worker文件在repo内但已加载内存，git merge替换磁盘文件无碍。
- 前端 admin-app：新增 updateStore.js reactive updateState/checkUpdate(refresh,silent)/resetUpdateState；router.js 加 /update name update component SystemUpdate.vue adminOnly；App.vue ALLOWED.update=["admin"]，watch(session.authed,role) + 60s poller 静默check，侧栏在 nav 之后插 `.side-pin`（flex:0 0 auto 固定底部，不随 nav滚动），按钮「系统更新」+ updateAvailable 时 `.update-pill`「有新版本」；仅 role admin显示。版本显示优先 updateState.data.current.version；logout/expired reset更新状态。style.css 添加 side-pin/update-pill及移动端样式。
- 新视图 SystemUpdate.vue：当前版本hero/状态badge/last checked/重新检查；available卡显示 remote版本/提交/作者/时间/message + 确认提示；canApply且applySupported才显示「确认自动更新」主按钮→ modal二次确认→POST apply→202 job写入 updateState.data.job→startFast 每1.5s静默checkUpdate(false,true)（重启断线时保留旧data、显示pollHint重试；终态停止并refresh=true同步新版本）；latest卡绿；local_ahead卡蓝；job卡显示阶段标签/进度条/steps时间线；success显示「刷新页面以使用新版本」；rolled_back/error提示与重新检查。作者卡(头像“摆”、作者/所有人链接)、链接卡(GitHub仓库/博客)、声明卡(AI辅助制作/非商业许可/自动更新须知/容器手动升级)，响应式<760px单列。二次确认modal展示 from→to、备份/重启/回滚/不push不改业务数据。
- 作者/声明按用户要求：仓库作者=仓库所有人=balareshe（摆烂人生），链接 GitHub；博客 https://blog.umrc.cn；明确 AI 辅助制作声明。UI 所有外部链接 target blank rel noopener noreferrer。
- 测试 tests/test_updater.py 新增10项（总55）：检测缓存/up-to-date/update available/remote error/local ahead不降级/manual guard/info；Windows skipUnless nt+pwsh 三项真 worker 集成（临时 git repo + bare remote + ThreadingHTTPServer假health）：成功fast-forward、broken新版本回滚rolled_back、远端又推进拒绝不改HEAD。worker测试用 fake runtime scripts只记录events，不接触真实部署。CI ubuntu会skip Windows集成，本地Windows全跑。
- 注意：本机真实自动更新端到端不可能在没有新远端提交时自然发生；用测试frozen repo验证核心worker。真实本机页面验收只显示最新/本地领先等实际状态，发现新版本的视觉与确认弹窗可用CDP拦截受控状态验证，不修改真实git或服务。未来真正发新版本时：本地当前提交=v0.5.0，推新commit后页面应提示，确认后worker自动更新；但更新到新版本运行后本文件也在新版本内。
- 版本VERSION/server.VERSION/admin package+lock 0.5.0，.env.example WATCHPOST_VERSION=0.5.0，本地.env同步；CI py_compile加入updater/update_worker。发布后需git push main/tag v0.5.0（注意网络/系统代理状态变化，曾代理7890关闭、ProxyEnable0后直连成功）。

## 10. 已知限制

- 监控端自身是单点：监控机挂了不会自动告警（规划：外部探活 + 面板心跳）
- 不做主机级指标（磁盘/内存/进程），只做可达性
- 慢响应只做「连续 N 次」判定，不区分上游/应用原因
- 前台日历按自然周固定展示最近 4 周，不随日期滚动
- 单机部署，无集群与多副本

---

## 11. 许可

**Watchpost 非商业源代码许可协议 1.0**（见 `LICENSE`）：允许个人/非营利使用与修改，**禁止商业使用**，分发须保留版权声明并署名 Watchpost。

Copyright (C) 2026 balareshe（摆烂人生） · https://github.com/balareshe/watchpost
第三方组件许可证见 `NOTICE`。

---

延伸阅读：[架构与设计取舍](docs/ARCHITECTURE.md)（为什么不用数据库、为什么先重试再开单等决策的完整说明）。
