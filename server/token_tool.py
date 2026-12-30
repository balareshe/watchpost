#!/usr/bin/env python3
# Copyright (C) 2026 balareshe（摆烂人生） <https://github.com/balareshe/watchpost>. All rights reserved.
# Licensed under the Watchpost Non-Commercial Source License 1.0 (see LICENSE).
"""Watchpost 绑定邀请工具：生成 5 位数字的一次性「令牌 App 绑定邀请码」（仅纯标准库）。

用法（在服务器本机执行）：
  python token_tool.py bootstrap          初始化首任管理员并绑定令牌 App
  python token_tool.py invite <用户名>    为待绑定成员重新签发首次绑定邀请
  python token_tool.py reset <用户名>     重置密码并重新绑定令牌 App（遗失手机/令牌码失效的找回通道）

Docker 部署：
  docker compose exec status-api python token_tool.py reset admin

令牌工具通过回环地址 http://127.0.0.1:8099 调用 status-api，使用 .env/环境变量里的
ADMIN_TOKEN 作为服务凭证（不会打印它）。工具只负责短时一次性的「绑定邀请码」；
它本身不是登录令牌。成员在 /admin/ 用自己的邀请码扫码绑定 Google Authenticator、
Microsoft Authenticator、1Password 等令牌 App 并设置密码。以后每次登录的 6 位动态码
由令牌 App 在本地每 30 秒生成，服务器不再签发登录令牌。
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

TIMEOUT = 15


def _load_dotenv():
    """本机裸跑时从仓库根 .env 读取配置；已有环境变量优先（Docker 内即如此）。"""
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.is_file():
        return
    try:
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            if key and key not in os.environ:
                os.environ[key] = value.strip()
    except OSError:
        pass


def _api(method, path, payload=None, auth=True):
    base = (os.environ.get("WATCHPOST_API_URL") or "http://127.0.0.1:8099").rstrip("/")
    headers = {"Accept": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if auth:
        token = (os.environ.get("ADMIN_TOKEN") or "").strip()
        if not token:
            raise RuntimeError("未找到 ADMIN_TOKEN：请在 .env 中配置，或通过环境变量传入")
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
            message = body.get("error") or body.get("message") or ("HTTP %s" % exc.code)
        except Exception:
            message = "HTTP %s" % exc.code
        raise RuntimeError(message)
    except urllib.error.URLError as exc:
        raise RuntimeError("无法连接 status-api（%s）：%s" % (base, exc.reason))


def _ttl_text(seconds):
    seconds = int(seconds or 0)
    if seconds % 3600 == 0 and seconds >= 3600:
        return "%d 小时" % (seconds // 3600)
    if seconds >= 60:
        return "%d 分钟" % round(seconds / 60)
    return "%d 秒" % seconds


def _issue(purpose, username=None):
    payload = {"purpose": purpose}
    if username:
        payload["username"] = username
    return _api("POST", "/api/auth/tokens", payload)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="token_tool.py",
        description="Watchpost 绑定邀请工具：生成 5 位一次性邀请码，用于把令牌 App 绑定到账号",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("bootstrap", help="生成首任管理员初始化邀请码")
    for name, help_text in (("login", "已弃用：登录动态码由令牌 App 生成，不再由服务器签发"),
                            ("invite", "为待绑定成员签发首次绑定邀请码"),
                            ("reset", "重置密码并重新绑定令牌 App（找回令牌/更换手机的通道）")):
        child = sub.add_parser(name, help=help_text)
        child.add_argument("username", help="后台用户名（不区分大小写）")
    sub.add_parser("status", help="查看后台是否需要初始化、邮箱是否开启")
    args = parser.parse_args(argv)

    _load_dotenv()
    if args.command == "login":
        print("提示：登录不再需要运行 token_tool.py。请在登录页输入「用户名 + 密码 + 已绑定令牌 App 里当前的 6 位动态码」。", file=sys.stderr)
        print("如果是首次绑定或遗失令牌 App：管理员用 bootstrap（首任）或 reset <用户名> 生成 5 位绑定邀请码，成员在登录页「首次绑定 / 重置令牌 App」扫码重新绑定。", file=sys.stderr)
        return 2
    try:
        if args.command == "status":
            data = _api("GET", "/api/auth/status", auth=False)
            print("后台状态：%s" % ("尚未初始化，需要 bootstrap" if data.get("bootstrapRequired") else "已初始化"))
            print("邮箱验证：%s" % ("已开启（普通成员必须绑定并验证邮箱）" if data.get("emailServiceEnabled") else "未开启（不进行邮箱验证）"))
            print("登录方式：用户名 + 密码 + 已绑定令牌 App 的 6 位动态码（TOTP，每 30 秒更新）")
            return 0
        purpose = args.command
        username = getattr(args, "username", None)
        data = _issue(purpose, username)
    except RuntimeError as exc:
        print("错误：%s" % exc, file=sys.stderr)
        return 1

    title = {
        "bootstrap": "管理员初始化绑定邀请码",
        "invite": "成员首次绑定邀请码",
        "reset": "重置密码并重新绑定令牌 App 邀请码",
    }.get(purpose, "令牌")
    print("=" * 52)
    print("  Watchpost %s" % title)
    print("=" * 52)
    print("  绑定邀请码（5 位）： %s" % data.get("code"))
    if data.get("username"):
        print("  对应账号： %s" % data.get("username"))
    print("  有效期： %s（至 %s）" % (_ttl_text(data.get("ttlSec")), data.get("expiresAt")))
    print("  使用次数： 仅 1 次，过期或使用后立即失效")
    print("-" * 52)
    hint = {
        "bootstrap": "打开 /admin/ → 输入邀请码与管理员用户名 → 用令牌 App 扫二维码（或手动输入密钥）→ 设置密码并填 App 当前 6 位动态码。",
        "invite": "把邀请码交给该成员：打开 /admin/ → 首次绑定 → 输入邀请码 → 用令牌 App 扫码 → 设置密码并填 App 当前 6 位动态码。",
        "reset": "把邀请码交给该成员：打开 /admin/ → 重置令牌 App → 输入邀请码 → 用令牌 App 扫码新绑定 → 设置新密码并填 App 当前 6 位动态码。",
    }[purpose]
    print("  " + hint)
    print("=" * 52)
    return 0


if __name__ == "__main__":
    sys.exit(main())
