# Watchpost 架构与设计取舍

这篇解释「为什么这么做」，以及每个选择付出的代价。想改架构之前先读一遍。

---

## 1. 数据存储：一个 JSON 文件，不用数据库

**选择**：业务数据（事件 / 公告 / 维护窗口 / 节点 / 用户 / 设置）全部存在
`/data/status-data.json`，写盘用 `临时文件 + os.replace` 原子替换，读时全量加载。

**为什么**

- 数据量极小：一年几百条事件，整个文件通常 < 100 KB；
- 零外部依赖：不需要跑 Postgres/MySQL，一台 1 核 1G 的机器就够；
- 备份和迁移就是拷一个文件；
- 出问题用 `cat` 就能看，不需要连客户端。

**代价**

- 所有写操作靠进程内 `threading.Lock` 串行化，**只支持单实例**；
- 每次读取都反序列化整个文件，数据涨到几万条后会变慢；
- 没有事务和查询能力，复杂统计要在 Python 里做。

**什么时候该换**：需要多副本 / 数据超过几 MB / 要做多维查询时，换成 SQLite（单机）或 Postgres（多副本），
并把 `load()/save()` 抽象替换成 DAO。

---

## 2. 后端：Python 标准库 `http.server`，不引框架

**选择**：`ThreadingHTTPServer` + 手写路由，零 pip 依赖。

**为什么**

- 镜像只有 Python 基础层，体积小、启动快；
- 不用维护依赖树，也不会有第三方库的 CVE 追着你；
- 逻辑量小（一个文件约 900 行），框架带来的收益有限。

**代价（都是真踩过的）**

- 要自己处理 keep-alive：**鉴权前必须读完请求体**，否则 401/403 时 body 留在连接里，
  被当作下一个请求行解析，出现 `{"email":...}GET /api/users → 501` 的诡异错误；
- 要自己处理路由匹配、JSON 解析、Content-Length、Cookie；
- 并发是线程模型，重活（发邮件）必须丢到后台线程，否则卡住请求。

**什么时候该换**：接口数量翻倍、需要 WebSocket/SSE、需要中间件生态时，换成 FastAPI/Flask。

---

## 3. 探针：交给 Gatus，不自己造

**选择**：实际探测与历史存储由 [Gatus](https://github.com/TwinProduction/gatus) 负责，
状态页只消费它的 API 与 SQLite。

**为什么**

- 成熟：HTTP/TCP/ICMP、条件表达式、30 秒级调度、历史聚合、失败事件记录，全都现成；
- 历史数据（`endpoint_events` / `endpoint_uptimes`）比自己维护轮子可靠；
- 出问题时可以用 Gatus 官方 UI 排查。

**代价**

- Gatus 配置是静态 YAML，**不支持运行时加节点** → 自定义节点只能由我们自己探测；
- 配置里 `ui.hide-url: true` 后 API 不返回 URL → 想做「失败后立刻重试」必须读配置文件拿 URL
  （因此 watcher 挂载了 `./config/gatus`）；仓库自带模板**没有**开这个开关，要藏 URL 得在部署配置里自己加；
- 自定义节点的地址同样不对匿名暴露（`GET /api/nodes` 匿名返回里没有 `url`）；
- 数据在 SQLite 且主要在 `-wal` 文件里，导出要注意。

---

## 4. 自定义节点：watcher 直接探测

**选择**：后台「节点」页加的自定义节点，由 `watch.py` 每轮直接发 HTTP 请求，
采样存 `watcher-state` 卷，输出 `/web/data/nodes.json`。

**为什么**

- 绕开 Gatus 不能热加节点的限制；
- 需求简单（HTTP 可达 + 延迟），不需要 Gatus 的全部能力。

**代价**

- 只有 24 小时采样（96 格），不像 Gatus 能查 7 天/30 天；
- 重启 watcher 后历史从零累积；
- 探测频率固定跟随 watcher 轮询（默认 60 秒），不能像 Gatus 那样每 30 秒。

---

## 5. 前台：原生 JS，不用 SPA

**选择**：`web/index.html` + `app.js`，无构建步骤，Caddy 直接托管。

**为什么**

- 首屏快：没有框架运行时，弱网下也秒开；
- 部署简单：改完直接生效，不需要 Node；
- 页面逻辑集中在「渲染列表 + 日历 + 事件」，规模可控。

**代价**

- 手写 DOM 更新，状态靠全局 `STORE` 对象；
- 逻辑再复杂就会难维护，届时应换成 Vue/Preact 构建版。

---

## 6. 后台：Vue 3 + Vite

**选择**：`admin-app/` 用 Vue 3 + Vue Router 构建，产物提交到 `web/admin/`。

**为什么**

- 后台有 10 个页面（概览、工单、事件、公告、维护、节点、用户、系统设置、通知、设置）、表单、角色控制、路由守卫，组件化收益明显；
- 构建产物是纯静态文件，部署机不需要 Node。

**代价**

- **产物必须与源码同步提交**，改了 `admin-app/` 不 `npm run build` 就等于没改；
- 多了一次构建步骤，CI 里必须跑。

---

## 7. 认证：令牌 App TOTP + 密码（v0.4.0）

> 完整规范、API、RFC 向量与迁移见 [AUTH.md](AUTH.md)。v0.1 邮箱验证码与 v0.2/v0.3 服务器签发 5 位日常登录令牌均已下线。

| 决策 | 理由 | 代价 |
|---|---|---|
| 采用标准 TOTP：RFC6238 / HMAC-SHA1 / 6 位 / 30 秒，而非自造 5 位登录码 | Google Authenticator、Microsoft Authenticator、1Password 等 App 通用支持；离线本地生成，不依赖短信/邮件/厂商云；6 位是 App 通用参数 | 动态码空间 10^6 且时间窗口有限，必须配合密码与失败限流；依赖手机与服务器时钟大致同步（允许 ±1 步） |
| 每用户独立 160bit Base32 密钥 `totpSecret`，只在扫码绑定阶段返回一次 | 绑定到本人令牌 App；服务端按用户校验；避免全站共享密钥 | 数据文件须保密；遗失 App 由管理员 reset 重绑 |
| 待确认密钥放 `mfaEnrollments`，begin 生成二维码、complete 验码后才升级并消费邀请 | 扫码前还不知道 App 当前码；两步才能既展示二维码又证明 App 已成功添加；重复 begin 作废旧二维码 | 多一步交互与短时待确认状态（默认10分钟） |
| 成功登录/绑定校验 `matched_step > totpLastStep` 并持久化 | 防止同一 6 位码在30秒内被重放；全局 LOCK 内校验写回，并发只有一个成功 | 绑定后立刻退出需等下一个码再登录；跨主机时钟/数据文件需一致 |
| 5 位随机码只作一次性绑定/重置邀请（HMAC 摘要、短时、限流） | 服务器权限用于入场/找回，日常登录不再依赖管理员签发；保留原令牌工具 bootstrap/invite/reset 语义 | 邀请码仍需通过可信渠道交给成员；`token_tool.py login` 废弃 |
| reset 邀请同时重置密码并替换 TOTP 密钥，踢会话/清旧邀请 | 手机遗失或令牌被删时可靠找回；旧 App 立即失效 | 重置后必须用新 App 的下一个动态码登录 |
| 邮箱找回密码只改密码，不动 TOTP | 邮箱验证码是重置密码通道，令牌 App 是持有因素；保持双因素独立 | 遗失 App 不能只靠邮箱恢复，需走服务器 CLI reset 破窗 |
| 前端引入 npm `qrcode`（MIT）渲染 otpauth URI；同时显示手动密钥 | 标准二维码比只给 Base32 更友好；仍兼容不能扫码的 App | 后台 bundle 增加约35KB；未扫码时可手动输入 |
| 旧 v2/v3 数据迁移 `authSchema:3`，清空服务器签发登录令牌/旧邀请/会话，保留账号密码 mfaEnabled=false | 旧 5 位登录方式不能继续登录；不给旧共享凭证留后门 | 升级后管理员需 CLI reset 一次，成员由管理员重发 invite/reset |

---

## 8. 自动化：先分类，再重试/升级/迟滞恢复（v0.3.0）

> 完整规则、默认值与验证矩阵见 [RULES.md](RULES.md)；实现唯一来源为 `server/health_rules.py`。

**单次探测先分四类**：`healthy` 正常 / `slow` 成功但耗时达到软阈值 / `degraded` 可连通但有 HTTP 响应、仅非可用性硬条件失败（硬延迟上限、正文/证书等）/ `unavailable` 连不上、无响应、DNS 或 `[STATUS]/[CONNECTED]/[DNS_RCODE]` 失败。旧实现只看 success=false 就一律当失败，会把「超过硬延迟上限但服务可达」误当断服；新实现用 Gatus `conditionResults` 区分。

**自动工单判定链**：

```
unavailable 连续 ≥ FAIL_THRESHOLD → 现场重试 RETRY_TIMES 次
   ├─ 任一次成功 → 瞬时波动，忽略（不开单/不发信）
   └─ 全失败 → 开 major（严重）工单 ── 异常段持续 ≥ CRITICAL_MIN_SEC → 同一张单升 critical（重大）+ 升级通知一次
degraded 连续 ≥ DEGRADED_THRESHOLD → 开 major 工单（不做断服重试；持续多久都不会单靠时长变 critical）
   降级期间进一步 unavailable 且确认 → 同一张单 kind=outage，已超门槛则直接升 critical 并通知一次
slow 成功但耗时 ≥ 阈值连续 ≥ SLOW_STREAK → 只记 silent minor，不发信/不弹红横幅
```

- 恢复：可用性自动工单需要连续 `RECOVER_THRESHOLD`(3) 次 `success=true`（慢但成功也算可用恢复）；慢记录需要连续 3 次成功且耗时**低于**软阈值（迟滞，避免一两次波动反复开关）。
- 慢记录与高优先级隔离：`kind=slow` 永远不能阻塞 outage/degraded 的开单；出现更高优先级时旧慢记录自动关闭并写明原因。
- 维护窗口内不新开任何自动工单/慢记录，已有工单仍可按真实恢复自动收敛。
- 自定义节点同样进入可用性状态机（本地采样 + 现场重试确认 + 同一重大门槛 + 连续成功恢复），不再只有慢响应记录。
- 通知触发：创建非 silent 工单时 API 统一发一封；自动 `major→critical` 升级补发 `kind=escalated` 一封；自动恢复不发。手动/人工接管工单不自动改级或关闭。

---

## 9. 事件状态机

```
investigating（排查中）
      ↓
identified（已定位）→ in_progress（修复中）
      ↓                       ↓
monitoring（监控中） ←────────┘
      ↓
resolved（已恢复，写入 resolvedAt）
```

- 允许跳级（比如直接从排查中到已恢复）；
- 每次状态变更都会追加一条「更新记录」，前台时间线按时间倒序展示；
- 删除用户时会同步清掉其会话，停用则不删历史。

---

## 10. 严重程度与展示（v0.3.0）

| 值 | 文案 | 状态页颜色 | 判定用途 |
|---|---|---|---|
| `critical`（旧 `down` 别名） | 重大 | 红 `#ef4444` | `unavailable` 持续 ≥ `CRITICAL_MIN_SEC`（默认 90s） |
| `major` | 严重 | 橙 `#f97316` | 可连通但硬条件失败的 `degraded`；或确认但未达持续门槛的短时 `unavailable` |
| `minor`（旧 `warn` 别名） | 一般 | 黄 `#f59e0b` | 连续软阈值慢响应 `slow`（silent 记录）或其他非关键提示 |
| `info` | 提示 | 灰 | 不影响使用的信息 |
| `maintenance` | 维护 | 蓝 | 计划内变更 |

- **红色仅代表持续不可用达到门槛**；短时不可用与可达降级是橙色「严重」，慢响应是一般黄色；不再出现「25 秒抖动标红」或「可达但慢被误判断服」。
- 日历按当天出现过什么级别上色：有 `critical` → 红；否则有 `major` → 橙；否则只有 `minor/warn/maint` → 黄；无异常且有数据 → 绿；无数据 → 灰。不是按可用率百分比分档，避免「99.51% 全绿但实际挂过」。
- 状态页组件行直接按最新 Gatus 结果分类：正常绿 / 软阈值慢响应黄 / 可达硬条件失败橙 / 不可用红；顶部摘要区分「部分服务异常（不可用）」「部分服务降级」「部分服务响应较慢」。
- 后台严重程度筛选拆分为重大/严重/一般/维护/提示，`major` 使用橙色标签。
- collector 导出事故新增 `category`（`unavailable`/`degraded`），严重度由共享规则给出；只合并真正时间重叠的窗口，重叠内出现不可用则合并后按不可用定级。旧数据别名保留。

## 11. API 约定

| 集合 | 公开读 | 写 | 说明 |
|---|---|---|---|
| `incidents` | ✅ | 管理员 / 维护人员 | 事件工单 |
| `announcements` | ✅ | 同上 | 公告 |
| `maintenance` | ✅ | 同上 | 维护窗口 |
| `nodes` | ✅（不含 url） | 同上 | 节点与排序；匿名读会剥掉 `url` 字段 |
| `users` | ❌ | **仅管理员** | 账号管理 |
| `settings` | 部分子集 | **仅管理员** | 站点信息 / 通知 / 模板 |

鉴权分三级：`read`（已登录且邮箱合规）、`write`（管理员或维护人员）、`admin`（仅管理员）。
服务令牌（`ADMIN_TOKEN`）可越过业务鉴权，供 watcher 与令牌工具使用；令牌签发有自己的权限规则（见 AUTH.md）。

认证接口（全部在 `/api/auth/*`，与业务集合分开）：`status|bootstrap|bind|login|logout|me|email/*|password/reset/*|tokens`，详见 AUTH.md。旧 `/api/setup` 仅兼容状态查询，旧 POST 登录/安装接口返回 410。

错误码：`400` 参数问题、`401` 未登录/凭据错误、`403` 权限不足或 `code=EMAIL_REQUIRED`、`404` 不存在、`409` 状态冲突、`410` 旧接口下线、`429` 频率限制、`503` 邮箱未开启时的邮箱重置请求。

---

## 12. 部署形态

- 5 个容器：`caddy`（入口）、`status-api`、`status-watcher`、`status-collector`、`gatus`；
- 后端代码来自 GHCR 镜像 `ghcr.io/balareshe/watchpost-core`（api/watcher/collector 共用）；
- `web/`、`config/`、`caddy/` 仍以挂载提供 —— 改探针、改前端不必重建镜像；
- 数据在 5 个命名卷里，`down` 不丢、`down -v` 会丢。

---

## 13. 已知边界与扩展方向

| 限制 | 现状 | 扩展方向 |
|---|---|---|
| 单实例 | 进程内锁 + 单 JSON | 换 SQLite/Postgres，锁移到 DB |
| 监控端单点 | 无自监控 | 外部探活（第三方）+ 面板心跳警示 |
| 无主机指标 | 只做可达性 | 受限 SSH 只读命令，或 node_exporter（需接受常驻进程） |
| 慢响应只有一段阈值 | 全局 + 单节点 | 可做分位数/滑动窗口 |
| 通知只有邮件 | `notify_incident()` | 抽成 provider：Webhook / IM / SMS |
| 日历固定 4 周 | 按自然周 | 改为滚动 28 天（今天固定在最后一格） |

---

## 14. 相关文档

- [README](../README.md) —— 快速开始与配置
- [USAGE](USAGE.md) —— 首次登录、后台各页面用法、备份升级
- [HANDOVER](../HANDOVER.md) —— 文件地图、运维命令、踩坑记录
- [SECURITY](../SECURITY.md) —— 安全基线与漏洞报告
