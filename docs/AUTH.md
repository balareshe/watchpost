# Watchpost v0.2 管理后台认证

> 适用于 v0.2.0 起。旧版的「邮箱验证码、免密码登录」与首次安装向导已经下线；本文描述新的令牌 + 密码双因素、成员绑定、邮箱验证和密码重置流程。

## 1. 设计概览

| 项目 | 规则 |
|---|---|
| 登录方式 | **用户名 + 密码 + 5 位一次性登录令牌**，三者缺一不可 |
| 登录令牌 | `server/token_tool.py` 用密码学安全随机数生成 `00000`–`99999`；绑定到具体账号，默认 5 分钟有效、仅可使用一次 |
| 成员首次绑定 | 管理员创建成员时自动签发「绑定令牌」（默认 1 小时有效）；成员本人输入令牌并设置密码后账号才激活 |
| 管理员首次绑定 | 全新实例或旧数据迁移后，在服务器运行 `token_tool.py bootstrap` 得到初始化令牌；在 `/admin/` 设置管理员用户名与密码，成功后直接进入后台 |
| 密码策略 | 30–128 个字符，必须同时包含英文大写字母、英文小写字母和数字；不做首尾裁剪，其他字符（含符号、空格）允许 |
| 密码存储 | 每个密码独立 16 字节随机盐，`hashlib.scrypt`（N=16384, r=8, p=1, dkLen=32）；只存自描述哈希串 |
| 令牌存储 | 数据文件只保存 HMAC-SHA256 摘要（密钥由 `ADMIN_TOKEN` 派生）与随机盐；明文只在签发时返回一次 |
| 会话 | `sid` Cookie：`HttpOnly; Secure; SameSite=Lax`，7 天；每次请求回查账号是否仍启用/已激活/角色 |
| 邮箱服务开关 | `resolve_smtp()` 能取到 SMTP 主机和账号即视为「邮箱已开启」（后台「通知」页保存的配置优先，其次环境变量） |
| 普通成员邮箱 | 邮箱开启时，首次绑定后必须绑定并验证邮箱；未验证的会话只能访问身份、退出、邮箱验证码接口，其余后台 API 返回 `403 {"code":"EMAIL_REQUIRED"}` |
| 管理员邮箱 | 不强制验证，可正常使用后台；邮箱开启且管理员未验证时，`GET /api/auth/me` 每满 1 小时标记一次 `emailReminderDue`，后台弹窗提醒（可稍后） |
| 邮箱未开启 | 全员都不进行邮箱验证：普通成员不因邮箱被挡，管理员无提醒，密码重置走管理员签发的重置令牌 |
| 忘记密码（邮箱开启） | 只向账号**已绑定且已验证**的邮箱发 6 位验证码；10 分钟有效、错 5 次作废、同账号 60 秒冷却、每小时上限 5 次；重置成功后旧密码失效、全部会话踢下线、该账号未使用令牌作废 |
| 忘记密码（邮箱未开启） | 管理员运行 `token_tool.py reset <用户名>`，成员在 `/admin/` 的「首次绑定 / 重置凭据」输入令牌并设置新密码 |

## 2. 账号生命周期

```
管理员创建成员（仅用户名、角色、备注名）
        │  状态 = pending_bind，无密码、无可用登录令牌（除一次性绑定令牌）
        ▼
成员打开 /admin/ →「首次绑定 / 邀请令牌」→ 输入 5 位绑定令牌 + 新密码（满足策略）
        │  令牌消费，状态 = active，自动建立会话
        ▼
邮箱服务开启？ ── 否 → 直接进入后台
        │ 是（且角色非 admin）
        ▼
强制「绑定并验证邮箱」页面 → 发送 6 位验证码到新邮箱 → 验证成功 → 进入后台
        │
        ▼
以后每次登录：新签发的登录令牌 + 用户名 + 密码
```

管理员路径：`bootstrap` 令牌 → 设置管理员用户名/密码 → 直接进入后台（不强制邮箱）；邮箱开启时若未验证，首次进入即提示一次，此后每满 1 小时再提示，直到验证成功或 SMTP 关闭。

### 账号状态字段（`data/status-data.json` → `users[]`）

| 字段 | 说明 |
|---|---|
| `username` | 规范化小写、唯一；3–32 位字母/数字/下划线/点/连字符，以字母或数字开头 |
| `passwordHash` | scrypt 哈希串；待绑定成员为 `null` |
| `state` | `pending_bind` 待首次绑定 / `active` 已激活 |
| `role` | `admin` / `maintainer` / `viewer` |
| `email`、`emailVerified` | 已验证的绑定邮箱；管理员可为未验证状态 |
| `pendingEmail` | 正在验证的新邮箱（不对外返回） |
| `lastEmailReminderAt` | 上次管理员提醒时间（epoch 秒，内部字段） |
| `authTokens[]`（顶层） | `id/purpose/userId/salt/hash/tag/createdAt/expiresAt`，不保存明文码 |

`GET /api/users` 只返回 `public_user()` 白名单字段，绝不包含密码哈希、令牌摘要、待验证邮箱。

## 3. 令牌工具

文件：[`server/token_tool.py`](../server/token_tool.py)，纯 Python 标准库；也复制进核心镜像 `/app/token_tool.py`。

```bash
# 源码/本机裸跑（在仓库根目录，自动读取 .env 的 ADMIN_TOKEN）
python server/token_tool.py bootstrap           # 首任管理员初始化
python server/token_tool.py login <用户名>       # 已激活成员每次登录前签发新的登录令牌
python server/token_tool.py invite <用户名>      # 待绑定成员：重新签发首次绑定令牌
python server/token_tool.py reset <用户名>       # 重置凭据令牌（邮箱未开启的通道；紧急破窗亦可用）
python server/token_tool.py status              # 查看是否已初始化、邮箱是否开启

# Docker
docker compose exec status-api python token_tool.py login admin
```

- 工具用环回 `http://127.0.0.1:8099` 调 `POST /api/auth/tokens`，凭证为 `Authorization: Bearer $ADMIN_TOKEN`；不会打印服务令牌。
- `bootstrap` 只能由服务令牌调用（即服务器本机工具）。已有启用管理员后接口拒绝。
- 管理员登录后台后也可在「用户」页为成员签发绑定/登录令牌；邮箱未开启时还可签发重置令牌。邮箱开启时，重置令牌只能由服务端工具作为紧急破窗签发，后台界面不提供，避免绕过邮箱验证。
- 同一账号同一用途签发新令牌时，旧令牌立即失效。登录令牌绑定账号，不跨账号通用。绑定类令牌在同时有效的范围内保证 5 位明文不重复。
- 5 位只有 100000 种取值，**仅适合作为短时一次性第二因素**，不能单独当登录凭证；配合密码策略与限流使用。

## 4. 浏览器流程与页面

| 页面/组件 | 作用 |
|---|---|
| `Setup.vue`（初始化管理员） | 仅 `bootstrapRequired=true` 时显示：绑定令牌、管理员用户名、密码 + 确认密码、实时规则指示 |
| `Login.vue` | 常规登录：用户名、密码（可显示/隐藏）、5 位登录令牌；入口链接到首次绑定和忘记密码 |
| `Bind.vue` | 「首次绑定 / 重置凭据」：输入绑定令牌并设置密码。邀请令牌成功 → 自动登录（可能需要继续验证邮箱）；重置令牌成功 → 不自动登录，提示用新密码 + 新令牌登录 |
| `EmailRequired.vue` | 邮箱开启时普通成员未验证邮箱的强制绑定页；只能操作邮箱验证码或退出登录 |
| `EmailVerifyForm.vue` | 可复用：发送 6 位邮箱验证码（60 秒冷却）、验证并绑定；管理员提醒弹窗和「设置」页共用 |
| `ForgotPassword.vue` | 邮箱开启时：用户名 → 发送验证码到已验证邮箱 → 验证码 + 新密码确认；邮箱关闭时显示管理员令牌重置指引 |
| `App.vue` | 启动读 `/api/auth/status`；管理后台每小时提醒弹窗；每分钟静默刷新 `/api/auth/me`；邮箱未验证的普通成员强制进入绑定页 |
| `Users.vue` | 创建成员（自动显示一次性绑定令牌）；待绑定成员重生绑定令牌；已激活成员签发登录令牌；邮箱关闭时签发重置令牌；角色、停用/启用、删除 |
| `Settings.vue` | 当前账号信息、邮箱状态；未验证且邮箱开启时内嵌验证表单；安全规则说明 |

令牌明文只在签发响应或令牌工具输出里出现一次，后台不写入 localStorage；弹窗关闭后无法再查看，只能重新签发（旧令牌作废）。

## 5. HTTP API（均在 `/api/auth*`，Caddy 已代理到 status-api）

公开：

| 方法与路径 | 说明 |
|---|---|
| `GET /api/auth/status`（兼容 `GET /api/setup`） | `{initialized, bootstrapRequired, emailServiceEnabled, passwordMin, passwordMax, tokenDigits, loginTokenTtlSec}` |
| `POST /api/auth/bootstrap` | `{token, username, password}` → 创建/激活首任管理员并设 Cookie |
| `POST /api/auth/bind` | `{token, password}` → 邀请令牌激活并登录（`kind:"invite"`）；重置令牌改密并清 Cookie（`kind:"reset"`） |
| `POST /api/auth/login` | `{username, password, token}` → 三者都匹配才设 Cookie；错误统一提示，不区分哪一项错 |
| `POST /api/auth/password/reset/request` | `{username}` → 邮箱开启时向已验证邮箱发重置码；响应不暴露账号是否存在；未开启返回 503 |
| `POST /api/auth/password/reset/confirm` | `{username, code, password}` → 校验验证码与新密码策略；成功后撤销全部会话/未使用令牌 |
| `POST /api/auth/logout` | 删除当前会话并清 Cookie |
| `GET /api/auth/me` | 当前账号安全视图；管理员未验证邮箱时计算 `emailReminderDue` 并持久化上次提醒时间 |

需要会话（`Auth: 邮箱未验证的普通成员也会被拒`）：

| 方法与路径 | 说明 |
|---|---|
| `POST /api/auth/email/request` | `{email}` → 仅邮箱开启时；唯一性检查 → 发送 6 位验证码，记录 `pendingEmail` |
| `POST /api/auth/email/verify` | `{email, code}` → 成功写入 `email`、`emailVerified=true`，清除 pendingEmail 与提醒时间；普通成员立即解除强制页 |
| `POST /api/auth/tokens` | `{purpose, username?}`；服务令牌可签 bootstrap/invite/login/reset；管理员会话可签 invite/login，邮箱未开启时还可签 reset。响应只此一次包含 5 位 `code` 与到期时间 |

旧的 `POST /api/setup`、`POST /api/auth/request-code`、`POST /api/auth/verify` 返回 HTTP 410。

## 6. 安全与限流

- **密码**：scrypt 加盐；校验使用 `hmac.compare_digest`。未知用户名登录时也执行同成本 scrypt（`dummy_password_check`），降低按耗时枚举账号。
- **登录限流**（内存滑动窗口）：同一用户名 15 分钟内最多 5 次失败，同一 IP 15 分钟最多 20 次；超限返回 429 并提示等待分钟数；成功后清除对应计数。未知账号/密码错/令牌错统一返回「用户名、密码或令牌不正确」。
- **令牌一次性**：`login` 校验成功才消费；密码错误不消耗令牌但计入失败限流；过期令牌会被清理。重启服务不会恢复已消费的令牌（消费已写入数据文件）。
- **引导/绑定限流**：`bootstrap` 与 `bind` 共用登录失败限流（分别以虚拟用户名 `__bootstrap__`、`__bind__` 记账），5 次失败后封锁 15 分钟。
- **令牌摘要**：`HMAC-SHA256(key=HMAC(ADMIN_TOKEN), msg=purpose|userId|salt|code)`；数据文件泄露不能离线反推 5 位码。修改 `ADMIN_TOKEN` 会使所有未使用令牌失效。
- **邮箱验证码**：6 位，只存带服务端密钥的 HMAC 摘要（仅内存）；10 分钟有效、错误 5 次作废、60 秒冷却、每小时最多 5 次；日志不打印验证码。重置密码请求另按 IP 每小时 10 次限流。
- **会话失效**：删除/停用账号立即失效并清理会话与未使用令牌；重置密码清除全部会话及该账号所有令牌；修改密码后必须重新走双因素。
- **管理员保护**：不能停用/删除/降级最后一个启用的管理员（API 强制）；后台界面不提供对当前账号的降级、停用、删除按钮。
- **令牌签发权限**：bootstrap 仅服务令牌；后台管理员会话不能签发 bootstrap；邮箱开启时后台会话不能签 reset。
- **生产注意**：`ADMIN_TOKEN` 是签发令牌与越过业务鉴权的根凭证，必须随机、保密、定期轮换；令牌工具只能在服务器本机执行，不要把工具或 `ADMIN_TOKEN` 暴露给成员。5 位令牌抗在线猜测能力有限，若允许公网暴露后台，务必在 Caddy/CDN/WAF 再叠加 `/admin` 与 `/api/auth` 速率限制与告警。

## 7. 旧数据迁移（v0.1.x → v0.2.0）

启动时 `migrate_auth_schema()` 幂等迁移一次（`authSchema: 2`）：

1. 旧 `users[]` 没有 `passwordHash/state` 的账号 → 状态 `pending_bind`，由邮箱前缀生成唯一的小写用户名，保留旧邮箱作为提示但 `emailVerified=false`；旧登录方式全部失效，不能凭旧会话或旧邮箱验证码进入。
2. 已有启用管理员后 `bootstrapRequired=false`。迁移后的旧管理员仍待绑定：全新库请运行 `token_tool.py bootstrap`；若存在待绑定的旧管理员，bootstrap 会激活其中第一位并允许设置新的管理员用户名与密码，其余旧账号由新管理员在「用户」页重新签发绑定令牌。
3. 旧 `ADMIN_EMAILS` 仅在「当前没有任何用户」时用于播种**待绑定**管理员（供 bootstrap 认领），不再赋予登录权限。
4. 旧 `sessions.json` 里没有 `uid` 的会话在读取时被丢弃；`authTokens` 初始为空。业务数据（事件、公告、维护、节点、设置）原样保留。

本机部署实测：v0.1.6 的旧管理员 `bai@umrca.com` 迁移为 `username=bai, role=admin, state=pending_bind`，bootstrap 可正常认领激活。

## 8. 邮件模板

实现：[`server/mail_templates.py`](../server/mail_templates.py)；`smtp_send()` 发送 `multipart/alternative`（纯文本 + HTML）。

| 邮件 | 函数 | 内容 |
|---|---|---|
| 邮箱绑定验证码 | `verify_email_message()` | 标题「验证你的邮箱地址」、6 位验证码大字块、10 分钟有效期、安全提示 |
| 重置密码验证码 | `password_reset_message()` | 标题「重置你的后台密码」、验证码、有效期、非本人操作提示 |
| 事件异常/恢复通知 | `incident_email()` | 标题 + 后台模板渲染的正文 + 受影响服务/严重程度徽章/当前状态/时间明细 + 「查看事件详情」按钮；`resolved=True` 时使用恢复配色与文案 |
| 测试邮件 | `test_email()` | 管理员在「通知」页点击发送测试时使用，展示站点、发送时间、模板特性与后台按钮 |

兼容性要点：

- 全部使用 `table role="presentation"` 布局，不使用 flex/grid/position；Outlook 桌面端读到的也是表格。
- 关键颜色、字号、间距内联；`<style>` 中的 `@media only screen and (max-width:620px)` 仅作移动端增强（收紧留白、缩小标题与验证码字号、按钮整行）。
- 流式宽度 `width:100%; max-width:600px`，并用 MSO 条件注释为 Outlook 固定 600px；不加载任何外部图片、字体或脚本。
- 所有动态内容（事件标题、正文、组件名、URL、站点名）HTML 转义；用户自定义正文换行转为 `<br>`。
- 手机上的 6 位验证码使用等宽字体、加大字距，方便查看/复制；深色文字在浅色底，不依赖邮件客户端暗色模式反相。
- 纯文本替代版本包含同样信息与链接，供纯文本客户端、通知摘要和可访问性读取器使用。
- 后台「通知」页内置实时预览：调用 `POST /api/settings/email-preview` 渲染当前表单主题/正文，可在「桌面端 / 手机端」间切换，无需先保存或真实发信。

已用本地 TLS SMTP 收件桩验证真实外发链路：验证码、密码重置、测试邮件、事件通知均收到 `multipart/alternative`；事件通知发送给所有「启用 + 已激活 + 邮箱已验证」的账号（未验证邮箱的管理员不会收到事件邮件，直至验证）。
