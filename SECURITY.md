# 安全策略

## 报告漏洞

请**不要**在公开 issue 里贴出可直接利用的细节。通过以下任一方式私下联系维护者：

- GitHub Security Advisories（仓库 Security 标签页 → Report a vulnerability）
- 邮件：见仓库维护者公开邮箱

我们会在 72 小时内确认，并尽快给出修复版本。

## 部署侧安全基线

本项目默认已包含：

- 后台登录采用 **用户名 + 密码 + 已绑定令牌 App 的 6 位 TOTP 动态码** 双因素（RFC6238，HMAC-SHA1/30秒）；无默认密码、无邮箱免密登录、无服务器签发的日常登录令牌（详见 [docs/AUTH.md](docs/AUTH.md)）
- 密码 30–128 位且必须同时含英文大写、英文小写与数字；scrypt 随机盐哈希，不存明文、不可逆
- TOTP 每用户 160bit 随机密钥（仅扫码绑定的待确认阶段返回给该浏览器一次）；API 永不回显 `totpSecret`；校验允许 ±1 个时间步并在全局锁内检查/更新 `totpLastStep`，同一动态码重放必失败
- 5 位随机码仅是一次性绑定/重置邀请：bootstrap/reset 默认 30 分钟、invite 1 小时、扫码待确认密钥 10 分钟且不超过邀请；只存带 `ADMIN_TOKEN` 派生密钥的 HMAC-SHA256 摘要（绑定邀请明文不重复）；`token_tool.py login` 已弃用
- reset 邀请成功即替换密码和 TOTP 密钥、踢掉全部旧会话并作废旧邀请；邮箱找回密码只换密码不动 TOTP
- 登录/绑定失败限流：同用户名 15 分钟 5 次、同 IP 15 分钟 20 次；统一错误文案；未知账号也做同成本 scrypt
- 会话 Cookie：`HttpOnly; Secure; SameSite=Lax`，7 天；停用/删除/重置密码立即撤销会话与未使用令牌；必须保留至少一个启用的管理员
- 普通成员在邮箱服务开启时，未验证邮箱前只能访问身份、退出与邮箱验证码接口，其余后台 API 返回 403 `EMAIL_REQUIRED`
- 邮箱验证码 6 位、10 分钟有效、错 5 次作废、60 秒冷却、每小时最多 5 次；仅内存保存 HMAC 摘要，日志不打印验证码；密码重置只发已验证邮箱
- 写接口全部需要合规登录或服务令牌，匿名请求返回 401；旧 `/api/setup`、`/api/auth/request-code`、`/api/auth/verify` 写请求返回 410
- `/data/*`、`/config/*`、`/.env`、`/.git/*` 一律 404；`/api/users` 永不返回密码哈希、令牌摘要等敏感字段
- 自定义节点地址不对匿名暴露：`GET /api/nodes` 匿名返回会剥掉 `url`，仅登录用户或服务令牌可见
- 安全响应头：HSTS、`X-Content-Type-Options`、`X-Frame-Options`、`CSP frame-ancestors`、`Referrer-Policy`
- SMTP 密码在设置接口中打码返回；保存时掩码或留空保留原密码
- 邮件模板全部动态内容做 HTML 转义，不加载外部图片/字体/脚本
- 系统更新接口仅管理员/服务令牌可访问；必须显式 `confirm:true` 且目标等于刚检查到的远端 40 位 SHA 才启动独立 worker；仅 fast-forward 合并干净工作区、先备份、健康校验失败自动回滚；不执行客户端传入的命令、不 push、不覆盖未跟踪数据/配置

部署者仍需自行确认：

1. **必须修改** `.env` 中的 `ADMIN_TOKEN`（至少 24 位随机串，建议如 `openssl rand -hex 24`）；它是服务间调用、令牌工具签发令牌的根凭证
2. `ADMIN_TOKEN` 只保留在服务器 `.env` 与秘密管理器中；不要把 `server/token_tool.py`、`.env` 或令牌明文交给不可信成员；一旦怀疑泄露立即轮换（会使全部未使用令牌失效）
3. TOTP 动态码不是抗钓鱼硬件密钥：不要把二维码/手动密钥截图分享，怀疑泄露立即 `reset` 重新绑定；公网部署请在 Caddy/CDN/WAF 对 `/admin`、`/api/auth/*` 再加速率限制与告警，并考虑限制后台仅内网/VPN 访问
4. 若使用自签证书，反向代理/CDN 需允许不校验证书（Cloudflare `Full`），推荐改用可信证书
5. 关闭 SSH 密码登录，仅保留密钥；限制谁能在服务器上执行令牌工具（工具自动读取 `.env`）
6. 定期轮换 `ADMIN_TOKEN` 与邮件账号授权码；定期备份 `api-data`；不要把 `.env`、`web/data/`、`docker volume` 导出的数据提交进仓库

---

本项目采用「Watchpost 非商业源代码许可协议 1.0」，详见 LICENSE 与 NOTICE。
