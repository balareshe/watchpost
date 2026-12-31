#!/usr/bin/env python3
# Copyright (C) 2026 balareshe（摆烂人生） <https://github.com/balareshe/watchpost>. All rights reserved.
# Licensed under the Watchpost Non-Commercial Source License 1.0 (see LICENSE).
# 本项目禁止商业使用；分发须保留本声明与授权协议，并署名 Watchpost。
"""站点事件 / 公告 / 维护窗口 API（标准库，无第三方依赖）。

公开 GET：
  /api/incidents  /api/announcements  /api/maintenance
管理写操作（Authorization: Bearer <ADMIN_TOKEN>）：
  POST/PATCH/DELETE 同上路径
数据存 /data/status-data.json，原子写入。
"""
import datetime as dt
import hashlib
import hmac
import json
import os
import secrets
import smtplib
import threading
import time
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import auth_core as auth
import mail_templates as mailtmpl
import updater
import retention

DATA = os.environ.get("DATA_FILE", "/data/status-data.json")
TOKEN = (os.environ.get("ADMIN_TOKEN") or "").strip()
TZ = dt.timezone(dt.timedelta(hours=8))
LOCK = threading.Lock()
# 会话文件用独立的可重入锁：读-改-写必须整体串行，否则并发登录会互相覆盖
# （与业务数据分开加锁，避免持 LOCK 时再取会话锁造成死锁）
SESS_LOCK = threading.RLock()
AUTH_LOCK = threading.RLock()

# ---- 登录 / 邮件 ----
ADMIN_EMAILS = {e.strip().lower() for e in (os.environ.get("ADMIN_EMAILS") or "").split(",") if e.strip()}
SMTP_HOST = (os.environ.get("SMTP_HOST") or "").strip()
SMTP_PORT = int(os.environ.get("SMTP_PORT") or 465)
SMTP_USER = (os.environ.get("SMTP_USER") or "").strip()
SMTP_PASS = os.environ.get("SMTP_PASS") or ""
SMTP_FROM = (os.environ.get("SMTP_FROM") or SMTP_USER).strip()
SMTP_SECURE = (os.environ.get("SMTP_SECURE") or "1") != "0"
SESSION_TTL = 7 * 86400
SESSIONS_FILE = os.path.join(os.path.dirname(DATA), "sessions.json")
SITE_URL = (os.environ.get("SITE_URL") or os.environ.get("PUBLIC_URL") or "https://status.example.com").rstrip("/")


def _runtime_dir():
    """本机原生部署的运行时目录（用于读取自动更新任务状态/脚本）；容器内通常为空。"""
    configured = (os.environ.get("WATCHPOST_RUNTIME_DIR") or "").strip()
    if configured and os.path.isdir(configured):
        return configured
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sibling = os.path.join(os.path.dirname(repo), "watchpost-local")
    return sibling if os.path.isdir(sibling) else ""


REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _env_int(name, default):
    try:
        return max(1, int(os.environ.get(name) or default))
    except (TypeError, ValueError):
        return default


# 5 位一次性「绑定邀请」令牌的有效期（秒）；日常登录动态码由令牌 App 本地生成，不经过服务器签发
INVITE_TOKEN_TTL = _env_int("INVITE_TOKEN_TTL", 3600)
BOOTSTRAP_TOKEN_TTL = _env_int("BOOTSTRAP_TOKEN_TTL", 1800)
RESET_TOKEN_TTL = _env_int("RESET_TOKEN_TTL", 1800)
# 扫码绑定令牌 App 的二维码/密钥有效期（秒），且不会超过邀请令牌本身的有效期
ENROLL_TTL_SEC = _env_int("MFA_ENROLL_TTL", 600)
MFA_ISSUER = (os.environ.get("MFA_ISSUER") or auth.TOTP_ISSUER).strip()[:64] or auth.TOTP_ISSUER
EMAIL_CODE_TTL = 600
EMAIL_CODE_RESEND = 60
EMAIL_CODE_MAX_PER_HOUR = 5
EMAIL_REMINDER_SEC = 3600
RETENTION_SWEEP_SEC = 6 * 3600
LOGIN_FAIL_LIMIT = 5
LOGIN_FAIL_WINDOW = 900
MAX_EMAIL_CHANGES_PER_HOUR = 5
AUTH_SCHEMA = 3
try:
    APP_VERSION = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION"), encoding="utf-8").read().strip()
except OSError:
    APP_VERSION = "dev"
# 仅存内存的短时凭据：邮箱验证码 / 密码重置码 / 登录失败限流
EMAIL_CODES = {}          # purpose:subject -> {"hash","salt","exp","tries","sentAt","email"}
EMAIL_SENT = {}           # (purpose,subject) -> [timestamps]
LOGIN_FAILS = {}          # key -> [timestamps]
LOGIN_LOCK = threading.Lock()

STATUSES = ("investigating", "identified", "in_progress", "monitoring", "resolved")
ROLES = ("admin", "maintainer", "viewer")
# 严重程度：critical 重大 / major 严重 / minor 一般 / info 提示 / maintenance 维护
SEVERITIES = ("critical", "major", "minor", "info", "maintenance")
SEVERITY_ALIASES = {"down": "critical", "warn": "minor"}
COLLECTIONS = ("incidents", "announcements", "maintenance", "nodes", "users")


def now_iso():
    return dt.datetime.now(TZ).isoformat(timespec="seconds")


def load():
    try:
        with open(DATA, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            raise ValueError
    except (OSError, ValueError):
        data = {}
        legacy = os.path.join(os.path.dirname(DATA), "incidents.json")
        try:
            with open(legacy, encoding="utf-8") as fh:
                old = json.load(fh)
            if isinstance(old, dict) and isinstance(old.get("incidents"), list):
                data["incidents"] = old["incidents"]
                print("migrated legacy incidents.json -> %s" % DATA, flush=True)
        except (OSError, ValueError):
            pass
    for key in COLLECTIONS:
        if not isinstance(data.get(key), list):
            data[key] = []
    if not isinstance(data.get("settings"), dict):
        data["settings"] = {}
    if not isinstance(data.get("authTokens"), list):
        data["authTokens"] = []
    if not isinstance(data.get("mfaEnrollments"), list):
        data["mfaEnrollments"] = []
    return data


def retention_sweep_once():
    """后台自动保留策略（业务侧）：清理已恢复超90天的工单记录；无手动清理接口。"""
    with LOCK:
        data = load()
        removed = retention.prune_old_incidents(data)
        if removed:
            save(data)
            print("[retention] 自动清理已恢复超过 %d 天的工单记录 %d 条" % (retention.RETENTION_DAYS, removed), flush=True)
    return removed


def retention_worker():
    while True:
        try:
            retention_sweep_once()
        except Exception as exc:
            print("[retention] 自动清理工单记录失败：%r（下一轮重试）" % (exc,), flush=True)
        time.sleep(RETENTION_SWEEP_SEC)


def save(data):
    tmp = DATA + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, DATA)


DEFAULT_SETTINGS = {
    "siteName": "站点状态",
    "pageTitle": "站点状态",
    "subtitle": "数据每 30 秒刷新一次",
    "favicon": "",
    "slowMs": 800,
    "slowStreak": 3,
    "templates": {
        "downTitle": "{name} 无法访问（{time} 起）",
        "downSummary": "自动监控发现「{name}」无法正常访问：连续 {fails} 次探测失败，"
                       "立即重试 {retries} 次仍未恢复，异常始于 {startedAt}。已自动创建工单并按严重程度持续跟踪。",
        "downUpdate": "最近一次探测：{status}，{cost}。自动监控已创建工单。",
        "degradedTitle": "{name} 服务降级（{time} 起）",
        "degradedSummary": "自动监控发现「{name}」可连通但未满足服务条件：连续 {streak} 次探测降级，"
                           "未通过条件：{conditions}。可用性可能未完全中断，已自动创建严重工单，等待值班确认。",
        "degradedUpdate": "最近一次探测：{status}，{cost}。未通过条件：{conditions}。",
        "slowTitle": "{name} 响应变慢（{time} 起）",
        "slowSummary": "自动监控发现「{name}」响应变慢：连续 {streak} 次探测耗时超过 {threshold} ms，"
                       "最近一次 {lastMs} ms。可用性未受影响，已记录以便观察。",
        "slowUpdate": "最近一次探测 {lastMs} ms，超过阈值 {threshold} ms。",
    },
    "notify": {
        "enabled": False,
        "smtpHost": "",
        "smtpPort": 465,
        "smtpUser": "",
        "smtpPass": "",
        "smtpFrom": "",
        "smtpSecure": True,
        "subject": "[{site}] {title}",
        "body": "{time}\n{site} 检测到异常：{title}\n\n受影响组件：{components}\n严重程度：{severity}\n\n{summary}\n\n查看详情：{url}",
    },
}

PUBLIC_SETTING_KEYS = ("siteName", "pageTitle", "subtitle", "favicon", "slowMs", "slowStreak")
MASKED = "********"


def get_settings():
    with LOCK:
        data = load()
    merged = json.loads(json.dumps(DEFAULT_SETTINGS))
    stored = data.get("settings") or {}
    for key, value in stored.items():
        if key in ("notify", "templates") and isinstance(value, dict):
            merged[key].update(value)
        elif key in merged:
            merged[key] = value
    return merged


def save_settings(patch):
    with LOCK:
        data = load()
        current = data.get("settings") or {}
        for key, value in patch.items():
            if key in ("notify", "templates") and isinstance(value, dict):
                incoming = dict(value)
                # SMTP 密码只写不读：后台读到的是掩码，留空表示沿用已保存的密码
                if key == "notify" and incoming.get("smtpPass") in ("", MASKED, None):
                    incoming.pop("smtpPass", None)
                current.setdefault(key, {}).update(incoming)
            elif key in DEFAULT_SETTINGS:
                current[key] = value
        data["settings"] = current
        save(data)
    return get_settings()


def new_id(prefix=""):
    return prefix + dt.datetime.now(TZ).strftime("%Y%m%d%H%M%S") + "-" + secrets.token_hex(3)


def norm_severity(value):
    value = str(value or "").strip().lower()
    value = SEVERITY_ALIASES.get(value, value)
    return value if value in SEVERITIES else "minor"


def clean_list(value, limit=20):
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        text = str(item).strip()
        if text and len(text) <= 60:
            out.append(text)
        if len(out) >= limit:
            break
    return out


def text(value, limit=600):
    return str(value or "").strip()[:limit]


# ---------- 各集合的构造与更新 ----------

def build_incident(body):
    status = body.get("status") if body.get("status") in STATUSES else "investigating"
    started = text(body.get("startedAt"), 40) or now_iso()
    incident = {
        "id": new_id(),
        "title": text(body.get("title"), 120) or "服务异常",
        "titleEn": text(body.get("titleEn"), 160),
        "status": status,
        "severity": norm_severity(body.get("severity")),
        "startedAt": started,
        "resolvedAt": started if status == "resolved" else None,
        "summary": text(body.get("summary")),
        "summaryEn": text(body.get("summaryEn")),
        "affected": clean_list(body.get("affected")),
        "owner": text(body.get("owner"), 40),
        "auto": bool(body.get("auto")),
        "silent": bool(body.get("silent")),
        "kind": text(body.get("kind"), 20),
        "updates": [],
        "createdAt": now_iso(),
    }
    first = text(body.get("firstUpdate"))
    if first:
        incident["updates"].append({
            "at": now_iso(), "status": status, "text": first,
            "textEn": text(body.get("firstUpdateEn")), "author": incident["owner"],
        })
    return incident


def build_announcement(body):
    return {
        "id": new_id(),
        "title": text(body.get("title"), 120) or "公告",
        "body": text(body.get("body"), 2000),
        "level": body.get("level") if body.get("level") in ("info", "warning") else "info",
        "pinned": bool(body.get("pinned")),
        "createdAt": now_iso(),
        "updatedAt": now_iso(),
    }


def build_maintenance(body):
    return {
        "id": new_id(),
        "title": text(body.get("title"), 120) or "维护窗口",
        "startAt": text(body.get("startAt"), 40),
        "endAt": text(body.get("endAt"), 40),
        "affected": clean_list(body.get("affected")),
        "note": text(body.get("note")),
        "createdAt": now_iso(),
    }


def build_node(body):
    return {
        "id": new_id("n"),
        "name": text(body.get("name"), 60) or "新节点",
        "url": text(body.get("url"), 300),
        "interval": max(30, min(int(body.get("interval") or 60), 3600)),
        "order": int(body.get("order") or 0),
        "slowMs": body.get("slowMs") if isinstance(body.get("slowMs"), (int, float)) else None,
        "builtin": bool(body.get("builtin")),
        "enabled": body.get("enabled", True) is not False,
        "createdAt": now_iso(),
    }


def build_user(body):
    username, err = auth.validate_username(body.get("username"))
    if err:
        raise ValueError(err)
    return {
        "id": new_id("u"),
        "username": username,
        "email": "",
        "emailVerified": False,
        "emailVerifiedAt": None,
        "pendingEmail": "",
        "passwordHash": None,
        "passwordUpdatedAt": None,
        "mfaEnabled": False,
        "totpSecret": "",
        "totpLastStep": None,
        "totpBoundAt": None,
        "state": "pending_bind",
        "name": text(body.get("name"), 40),
        "role": body.get("role") if body.get("role") in ROLES else "viewer",
        "managedNodes": normalize_node_ids(body.get("managedNodeIds") if "managedNodeIds" in body else body.get("managedNodes")),
        "enabled": body.get("enabled", True) is not False,
        "createdAt": now_iso(),
        "lastLoginAt": None,
        "lastEmailReminderAt": None,
    }


BUILDERS = {
    "incidents": build_incident,
    "announcements": build_announcement,
    "maintenance": build_maintenance,
    "nodes": build_node,
    "users": build_user,
}


def apply_update(name, item, body):
    if name == "incidents":
        if "status" in body and body["status"] in STATUSES:
            item["status"] = body["status"]
            item["resolvedAt"] = now_iso() if body["status"] == "resolved" else None
        for key in ("title", "titleEn", "summary", "summaryEn", "owner"):
            if key in body:
                item[key] = text(body[key])
        if "affected" in body:
            item["affected"] = clean_list(body["affected"])
        if "severity" in body:
            item["severity"] = norm_severity(body["severity"])
        if "kind" in body:
            item["kind"] = text(body["kind"], 20)
    elif name == "announcements":
        for key in ("title", "body"):
            if key in body:
                item[key] = text(body[key], 2000)
        if "level" in body and body["level"] in ("info", "warning"):
            item["level"] = body["level"]
        if "pinned" in body:
            item["pinned"] = bool(body["pinned"])
        item["updatedAt"] = now_iso()
    elif name == "users":
        # 账号的敏感字段（密码哈希/邮箱验证状态）只能走专门的接口，见 update_user_admin
        if "name" in body:
            item["name"] = text(body["name"], 40)
    elif name == "nodes":
        if "name" in body:
            item["name"] = text(body["name"], 60)
        if "url" in body:
            item["url"] = text(body["url"], 300)
        if "interval" in body:
            try:
                item["interval"] = max(30, min(int(body["interval"]), 3600))
            except (TypeError, ValueError):
                pass
        if "order" in body:
            try:
                item["order"] = int(body["order"])
            except (TypeError, ValueError):
                pass
        if "slowMs" in body:
            value = body["slowMs"]
            item["slowMs"] = value if isinstance(value, (int, float)) else None
        if "enabled" in body:
            item["enabled"] = bool(body["enabled"])
    elif name == "maintenance":
        for key in ("title", "startAt", "endAt", "note"):
            if key in body:
                item[key] = text(body[key], 2000 if key == "note" else 120)
        if "affected" in body:
            item["affected"] = clean_list(body["affected"])
    return item


# ---------------- 登录 / 会话 / 账号（v3：令牌 App TOTP + 密码 + 邮箱验证） ----------------

def load_sessions():
    try:
        with open(SESSIONS_FILE, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_sessions(data):
    os.makedirs(os.path.dirname(SESSIONS_FILE) or ".", exist_ok=True)
    tmp = SESSIONS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, separators=(",", ":"))
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, SESSIONS_FILE)


def find_user(data, username):
    username = auth.normalize_username(username)
    for user in data.get("users", []):
        if (user.get("username") or "").lower() == username:
            return user
    return None


def find_user_by_id(data, user_id):
    for user in data.get("users", []):
        if user.get("id") == user_id:
            return user
    return None


def find_user_by_email(data, email):
    email = (email or "").lower()
    if not email:
        return None
    for user in data.get("users", []):
        if user.get("emailVerified") and (user.get("email") or "").lower() == email:
            return user
    return None


def is_active_user(user):
    return bool(user and user.get("enabled", True) is not False
                and user.get("state") == "active" and user.get("passwordHash"))


def is_mfa_ready(user):
    """是否已把令牌 App（TOTP）绑定到该账号。"""
    return bool(user and user.get("mfaEnabled") and user.get("totpSecret"))


def is_active_admin(user):
    return bool(is_active_user(user) and user.get("role") == "admin")


def normalize_node_ids(value, valid_ids=None):
    """规范化“可管理节点”列表；valid_ids 非空时拒绝不存在的节点。"""
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise ValueError("节点权限必须是节点 ID 列表")
    out = []
    for raw in value:
        nid = str(raw or "").strip()
        if not nid or len(nid) > 80:
            continue
        if valid_ids is not None and nid not in valid_ids:
            raise ValueError("包含不存在的节点：%s" % nid[:80])
        if nid not in out:
            out.append(nid)
        if len(out) > 500:
            raise ValueError("节点权限数量过多")
    return out


def node_scope_for(user):
    """返回 (all_nodes, ids)。管理员或旧数据未设置 managedNodes(None) 视为全部节点；
    新成员默认显式 [] 表示尚未分配；显式列表表示仅可管理/显示这些节点。"""
    if not user or user.get("role") == "admin":
        return True, []
    # session_user / public_user 快照使用展开后的 allNodes + managedNodeIds 字段。
    if "managedNodes" not in user and "allNodes" in user:
        return bool(user.get("allNodes")), normalize_node_ids(user.get("managedNodeIds") or [])
    raw = user.get("managedNodes", None)
    if raw is None:
        return True, []
    return False, normalize_node_ids(raw)


def can_manage_node(user, node_id):
    all_nodes, ids = node_scope_for(user)
    return bool(all_nodes or str(node_id) in ids)


def bootstrap_required(data):
    return not any(is_active_admin(u) for u in data.get("users", []))


def public_user(user):
    """给 API / 管理台的用户视图：绝不包含密码哈希、令牌、验证码或 pendingEmail 明细。"""
    all_nodes, managed_ids = node_scope_for(user)
    return {
        "id": user.get("id"),
        "username": user.get("username") or "",
        "name": user.get("name") or "",
        "role": user.get("role") or "viewer",
        "enabled": user.get("enabled", True) is not False,
        "state": user.get("state") or "pending_bind",
        "email": user.get("email") or "",
        "emailVerified": bool(user.get("emailVerified")),
        "emailVerifiedAt": user.get("emailVerifiedAt"),
        "hasPassword": bool(user.get("passwordHash")),
        "passwordUpdatedAt": user.get("passwordUpdatedAt"),
        "mfaEnabled": is_mfa_ready(user),
        "totpBoundAt": user.get("totpBoundAt"),
        "createdAt": user.get("createdAt"),
        "lastLoginAt": user.get("lastLoginAt"),
        "allNodes": all_nodes,
        "managedNodeIds": managed_ids,
    }


def _email_claimed_by_other(data, email, user_id):
    email = (email or "").lower()
    for other in data.get("users", []):
        if other.get("id") == user_id:
            continue
        if ((other.get("email") or "").lower() == email and other.get("emailVerified")) or \
                (other.get("pendingEmail") or "").lower() == email:
            return True
    return False


def _legacy_username(email, used):
    raw = (email or "").split("@")[0].lower()
    base = "".join(ch for ch in raw if ch in "abcdefghijklmnopqrstuvwxyz0123456789_.-")
    if not base or not base[0].isalnum():
        base = "u" + base
    if len(base) < 3:
        base = (base + "_user")[:32]
    base = base[:32]
    candidate = base
    n = 2
    while candidate in used:
        suffix = "-%d" % n
        candidate = base[:32 - len(suffix)] + suffix
        n += 1
    used.add(candidate)
    return candidate


def migrate_auth_schema():
    """启动时迁移到 v3 认证数据（令牌 App / TOTP）。

    * v1（邮箱验证码、无密码）→ 待绑定；
    * v2（服务器签发 5 位登录令牌）→ 保留密码与账号，但强制清除旧的一次性登录令牌/邀请，
      所有账号需通过新的 reset/invite 绑定令牌 App 后才能登录（mfaEnabled=false）；
    * 幂等：只在 authSchema != 3 时执行。
    """
    global EMAIL_CODES
    with LOCK:
        data = load()
        if data.get("authSchema") == AUTH_SCHEMA:
            return False
        used = set()
        users = data.get("users", [])
        # 先把已经是新结构的用户名登记进占用集合（理论上没有混合态，防御性处理）
        for user in users:
            if isinstance(user, dict) and user.get("username"):
                used.add(str(user["username"]).lower())
        for index, user in enumerate(users):
            if not isinstance(user, dict):
                continue
            if "passwordHash" not in user or "state" not in user:
                email = (user.get("email") or "").strip().lower()
                username = _legacy_username(email or ("user%d" % (index + 1)), used)
                user["username"] = username
                user["passwordHash"] = None
                user["passwordUpdatedAt"] = None
                user["state"] = "pending_bind"
                user["email"] = email
                user["emailVerified"] = False
                user["emailVerifiedAt"] = None
                user["pendingEmail"] = ""
                user.setdefault("lastEmailReminderAt", None)
                user.setdefault("role", "viewer")
                user.setdefault("enabled", True)
                user["name"] = user.get("name") or ""
            else:
                user.setdefault("email", "")
                user.setdefault("emailVerified", False)
                user.setdefault("emailVerifiedAt", None)
                user.setdefault("pendingEmail", "")
                user.setdefault("lastEmailReminderAt", None)
            # v2 → v3：旧的服务器签发登录令牌全部失效，账号需重新把令牌 App 绑定到本人
            user["mfaEnabled"] = False
            user["totpSecret"] = ""
            user["totpLastStep"] = None
            user["totpBoundAt"] = None
        # 兼容旧环境变量：没有用户但配置了 ADMIN_EMAILS 时，只播种「待绑定管理员」，不能直接登录
        if not users and ADMIN_EMAILS:
            for email in sorted(ADMIN_EMAILS):
                seed = build_user({"username": _legacy_username(email, used), "role": "admin"})
                seed["email"] = email
                seed["emailVerified"] = False
                users.append(seed)
        data["users"] = users
        data["authSchema"] = AUTH_SCHEMA
        data["authTokens"] = []
        data["mfaEnrollments"] = []
        save(data)
        # 旧登录会话全部失效，必须重新用「密码 + 令牌 App 动态码」登录
        try:
            save_sessions({})
        except OSError:
            pass
        return True


def create_session(user):
    sid = secrets.token_urlsafe(32)
    now = time.time()
    with SESS_LOCK:
        sessions = load_sessions()
        sessions = {k: v for k, v in sessions.items() if v.get("exp", 0) > now and v.get("uid")}
        sessions[sid] = {"uid": user["id"], "username": user.get("username") or "",
                         "role": user.get("role") or "viewer", "exp": now + SESSION_TTL, "at": now}
        save_sessions(sessions)
    return sid


def session_user(sid):
    """返回当前有效会话对应的用户快照（每次回查账号状态），否则 None。"""
    if not sid:
        return None
    with SESS_LOCK:
        sessions = load_sessions()
        item = sessions.get(sid)
        if not item:
            return None
        if item.get("exp", 0) < time.time() or not item.get("uid"):
            sessions.pop(sid, None)
            save_sessions(sessions)
            return None
        uid = item["uid"]
    with LOCK:
        data = load()
        user = find_user_by_id(data, uid)
    if not is_active_user(user) or not is_mfa_ready(user):
        return None
    all_nodes, managed_ids = node_scope_for(user)
    return {
        "id": user["id"], "username": user.get("username") or "",
        "role": user.get("role") or "viewer", "email": user.get("email") or "",
        "emailVerified": bool(user.get("emailVerified")), "state": user.get("state"),
        "enabled": user.get("enabled", True) is not False,
        "mfaEnabled": True,
        "passwordUpdatedAt": user.get("passwordUpdatedAt"),
        "allNodes": all_nodes,
        "managedNodeIds": managed_ids,
    }


def drop_session(sid):
    with SESS_LOCK:
        sessions = load_sessions()
        if sid in sessions:
            sessions.pop(sid)
            save_sessions(sessions)


def drop_user_sessions(user_id):
    with SESS_LOCK:
        sessions = load_sessions()
        keep = {k: v for k, v in sessions.items() if v.get("uid") != user_id}
        if len(keep) != len(sessions):
            save_sessions(keep)


def email_service_enabled():
    """邮箱功能是否开启：SMTP 服务器与账号均已配置（后台通知页优先，其次环境变量）。"""
    cfg = resolve_smtp()
    return bool(cfg.get("host") and cfg.get("user"))


def email_ready(user, smtp_on=None):
    """账号是否可以使用后台业务功能。普通成员在邮箱开启时必须已验证邮箱；管理员豁免。"""
    if not user or user.get("enabled", True) is False or user.get("state") != "active":
        return False
    if smtp_on is None:
        smtp_on = email_service_enabled()
    if not smtp_on:
        return True
    if user.get("role") == "admin":
        return True
    return bool(user.get("emailVerified") and user.get("email"))


def me_payload(user, smtp_on, reminder_due=False):
    all_nodes, managed_ids = node_scope_for(user)
    return {
        "id": user["id"],
        "username": user.get("username") or "",
        "name": user.get("name") or "",
        "role": user.get("role") or "viewer",
        "email": user.get("email") or "",
        "emailVerified": bool(user.get("emailVerified")),
        "mfaEnabled": is_mfa_ready(user),
        "emailServiceEnabled": bool(smtp_on),
        "emailVerificationRequired": bool(smtp_on and user.get("role") != "admin" and not user.get("emailVerified")),
        "emailReminderDue": bool(reminder_due),
        "allNodes": all_nodes,
        "managedNodeIds": managed_ids,
    }

def resolve_smtp():
    """后台「通知」页配置优先，未配置时回落到环境变量。"""
    cfg = (get_settings().get("notify") or {})
    saved_host = (cfg.get("smtpHost") or "").strip()
    saved_user = (cfg.get("smtpUser") or "").strip()
    host = saved_host or SMTP_HOST
    user = saved_user or SMTP_USER
    password = cfg.get("smtpPass") or SMTP_PASS or ""
    sender = (cfg.get("smtpFrom") or SMTP_FROM or user or "").strip()
    # 默认设置里的 smtpPort=465 不能盖掉环境变量：只有后台确实保存了 SMTP 主机/账号时才用后台的端口与加密方式
    use_saved = bool(saved_host or saved_user)
    try:
        port = int((cfg.get("smtpPort") if use_saved else SMTP_PORT) or SMTP_PORT)
    except (TypeError, ValueError):
        port = SMTP_PORT
    secure = cfg.get("smtpSecure") if use_saved else SMTP_SECURE
    if secure is None:
        secure = SMTP_SECURE
    return {"host": host, "port": port, "user": user, "password": password,
            "sender": sender, "secure": bool(secure)}


def smtp_send(to_addr, subject, body, cfg=None, html_body=None):
    """发送邮件：纯文本 + 可选 HTML 替代版本（multipart/alternative，兼容老客户端）。"""
    cfg = cfg or resolve_smtp()
    if not cfg["host"] or not cfg["user"]:
        raise RuntimeError("邮件服务未配置")
    msg = EmailMessage()
    msg["From"] = cfg["sender"] or cfg["user"]
    msg["To"] = to_addr
    msg["Subject"] = " ".join(str(subject).splitlines())
    msg.set_content(body or "")
    if html_body:
        msg.add_alternative(html_body, subtype="html")
    if cfg["secure"]:
        server = smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=15)
    else:
        server = smtplib.SMTP(cfg["host"], cfg["port"], timeout=15)
        server.starttls()
    try:
        server.login(cfg["user"], cfg["password"])
        server.send_message(msg)
    finally:
        try:
            server.quit()
        except Exception:
            pass


def render_template(tpl, ctx):
    out = tpl
    for key, value in ctx.items():
        out = out.replace("{" + key + "}", str(value))
    return out


STATUS_LABEL = {"investigating": "排查中", "identified": "已定位", "in_progress": "修复中",
                "monitoring": "监控中", "resolved": "已恢复"}
SEVERITY_LABEL = {"critical": "不可用", "major": "严重", "minor": "部分异常",
                  "info": "提示", "maintenance": "维护"}


def render_incident_mail(site, incident, kind, subject_tpl, body_tpl):
    """把事件 + 后台可编辑的主题/正文模板渲染成 (subject, plain_text, html)。"""
    severity_key = norm_severity(incident.get("severity"))
    ctx = {
        "site": site,
        "title": incident.get("title") or "",
        "components": "、".join(incident.get("affected") or []) or "—",
        "severity": SEVERITY_LABEL.get(severity_key, "部分异常"),
        "summary": incident.get("summary") or "",
        "status": incident.get("status") or "",
        "time": dt.datetime.now(TZ).strftime("%Y-%m-%d %H:%M"),
        "url": SITE_URL + "/incident.html?id=" + str(incident.get("id") or ""),
    }
    resolved = kind == "resolved"
    escalated = kind == "escalated"
    if resolved:
        subject_tpl = "[已恢复] " + subject_tpl
        ctx["title"] = "%s（已恢复）" % ctx["title"]
    elif escalated:
        subject_tpl = "[升级为重大] " + subject_tpl
    subject = render_template(subject_tpl, ctx)
    message_text = render_template(body_tpl, ctx)
    html_body, plain = mailtmpl.incident_email(
        site, ctx["title"], message_text, components=ctx["components"],
        severity_label=ctx["severity"], severity_key=severity_key,
        status_label=STATUS_LABEL.get(ctx["status"], ctx["status"]),
        time_text=ctx["time"], url=ctx["url"], resolved=resolved, escalated=escalated,
    )
    return subject, plain, html_body


def notify_incident(incident, kind="new"):
    """给所有启用、已激活且已验证邮箱的用户发 HTML 邮件；返回 (sent, failed, skipped)。"""
    settings = get_settings()
    notify = settings.get("notify") or {}
    cfg = resolve_smtp()
    with LOCK:
        data = load()
    recipients = [u.get("email") for u in data.get("users", [])
                  if is_active_user(u) and u.get("emailVerified") and u.get("email")]
    if not notify.get("enabled"):
        print("notify skipped: disabled, %d recipient(s)" % len(recipients), flush=True)
        return 0, 0, len(recipients)
    if not cfg["host"] or not cfg["user"]:
        print("notify skipped: smtp not configured, %d recipient(s)" % len(recipients), flush=True)
        return 0, 0, len(recipients)

    site = settings.get("siteName") or "站点状态"
    subject_tpl = notify.get("subject") or DEFAULT_SETTINGS["notify"]["subject"]
    body_tpl = notify.get("body") or DEFAULT_SETTINGS["notify"]["body"]
    try:
        subject, plain, html_body = render_incident_mail(site, incident, kind, subject_tpl, body_tpl)
    except Exception as exc:
        print("notify render failed: %r" % (exc,), flush=True)
        return 0, 0, 0

    sent = failed = 0
    for email in recipients:
        try:
            smtp_send(email, subject, plain, cfg, html_body)
            sent += 1
        except Exception as exc:
            failed += 1
            print("notify failed %s: %r" % (email, exc), flush=True)
    return sent, failed, 0


# ---------------- 邮箱验证码（绑定邮箱 / 重置密码） ----------------

def _email_send_codes():
    return EMAIL_CODES


def issue_email_code(purpose, subject_id, to_addr, site_name):
    """生成 6 位邮箱验证码并用美化模板发送。返回 (ok, message)。

    purpose: verify_email | reset_password；subject_id 是限流/存储键（用户 id 或用户名）。
    验证码只存 HMAC 摘要；日志不打印明文验证码。
    """
    now = time.time()
    key = purpose + ":" + str(subject_id)
    with AUTH_LOCK:
        sent = [t for t in EMAIL_SENT.get(key, []) if t > now - 3600]
        EMAIL_SENT[key] = sent
        existing = EMAIL_CODES.get(key)
        if existing and now - existing.get("sentAt", 0) < EMAIL_CODE_RESEND:
            wait = int(EMAIL_CODE_RESEND - (now - existing["sentAt"])) + 1
            return False, "请求过于频繁，请 %d 秒后再试" % wait
        if len(sent) >= EMAIL_CODE_MAX_PER_HOUR:
            return False, "本小时发送次数过多，请稍后再试"
        code = "%06d" % secrets.randbelow(1000000)
        salt = secrets.token_hex(8)
        EMAIL_CODES[key] = {
            "hash": auth.email_code_digest(TOKEN, purpose, subject_id, salt, code),
            "salt": salt, "exp": now + EMAIL_CODE_TTL, "tries": 0, "sentAt": now, "to": to_addr,
        }
        sent.append(now)
    minutes = EMAIL_CODE_TTL // 60
    site = site_name or "站点状态"
    if purpose == "verify_email":
        html_body, plain = mailtmpl.verify_email_message(site, code, minutes)
        mail_subject = "[%s] 验证你的邮箱 · 验证码 %s" % (site, code)
    else:
        html_body, plain = mailtmpl.password_reset_message(site, code, minutes)
        mail_subject = "[%s] 重置后台密码 · 验证码 %s" % (site, code)
    try:
        smtp_send(to_addr, mail_subject, plain, None, html_body)
    except Exception as exc:
        print("[mail] %s send failed to %s: %r" % (purpose, to_addr, exc), flush=True)
        with AUTH_LOCK:
            item = EMAIL_CODES.get(key)
            if item and item.get("hash") == auth.email_code_digest(TOKEN, purpose, subject_id, salt, code):
                EMAIL_CODES.pop(key, None)
        return False, "邮件发送失败，请检查邮件服务配置后重试"
    print("[mail] %s sent to %s" % (purpose, to_addr), flush=True)
    return True, "验证码已发送"


def check_email_code(purpose, subject_id, code):
    key = purpose + ":" + str(subject_id)
    code = str(code or "").strip()
    with AUTH_LOCK:
        item = EMAIL_CODES.get(key)
        if not item:
            return False, "请先获取验证码"
        if item["exp"] < time.time():
            EMAIL_CODES.pop(key, None)
            return False, "验证码已过期，请重新获取"
        if item["tries"] >= 5:
            EMAIL_CODES.pop(key, None)
            return False, "尝试次数过多，请重新获取验证码"
        item["tries"] += 1
        expected = auth.email_code_digest(TOKEN, purpose, subject_id, item["salt"], code)
        if len(code) != 6 or not hmac.compare_digest(expected, item["hash"]):
            if item["tries"] >= 5:
                EMAIL_CODES.pop(key, None)
                return False, "验证码不正确，已连续错误 5 次，请重新获取"
            return False, "验证码不正确"
        EMAIL_CODES.pop(key, None)
        return True, ""


# ---------------- 登录失败限流（内存） ----------------

def login_blocked(username, ip):
    now = time.time()
    with AUTH_LOCK:
        for key in ("user:" + username, "ip:" + ip):
            stamps = [t for t in LOGIN_FAILS.get(key, []) if t > now - LOGIN_FAIL_WINDOW]
            LOGIN_FAILS[key] = stamps
            limit = LOGIN_FAIL_LIMIT if key.startswith("user:") else LOGIN_FAIL_LIMIT * 4
            if len(stamps) >= limit:
                retry = int(max(stamps[-1] + LOGIN_FAIL_WINDOW - now, 1) // 60) + 1
                return True, retry
    return False, 0


def record_login_failure(username, ip):
    now = time.time()
    with AUTH_LOCK:
        for key in ("user:" + username, "ip:" + ip):
            stamps = [t for t in LOGIN_FAILS.get(key, []) if t > now - LOGIN_FAIL_WINDOW]
            stamps.append(now)
            LOGIN_FAILS[key] = stamps


def clear_login_failures(username, ip):
    with AUTH_LOCK:
        LOGIN_FAILS.pop("user:" + username, None)
        LOGIN_FAILS.pop("ip:" + ip, None)


def _rate_allow(key, limit, window_sec):
    """滑动窗口限流：允许则记录一次并返回 True。"""
    now = time.time()
    with AUTH_LOCK:
        stamps = [t for t in LOGIN_FAILS.get(key, []) if t > now - window_sec]
        if len(stamps) >= limit:
            LOGIN_FAILS[key] = stamps
            return False
        stamps.append(now)
        LOGIN_FAILS[key] = stamps
        return True


def token_ttl_for(purpose):
    return {"invite": INVITE_TOKEN_TTL, "bootstrap": BOOTSTRAP_TOKEN_TTL,
            "reset": RESET_TOKEN_TTL}.get(purpose, INVITE_TOKEN_TTL)


def iso_from_epoch(value):
    return dt.datetime.fromtimestamp(int(value), TZ).isoformat(timespec="seconds")


def issue_auth_token(data, purpose, user=None):
    """在已加锁的 data 上签发一次性令牌（会回收该用途的旧令牌），返回 (记录, 明文码)。"""
    if purpose not in auth.TOKEN_PURPOSES:
        raise ValueError("unknown token purpose")
    if purpose != "bootstrap" and not user:
        raise ValueError("user required")
    now = time.time()
    uid = user.get("id") if user else ""
    tokens = auth.active_tokens(data.get("authTokens") or [], now)
    # 同一用户同一用途只保留最新一枚；旧的立即失效
    tokens = [t for t in tokens if not (t.get("purpose") == purpose and t.get("userId", "") == uid)]
    # 绑定类令牌（只凭码定位账号）保证明文不重复
    if purpose in auth.BIND_PURPOSES:
        used_tags = {t.get("tag") for t in tokens if t.get("purpose") in auth.BIND_PURPOSES and t.get("tag")}
        for _ in range(200):
            record, code = auth.make_token(TOKEN, purpose, uid, token_ttl_for(purpose), now)
            if record["tag"] not in used_tags:
                break
        else:
            raise RuntimeError("无法生成不冲突的令牌，请稍后重试")
    else:
        record, code = auth.make_token(TOKEN, purpose, uid, token_ttl_for(purpose), now)
    tokens.append(record)
    data["authTokens"] = tokens
    return record, code


def consume_token_record(tokens, record_id):
    return [t for t in tokens if t.get("id") != record_id]


def _active_enrollments(data, now=None):
    now = time.time() if now is None else now
    return [e for e in (data.get("mfaEnrollments") or [])
            if isinstance(e, dict) and float(e.get("expiresAt") or 0) > now]


def create_mfa_enrollment(data, purpose, token_record, user=None, username=""):
    """为即将绑定的令牌 App 生成新的 TOTP 密钥；密钥只在本次绑定期间待确认。

    同一邀请令牌重复 begin 会作废之前的待确认密钥，防止多个二维码同时有效。
    """
    now = time.time()
    others = [e for e in _active_enrollments(data, now) if e.get("tokenId") != token_record.get("id")]
    secret = auth.new_totp_secret()
    account = username or (user.get("username") if user else "") or ""
    record = {
        "id": "enr_" + secrets.token_hex(12),
        "purpose": purpose,
        "tokenId": token_record.get("id"),
        "userId": user.get("id") if user else "",
        "username": account,
        "secret": secret,
        "createdAt": now,
        "expiresAt": min(now + ENROLL_TTL_SEC, int(token_record.get("expiresAt") or 0)),
    }
    data["mfaEnrollments"] = others + [record]
    return record


def enrollment_payload(enrollment):
    """返回扫码绑定所需的公开信息（密钥仅在绑定阶段返回给正在绑定的浏览器）。"""
    secret = enrollment["secret"]
    account = enrollment["username"]
    return {
        "ok": True,
        "enrollmentId": enrollment["id"],
        "mode": enrollment["purpose"],
        "username": account,
        "issuer": MFA_ISSUER,
        "account": account,
        "secret": secret,
        "formattedSecret": auth.format_totp_secret(secret),
        "otpauthUri": auth.totp_uri(MFA_ISSUER, account, secret),
        "algorithm": "SHA1",
        "digits": auth.TOTP_DIGITS,
        "period": auth.TOTP_PERIOD,
        "expiresAt": iso_from_epoch(enrollment["expiresAt"]),
        "expiresAtEpoch": enrollment["expiresAt"],
    }


def cookie_sid(handler):
    raw = handler.headers.get("Cookie", "") or ""
    for part in raw.split(";"):
        name, _, value = part.strip().partition("=")
        if name == "sid":
            return value.strip()
    return ""


class Handler(BaseHTTPRequestHandler):
    server_version = "status-api"
    protocol_version = "HTTP/1.1"

    def _send(self, code, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _service_ok(self):
        header = self.headers.get("Authorization", "") or ""
        return bool(TOKEN) and hmac.compare_digest(header, "Bearer " + TOKEN)

    def _user(self):
        return session_user(cookie_sid(self))

    def _authorized(self, level="read"):
        """level: read（已登录且邮箱合规） / write（管理员或维护人员） / admin（仅管理员）。"""
        if self._service_ok():
            return True
        user = self._user()
        if not user:
            return False
        if not email_ready(user):
            return False
        role = user.get("role") or "viewer"
        if level == "admin":
            return role == "admin"
        if level == "write":
            return role in ("admin", "maintainer")
        return True

    def _deny(self, level="read"):
        user = self._user()
        if user:
            if not email_ready(user):
                return self._send(403, {"error": "请先绑定并验证邮箱后再使用后台", "code": "EMAIL_REQUIRED"})
            return self._send(403, {"error": "权限不足"})
        return self._send(401, {"error": "unauthorized"})

    def _level_for(self, parts):
        if len(parts) >= 2 and parts[1] == "users":
            return "admin"
        return "write"

    def _send_cookie(self, code, payload, sid):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if sid:
            self.send_header("Set-Cookie",
                             "sid=%s; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=%d"
                             % (sid, SESSION_TTL))
        else:
            self.send_header("Set-Cookie", "sid=; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=0")
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _read_body(self):
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if size <= 0 or size > 2_000_000:
            return None
        try:
            body = json.loads(self.rfile.read(size))
            return body if isinstance(body, dict) else None
        except ValueError:
            return None

    def _client_ip(self):
        forwarded = self.headers.get("X-Forwarded-For") or ""
        if forwarded:
            return forwarded.split(",")[0].strip()
        return self.client_address[0] if self.client_address else "?"

    def _parts(self):
        return [p for p in self.path.split("?", 1)[0].split("/") if p]

    def _status_payload(self, data):
        needed = bootstrap_required(data)
        return {
            "initialized": not needed,
            "bootstrapRequired": needed,
            "needed": needed,  # 兼容官方旧字段名
            "emailServiceEnabled": email_service_enabled(),
            "passwordMin": auth.PASSWORD_MIN,
            "passwordMax": auth.PASSWORD_MAX,
            "tokenDigits": auth.TOKEN_DIGITS,
            "enrollTtlSec": ENROLL_TTL_SEC,
            "mfa": {
                "type": "totp", "algorithm": "SHA1", "digits": auth.TOTP_DIGITS,
                "period": auth.TOTP_PERIOD, "issuer": MFA_ISSUER, "window": auth.TOTP_WINDOW,
            },
        }

    # ---------------- GET ----------------

    def do_GET(self):
        parts = self._parts()
        if parts in (["api", "setup"], ["api", "auth", "status"]):
            with LOCK:
                data = load()
            return self._send(200, self._status_payload(data))
        if parts == ["api", "settings"]:
            settings = get_settings()
            return self._send(200, {k: settings.get(k) for k in PUBLIC_SETTING_KEYS})
        if parts == ["api", "settings", "full"]:
            if not self._authorized("admin"):
                return self._deny("admin")
            settings = json.loads(json.dumps(get_settings()))
            notify = settings.get("notify") or {}
            if notify.get("smtpPass"):
                notify["smtpPass"] = MASKED
            return self._send(200, settings)
        if parts == ["api", "auth", "me"]:
            current = self._user()
            if not current:
                return self._send(401, {"error": "unauthorized"})
            smtp_on = email_service_enabled()
            reminder_due = False
            with LOCK:
                data = load()
                user = find_user_by_id(data, current["id"])
                if not is_active_user(user):
                    return self._send(401, {"error": "unauthorized"})
                if smtp_on and user.get("role") == "admin" and not user.get("emailVerified"):
                    now = time.time()
                    last = float(user.get("lastEmailReminderAt") or 0)
                    if now - last >= EMAIL_REMINDER_SEC:
                        user["lastEmailReminderAt"] = now
                        save(data)
                        reminder_due = True
                payload = me_payload(user, smtp_on, reminder_due)
            return self._send(200, payload)
        if parts == ["api", "health"]:
            return self._send(200, {"ok": True, "version": APP_VERSION})
        if parts == ["api", "system", "update"]:
            if not self._authorized("admin"):
                return self._deny("admin")
            refresh = "refresh=1" in (self.path or "")
            try:
                payload = updater.check_updates(REPO_DIR, _runtime_dir(), refresh=refresh)
            except Exception as exc:
                payload = {"ok": False, "status": "error", "error": "检查更新失败：%s" % str(exc)[:200],
                           "applySupported": False, "job": updater.read_job(_runtime_dir()), "project": updater.PROJECT_INFO}
            return self._send(200, payload)
        if len(parts) == 2 and parts[0] == "api" and parts[1] in COLLECTIONS:
            if parts[1] == "users":
                if not self._authorized("admin"):
                    return self._deny("admin")
                with LOCK:
                    data = load()
                return self._send(200, {"users": [public_user(u) for u in data["users"]]})
            with LOCK:
                data = load()
            items = data[parts[1]]
            if parts[1] == "nodes":
                # 匿名：看到公开节点列表但拿不到 URL；管理员/旧版不受限账号：全部；
                # 明确分配了节点的非管理员：只返回其权限范围内的节点（供后台节点页/概览显示）。
                if self._service_ok():
                    pass
                elif not self._authorized("read"):
                    items = [{k: v for k, v in node.items() if k != "url"} for node in items]
                else:
                    me = self._user()
                    all_nodes, allowed_ids = node_scope_for(me)
                    if not all_nodes:
                        allowed = set(allowed_ids)
                        items = [node for node in items if str(node.get("id")) in allowed]
            return self._send(200, {parts[1]: items})
        self._send(404, {"error": "not found"})

    # ---------------- POST ----------------

    def do_POST(self):
        parts = self._parts()
        # 先读掉请求体：否则鉴权失败返回 401/403 时，body 会留在 socket 里污染下一个连接请求
        raw_body = self._read_body()
        ip = self._client_ip()

        # ---- 后台管理设置 ----
        if parts == ["api", "settings"]:
            if not self._authorized("admin"):
                return self._deny("admin")
            if raw_body is None:
                return self._send(400, {"error": "invalid json"})
            updated = save_settings(raw_body)
            public = {k: updated.get(k) for k in PUBLIC_SETTING_KEYS}
            full = json.loads(json.dumps(updated))
            notify = full.get("notify") or {}
            if notify.get("smtpPass"):
                notify["smtpPass"] = MASKED
            return self._send(200, {"settings": full, "public": public})

        if parts == ["api", "settings", "test"]:
            if not self._authorized("admin"):
                return self._deny("admin")
            body = raw_body or {}
            target, err = auth.validate_email(body.get("email"))
            if err:
                return self._send(400, {"error": "请填写正确的收件邮箱"})
            cfg = resolve_smtp()
            settings = get_settings()
            site = settings.get("siteName") or "站点状态"
            stamp = dt.datetime.now(TZ).strftime("%Y-%m-%d %H:%M")
            html_body, plain = mailtmpl.test_email(site, stamp, SITE_URL + "/admin/")
            try:
                smtp_send(target, "【测试】%s 邮件通道测试" % site, plain, cfg, html_body)
            except Exception as exc:
                print("[mail] test send failed: %r" % (exc,), flush=True)
                return self._send(400, {"error": "发送失败：%s" % exc})
            return self._send(200, {"ok": True, "message": "测试邮件已发送，请查收"})

        if parts == ["api", "settings", "email-preview"]:
            if not self._authorized("admin"):
                return self._deny("admin")
            body = raw_body or {}
            settings = get_settings()
            saved = settings.get("notify") or {}
            subject_tpl = str(body.get("subject") or saved.get("subject") or DEFAULT_SETTINGS["notify"]["subject"])
            body_tpl = str(body.get("body") or saved.get("body") or DEFAULT_SETTINGS["notify"]["body"])
            sample = {
                "id": "preview", "title": "主站 无法访问", "severity": "critical", "status": "investigating",
                "affected": ["主站", "应用"],
                "summary": "自动监控发现主站连续探测失败，已开始排查。",
            }
            try:
                subject, _plain, html_body = render_incident_mail(settings.get("siteName") or "站点状态",
                                                                   sample, "new", subject_tpl, body_tpl)
            except Exception as exc:
                return self._send(400, {"error": "预览生成失败：%s" % exc})
            return self._send(200, {"subject": subject, "html": html_body})

        if parts == ["api", "notify"]:
            if not self._service_ok():
                return self._send(401, {"error": "unauthorized"})
            body = raw_body or {}
            incident = body.get("incident") or {}
            sent, failed, skipped = notify_incident(incident, body.get("kind") or "new")
            return self._send(200, {"sent": sent, "failed": failed, "skipped": skipped})

        # ---- 已下线的旧登录方式 ----
        if parts in (["api", "setup"], ["api", "auth", "request-code"], ["api", "auth", "verify"]):
            return self._send(410, {"error": "旧版邮箱验证码登录已下线，请使用「令牌 App 动态码 + 密码」登录"})
        if parts in (["api", "auth", "bootstrap"], ["api", "auth", "bind"]):
            return self._send(410, {"error": "旧版单步绑定已下线，请升级客户端：先调用对应的 /begin 获取令牌 App 二维码，再调用 /complete 设置密码并提交 6 位动态码"})

        # ---- 首次初始化第一步：验证管理员绑定邀请码，返回令牌 App 绑定二维码/密钥 ----
        if parts == ["api", "auth", "bootstrap", "begin"]:
            body = raw_body or {}
            blocked, retry = login_blocked("__bootstrap__", ip)
            if blocked:
                return self._send(429, {"error": "尝试次数过多，请 %d 分钟后再试" % retry})
            code = auth.normalize_token_code(body.get("token"))
            if not code:
                return self._send(400, {"error": "请输入 5 位数字绑定令牌"})
            username, err = auth.validate_username(body.get("username"))
            if err:
                return self._send(400, {"error": err})
            with LOCK:
                data = load()
                if not bootstrap_required(data):
                    return self._send(409, {"error": "已存在启用的管理员，请直接登录；如遗失令牌 App 请联系服务器管理员重置绑定"})
                tokens = auth.active_tokens(data.get("authTokens") or [])
                record = next((t for t in tokens if t.get("purpose") == "bootstrap"
                               and auth.token_matches(t, TOKEN, code)), None)
                if not record:
                    record_login_failure("__bootstrap__", ip)
                    return self._send(403, {"error": "绑定令牌不正确、已过期或已被使用"})
                taken = find_user(data, username)
                target = next((u for u in data.get("users", []) if u.get("role") == "admin"
                               and u.get("state") == "pending_bind" and u.get("enabled", True) is not False), None)
                if taken and taken is not target:
                    return self._send(409, {"error": "该用户名已被使用"})
                enrollment = create_mfa_enrollment(data, "bootstrap", record, None, username)
                save(data)
                payload = enrollment_payload(enrollment)
            print("[auth] 管理员开始绑定令牌 App: %s" % username, flush=True)
            return self._send(200, payload)

        # ---- 首次初始化第二步：设置管理员用户名/密码，并验证令牌 App 的 6 位动态码 ----
        if parts == ["api", "auth", "bootstrap", "complete"]:
            body = raw_body or {}
            blocked, retry = login_blocked("__bootstrap__", ip)
            if blocked:
                return self._send(429, {"error": "尝试次数过多，请 %d 分钟后再试" % retry})
            enrollment_id = str(body.get("enrollmentId") or "").strip()
            if not enrollment_id:
                return self._send(400, {"error": "请先验证绑定令牌并获取令牌 App 绑定二维码"})
            totp = auth.normalize_totp_code(body.get("totp") or body.get("totpCode"))
            if not totp:
                return self._send(400, {"error": "请输入令牌 App 中的 6 位动态码"})
            password, err = auth.validate_password(body.get("password"))
            if err:
                return self._send(400, {"error": err})
            with LOCK:
                data = load()
                if not bootstrap_required(data):
                    return self._send(409, {"error": "已存在启用的管理员，请直接登录"})
                now = time.time()
                enrollment = next((e for e in _active_enrollments(data, now)
                                   if e.get("id") == enrollment_id and e.get("purpose") == "bootstrap"), None)
                if not enrollment:
                    return self._send(400, {"error": "绑定二维码已过期，请返回上一步重新验证绑定令牌"})
                tokens = auth.active_tokens(data.get("authTokens") or [], now)
                record = next((t for t in tokens if t.get("id") == enrollment.get("tokenId")
                               and t.get("purpose") == "bootstrap"), None)
                if not record:
                    return self._send(409, {"error": "绑定令牌已失效，请返回上一步重新开始"})
                username = enrollment["username"]
                taken = find_user(data, username)
                target = next((u for u in data.get("users", []) if u.get("role") == "admin"
                               and u.get("state") == "pending_bind" and u.get("enabled", True) is not False), None)
                if taken and taken is not target:
                    return self._send(409, {"error": "该用户名已被使用，请换一个用户名重新开始"})
                ok, matched_step = auth.verify_totp(enrollment["secret"], totp)
                if not ok:
                    record_login_failure("__bootstrap__", ip)
                    return self._send(403, {"error": "动态码不正确：请确认手机时间准确，并输入令牌 App 当前显示的 6 位数字"})
                password_hash = auth.hash_password(password)
                stamp = now_iso()
                if target is None:
                    target = build_user({"username": username, "role": "admin"})
                    target["email"] = ""
                    data["users"].append(target)
                target["username"] = username
                target["role"] = "admin"
                target["enabled"] = True
                target["state"] = "active"
                target["passwordHash"] = password_hash
                target["passwordUpdatedAt"] = stamp
                target["mfaEnabled"] = True
                target["totpSecret"] = enrollment["secret"]
                target["totpLastStep"] = matched_step
                target["totpBoundAt"] = stamp
                target["lastLoginAt"] = stamp
                data["authTokens"] = consume_token_record(tokens, record["id"])
                data["mfaEnrollments"] = [e for e in data.get("mfaEnrollments", []) if e.get("id") != enrollment_id]
                save(data)
                snapshot = dict(target)
            clear_login_failures("__bootstrap__", ip)
            sid = create_session(snapshot)
            smtp_on = email_service_enabled()
            print("[auth] 管理员初始化并绑定令牌 App 完成: %s" % snapshot["username"], flush=True)
            return self._send_cookie(201, {"ok": True, "user": me_payload(snapshot, smtp_on, False)}, sid)

        # ---- 成员首次绑定 / 重置凭据第一步：验证 5 位邀请令牌，生成令牌 App 绑定二维码 ----
        if parts == ["api", "auth", "bind", "begin"]:
            body = raw_body or {}
            blocked, retry = login_blocked("__bind__", ip)
            if blocked:
                return self._send(429, {"error": "尝试次数过多，请 %d 分钟后再试" % retry})
            code = auth.normalize_token_code(body.get("token"))
            if not code:
                return self._send(400, {"error": "请输入 5 位数字绑定令牌"})
            with LOCK:
                data = load()
                tokens = auth.active_tokens(data.get("authTokens") or [])
                record = next((t for t in tokens if t.get("purpose") in ("invite", "reset")
                               and auth.token_matches(t, TOKEN, code)), None)
                if not record:
                    record_login_failure("__bind__", ip)
                    return self._send(403, {"error": "绑定令牌不正确、已过期或已被使用"})
                user = find_user_by_id(data, record.get("userId"))
                purpose = record.get("purpose")
                if not user or user.get("enabled", True) is False:
                    return self._send(403, {"error": "账号不存在或已停用"})
                if purpose == "invite" and user.get("state") != "pending_bind":
                    return self._send(409, {"error": "该账号已完成首次绑定，请直接登录；如遗失令牌 App 请联系管理员重置绑定"})
                if purpose == "reset" and not is_active_user(user):
                    return self._send(409, {"error": "账号尚未完成首次绑定，请使用邀请令牌"})
                enrollment = create_mfa_enrollment(data, purpose, record, user, user.get("username") or "")
                save(data)
                payload = enrollment_payload(enrollment)
            print("[auth] 开始绑定令牌 App: user=%s mode=%s" % (payload["username"], purpose), flush=True)
            return self._send(200, payload)

        # ---- 成员首次绑定 / 重置凭据第二步：设置密码 + 校验令牌 App 动态码，完成绑定 ----
        if parts == ["api", "auth", "bind", "complete"]:
            body = raw_body or {}
            blocked, retry = login_blocked("__bind__", ip)
            if blocked:
                return self._send(429, {"error": "尝试次数过多，请 %d 分钟后再试" % retry})
            enrollment_id = str(body.get("enrollmentId") or "").strip()
            if not enrollment_id:
                return self._send(400, {"error": "请先验证绑定令牌并获取令牌 App 绑定二维码"})
            totp = auth.normalize_totp_code(body.get("totp") or body.get("totpCode"))
            if not totp:
                return self._send(400, {"error": "请输入令牌 App 中的 6 位动态码"})
            password, err = auth.validate_password(body.get("password"))
            if err:
                return self._send(400, {"error": err})
            with LOCK:
                data = load()
                now_ts = time.time()
                enrollment = next((e for e in _active_enrollments(data, now_ts)
                                   if e.get("id") == enrollment_id and e.get("purpose") in ("invite", "reset")), None)
                if not enrollment:
                    return self._send(400, {"error": "绑定二维码已过期，请返回上一步重新验证绑定令牌"})
                tokens = auth.active_tokens(data.get("authTokens") or [], now_ts)
                record = next((t for t in tokens if t.get("id") == enrollment.get("tokenId")
                               and t.get("purpose") == enrollment.get("purpose")), None)
                user = find_user_by_id(data, enrollment.get("userId"))
                purpose = enrollment.get("purpose")
                if not record or not user or user.get("enabled", True) is False:
                    return self._send(409, {"error": "绑定令牌已失效或账号不可用，请返回上一步重新开始"})
                if purpose == "invite" and user.get("state") != "pending_bind":
                    return self._send(409, {"error": "该账号已完成首次绑定，请直接登录"})
                if purpose == "reset" and not is_active_user(user):
                    return self._send(409, {"error": "账号尚未完成首次绑定，请使用邀请令牌"})
                ok, matched_step = auth.verify_totp(enrollment["secret"], totp)
                if not ok:
                    record_login_failure("__bind__", ip)
                    return self._send(403, {"error": "动态码不正确：请确认手机时间准确，并输入令牌 App 当前显示的 6 位数字"})
                password_hash = auth.hash_password(password)
                stamp = now_iso()
                user["passwordHash"] = password_hash
                user["passwordUpdatedAt"] = stamp
                user["mfaEnabled"] = True
                user["totpSecret"] = enrollment["secret"]
                user["totpLastStep"] = matched_step
                user["totpBoundAt"] = stamp
                # 该账号所有尚未完成的绑定二维码/密钥一并作废
                data["mfaEnrollments"] = [e for e in data.get("mfaEnrollments", []) if e.get("id") != enrollment_id]
                uid = user["id"]
                if purpose == "invite":
                    user["state"] = "active"
                    user["lastLoginAt"] = stamp
                    data["authTokens"] = consume_token_record(tokens, record["id"])
                    save(data)
                    snapshot = dict(user)
                else:
                    # reset：换新密码 + 重新绑定令牌 App；踢掉所有旧会话与旧邀请，不自动登录
                    data["authTokens"] = [t for t in tokens if t.get("userId") != user["id"]]
                    data["mfaEnrollments"] = [e for e in data.get("mfaEnrollments", []) if e.get("userId") != user["id"]]
                    save(data)
                    snapshot = None
            clear_login_failures("__bind__", ip)
            if purpose == "invite":
                sid = create_session(snapshot)
                smtp_on = email_service_enabled()
                print("[auth] 成员完成首次绑定并绑定令牌 App: %s" % snapshot.get("username"), flush=True)
                return self._send_cookie(200, {"ok": True, "kind": "invite", "user": me_payload(snapshot, smtp_on, False)}, sid)
            drop_user_sessions(uid)
            print("[auth] 通过绑定令牌重置密码与令牌 App 成功: uid=%s" % uid, flush=True)
            return self._send_cookie(200, {"ok": True, "kind": "reset", "message": "密码与令牌 App 绑定已重置，请使用新的 6 位动态码 + 新密码登录"}, None)

        # ---- 每次登录：用户名 + 密码 + 令牌 App 当前 6 位 TOTP 动态码（双因素） ----
        if parts == ["api", "auth", "login"]:
            body = raw_body or {}
            username = auth.normalize_username(body.get("username"))
            password = body.get("password") if isinstance(body.get("password"), str) else ""
            code = auth.normalize_totp_code(body.get("totp") or body.get("totpCode") or body.get("token"))
            if not username or not password or not code:
                return self._send(400, {"error": "请输入用户名、密码和令牌 App 中的 6 位动态码"})
            blocked, retry = login_blocked(username, ip)
            if blocked:
                return self._send(429, {"error": "尝试次数过多，请 %d 分钟后再试" % retry})
            valid = False
            mfa_not_bound = False
            snapshot = None
            with LOCK:
                data = load()
                user = find_user(data, username)
                if not is_active_user(user):
                    auth.dummy_password_check(password)
                else:
                    password_ok = auth.verify_password(password, user.get("passwordHash"))
                    if password_ok and not is_mfa_ready(user):
                        mfa_not_bound = True
                    elif password_ok:
                        ok, matched_step = auth.verify_totp(user.get("totpSecret") or "", code, user.get("totpLastStep"))
                        if ok:
                            user["lastLoginAt"] = now_iso()
                            user["totpLastStep"] = matched_step
                            save(data)
                            snapshot = dict(user)
                            valid = True
            if mfa_not_bound:
                return self._send(409, {"error": "该账号尚未绑定令牌 App，请使用「首次绑定 / 重置令牌 App」完成绑定", "code": "MFA_NOT_BOUND"})
            if not valid:
                record_login_failure(username, ip)
                print("[auth] 登录失败 user=%s ip=%s" % (username[:40], ip), flush=True)
                return self._send(401, {"error": "用户名、密码或令牌 App 动态码不正确"})
            clear_login_failures(username, ip)
            sid = create_session(snapshot)
            smtp_on = email_service_enabled()
            print("[auth] 登录成功 user=%s role=%s mfa=totp" % (snapshot["username"], snapshot.get("role")), flush=True)
            return self._send_cookie(200, {"ok": True, "user": me_payload(snapshot, smtp_on, False)}, sid)

        if parts == ["api", "auth", "logout"]:
            drop_session(cookie_sid(self))
            return self._send_cookie(200, {"ok": True}, None)

        # ---- 重置密码：必须先通过绑定邮箱验证码（邮箱未开启时不走此流程） ----
        if parts == ["api", "auth", "password", "reset", "request"]:
            body = raw_body or {}
            if not email_service_enabled():
                return self._send(503, {"error": "邮箱服务未开启，无法通过邮箱重置密码，请联系管理员重置"})
            if not _rate_allow("reset-ip:" + ip, 10, 3600):
                return self._send(429, {"error": "请求过于频繁，请稍后再试"})
            username = auth.normalize_username(body.get("username"))
            with LOCK:
                data = load()
                user = find_user(data, username)
                snapshot = dict(user) if is_active_user(user) and user.get("emailVerified") and user.get("email") else None
            generic = "如果该账号存在且已验证邮箱，重置验证码会发送到绑定邮箱"
            if snapshot:
                site = get_settings().get("siteName") or "站点状态"
                ok, info = issue_email_code("reset_password", snapshot["id"], snapshot["email"], site)
                if not ok and ("频繁" in info or "过多" in info):
                    return self._send(429, {"error": info})
            return self._send(200, {"ok": True, "message": generic})

        if parts == ["api", "auth", "password", "reset", "confirm"]:
            body = raw_body or {}
            if not email_service_enabled():
                return self._send(503, {"error": "邮箱服务未开启，无法通过邮箱重置密码，请联系管理员重置"})
            username = auth.normalize_username(body.get("username"))
            code = str(body.get("code") or "").strip()
            password, err = auth.validate_password(body.get("password"))
            if err:
                return self._send(400, {"error": err})
            with LOCK:
                data = load()
                user = find_user(data, username)
                snapshot = dict(user) if is_active_user(user) and user.get("emailVerified") and user.get("email") else None
            if not snapshot:
                return self._send(400, {"error": "验证码不正确或已过期"})
            ok, msg = check_email_code("reset_password", snapshot["id"], code)
            if not ok:
                return self._send(400, {"error": msg})
            password_hash = auth.hash_password(password)
            with LOCK:
                data = load()
                user = find_user_by_id(data, snapshot["id"])
                if not is_active_user(user):
                    return self._send(400, {"error": "账号不可用"})
                user["passwordHash"] = password_hash
                user["passwordUpdatedAt"] = now_iso()
                data["authTokens"] = [t for t in data.get("authTokens", []) if t.get("userId") != user["id"]]
                save(data)
            drop_user_sessions(snapshot["id"])
            print("[auth] 邮箱验证重置密码成功: %s" % snapshot["username"], flush=True)
            return self._send_cookie(200, {"ok": True, "message": "密码已重置，旧会话已失效；请用令牌 App 当前动态码 + 新密码重新登录"}, None)

        # ---- 绑定并验证邮箱（需要已登录会话） ----
        if parts == ["api", "auth", "email", "request"]:
            current = self._user()
            if not current:
                return self._send(401, {"error": "unauthorized"})
            if not email_service_enabled():
                return self._send(400, {"error": "邮箱服务未开启，无需绑定邮箱"})
            body = raw_body or {}
            email, err = auth.validate_email(body.get("email"))
            if err:
                return self._send(400, {"error": err})
            with LOCK:
                data = load()
                user = find_user_by_id(data, current["id"])
                if not is_active_user(user):
                    return self._send(401, {"error": "unauthorized"})
                if _email_claimed_by_other(data, email, user["id"]):
                    return self._send(409, {"error": "该邮箱已被其他账号使用"})
                uid = user["id"]
            site = get_settings().get("siteName") or "站点状态"
            ok, msg = issue_email_code("verify_email", uid, email, site)
            if not ok:
                return self._send(429, {"error": msg})
            with LOCK:
                data = load()
                user = find_user_by_id(data, uid)
                if user and is_active_user(user):
                    user["pendingEmail"] = email
                    save(data)
            return self._send(200, {"ok": True, "message": "验证码已发送至 %s，10 分钟内有效" % email})

        if parts == ["api", "auth", "email", "verify"]:
            current = self._user()
            if not current:
                return self._send(401, {"error": "unauthorized"})
            if not email_service_enabled():
                return self._send(400, {"error": "邮箱服务未开启，无需验证邮箱"})
            body = raw_body or {}
            email, err = auth.validate_email(body.get("email"))
            if err:
                return self._send(400, {"error": err})
            code = str(body.get("code") or "").strip()
            with LOCK:
                data = load()
                user = find_user_by_id(data, current["id"])
                if not is_active_user(user):
                    return self._send(401, {"error": "unauthorized"})
                pending = (user.get("pendingEmail") or "").lower()
            if not pending or pending != email:
                return self._send(400, {"error": "请先获取该邮箱的验证码"})
            ok, msg = check_email_code("verify_email", current["id"], code)
            if not ok:
                return self._send(400, {"error": msg})
            with LOCK:
                data = load()
                user = find_user_by_id(data, current["id"])
                if not is_active_user(user) or (user.get("pendingEmail") or "").lower() != email:
                    return self._send(400, {"error": "邮箱绑定状态已变更，请重新获取验证码"})
                if _email_claimed_by_other(data, email, user["id"]):
                    return self._send(409, {"error": "该邮箱已被其他账号使用"})
                user["email"] = email
                user["emailVerified"] = True
                user["emailVerifiedAt"] = now_iso()
                user["pendingEmail"] = ""
                user["lastEmailReminderAt"] = None
                save(data)
                snapshot = dict(user)
            print("[auth] 邮箱验证成功 user=%s" % snapshot["username"], flush=True)
            return self._send(200, {"ok": True, "user": me_payload(snapshot, True, False)})

        # ---- 系统更新：仅管理员显式确认后启动独立更新进程（仅 git 原生部署可自动应用） ----
        if parts == ["api", "system", "update", "apply"]:
            if not self._authorized("admin"):
                return self._deny("admin")
            body = raw_body or {}
            if body.get("confirm") is not True:
                return self._send(400, {"error": "请先确认要自动更新（confirm=true）"})
            runtime_dir = _runtime_dir()
            try:
                status = updater.check_updates(REPO_DIR, runtime_dir, refresh=True)
                wanted = str(body.get("target") or "").strip().lower()
                remote_sha = (status.get("remote") or {}).get("sha") or ""
                if wanted and wanted != remote_sha:
                    return self._send(409, {"error": "远端版本在确认后已变化，请重新检查更新后再确认。"})
                if not status.get("updateAvailable"):
                    return self._send(409, {"error": status.get("error") or "当前已是最新版本，无需更新。"})
                job = updater.start_update(REPO_DIR, runtime_dir, status)
            except RuntimeError as exc:
                return self._send(409, {"error": str(exc)})
            except Exception as exc:
                return self._send(500, {"error": "启动更新失败：%s" % str(exc)[:200]})
            print("[update] job=%s from=%s target=%s by=%s" % (
                job.get("jobId"), (job.get("fromCommit") or "")[:7], (job.get("targetCommit") or "")[:7],
                (self._user() or {}).get("username")), flush=True)
            return self._send(202, {"ok": True, "job": job, "message": "已确认，自动更新任务已启动"})

        # ---- 令牌签发：CLI 用服务令牌；管理员也可在用户页为成员签发 ----
        if parts == ["api", "auth", "tokens"]:
            service = self._service_ok()
            current = None if service else self._user()
            if not service:
                if not self._authorized("admin"):
                    return self._deny("admin")
                current = self._user()
            body = raw_body or {}
            purpose = str(body.get("purpose") or "").strip().lower()
            if purpose == "login":
                return self._send(400, {"error": "登录动态码由已绑定的令牌 App 本地生成，服务器不再签发登录令牌；这里只签发 5 位一次性绑定邀请"})
            if purpose not in auth.TOKEN_PURPOSES:
                return self._send(400, {"error": "未知的令牌用途（仅支持 bootstrap / invite / reset 一次性绑定邀请）"})
            username = auth.normalize_username(body.get("username"))
            smtp_on = email_service_enabled()
            with LOCK:
                data = load()
                target = None
                if purpose == "bootstrap":
                    if not service:
                        return self._send(403, {"error": "初始化令牌只能通过服务器上的令牌工具生成"})
                    if not bootstrap_required(data):
                        return self._send(409, {"error": "已存在启用的管理员，无需初始化令牌"})
                else:
                    if not username:
                        return self._send(400, {"error": "请指定用户名"})
                    target = find_user(data, username)
                    if not target:
                        return self._send(404, {"error": "用户不存在"})
                    if purpose == "invite":
                        if target.get("state") != "pending_bind":
                            return self._send(409, {"error": "该账号已完成首次绑定；如遗失令牌 App，请管理员签发重置令牌重新绑定"})
                        if target.get("enabled", True) is False:
                            return self._send(409, {"error": "账号已停用"})
                    else:
                        if not is_active_user(target):
                            return self._send(409, {"error": "账号尚未完成绑定"})
                    if purpose == "reset" and not service and smtp_on:
                        return self._send(400, {"error": "邮箱服务已开启；重置令牌 App 属于紧急找回，只能由服务器管理员用令牌工具签发"})
                record, code = issue_auth_token(data, purpose, target)
                save(data)
                uname = target.get("username") if target else ""
                purpose_out = purpose
                expires = record["expiresAt"]
                ttl = token_ttl_for(purpose)
            print("[token] issued purpose=%s user=%s by=%s" % (purpose_out, uname or "-", "service" if service else (current or {}).get("username")), flush=True)
            return self._send(201, {"ok": True, "purpose": purpose_out, "username": uname, "code": code,
                                    "expiresAt": iso_from_epoch(expires), "expiresAtEpoch": expires, "ttlSec": ttl})

        # ---- 以下是需要登录的后台写操作 ----
        level = self._level_for(parts)
        if not self._authorized(level):
            return self._deny(level)
        body = raw_body
        if body is None:
            return self._send(400, {"error": "invalid json"})

        if len(parts) == 2 and parts == ["api", "users"]:
            with LOCK:
                data = load()
                try:
                    user = build_user(body)
                    valid_node_ids = {str(node.get("id")) for node in data.get("nodes", []) if node.get("id")}
                    if "managedNodeIds" in body or "managedNodes" in body:
                        given = body.get("managedNodeIds") if "managedNodeIds" in body else body.get("managedNodes")
                        user["managedNodes"] = normalize_node_ids(given, valid_node_ids)
                except ValueError as exc:
                    return self._send(400, {"error": str(exc)})
                if find_user(data, user["username"]):
                    return self._send(409, {"error": "用户名已存在"})
                data["users"].insert(0, user)
                try:
                    record, code = issue_auth_token(data, "invite", user)
                except Exception as exc:
                    data["users"].remove(user)
                    return self._send(500, {"error": "生成绑定令牌失败：%s" % exc})
                save(data)
                out = public_user(user)
                invite = {"code": code, "expiresAt": iso_from_epoch(record["expiresAt"]),
                          "expiresAtEpoch": record["expiresAt"], "ttlSec": INVITE_TOKEN_TTL}
            print("[users] 新建待绑定成员: %s role=%s" % (out["username"], out["role"]), flush=True)
            return self._send(201, {"user": out, "invite": invite})

        node_actor = None if self._service_ok() else self._user()
        with LOCK:
            data = load()
            # 新建（事件/公告/维护/节点）
            if len(parts) == 2 and parts[0] == "api" and parts[1] in COLLECTIONS:
                name = parts[1]
                if name == "nodes" and node_actor is not None and not node_scope_for(node_actor)[0]:
                    return self._send(403, {"error": "当前账号仅可管理被分配的节点，不能新增节点"})
                item = BUILDERS[name](body)
                data[name].insert(0, item)
                save(data)
                if name == "incidents" and not item.get("silent"):
                    threading.Thread(target=notify_incident, args=(item, "new"), daemon=True).start()
                return self._send(201, {name[:-1] if name.endswith("s") else name: item})

            # 事件：追加更新
            if len(parts) == 4 and parts[:2] == ["api", "incidents"] and parts[3] == "updates":
                incident = next((i for i in data["incidents"] if i.get("id") == parts[2]), None)
                if not incident:
                    return self._send(404, {"error": "not found"})
                status = body.get("status") if body.get("status") in STATUSES else ""
                update = {
                    "at": now_iso(), "status": status,
                    "text": text(body.get("text")), "textEn": text(body.get("textEn")),
                    "author": text(body.get("author"), 40),
                }
                if not update["text"]:
                    return self._send(400, {"error": "text required"})
                incident["updates"].append(update)
                if status:
                    incident["status"] = status
                    incident["resolvedAt"] = update["at"] if status == "resolved" else None
                save(data)
                return self._send(201, {"incident": incident})

        self._send(404, {"error": "not found"})

    # ---------------- PATCH ----------------

    def do_PATCH(self):
        parts = self._parts()
        # 先读掉请求体，否则鉴权失败时 body 会留在 keep-alive 连接里
        raw_body = self._read_body()
        level = self._level_for(parts)
        if not self._authorized(level):
            return self._deny(level)
        if len(parts) != 3 or parts[0] != "api" or parts[1] not in COLLECTIONS:
            return self._send(404, {"error": "not found"})
        body = raw_body
        if body is None:
            return self._send(400, {"error": "invalid json"})
        name = parts[1]
        revoke_uid = None
        node_actor = None if self._service_ok() else self._user()
        with LOCK:
            data = load()
            item = next((i for i in data[name] if i.get("id") == parts[2]), None)
            if not item:
                return self._send(404, {"error": "not found"})
            if name == "nodes" and node_actor is not None and not can_manage_node(node_actor, item.get("id")):
                return self._send(403, {"error": "无权管理该节点：仅可操作分配给当前账号的节点"})
            if name == "users":
                if "role" in body:
                    if body["role"] not in ROLES:
                        return self._send(400, {"error": "无效的角色"})
                    new_role = body["role"]
                else:
                    new_role = item.get("role") or "viewer"
                if "enabled" in body:
                    new_enabled = bool(body["enabled"])
                else:
                    new_enabled = item.get("enabled", True) is not False
                if "username" in body:
                    new_username, err = auth.validate_username(body["username"])
                    if err:
                        return self._send(400, {"error": err})
                    other = find_user(data, new_username)
                    if other and other is not item:
                        return self._send(409, {"error": "用户名已被使用"})
                    item["username"] = new_username
                was_admin = is_active_admin(item)
                if was_admin and (new_role != "admin" or not new_enabled):
                    others = [u for u in data["users"] if u is not item and is_active_admin(u)]
                    if not others:
                        return self._send(400, {"error": "必须保留至少一个启用的管理员"})
                if was_admin and new_role != "admin" and "managedNodes" not in item:
                    # 管理员降级后不继承“旧版全部节点”通配权限，默认无节点权限，除非同时显式分配。
                    item["managedNodes"] = []
                item["role"] = new_role
                if "enabled" in body:
                    item["enabled"] = new_enabled
                if "name" in body:
                    item["name"] = text(body["name"], 40)
                if "managedNodeIds" in body:
                    valid_node_ids = {str(node.get("id")) for node in data.get("nodes", []) if node.get("id")}
                    try:
                        item["managedNodes"] = normalize_node_ids(body.get("managedNodeIds"), valid_node_ids)
                    except ValueError as exc:
                        return self._send(400, {"error": str(exc)})
                if item.get("enabled", True) is False:
                    data["authTokens"] = [t for t in data.get("authTokens", []) if t.get("userId") != item["id"]]
                    revoke_uid = item["id"]
                save(data)
                out = public_user(item)
            else:
                apply_update(name, item, body)
                save(data)
                out = item
        if revoke_uid:
            drop_user_sessions(revoke_uid)
        return self._send(200, {name[:-1] if name.endswith("s") else name: out})

    # ---------------- DELETE ----------------

    def do_DELETE(self):
        parts = self._parts()
        raw_body = self._read_body()
        level = self._level_for(parts)
        if not self._authorized(level):
            return self._deny(level)
        if len(parts) != 3 or parts[0] != "api" or parts[1] not in COLLECTIONS:
            return self._send(404, {"error": "not found"})
        name = parts[1]
        gone_uid = None
        node_actor = None if self._service_ok() else self._user()
        with LOCK:
            data = load()
            removed = [i for i in data[name] if i.get("id") == parts[2]]
            if name == "nodes" and removed and node_actor is not None and not can_manage_node(node_actor, parts[2]):
                return self._send(403, {"error": "无权删除该节点：仅可操作分配给当前账号的节点"})
            if name == "users" and removed:
                target = removed[0]
                if is_active_admin(target) and not any(u is not target and is_active_admin(u) for u in data["users"]):
                    return self._send(400, {"error": "必须保留至少一个启用的管理员"})
                gone_uid = target.get("id")
                data["authTokens"] = [t for t in data.get("authTokens", []) if t.get("userId") != gone_uid]
            before = len(data[name])
            data[name] = [i for i in data[name] if i.get("id") != parts[2]]
            if name == "nodes":
                # 删除节点后同步收回所有非管理员显式分配，避免残留失效引用。
                for account in data.get("users", []):
                    if isinstance(account.get("managedNodes"), list) and parts[2] in account["managedNodes"]:
                        account["managedNodes"] = [nid for nid in account["managedNodes"] if nid != parts[2]]
            save(data)
            deleted = before - len(data[name])
        if gone_uid:
            drop_user_sessions(gone_uid)
        return self._send(200, {"deleted": deleted})

    def log_message(self, fmt, *args):
        print("[%s] %s" % (now_iso(), fmt % args), flush=True)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8099"))
    os.makedirs(os.path.dirname(DATA) or ".", exist_ok=True)
    print("status-api :%d data=%s token=%s version=%s" % (port, DATA, "set" if TOKEN else "MISSING", APP_VERSION), flush=True)
    try:
        if migrate_auth_schema():
            print("[auth] 已迁移到 v3 认证数据（令牌 App / TOTP；旧会话与服务器签发登录令牌已失效，账号需重新绑定 App）", flush=True)
    except Exception as exc:
        print("[auth] schema migration failed: %r" % (exc,), flush=True)
    if not TOKEN:
        print("[auth] 警告：ADMIN_TOKEN 未设置，令牌工具与管理接口将不可用", flush=True)
    # 后台自动保留 90 天记录；只有定时清理，不提供任何手动清理入口。
    print("[retention] 后台自动保留策略已启动：记录保留 %d 天，每 %d 小时自动清理；不提供手动清理入口" % (retention.RETENTION_DAYS, RETENTION_SWEEP_SEC // 3600), flush=True)
    threading.Thread(target=retention_worker, name="retention-worker", daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
