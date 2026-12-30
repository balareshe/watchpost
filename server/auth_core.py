# Copyright (C) 2026 balareshe（摆烂人生） <https://github.com/balareshe/watchpost>. All rights reserved.
# Licensed under the Watchpost Non-Commercial Source License 1.0 (see LICENSE).
"""Watchpost 后台认证原语（纯标准库，无第三方依赖）。

包含：
  * 用户名与密码策略校验（密码 30–128 位，必须含英文大小写与数字）
  * scrypt 加盐密码哈希
  * 5 位数字一次性「绑定邀请」令牌的生成与带服务端密钥的摘要校验
  * 标准 TOTP（RFC 6238，HMAC-SHA1 / 30 秒 / 6 位）供 Google Authenticator、
    Microsoft Authenticator、1Password 等令牌 App 绑定；含一次性使用防重放

令牌明文只在签发时返回一次；status-data.json 里只保存摘要（HMAC-SHA256，
密钥由 ADMIN_TOKEN 派生），因此即使数据文件泄露也不能离线穷举 5 位码。
"""
import base64
import hashlib
import hmac
import os
import re
import secrets
import struct
import time
from urllib.parse import quote, urlencode

USERNAME_MIN = 3
USERNAME_MAX = 32
USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{2,31}$")

PASSWORD_MIN = 30
PASSWORD_MAX = 128
PASSWORD_RULE_TEXT = "密码需为 30–128 个字符，且同时包含英文大写字母、英文小写字母和数字"

TOKEN_DIGITS = 5
TOKEN_RE = re.compile(r"^\d{5}$")
# 仅用于首次绑定 / 重新绑定令牌 App 的短时邀请码；日常登录不再由服务器签发令牌
TOKEN_PURPOSES = ("bootstrap", "invite", "reset")
BIND_PURPOSES = ("bootstrap", "invite", "reset")

# ---- 令牌 App（TOTP）参数：采用 App 通用标准，不自造 5 位非标算法 ----
TOTP_DIGITS = 6
TOTP_PERIOD = 30
TOTP_WINDOW = 1            # 允许前后各 1 个时间步，容忍最多约 ±30 秒时钟偏差
TOTP_ISSUER = "Watchpost"

EMAIL_RE = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)

_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32
_SCRYPT_MAXMEM = 64 * 1024 * 1024


# ---------------- 用户名 / 密码策略 ----------------

def normalize_username(value):
    return str(value or "").strip().lower()


def validate_username(value):
    """返回 (规范化用户名, 错误信息)。成功时错误信息为空串。"""
    name = normalize_username(value)
    if not name:
        return "", "请填写用户名"
    if not (USERNAME_MIN <= len(name) <= USERNAME_MAX):
        return "", "用户名需为 %d–%d 个字符" % (USERNAME_MIN, USERNAME_MAX)
    if not USERNAME_RE.fullmatch(name):
        return "", "用户名只能包含英文字母、数字、下划线、点或连字符，且以字母或数字开头"
    return name, ""


def validate_password(password):
    """返回 (原样密码, 错误信息)。成功时错误信息为空串。不裁剪空格。"""
    if not isinstance(password, str):
        return "", PASSWORD_RULE_TEXT
    length = len(password)
    if length < PASSWORD_MIN:
        return "", "密码至少需要 %d 个字符（当前 %d 个）" % (PASSWORD_MIN, length)
    if length > PASSWORD_MAX:
        return "", "密码最多 %d 个字符（当前 %d 个）" % (PASSWORD_MAX, length)
    has_upper = any("A" <= ch <= "Z" for ch in password)
    has_lower = any("a" <= ch <= "z" for ch in password)
    has_digit = any("0" <= ch <= "9" for ch in password)
    if not (has_upper and has_lower and has_digit):
        return "", "密码必须同时包含英文大写字母、英文小写字母和数字"
    return password, ""


def password_checks(password):
    """给前端/工具复用的分项检查结果。"""
    password = password if isinstance(password, str) else ""
    return {
        "length": PASSWORD_MIN <= len(password) <= PASSWORD_MAX,
        "upper": any("A" <= ch <= "Z" for ch in password),
        "lower": any("a" <= ch <= "z" for ch in password),
        "digit": any("0" <= ch <= "9" for ch in password),
    }


def validate_email(value):
    email = str(value or "").strip().lower()
    if not email or len(email) > 254 or not EMAIL_RE.fullmatch(email):
        return "", "邮箱格式不正确"
    return email, ""


# ---------------- 密码哈希（scrypt） ----------------

def _b64e(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _scrypt(password, salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P):
    # hashlib.scrypt 需要字节串；口令先做 UTF-8，再交给 scrypt（内部 PBKDF2）。
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p,
                          dklen=_SCRYPT_DKLEN, maxmem=_SCRYPT_MAXMEM)


def hash_password(password):
    """生成形如 scrypt$N$r$p$salt$hash 的自描述哈希串。"""
    salt = os.urandom(16)
    digest = _scrypt(password, salt)
    return "scrypt$%d$%d$%d$%s$%s" % (_SCRYPT_N, _SCRYPT_R, _SCRYPT_P, _b64e(salt), _b64e(digest))


def verify_password(password, encoded):
    if not isinstance(password, str) or not isinstance(encoded, str):
        return False
    try:
        scheme, n, r, p, salt_b64, digest_b64 = encoded.split("$")
        if scheme != "scrypt":
            return False
        n, r, p = int(n), int(r), int(p)
        # 只接受本项目的参数档位，避免数据文件被篡改后触发异常内存/CPU 消耗
        if (n, r, p) != (_SCRYPT_N, _SCRYPT_R, _SCRYPT_P):
            return False
        digest = _scrypt(password, _b64d(salt_b64), n=n, r=r, p=p)
        return hmac.compare_digest(digest, _b64d(digest_b64))
    except (ValueError, TypeError, MemoryError):
        return False


def dummy_password_check(password):
    """未知用户名时也跑一遍同成本 scrypt，降低按耗时枚举账号的风险。"""
    try:
        _scrypt(password if isinstance(password, str) else "", b"\x00" * 16)
    except Exception:
        pass


# ---------------- 5 位一次性令牌 ----------------

def new_token_code():
    """密码学安全随机：00000–99999 等概率。"""
    return "%05d" % secrets.randbelow(10 ** TOKEN_DIGITS)


def normalize_token_code(value):
    text = str(value or "").strip()
    return text if TOKEN_RE.fullmatch(text) else ""


def _token_key(server_secret):
    return hashlib.sha256(("watchpost-login-token-v1:" + str(server_secret)).encode("utf-8")).digest()


def token_digest(server_secret, purpose, user_id, salt, code):
    msg = ("wp1|%s|%s|%s|%s" % (purpose, user_id or "-", salt, code)).encode("utf-8")
    return hmac.new(_token_key(server_secret), msg, hashlib.sha256).hexdigest()


def bind_tag(server_secret, code):
    """仅用于保证同时有效的绑定类令牌明文不重复（不可逆，密钥为服务端密钥）。"""
    return hmac.new(_token_key(server_secret), ("bindtag|" + code).encode("utf-8"), hashlib.sha256).hexdigest()


def make_token(server_secret, purpose, user_id, ttl_sec, now=None):
    """返回 (记录, 5 位明文码)。调用方负责把记录持久化，明文只返回给签发方一次。"""
    if purpose not in TOKEN_PURPOSES:
        raise ValueError("unknown token purpose")
    now = int(now if now is not None else time.time())
    salt = secrets.token_hex(8)
    code = new_token_code()
    record = {
        "id": "tok_" + secrets.token_hex(8),
        "purpose": purpose,
        "userId": user_id or "",
        "salt": salt,
        "hash": token_digest(server_secret, purpose, user_id or "", salt, code),
        "tag": bind_tag(server_secret, code) if purpose in BIND_PURPOSES else "",
        "createdAt": now,
        "expiresAt": now + max(1, int(ttl_sec)),
    }
    return record, code


def token_matches(record, server_secret, code):
    if not isinstance(record, dict) or not record.get("hash"):
        return False
    expected = token_digest(server_secret, record.get("purpose", ""), record.get("userId", ""),
                            record.get("salt", ""), code)
    return hmac.compare_digest(expected, str(record.get("hash")))


def active_tokens(tokens, now=None):
    now = time.time() if now is None else now
    return [t for t in (tokens or []) if isinstance(t, dict) and float(t.get("expiresAt") or 0) > now]


def prune_tokens(tokens, now=None):
    return active_tokens(tokens, now)


def email_code_digest(server_secret, purpose, subject, salt, code):
    """邮箱验证码摘要（仅存内存）；同样用服务端密钥做 HMAC。"""
    msg = ("wpmail1|%s|%s|%s|%s" % (purpose, subject, salt, code)).encode("utf-8")
    return hmac.new(_token_key(server_secret), msg, hashlib.sha256).hexdigest()


# ---------------- 令牌 App：标准 TOTP（RFC 6238） ----------------

def new_totp_secret():
    """生成 160 bit 随机共享密钥，Base32（无填充）供令牌 App 导入。"""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def normalize_totp_secret(secret):
    """去掉界面分组空格/连字符、转大写并补回 Base32 填充。"""
    raw = re.sub(r"[\s-]+", "", str(secret or "")).upper()
    return raw + "=" * (-len(raw) % 8) if raw else ""


def format_totp_secret(secret):
    """给手动输入用的 4 位分组展示（不是秘密本身的另一种编码）。"""
    raw = str(secret or "").replace(" ", "").upper()
    return " ".join(raw[i:i + 4] for i in range(0, len(raw), 4))


def _totp_key(secret):
    try:
        return base64.b32decode(normalize_totp_secret(secret), casefold=True)
    except (ValueError, TypeError):
        return b""


def totp_at(secret, for_time=None, period=TOTP_PERIOD, digits=TOTP_DIGITS):
    """计算指定时刻的 TOTP（默认 SHA1，兼容主流令牌 App）。"""
    key = _totp_key(secret)
    if not key:
        return ""
    moment = time.time() if for_time is None else float(for_time)
    counter = int(moment // max(1, int(period)))
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(binary % (10 ** int(digits))).zfill(int(digits))


def normalize_totp_code(value, digits=TOTP_DIGITS):
    text = re.sub(r"\s+", "", str(value or ""))
    return text if len(text) == int(digits) and text.isdigit() else ""


def verify_totp(secret, code, last_step=None, now=None, window=TOTP_WINDOW,
                period=TOTP_PERIOD, digits=TOTP_DIGITS):
    """校验令牌 App 动态码，返回 (ok, matched_step)。

    * 允许 ±window 个时间步的时钟偏差；
    * 同一个时间步（或更早的）只能成功使用一次：成功后调用方必须把 matched_step
      保存为该用户的 last_step，重放同一动态码会失败。
    """
    clean = normalize_totp_code(code, digits)
    if not clean or not _totp_key(secret):
        return False, None
    moment = time.time() if now is None else float(now)
    current = int(moment // max(1, int(period)))
    try:
        used = int(last_step) if last_step is not None and last_step != "" else -1
    except (TypeError, ValueError):
        used = -1
    for delta in range(-int(window), int(window) + 1):
        step = current + delta
        if step < 0 or step <= used:
            continue
        expected = totp_at(secret, for_time=step * int(period), period=period, digits=digits)
        if expected and hmac.compare_digest(expected, clean):
            return True, step
    return False, None


def totp_uri(issuer, account, secret, period=TOTP_PERIOD, digits=TOTP_DIGITS):
    """生成 otpauth:// URI，供 App 扫码绑定。"""
    issuer = str(issuer or TOTP_ISSUER).strip() or TOTP_ISSUER
    account = str(account or "").strip()
    label = quote("%s:%s" % (issuer, account), safe="")
    query = urlencode({"secret": str(secret or ""), "issuer": issuer, "algorithm": "SHA1",
                       "digits": int(digits), "period": int(period)})
    return "otpauth://totp/%s?%s" % (label, query)
