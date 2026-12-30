#!/usr/bin/env python3
# Copyright (C) 2026 balareshe（摆烂人生） <https://github.com/balareshe/watchpost>. All rights reserved.
# Licensed under the Watchpost Non-Commercial Source License 1.0 (see LICENSE).
"""Watchpost 令牌工具：生成 5 位数字的一次性令牌（仅纯标准库）。

用法（在服务器本机执行）：
  python token_tool.py bootstrap          初始化首任管理员（尚未有已激活管理员时）
  python token_tool.py login <用户名>     为某位已激活成员签发下一次登录用的登录令牌
  python token_tool.py invite <用户名>    为待绑定成员重新签发首次绑定令牌
  python token_tool.py reset <用户名>     签发重置凭据令牌（邮箱未开启时的重置通道）

Docker 部署：
  docker compose exec status-api python token_tool.py login admin

令牌工具通过回环地址 http://127.0.0.1:8099 调用 status-api，使用 .env/环境变量里的
ADMIN_TOKEN 作为服务凭证（不会打印它）。每次登录都需要「用户名 + 密码 + 新的登录令牌」；
令牌一次性、短时有效，服务端只保存带密钥的摘要。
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
        description="Watchpost 令牌工具：生成 5 位数字的一次性随机令牌",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("bootstrap", help="生成首任管理员初始化令牌")
    for name, help_text in (("login", "为已激活成员签发登录令牌（每次登录都需要新的）"),
                            ("invite", "为待绑定成员签发首次绑定令牌"),
                            ("reset", "为成员签发重置凭据令牌（邮箱未开启时的通道）")):
        child = sub.add_parser(name, help=help_text)
        child.add_argument("username", help="后台用户名（不区分大小写）")
    sub.add_parser("status", help="查看后台是否需要初始化、邮箱是否开启")
    args = parser.parse_args(argv)

    _load_dotenv()
    try:
        if args.command == "status":
            data = _api("GET", "/api/auth/status", auth=False)
            print("后台状态：%s" % ("尚未初始化，需要 bootstrap" if data.get("bootstrapRequired") else "已初始化"))
            print("邮箱验证：%s" % ("已开启（普通成员必须绑定并验证邮箱）" if data.get("emailServiceEnabled") else "未开启（不进行邮箱验证）"))
            return 0
        purpose = args.command
        username = getattr(args, "username", None)
        data = _issue(purpose, username)
    except RuntimeError as exc:
        print("错误：%s" % exc, file=sys.stderr)
        return 1

    title = {
        "bootstrap": "管理员初始化令牌",
        "login": "登录令牌",
        "invite": "成员首次绑定令牌",
        "reset": "重置凭据令牌",
    }.get(purpose, "令牌")
    print("=" * 52)
    print("  Watchpost %s" % title)
    print("=" * 52)
    print("  令牌（5 位数字）： %s" % data.get("code"))
    if data.get("username"):
        print("  对应账号： %s" % data.get("username"))
    print("  有效期： %s（至 %s）" % (_ttl_text(data.get("ttlSec")), data.get("expiresAt")))
    print("  使用次数： 仅 1 次，过期或使用后立即失效")
    print("-" * 52)
    hint = {
        "bootstrap": "打开 /admin/ → 首次绑定 → 输入令牌，并设置管理员用户名与密码。",
        "login": "登录页输入「用户名 + 密码 + 本次登录令牌」；每次登录都要重新生成。",
        "invite": "把令牌交给该成员：打开 /admin/ → 首次绑定 → 输入令牌并设置密码。",
        "reset": "把令牌交给该成员：打开 /admin/ → 首次绑定/重置凭据 → 输入令牌并设置新密码。",
    }[purpose]
    print("  " + hint)
    print("=" * 52)
    return 0


if __name__ == "__main__":
    sys.exit(main())
