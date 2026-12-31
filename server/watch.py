#!/usr/bin/env python3
# Copyright (C) 2026 balareshe（摆烂人生） <https://github.com/balareshe/watchpost>. All rights reserved.
# Licensed under the Watchpost Non-Commercial Source License 1.0 (see LICENSE).
# 本项目禁止商业使用；分发须保留本声明与授权协议，并署名 Watchpost。
"""自动工单（按故障分类分级）+ 维护窗口抑制 + RSS 生成。

每 INTERVAL 秒执行一轮判定，规则集中在 health_rules.py（与 collector 共用）：

  1. 不可用 unavailable：连接/DNS/状态码等可用性条件失败。连续 FAIL_THRESHOLD 次后立即重试
     RETRY_TIMES 次，全部失败才开「严重 major」工单；持续达到 CRITICAL_MIN_SEC 自动升级为
     「重大 critical」并补发升级通知。连续 RECOVER_THRESHOLD 次成功（可用）后自动恢复。
  2. 降级 degraded：可连通、有 HTTP 响应，但硬性条件（响应时间上限/正文/证书等）未通过。
     连续 DEGRADED_THRESHOLD 次才开「严重 major」工单（不当作断服「重大」）；恢复口径同上。
     降级期间若进一步变为不可用，同一张工单升级为 outage，不重复开单。
  3. 慢响应 slow：满足全部 Gatus 条件但耗时达到软阈值，连续 SLOW_STREAK 次仅记 silent 的
     「一般 minor」记录，不发邮件；连续 RECOVER_THRESHOLD 次恢复正常速度后关闭。
     慢响应记录不会阻塞更高级别的不可用/降级工单；出现更高级别异常时旧慢记录自动关闭。
  4. 自定义节点同样参与可用性判定（一次失败即现场重试确认）；内置节点与自定义节点都支持慢响应。
  5. 维护窗口内不新开任何自动工单/慢记录；已有工单按实际恢复情况正常收敛。
  6. 创建非 silent 工单时 API 统一发通知；自动升级为 critical 时补发一次升级通知；自动恢复不重复发信。
"""
import datetime as dt
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from xml.sax.saxutils import escape

import health_rules as rules
import retention

GATUS = os.environ.get("GATUS_URL", "http://gatus:8080").rstrip("/")
API = os.environ.get("API_URL", "http://status-api:8099").rstrip("/")
TOKEN = (os.environ.get("ADMIN_TOKEN") or "").strip()
WEB = os.environ.get("WEB_DIR", "/web")
STATE_DIR = os.environ.get("STATE_DIR", "/state")
NODES_STATE = os.path.join(STATE_DIR, "nodes.json")
NODES_HISTORY = os.path.join(STATE_DIR, "nodes-history.json")
SITE = os.environ.get("SITE_URL", "https://status.example.com")
FAIL_THRESHOLD = int(os.environ.get("FAIL_THRESHOLD", "1"))
RECOVER_THRESHOLD = int(os.environ.get("RECOVER_THRESHOLD", "3"))
INTERVAL = int(os.environ.get("INTERVAL_SEC", "60"))
RETRY_TIMES = int(os.environ.get("RETRY_TIMES", "3"))
RETRY_GAP = float(os.environ.get("RETRY_GAP_SEC", "2"))
CONFIG_PATH = os.environ.get("GATUS_CONFIG", "/config/config.yaml")
SLOW_MS = int(os.environ.get("SLOW_MS", "800"))
SLOW_STREAK = int(os.environ.get("SLOW_STREAK", "3"))
DEGRADED_THRESHOLD = max(1, int(os.environ.get("DEGRADED_THRESHOLD", "2")))
CRITICAL_MIN_SEC = max(1, int(os.environ.get("CRITICAL_MIN_SEC", "90")))
TZ = dt.timezone(dt.timedelta(hours=8))

DEFAULT_TEMPLATES = {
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
}


def log(msg):
    print("[%s] %s" % (dt.datetime.now(TZ).strftime("%H:%M:%S"), msg), flush=True)


def http_json(url, method="GET", body=None, auth=False):
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if auth and TOKEN:
        headers["Authorization"] = "Bearer " + TOKEN
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=15) as resp:
        raw = resp.read()
    return json.loads(raw) if raw else {}


def trailing_run(results, want_success):
    """（兼容保留）从最新往回数连续成功/失败次数。新逻辑请用 health_rules。"""
    count = 0
    for item in reversed(results or []):
        ok = bool(item.get("success"))
        if ok == want_success:
            count += 1
        else:
            break
    return count


def active_window(maintenance):
    now = dt.datetime.now(TZ)
    for win in maintenance or []:
        try:
            start = dt.datetime.fromisoformat(win.get("startAt", ""))
            end = dt.datetime.fromisoformat(win.get("endAt", ""))
        except ValueError:
            continue
        if start.tzinfo is None:
            start = start.replace(tzinfo=TZ)
        if end.tzinfo is None:
            end = end.replace(tzinfo=TZ)
        if start <= now <= end:
            return win
    return None


def load_site_name():
    """RSS 里的站点名跟着「系统设置」走，读不到就用通用名。"""
    try:
        return (http_json(API + "/api/settings").get("siteName") or "").strip()
    except Exception:
        return ""


def write_feed(incidents, announcements, site_name=""):
    items = []

    for inc in (incidents or [])[:30]:
        title = inc.get("title", "服务异常")
        link = "%s/incident.html?id=%s" % (SITE, urllib.parse.quote(inc.get("id", "")))
        parts = []
        if inc.get("summary"):
            parts.append(inc["summary"])
        for upd in reversed(inc.get("updates") or []):
            parts.append("%s %s" % (upd.get("at", "")[11:16], upd.get("text", "")))
        desc = "\n".join(p for p in parts if p)
        items.append({
            "title": title,
            "link": link,
            "guid": inc.get("id", ""),
            "date": inc.get("startedAt") or inc.get("createdAt"),
            "desc": desc,
        })

    for ann in (announcements or [])[:20]:
        items.append({
            "title": "公告：" + ann.get("title", ""),
            "link": SITE + "/#announcements",
            "guid": ann.get("id", ""),
            "date": ann.get("createdAt"),
            "desc": ann.get("body", ""),
        })

    items.sort(key=lambda i: i["date"] or "", reverse=True)

    def rfc822(value):
        try:
            moment = dt.datetime.fromisoformat(value)
        except (TypeError, ValueError):
            moment = dt.datetime.now(TZ)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=TZ)
        return moment.astimezone(dt.timezone.utc).strftime("%a, %d %b %Y %H:%M:%S +0000")

    entries = "".join(
        "<item><title>%s</title><link>%s</link><guid isPermaLink=\"false\">%s</guid>"
        "<pubDate>%s</pubDate><description>%s</description></item>"
        % (escape(i["title"]), escape(i["link"]), escape(i["guid"]),
           rfc822(i["date"]), escape(i["desc"]))
        for i in items
    )

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0"><channel>'
        "<title>站点状态 · 事件与公告</title>"
        "<link>%s/</link><description>%s · 服务状态与公告</description>"
        "<language>zh-CN</language>%s</channel></rss>\n" % (SITE, escape(site_name or "站点状态"), entries)
    )
    target = os.path.join(WEB, "feed.xml")
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(xml)
    os.replace(tmp, target)


def load_probe_urls():
    """从 Gatus 配置里读 name -> url（API 里隐藏了 url）。"""
    mapping = {}
    try:
        with open(CONFIG_PATH, encoding="utf-8") as fh:
            current = None
            for raw in fh:
                line = raw.strip()
                if line.startswith("- name:"):
                    current = line.split(":", 1)[1].strip().strip('"').strip("'")
                elif line.startswith("url:") and current:
                    mapping[current] = line.split(":", 1)[1].strip().strip('"').strip("'")
                    current = None
    except OSError:
        pass
    return mapping


def probe(url):
    """返回 (ok, status, ms)。ok 表示 HTTP 200–399（可用），用于自定义节点与失败复核。"""
    started = time.time()
    code = 0
    ok = False
    try:
        req = urllib.request.Request(url, method="GET",
                                     headers={"User-Agent": "status-watcher/1.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            code = getattr(resp, "status", 0) or 0
        ok = 200 <= code < 400
    except urllib.error.HTTPError as exc:
        code = exc.code
        ok = 200 <= code < 300
    except Exception:
        ok = False
    return ok, code, int((time.time() - started) * 1000)


def confirm_failure(url):
    """连不上时立刻重试 N 次；任一次成功即视为波动。返回 (全部失败, 明细)。"""
    if not url:
        return True, []
    detail = []
    for i in range(RETRY_TIMES):
        ok, code, ms = probe(url)
        detail.append({"ok": ok, "code": code, "ms": ms})
        if ok:
            return False, detail
        if i < RETRY_TIMES - 1:
            time.sleep(RETRY_GAP)
    return True, detail


def load_state():
    try:
        with open(NODES_STATE, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(data):
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = NODES_STATE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.replace(tmp, NODES_STATE)


def sync_nodes(nodes=None):
    """探测自定义节点，维护 24h 采样，写出 /web/data/nodes.json。"""
    if nodes is None:
        try:
            nodes = http_json(API + "/api/nodes", auth=True).get("nodes", [])
        except Exception as exc:
            log("读取节点失败: %r" % (exc,))
            return

    state = load_state()
    history = retention.load_custom_history(NODES_HISTORY)
    now = time.time()

    for node in nodes:
        if node.get("builtin") or not node.get("enabled", True) or not node.get("url"):
            continue
        ok, code, ms = probe(node["url"])
        state.setdefault(node["id"], []).append([now, 1 if ok else 0, ms, code])
        retention.record_custom_sample(history, node["id"], now, ok)

    for key in list(state):
        state[key] = [s for s in state[key] if s[0] > now - 86400]

    save_state(state)
    # 原始采样只留最近 24h 供前台时间轴；另存按日聚合的 90 天记录，超期自动清理。
    try:
        retention.prune_custom_history(history, now=dt.datetime.fromtimestamp(now, TZ))
        retention.save_custom_history(NODES_HISTORY, history)
    except OSError as exc:
        log("保存自定义节点90天记录失败: %r" % (exc,))

    step = 86400 / 96
    out = {"generatedAt": dt.datetime.now(TZ).isoformat(timespec="seconds"), "nodes": []}
    for node in nodes:
        if node.get("builtin"):
            continue
        samples = state.get(node["id"], [])
        buckets = [None] * 96
        for ts, ok, ms, code in samples:
            idx = int((ts - (now - 86400)) // step)
            if idx < 0 or idx > 95:
                continue
            cell = buckets[idx] or {"ok": 0, "total": 0}
            cell["total"] += 1
            cell["ok"] += ok
            buckets[idx] = cell
        total = len(samples)
        ok_count = sum(1 for sm in samples if sm[1])
        latest = samples[-1] if samples else None
        out["nodes"].append({
            "id": node["id"],
            "name": node.get("name"),
            "order": node.get("order", 0),
            "ok": bool(latest and latest[1]),
            "status": latest[3] if latest else None,
            "ms": latest[2] if latest else None,
            "uptime": (ok_count / total) if total else None,
            "bars": buckets,
            # 最近 50 次逐次探测，供前台「详情」使用
            "recent": [[int(ts), ok, ms, code] for ts, ok, ms, code in samples[-50:]],
            # 90 天每日可用记录（自动清理超期项；前端当前仅使用最近24h的 bars）
            "daily": history.get("nodes", {}).get(str(node["id"]), {}),
        })

    target = os.path.join(WEB, "data", "nodes.json")
    os.makedirs(os.path.dirname(target), exist_ok=True)
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, target)


def slow_streak_from_results(results, threshold_ms):
    """（兼容保留）连续「成功但慢」次数；新逻辑用 health_rules.trailing_streak(..., SLOW)。"""
    return rules.trailing_streak(results, rules.SLOW, threshold_ms)


def is_slow_incident(inc):
    """慢响应用的稳定标识。kind 是新字段；老数据回退到「silent + 标题」判断。"""
    if inc.get("kind") == "slow":
        return True
    return bool(inc.get("silent")) and "响应变慢" in (inc.get("title") or "")


def incident_kind(inc):
    """归一化自动工单类别：slow / degraded / outage（旧数据无 kind 的自动工单按 outage）。"""
    if is_slow_incident(inc):
        return "slow"
    kind = inc.get("kind")
    return kind if kind in ("degraded", "outage") else "outage"


def is_auto_availability(inc):
    return bool(inc.get("auto")) and not is_slow_incident(inc)


def parse_when(value):
    if not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=TZ)
    return parsed.astimezone(TZ)


def incident_age_sec(inc, now=None):
    start = parse_when(inc.get("startedAt") or inc.get("createdAt"))
    if not start:
        return 0.0
    now = now or dt.datetime.now(TZ)
    return max(0.0, (now - start).total_seconds())


def fmt_hm(value):
    moment = parse_when(value)
    return moment.strftime("%H:%M") if moment else ""


def fmt_when(value):
    """把 ISO/Gatus 时间戳格式化成 2026-11-12 22:31。"""
    moment = parse_when(value)
    return moment.strftime("%Y-%m-%d %H:%M") if moment else ""


def fmt_epoch(ts):
    try:
        moment = dt.datetime.fromtimestamp(float(ts), TZ)
    except (TypeError, ValueError, OSError):
        return ""
    return moment.strftime("%Y-%m-%d %H:%M")


def load_site_settings():
    """模板与慢响应参数以「系统设置」为准，读取失败回落到内置默认值 / 环境变量。"""
    try:
        data = http_json(API + "/api/settings/full", auth=True)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def as_int(value, default, minimum=0):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if number >= minimum else default


def render_tpl(tpl, ctx):
    out = tpl or ""
    for key, value in ctx.items():
        out = out.replace("{" + key + "}", str(value))
    return out


def last_probe_info(results):
    """最近一次探测的耗时 / 状态码 / 条件结果。"""
    if not results:
        return None
    item = results[-1]
    return {
        "ms": int(rules.duration_ms(item)),
        "status": item.get("status"),
        "success": bool(item.get("success")),
        "errors": item.get("errors") or [],
        "conditions": item.get("conditionResults") or [],
        "timestamp": item.get("timestamp"),
    }


def failure_started_at(results):
    """当前连续异常段（任何非 success 结果）的起始时间戳。"""
    start = None
    for item in reversed(results or []):
        if item.get("success"):
            break
        start = item.get("timestamp")
    return start


def failure_detail_text(results, limit=3):
    if not results:
        return "未知"
    failed = rules.failed_conditions(results[-1])
    if not failed:
        return "服务条件未满足"
    cleaned = [" ".join(str(x).split())[:120] for x in failed[:limit]]
    return "、".join(cleaned)


def probe_status_text(probe):
    code = probe.get("status") if probe else None
    if not code:
        return "连接失败"
    if int(code) == 200:
        return "HTTP 200"
    return "HTTP %s" % code


def probe_cost_text(probe):
    return ("耗时 %d ms" % probe["ms"]) if (probe and probe["ms"] > 0) else "无响应"


def tick():
    now = dt.datetime.now(TZ)
    statuses = http_json(GATUS + "/api/v1/endpoints/statuses")
    incidents = http_json(API + "/api/incidents").get("incidents", [])
    maintenance = http_json(API + "/api/maintenance").get("maintenance", [])
    announcements = http_json(API + "/api/announcements").get("announcements", [])

    urls = load_probe_urls()
    window = active_window(maintenance)
    changed = False
    settings = load_site_settings()
    tpl = dict(DEFAULT_TEMPLATES)
    tpl.update(settings.get("templates") or {})
    slow_streak = as_int(settings.get("slowStreak"), SLOW_STREAK, minimum=1)
    slow_ms = as_int(settings.get("slowMs"), SLOW_MS, minimum=0)

    def open_avail_for(name):
        for inc in incidents:
            if inc.get("status") == "resolved":
                continue
            if name in (inc.get("affected") or []) and not is_slow_incident(inc):
                return inc
        return None

    def open_slow_for(name):
        for inc in incidents:
            if inc.get("status") == "resolved":
                continue
            if name in (inc.get("affected") or []) and is_slow_incident(inc):
                return inc
        return None

    def replace_local(updated):
        if not updated or not updated.get("id"):
            return
        for i, inc in enumerate(incidents):
            if inc.get("id") == updated.get("id"):
                incidents[i] = updated
                return
        incidents.insert(0, updated)

    def close_slow(name, reason):
        """更高级别异常出现时，关闭该组件仍打开的慢响应记录。"""
        nonlocal changed
        closed = 0
        for inc in list(incidents):
            if inc.get("status") == "resolved" or not is_slow_incident(inc):
                continue
            if name not in (inc.get("affected") or []):
                continue
            try:
                res = http_json(API + "/api/incidents/%s/updates" % inc["id"], "POST", {
                    "status": "resolved", "text": reason,
                    "textEn": "Closed automatically because a higher-severity condition was detected.",
                    "author": "自动监控",
                }, auth=True)
                replace_local(res.get("incident"))
                changed = True
                closed += 1
                log("慢响应记录自动关闭: %s（%s）" % (name, reason))
            except Exception as exc:
                log("关闭慢响应记录失败 %s: %r" % (name, exc))
        return closed

    def notify_escalation(updated):
        try:
            res = http_json(API + "/api/notify", "POST", {"incident": updated, "kind": "escalated"}, auth=True)
            log("升级通知: %s -> %s（sent=%s failed=%s skipped=%s）" % (
                updated.get("title", ""), updated.get("severity", ""),
                res.get("sent"), res.get("failed"), res.get("skipped")))
        except Exception as exc:
            log("升级通知发送失败: %r" % (exc,))

    # ============ 一、Gatus 内置端点：可用性 / 降级 / 自动恢复 ============
    for ep in statuses:
        name = ep.get("name")
        results = ep.get("results") or []
        if not results:
            continue
        threshold_ms = slow_ms
        outage_streak = rules.trailing_streak(results, rules.UNAVAILABLE, threshold_ms)
        degraded_streak = rules.trailing_streak(results, rules.DEGRADED, threshold_ms)
        ok_streak = rules.availability_success_streak(results)
        open_inc = open_avail_for(name)

        # ---- 自动恢复：连续 RECOVER_THRESHOLD 次探测成功（可用） ----
        if open_inc and open_inc.get("auto") and ok_streak >= RECOVER_THRESHOLD:
            affected = open_inc.get("affected") or []
            recovered_all = True
            for other in affected:
                if other == name:
                    other_ok = ok_streak
                else:
                    other_ep = next((e for e in statuses if e.get("name") == other), None)
                    other_ok = rules.availability_success_streak(other_ep.get("results") or []) if other_ep else 0
                if other_ok < RECOVER_THRESHOLD:
                    recovered_all = False
                    break
            if recovered_all:
                try:
                    res = http_json(API + "/api/incidents/%s/updates" % open_inc["id"], "POST", {
                        "status": "resolved",
                        "text": "监控确认服务已连续 %d 次探测成功，自动标记恢复。" % ok_streak,
                        "textEn": "Service recovered after %d consecutive successful checks." % ok_streak,
                        "author": "自动监控",
                    }, auth=True)
                    replace_local(res.get("incident"))
                    log("自动恢复: %s（%s，类别=%s）" % ("、".join(affected), open_inc["id"], incident_kind(open_inc)))
                    changed = True
                    open_inc = None
                except Exception as exc:
                    log("恢复失败: %s" % exc)

        # ---- 不可用：连续失败达到阈值 → 现场重试确认 → 开单 / 升级 ----
        created_or_upgraded = False
        if outage_streak >= FAIL_THRESHOLD and not window:
            is_degraded_ticket = bool(open_inc and open_inc.get("auto") and incident_kind(open_inc) == "degraded")
            if open_inc is None or is_degraded_ticket:
                confirmed, _detail = confirm_failure(urls.get(name))
                if not confirmed:
                    log("重试成功，忽略本次不可用波动: %s（连续失败 %d 次）" % (name, outage_streak))
                else:
                    probe = last_probe_info(results)
                    started_raw = failure_started_at(results)
                    started_dt = parse_when(started_raw)
                    started_iso = started_dt.isoformat(timespec="seconds") if started_dt else now.isoformat(timespec="seconds")
                    age = max(0.0, (dt.datetime.now(TZ) - started_dt).total_seconds()) if started_dt else 0.0
                    severe = rules.outage_severity(age, CRITICAL_MIN_SEC)
                    ctx_down = {
                        "name": name, "time": fmt_hm(started_iso) or now.strftime("%H:%M"),
                        "startedAt": fmt_when(started_iso) or now.strftime("%Y-%m-%d %H:%M"),
                        "fails": outage_streak, "retries": RETRY_TIMES,
                        "status": probe_status_text(probe), "cost": probe_cost_text(probe),
                        "components": name,
                    }
                    if open_inc is None:
                        close_slow(name, "服务已不可用，本条慢响应记录自动关闭。")
                        try:
                            created = http_json(API + "/api/incidents", "POST", {
                                "title": render_tpl(tpl["downTitle"], ctx_down),
                                "titleEn": "%s Unavailable" % name,
                                "severity": severe, "status": "investigating", "affected": [name],
                                "owner": "自动监控", "auto": True, "kind": "outage",
                                "startedAt": started_iso,
                                "summary": render_tpl(tpl["downSummary"], ctx_down),
                                "summaryEn": "%s has been unreachable%s (%d failed checks, %d retries)."
                                             % (name, (" since " + started_iso) if started_iso else "", outage_streak, RETRY_TIMES),
                                "firstUpdate": render_tpl(tpl["downUpdate"], ctx_down),
                            }, auth=True)
                            incidents_item = created.get("incident")
                            replace_local(incidents_item)
                            open_inc = incidents_item
                            log("自动开单[不可用/%s]: %s（连续失败 %d 次，已持续 %ds）" % (severe, name, outage_streak, int(age)))
                            changed = True
                            created_or_upgraded = True
                        except Exception as exc:
                            log("开单失败 %s: %r" % (name, exc))
                    else:
                        # 同一张工单：degraded → outage 升级，不重复开单
                        target_sev = severe
                        previous_severity = open_inc.get("severity")
                        try:
                            res = http_json(API + "/api/incidents/%s" % open_inc["id"], "PATCH", {
                                "kind": "outage", "severity": target_sev,
                                "title": render_tpl(tpl["downTitle"], ctx_down),
                                "titleEn": "%s Unavailable" % name,
                            }, auth=True)
                            updated = res.get("incident")
                            if updated:
                                res2 = http_json(API + "/api/incidents/%s/updates" % open_inc["id"], "POST", {
                                    "status": updated.get("status") or "investigating",
                                    "text": "监控确认服务已从降级变为不可用，已按不可用故障继续跟踪。最近一次探测：%s，%s。" % (ctx_down["status"], ctx_down["cost"]),
                                    "textEn": "Service became unavailable; the existing ticket was upgraded to an outage.",
                                    "author": "自动监控",
                                }, auth=True)
                                updated = res2.get("incident") or updated
                            replace_local(updated)
                            open_inc = updated
                            log("工单升级[降级→不可用/%s]: %s" % (target_sev, name))
                            changed = True
                            created_or_upgraded = True
                            # 若异常段已经持续到重大门槛，降级→不可用时直接升为 critical，补发一次升级通知
                            if updated and updated.get("severity") == "critical" and previous_severity != "critical":
                                notify_escalation(updated)
                        except Exception as exc:
                            log("工单升级失败 %s: %r" % (name, exc))

        # ---- 降级：可连通但硬条件连续失败，独立开「严重」工单 ----
        if degraded_streak >= DEGRADED_THRESHOLD and not window and open_avail_for(name) is None:
            probe = last_probe_info(results)
            started_raw = failure_started_at(results)
            started_dt = parse_when(started_raw)
            started_iso = started_dt.isoformat(timespec="seconds") if started_dt else now.isoformat(timespec="seconds")
            ctx_deg = {
                "name": name, "time": fmt_hm(started_iso) or now.strftime("%H:%M"),
                "startedAt": fmt_when(started_iso) or now.strftime("%Y-%m-%d %H:%M"),
                "streak": degraded_streak, "conditions": failure_detail_text(results),
                "status": probe_status_text(probe), "cost": probe_cost_text(probe),
                "components": name,
            }
            close_slow(name, "服务已降级为严重异常，本条慢响应记录自动关闭。")
            try:
                created = http_json(API + "/api/incidents", "POST", {
                    "title": render_tpl(tpl["degradedTitle"], ctx_deg),
                    "titleEn": "%s Degraded" % name,
                    "severity": "major", "status": "investigating", "affected": [name],
                    "owner": "自动监控", "auto": True, "kind": "degraded",
                    "startedAt": started_iso,
                    "summary": render_tpl(tpl["degradedSummary"], ctx_deg),
                    "summaryEn": "%s is reachable but failed non-availability conditions %d times in a row: %s."
                                 % (name, degraded_streak, ctx_deg["conditions"]),
                    "firstUpdate": render_tpl(tpl["degradedUpdate"], ctx_deg),
                }, auth=True)
                replace_local(created.get("incident"))
                log("自动开单[降级/严重]: %s（连续 %d 次，未通过：%s）" % (name, degraded_streak, ctx_deg["conditions"]))
                changed = True
            except Exception as exc:
                log("降级开单失败 %s: %r" % (name, exc))
        if created_or_upgraded and changed:
            # 让后续端点/阶段看到最新待处理工单，避免本 tick 重复开单或慢记录
            try:
                incidents = http_json(API + "/api/incidents").get("incidents", incidents)
            except Exception:
                pass

    # ============ 二、自定义节点：采样已由 sync_nodes 写入本地状态 ============
    try:
        nodes_cfg = http_json(API + "/api/nodes", auth=True).get("nodes", [])
    except Exception as exc:
        log("读取节点失败: %r" % (exc,))
        nodes_cfg = []
    try:
        sync_nodes(nodes_cfg)
    except Exception as exc:
        log("自定义节点同步失败: %r" % (exc,))
    local_state = load_state()

    for node in nodes_cfg:
        if node.get("builtin") or not node.get("enabled", True) or not node.get("url"):
            continue
        name = node.get("name")
        samples = local_state.get(node.get("id"), [])
        if not samples:
            continue
        down_streak = 0
        for sm in reversed(samples):
            if sm[1]:
                break
            down_streak += 1
        ok_streak = 0
        for sm in reversed(samples):
            if not sm[1]:
                break
            ok_streak += 1
        open_inc = open_avail_for(name)

        if open_inc and open_inc.get("auto") and ok_streak >= RECOVER_THRESHOLD:
            try:
                res = http_json(API + "/api/incidents/%s/updates" % open_inc["id"], "POST", {
                    "status": "resolved",
                    "text": "监控确认服务已连续 %d 次探测成功，自动标记恢复。" % ok_streak,
                    "textEn": "Service recovered after %d consecutive successful checks." % ok_streak,
                    "author": "自动监控",
                }, auth=True)
                replace_local(res.get("incident"))
                log("自动恢复[自定义节点]: %s（%s）" % (name, open_inc["id"]))
                changed = True
                open_inc = None
            except Exception as exc:
                log("自定义节点恢复失败 %s: %r" % (name, exc))

        if down_streak >= FAIL_THRESHOLD and not window and open_inc is None:
            confirmed, _detail = confirm_failure(node.get("url"))
            if not confirmed:
                log("重试成功，忽略本次自定义节点不可用波动: %s" % name)
            else:
                fail_samples = samples[-down_streak:]
                started_epoch = fail_samples[0][0]
                started_iso = dt.datetime.fromtimestamp(float(started_epoch), TZ).isoformat(timespec="seconds")
                age = max(0.0, time.time() - float(started_epoch))
                severe = rules.outage_severity(age, CRITICAL_MIN_SEC)
                last = samples[-1]
                probe = {"ms": last[2] or 0, "status": last[3] or 0}
                ctx_down = {
                    "name": name, "time": fmt_hm(started_iso), "startedAt": fmt_when(started_iso),
                    "fails": down_streak, "retries": RETRY_TIMES,
                    "status": probe_status_text(probe), "cost": probe_cost_text(probe),
                    "components": name,
                }
                close_slow(name, "服务已不可用，本条慢响应记录自动关闭。")
                try:
                    created = http_json(API + "/api/incidents", "POST", {
                        "title": render_tpl(tpl["downTitle"], ctx_down),
                        "titleEn": "%s Unavailable" % name,
                        "severity": severe, "status": "investigating", "affected": [name],
                        "owner": "自动监控", "auto": True, "kind": "outage", "startedAt": started_iso,
                        "summary": render_tpl(tpl["downSummary"], ctx_down),
                        "summaryEn": "%s has been unreachable since %s (%d failed checks, %d retries)."
                                     % (name, started_iso, down_streak, RETRY_TIMES),
                        "firstUpdate": render_tpl(tpl["downUpdate"], ctx_down),
                    }, auth=True)
                    replace_local(created.get("incident"))
                    log("自动开单[自定义节点不可用/%s]: %s（连续 %d 次，已持续 %ds）" % (severe, name, down_streak, int(age)))
                    changed = True
                    incidents = http_json(API + "/api/incidents").get("incidents", incidents)
                except Exception as exc:
                    log("自定义节点开单失败 %s: %r" % (name, exc))

    # ============ 三、不可用持续达到门槛：major → critical 自动升级并补发通知 ============
    for inc in list(incidents):
        if inc.get("status") == "resolved" or not is_auto_availability(inc):
            continue
        if incident_kind(inc) != "outage" or inc.get("severity") != "major":
            continue
        age = incident_age_sec(inc, now)
        if age < CRITICAL_MIN_SEC:
            continue
        try:
            res = http_json(API + "/api/incidents/%s" % inc["id"], "PATCH", {"severity": "critical"}, auth=True)
            updated = res.get("incident")
            if updated:
                mins = max(1, int(age // 60))
                res2 = http_json(API + "/api/incidents/%s/updates" % inc["id"], "POST", {
                    "status": updated.get("status") or "investigating",
                    "text": "不可用状态已持续约 %d 分钟，达到 %d 秒门槛，自动从「严重」升级为「重大」。" % (mins, CRITICAL_MIN_SEC),
                    "textEn": "Unavailability persisted for about %d minutes; severity escalated to critical." % mins,
                    "author": "自动监控",
                }, auth=True)
                updated = res2.get("incident") or updated
                replace_local(updated)
                log("自动升级[严重→重大]: %s（持续 %ds ≥ %ds）" % (updated.get("title", ""), int(age), CRITICAL_MIN_SEC))
                changed = True
                notify_escalation(updated)
        except Exception as exc:
            log("自动升级失败 %s: %r" % (inc.get("id"), exc))

    if changed:
        try:
            incidents = http_json(API + "/api/incidents").get("incidents", incidents)
        except Exception:
            pass

    try:
        write_feed(incidents, announcements, load_site_name())
    except OSError as exc:
        log("RSS 写入失败: %s" % exc)

    # ============ 四、慢响应（仅成功但慢；低于可用性异常优先级） ============
    thresholds = {}
    for n in nodes_cfg:
        if not n.get("builtin") and isinstance(n.get("slowMs"), (int, float)) and n["slowMs"] > 0:
            thresholds[n.get("name")] = n["slowMs"]

    def threshold_for(name):
        return thresholds.get(name, slow_ms)

    slow_candidates = []
    for ep in statuses:
        name = ep.get("name")
        results_ep = ep.get("results") or []
        threshold = threshold_for(name)
        last_ms = int(rules.duration_ms(results_ep[-1])) if results_ep else 0
        s_streak = rules.trailing_streak(results_ep, rules.SLOW, threshold) if threshold else 0
        n_streak = rules.normal_speed_streak(results_ep, threshold) if threshold else 0
        slow_started = None
        if s_streak and len(results_ep) >= s_streak:
            slow_started = results_ep[-s_streak].get("timestamp")
        slow_candidates.append((name, s_streak, n_streak, last_ms, slow_started or now.isoformat(timespec="seconds")))
    for node in nodes_cfg:
        if node.get("builtin"):
            continue
        name = node.get("name")
        samples = local_state.get(node.get("id"), [])
        threshold = threshold_for(name)
        s_streak = 0
        for ts, ok, ms, code in reversed(samples):
            if not ok or not threshold or (ms or 0) < threshold:
                break
            s_streak += 1
        n_streak = 0
        for ts, ok, ms, code in reversed(samples):
            if not ok or not threshold or (ms or 0) >= threshold:
                break
            n_streak += 1
        last_ms = samples[-1][2] if samples else 0
        slow_started = dt.datetime.fromtimestamp(float(samples[-s_streak][0]), TZ).isoformat(timespec="seconds") if s_streak else now.isoformat(timespec="seconds")
        slow_candidates.append((name, s_streak, n_streak, last_ms, slow_started))

    for name, streak, normal_streak_count, last_ms, started_iso in slow_candidates:
        threshold = threshold_for(name)
        if not threshold:  # 阈值 0 = 关闭慢响应判定
            continue
        open_slow = open_slow_for(name)
        open_avail = open_avail_for(name)
        if open_avail is not None:
            if open_slow is not None:
                close_slow(name, "已有更高级别的异常工单，本条慢响应记录自动关闭。")
            continue
        ctx_slow = {
            "name": name, "time": fmt_hm(started_iso) or now.strftime("%H:%M"),
            "startedAt": fmt_when(started_iso) or now.strftime("%Y-%m-%d %H:%M"),
            "streak": streak, "threshold": threshold, "lastMs": last_ms, "components": name,
        }
        if streak >= slow_streak and open_slow is None and not window:
            try:
                created = http_json(API + "/api/incidents", "POST", {
                    "title": render_tpl(tpl["slowTitle"], ctx_slow),
                    "titleEn": "%s Slow Response" % name,
                    "severity": "minor", "status": "investigating", "affected": [name],
                    "owner": "自动监控", "auto": True, "silent": True, "kind": "slow",
                    "startedAt": started_iso,
                    "summary": render_tpl(tpl["slowSummary"], ctx_slow),
                    "summaryEn": "%s latency exceeded %d ms for %d consecutive checks (latest %d ms)."
                                 % (name, threshold, streak, last_ms),
                    "firstUpdate": render_tpl(tpl["slowUpdate"], ctx_slow),
                }, auth=True)
                replace_local(created.get("incident"))
                log("慢响应记录: %s（连续 %d 次 ≥ %d ms）" % (name, streak, threshold))
            except Exception as exc:
                log("慢响应记录失败 %s: %r" % (name, exc))
        elif open_slow is not None and normal_streak_count >= RECOVER_THRESHOLD:
            try:
                res = http_json(API + "/api/incidents/%s/updates" % open_slow["id"], "POST", {
                    "status": "resolved",
                    "text": "延迟已恢复正常，连续 %d 次探测低于 %d ms，自动关闭本条记录。" % (normal_streak_count, threshold),
                    "textEn": "Latency returned to normal for %d consecutive checks." % normal_streak_count,
                    "author": "自动监控",
                }, auth=True)
                replace_local(res.get("incident"))
                log("慢响应恢复: %s（连续 %d 次正常）" % (name, normal_streak_count))
            except Exception as exc:
                log("慢响应恢复失败 %s: %r" % (name, exc))

    if window:
        log("维护窗口进行中：%s（不新开自动工单/慢记录）" % window.get("title"))


def main():
    log("watcher 启动：失败阈值=%d 降级阈值=%d 恢复阈值=%d 重大门槛=%ds 间隔=%ds" % (
        FAIL_THRESHOLD, DEGRADED_THRESHOLD, RECOVER_THRESHOLD, CRITICAL_MIN_SEC, INTERVAL))
    while True:
        try:
            tick()
        except Exception as exc:  # 单轮失败不影响下一轮
            log("本轮异常: %r" % (exc,))
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
