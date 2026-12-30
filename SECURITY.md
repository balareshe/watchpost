# 安全策略

## 报告漏洞

请**不要**在公开 issue 里贴出可直接利用的细节。通过以下任一方式私下联系维护者：

- GitHub Security Advisories（仓库 Security 标签页 → Report a vulnerability）
- 邮件：见仓库维护者公开邮箱

我们会在 72 小时内确认，并尽快给出修复版本。

## 部署侧安全基线

本项目默认已包含：

- 后台登录采用 **用户名 + 密码 + 5 位一次性令牌** 双因素；无默认密码、无邮箱免密登录（详见 [docs/AUTH.md](docs/AUTH.md)）
- 密码 30–128 位且必须同时含英文大写、英文小写与数字；scrypt 随机盐哈希，不存明文、不可逆
- 一次性令牌：登录默认 5 分钟、邀请 1 小时、bootstrap/reset 30 分钟；账号+用途绑定，只存带 `ADMIN_TOKEN` 派生密钥的 HMAC-SHA256 摘要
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

部署者仍需自行确认：

1. **必须修改** `.env` 中的 `ADMIN_TOKEN`（至少 24 位随机串，建议如 `openssl rand -hex 24`）；它是服务间调用、令牌工具签发令牌的根凭证
2. `ADMIN_TOKEN` 只保留在服务器 `.env` 与秘密管理器中；不要把 `server/token_tool.py`、`.env` 或令牌明文交给不可信成员；一旦怀疑泄露立即轮换（会使全部未使用令牌失效）
3. 5 位数字令牌空间有限，必须保证登录令牌短 TTL、一次性、不与密码分离传递到同一不安全渠道；公网部署请在 Caddy/CDN/WAF 对 `/admin`、`/api/auth/*` 再加速率限制与告警，并考虑限制后台仅内网/VPN 访问
4. 若使用自签证书，反向代理/CDN 需允许不校验证书（Cloudflare `Full`），推荐改用可信证书
5. 关闭 SSH 密码登录，仅保留密钥；限制谁能在服务器上执行令牌工具（工具自动读取 `.env`）
6. 定期轮换 `ADMIN_TOKEN` 与邮件账号授权码；定期备份 `api-data`；不要把 `.env`、`web/data/`、`docker volume` 导出的数据提交进仓库

---

本项目采用「Watchpost 非商业源代码许可协议 1.0」，详见 LICENSE 与 NOTICE。