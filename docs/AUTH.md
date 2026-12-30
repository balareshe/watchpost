# Watchpost 管理后台认证（v0.4.0：令牌 App TOTP + 密码）

> 适用于 v0.4.0 起。v0.1 的邮箱验证码登录、v0.2–v0.3 由服务器每次签发 5 位登录令牌的方案都已下线。现在令牌是绑在成员自己手机令牌 App 上的标准 TOTP 动态码（Google Authenticator / Microsoft Authenticator / 1Password 等），每 30 秒本地生成，服务器不再签发日常登录令牌。

## 1. 两种「码」不要混淆

| | 绑定邀请码 | 令牌 App 动态码（TOTP） |
|---|---|---|
| 长度/形态 | 5 位纯数字随机码 | 6 位数字，每 30 秒变化 |
| 谁生成 | 服务器 `token_tool.py` 或后台用户页，安全随机 | 成员手机上的令牌 App 用共享密钥本地计算 |
| 用途 | **仅一次性**开始首次绑定 / 重置并重新绑定令牌 App | **每次登录**的第二因素，与用户名、密码同时提交 |
| 有效期 | 邀请 1h、bootstrap/reset 30min（可配），扫码待确认密钥另限 10min | 当前时间步 ±1 步（约 ±30 秒时钟偏差）；同一时间步只能用一次 |
| 是否可登录 | 不能单独登录 | 必须配合正确用户名+密码，单独无效 |

> 最初需求提到「5 位数字令牌」，但主流令牌 App 的 TOTP 通用标准是 6 位、SHA1、30 秒；5 位非标算法无法直接添加到 Google Authenticator 等 App。因此 v0.4 把 **5 位保留给一次性绑定邀请码**，把 **登录动态码升级为 App 标准的 6 位 TOTP**。这是为了真正兼容「那种令牌 App」。

## 2. TOTP 标准与实现

实现：`server/auth_core.py`（纯标准库），参数常量：

| 参数 | 值 | 说明 |
|---|---|---|
| 类型 | TOTP，RFC 6238 | 兼容 Google Authenticator、Microsoft Authenticator、1Password、Bitwarden 等 |
| 算法 | HMAC-SHA1 | 令牌 App 默认通用算法 |
| 位数 | 6 位十进制 | 显示前导零，如 `004281` |
| 周期 | 30 秒 | 每 30 秒产生新码 |
| 共享密钥 | 20 字节（160 bit）随机，Base32（无填充，32 字符） | `secrets.token_bytes(20)`；导入后存于账号的 `totpSecret` |
| 容差窗口 | 当前步 ±1 步 | 允许手机/服务器最多约 ±30 秒偏差 |
| 防重放 | 每用户保存 `totpLastStep`，只接受 `matched_step > lastStep` | 校验成功立即持久化；同一码（或更早窗口码）重放失败 |
| QR URI | `otpauth://totp/Watchpost%3A<用户名>?secret=...&issuer=...&algorithm=SHA1&digits=6&period=30` | `server/auth_core.totp_uri()`；后台用 npm `qrcode` 渲染为二维码，同时显示 Base32 手动密钥 |
| 发行方 | `MFA_ISSUER`，默认 `Watchpost` | 可在 `.env` 改为自己站点名 |
| 绑定密钥有效期 | `MFA_ENROLL_TTL` 默认 600 秒，且不超过邀请码到期时间 | 存在服务端 `mfaEnrollments` 待确认记录，完成绑定才升级为账号正式 `totpSecret` |

已用 RFC 6238 Appendix B 的 SHA1 官方向量（T=59 → 94287082 等）验证，详见 `tests/test_auth_core.py::TotpTests`。令牌 App 的校验完全在本地离线计算；服务器只需要能对时，不依赖第三方云服务。

## 3. 账号生命周期

### 3.1 首次初始化管理员（全新实例或旧数据迁移后）

```bash
python server/token_tool.py bootstrap
# Docker:
docker compose exec status-api python token_tool.py bootstrap
```

工具输出 5 位**绑定邀请码**（默认 30 分钟有效，一次性）。打开 `/admin/`：

1. **第 1 步**：输入 5 位邀请码 + 想用的管理员用户名 →「下一步：绑定令牌 App」。后端 `POST /api/auth/bootstrap/begin` 验证邀请码与用户名占用，生成待确认 TOTP 密钥与 `otpauth` URI；**邀请码此时尚未消费**。重复 begin 会让旧二维码失效。
2. **第 2 步**：页面显示二维码与手动密钥。用手机令牌 App 扫描（或选「输入设置密钥」手动添加 Watchpost / 用户名），App 开始显示 6 位动态码。在页面设置管理员密码（30–128 位，含英文大写、小写、数字）+ 确认密码，并填写 App **当前** 6 位动态码 →「完成绑定并进入后台」。
3. 后端 `POST /api/auth/bootstrap/complete` 校验待确认密钥未过期、邀请码仍有效、用户名仍可用、密码策略、TOTP 当前窗口且未重放；成功后创建/认领管理员账号，保存 scrypt 密码哈希与 TOTP 密钥，消费邀请码、删除待确认记录，直接建立会话进入后台。

管理员不强制验证邮箱：邮箱开启且未验证时首次进入提醒一次，此后每满 1 小时提醒，可稍后继续；邮箱关闭则无提醒。

### 3.2 后续创建成员

管理员在「用户」页创建成员（用户名、角色、备注名）→ `POST /api/users` 创建 `pending_bind` 账号并自动签发 5 位 `invite` 绑定邀请码，只显示一次。管理员**不能**代设密码或代绑令牌 App。

成员打开 `/admin/` →「首次绑定 / 重置令牌 App」：

1. 第 1 步输入 5 位邀请码 → `POST /api/auth/bind/begin`。后端返回该成员固定用户名、二维码、手动密钥。重复 begin 会作废旧二维码。
2. 第 2 步用自己的令牌 App 扫码，设置密码并确认，输入 App 当前 6 位动态码 → `POST /api/auth/bind/complete`。
3. 成功：`state=active`、`passwordHash`、`totpSecret`、`mfaEnabled=true`、`totpLastStep`、`totpBoundAt` 写入；邀请码消费；自动登录。若邮箱服务开启且为普通成员，仍需进入强制邮箱验证页（现有逻辑不变，见第 7 节）。

### 3.3 每次登录（真正绑定 App 的双因素）

打开 `/admin/`，输入 **用户名 + 密码 + 手机上已绑定令牌 App 当前显示的 6 位动态码**。`POST /api/auth/login`：

- 检查账号启用/激活/已绑定 App；未知账号或密码错误跑同成本 scrypt，返回统一错误。
- 密码正确后校验 TOTP：匹配当前或相邻时间步，并且 `matched_step > 用户.totpLastStep`；成功则把 `totpLastStep=matched_step`、`lastLoginAt` 写入，建立 7 天会话。
- 同一动态码第二次提交失败（即使还在 30 秒内）；需要等 App 显示下一个动态码再登录。绑定完成时使用的那个动态码也已被消费，重置绑定后需用**新出现**的码登录。
- 失败限流沿用：同一用户名 15 分钟 5 次、同一 IP 15 分钟 20 次；返回统一「用户名、密码或令牌 App 动态码不正确」。
- 密码正确但账号尚未绑定 App（旧数据迁移后）：返回 `409 {"code":"MFA_NOT_BOUND"}`，提示用绑定/重置邀请码完成绑定。
- 服务器不再有 `login` 用途令牌：`POST /api/auth/tokens {"purpose":"login"}` 返回 400，`token_tool.py login` 只打印提示并退出 2。

### 3.4 遗失手机 / 删除令牌 App / 忘记密码

- **遗失令牌 App 或需要换手机**：服务器管理员运行 `token_tool.py reset <用户名>`（Docker `docker compose exec status-api python token_tool.py reset <用户名>`），或邮箱服务未开启时管理员在「用户」页点该成员「重置密码 / 令牌 App」。得到 5 位 `reset` 邀请码交给成员 → 登录页「首次绑定 / 重置令牌 App」→ 输入邀请码 → 扫**新**二维码（新随机密钥，旧 App 绑定在完成时失效）→ 设置新密码 + App 新码。成功后会重置密码、替换 TOTP 密钥与 lastStep、撤销该用户全部旧会话与所有旧邀请/待确认记录、不自动登录。旧密码/旧 App 码随即失效。邮箱开启时后台界面不提供 reset 邀请（保持只有服务器级 CLI 可破窗），避免绕过邮箱策略。
- **邮箱开启且记得密码、App 正常只是忘记密码**：登录页「忘记密码？」仍走绑定邮箱 6 位验证码重置密码；此流程**只换密码，不解绑或更换 TOTP 密钥**，之后仍需原令牌 App 的动态码。邮箱未开启时忘记密码走上面的 reset 邀请流程（同时重新绑定 App）。
- 重置密码成功后旧会话全部失效；旧密码不可登录。

## 4. 令牌工具（只签发绑定邀请）

文件 `server/token_tool.py`（镜像内 `/app/token_tool.py`），纯标准库：

```bash
python server/token_tool.py bootstrap          # 首任管理员初始化邀请（仅无启用管理员时）
python server/token_tool.py invite <用户名>     # 待绑定成员重新签发首次绑定邀请（作废旧码）
python server/token_tool.py reset <用户名>      # 重置密码并重新绑定令牌 App 的邀请（找回/换机/破窗）
python server/token_tool.py status             # 初始化状态、邮箱是否开启、登录方式
python server/token_tool.py login <用户名>      # 已弃用：打印不再需要的提示，返回码 2
```

- 用回环 API + `.env`/环境里的 `ADMIN_TOKEN` 服务凭证；不打印服务令牌。5 位邀请码带服务端密钥 HMAC 摘要存储，一次性、短时有效；同时有效的绑定类邀请码明文不重复。
- 后台管理员会话可在用户页为成员签发 `invite`（待绑定成员）或 `reset`（仅邮箱服务未开启时）。管理员会话**不能**签 bootstrap；邮箱开启时不能签 reset，只有服务端工具可作找回破窗。
- 工具生成的只是入场邀请；日常登录动态码由手机 App 生成。

## 5. 数据字段（`data/status-data.json`）

`users[]` 新增/相关：

| 字段 | 说明 |
|---|---|
| `username` | 唯一小写；3–32 位 |
| `passwordHash` | scrypt 加盐；永不返回 API |
| `state` | `pending_bind` / `active` |
| `mfaEnabled` / `totpSecret` / `totpLastStep` / `totpBoundAt` | 是否绑定 App、Base32 共享密钥（**绝不返回 API/日志**）、最后消费时间步、绑定时间 |
| `role`,`enabled`,`email`,`emailVerified`,`pendingEmail`,`lastEmailReminderAt` | 角色权限、邮箱与管理员提醒（同 v0.2） |

顶层 `mfaEnrollments[]`：待完成的绑定 `{id,purpose,tokenId,userId,username,secret,createdAt,expiresAt}`，只在扫码到提交动态码的短暂窗口存在；完成/过期/重签即清理。`GET /api/users` 的 `public_user()` 只返回 `mfaEnabled`,`totpBoundAt` 等，绝不含 `totpSecret`、密码哈希、邀请摘要。

## 6. HTTP API 变化（均在 `/api/auth*`）

公开：

| 方法路径 | 说明 |
|---|---|
| `GET /api/auth/status`（兼容 `/api/setup`） | 增加 `mfa:{type:"totp",algorithm:"SHA1",digits:6,period:30,issuer,window:1}`、`enrollTtlSec`；`tokenDigits:5` 仅指邀请码 |
| `POST /api/auth/bootstrap/begin` | `{token,username}` → `{enrollmentId,mode:"bootstrap",username,issuer,account,secret,formattedSecret,otpauthUri,algorithm,digits,period,expiresAt}`；不消费邀请 |
| `POST /api/auth/bootstrap/complete` | `{enrollmentId,password,totp}` → 201 设 Cookie 自动登录 |
| `POST /api/auth/bind/begin` | `{token}`（invite/reset）→ 同上绑定包，`mode:"invite"|"reset"`，账号用户名固定 |
| `POST /api/auth/bind/complete` | `{enrollmentId,password,totp}`；invite → 200 设会话 `kind:"invite"`；reset → 200 清 Cookie `kind:"reset"` 不自动登录 |
| `POST /api/auth/login` | `{username,password,totp}`；`token`/`code` 字段兼容读取但只接受 6 位 TOTP；错误401/限流429/MFA未绑定409 |
| `POST /api/auth/password/reset/request`、`POST /api/auth/password/reset/confirm` | 邮箱开启时重置密码，保持 TOTP 绑定；新密码登录仍需 App 码 |
| `POST /api/auth/logout` | 删除当前会话 |

需要会话/服务：`GET /api/auth/me`（返回 `mfaEnabled:true`）、邮箱 request/verify 同旧版；`POST /api/auth/tokens` 仅支持 `bootstrap|invite|reset`，`login` 明确 400。

已下线：`POST /api/auth/bootstrap`、`POST /api/auth/bind`（旧单步）→ 410，提示先 begin 再 complete；更旧的 `/api/setup` POST、`/api/auth/request-code`、`/api/auth/verify` →410。

## 7. 不变的部分

- 首次绑定后邮箱验证：SMTP 主机+账号可用即开启；普通成员未验证只能访问 me/logout/email 接口，业务 API 403 `EMAIL_REQUIRED`；管理员豁免但每小时提醒；邮箱未开启则全员免邮箱验证。详见下方历史说明/代码，行为与 v0.2 相同。
- 密码策略 30–128 位、大小写字母+数字；scrypt 加盐。会话 Cookie `HttpOnly; Secure; SameSite=Lax` 7 天，每次请求回查账号激活、启用、已绑定 App。
- 邮箱验证码/密码重置码 6 位、只存内存 HMAC、10 分钟、错 5 废、60 秒冷却、每小时 5 次；日志不打印验证码。
- 响应式 HTML 邮件模板用于验证码、密码重置、测试与事件通知，未变。
- 健康分类与工单规则见 [RULES.md](RULES.md)，未变。

## 8. 安全边界与注意

- TOTP 密钥是生成动态码的共享秘密：只应出现在本次扫码绑定响应/二维码/手动密钥中，之后服务端不回显；不要截图分享二维码，不在日志/工单里粘贴密钥。拥有服务器数据文件读写权限的人可以读取 `totpSecret`，与能读数据库的托管方等价；可把 `data/` 权限限制为服务用户。
- TOTP 不是抗钓鱼的硬件密钥：仍可能被实时钓鱼；高安全场景建议升级到 WebAuthn/通行密钥或多因素硬件密钥。当前需求为令牌 App，实现为通用 TOTP。
- 服务器与手机时钟需大致准确；允许 ±1 步（约 ±30 秒）。若 App 码总是不对，先在手机设置开启自动时间同步。
- 防重放按用户 `totpLastStep` 单调递增，持久化到数据文件；并发请求中只有一个能消费同一时间步（在全局 LOCK 内校验并写回）。
- 5 位邀请码仅用于一次性绑定，有 HMAC 摘要、过期、邀请失败限流；不能用于登录。
- `ADMIN_TOKEN` 仍是服务/令牌工具根凭证；泄露可签发 reset 邀请，必须保密并周期轮换。轮换会使未使用邀请摘要失效。
- 所有认证关键逻辑均有单测：密码、scrypt、邀请摘要、RFC6238 TOTP 向量、6 位、±窗口、重放拒绝、下个时间步接受、otpauth URI。完整端到端流程见 HANDOVER 的 v0.4 记录。

## 9. 旧数据迁移（v0.3 → v0.4）

启动时 `migrate_auth_schema()` 幂等迁移到 `authSchema: 3`：

1. 保留所有用户、业务数据、角色、邮箱、密码哈希（若已有）。给每个用户补 `mfaEnabled=false, totpSecret="", totpLastStep=null, totpBoundAt=null`。
2. `authTokens` 全部清空（旧服务器签发登录令牌/未使用邀请均失效）；`mfaEnrollments=[]`；`sessions.json` 清空（旧会话需重新登录）。
3. 已有启用管理员仍满足 `bootstrapRequired=false`，不会开放公开初始化。旧管理员需由服务器管理员运行 `token_tool.py reset <用户名>` 生成一次性重置邀请，在 `/admin/`「首次绑定 / 重置令牌 App」扫码绑定 App、设置密码（可沿用原密码）后才能用 6 位 App 码登录。其他 v2 成员同理（或待绑定成员用管理员新签发的 invite）。
4. 本机原生部署实测：v0.3.0 管理员 `admin` 迁移后 `mfaEnabled=false`，用 CLI reset 邀请经真实浏览器二维码流程完成 App 绑定，再用独立生成的 TOTP 动态码登录成功；重放旧码失败、时钟窗口与重置流程通过。
