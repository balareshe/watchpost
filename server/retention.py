# -*- coding: utf-8 -*-
# Copyright (C) 2026 balareshe（摆烂人生） <https://github.com/balareshe/watchpost>.
# Licensed under the Watchpost Non-Commercial Source License 1.0 (see LICENSE).
"""Watchpost 自动记录保留策略：固定保留 90 天，超期由后台自动清理，无手动清理入口。

职责：
  * sync_daily_archive / read_daily_archive：从 Gatus 原始探测结果增量归档“端点 × 本地日”的可用率。
    Gatus 内置的 endpoint_uptimes 会在约 30 天后被它自己删除，因此独立归档到同库的
    watchpost_daily_uptime 表，供 collector 导出最近 90 天每日记录。
  * cleanup_gatus：删除 Gatus SQLite 中超过 90 天的原始探测结果/条件明细/状态事件/小时聚合；
    同时删除归档表中超过 90 天的每日记录。由 collector 每轮自动调用。
  * prune_old_incidents：删除 status-api 业务数据中“已恢复且恢复时间超过 90 天”的工单记录；
    未恢复事件（无论多久）不删，公告/维护/用户/设置/节点配置不属于记录，不删。

本模块只提供后台内部函数，不暴露任何 HTTP/UI 手动清理按钮或接口。
"""
import datetime as dt
import json
import os

RETENTION_DAYS = 90
ARCHIVE_TABLE = "watchpost_daily_uptime"
META_TABLE = "watchpost_retention_meta"
TZ = dt.timezone(dt.timedelta(hours=8))


def _now(now=None):
    if now is None:
        return dt.datetime.now(TZ)
    if now.tzinfo is None:
        return now.replace(tzinfo=TZ)
    return now.astimezone(TZ)


def _utc_prefix(moment):
    return moment.astimezone(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _parse_gatus_ts(raw):
    # 例："2026-12-31 11:14:04.2895587 +0000 UTC"（只取秒，足够按日归档）
    s = str(raw).strip().replace(" UTC", "").strip()
    if "." in s:
        head, tail = s.split(".", 1)
        # 去掉小数秒直到遇到空格时区
        space = tail.find(" ")
        s = head + (tail[space:] if space >= 0 else "")
    return dt.datetime.strptime(s, "%Y-%m-%d %H:%M:%S %z")


def _ensure_archive(con):
    con.execute(
        "CREATE TABLE IF NOT EXISTS %s ("
        "endpoint_name TEXT NOT NULL, day TEXT NOT NULL, up INTEGER NOT NULL DEFAULT 0, "
        "total INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(endpoint_name, day))" % ARCHIVE_TABLE
    )
    con.execute("CREATE TABLE IF NOT EXISTS %s (key TEXT PRIMARY KEY, value TEXT)" % META_TABLE)


def _meta_get(con, key):
    try:
        row = con.execute("SELECT value FROM %s WHERE key = ?" % META_TABLE, (key,)).fetchone()
    except Exception:
        return None
    if row is None:
        return None
    try:
        return row["value"]
    except (IndexError, KeyError, TypeError):
        return row[0]


def sync_daily_archive(con, names, now=None):
    """把原始 endpoint_results 增量汇总进 watchpost_daily_uptime（只归档，不删原始行）。

    首次运行完整回填库中仍在保留期内的结果；之后每次至少重算“本地昨天 00:00 至今”，
    并在长期停机后从上次同步时间补算。按自然日覆盖写入，不会重复累加。
    """
    now_local = _now(now)
    _ensure_archive(con)
    last_raw = _meta_get(con, "archive_last_sync")
    full = last_raw is None
    since = None
    if not full:
        try:
            last = dt.datetime.fromisoformat(last_raw)
            if last.tzinfo is None:
                last = last.replace(tzinfo=TZ)
            yesterday = dt.datetime.combine(now_local.date() - dt.timedelta(days=1), dt.time.min, tzinfo=TZ)
            since = min(last - dt.timedelta(hours=1), yesterday).astimezone(dt.timezone.utc)
        except (TypeError, ValueError):
            full = True
    cutoff_text = None if since is None else since.strftime("%Y-%m-%d %H:%M:%S")
    totals = {}
    for eid, name in names.items():
        if full:
            rows = con.execute("SELECT success, timestamp FROM endpoint_results WHERE endpoint_id = ?", (eid,))
        else:
            rows = con.execute(
                "SELECT success, timestamp FROM endpoint_results WHERE endpoint_id = ? AND timestamp >= ?",
                (eid, cutoff_text),
            )
        for ok, ts_raw in rows:
            try:
                day = _parse_gatus_ts(ts_raw).astimezone(TZ).strftime("%Y-%m-%d")
            except (TypeError, ValueError):
                continue
            bucket = totals.setdefault((name, day), [0, 0])
            bucket[0] += 1 if ok else 0
            bucket[1] += 1
    if full:
        # 首次接管时，Gatus 自带的 endpoint_uptimes 可能还留有比原始结果更早的历史
        # （原始结果旧配置只留约24h，而 uptime 约留30天）。对每个端点，早于原始结果
        # 最早那一天的日期用 uptime 聚合补种；重叠边界当天 uptime 更完整，也优先采用。
        # 之后增量归档只从原始结果覆盖最近日期，不再重复叠加。
        earliest_raw_day = {}
        for name, day in totals:
            if name not in earliest_raw_day or day < earliest_raw_day[name]:
                earliest_raw_day[name] = day
        legacy = {}
        for eid, name in names.items():
            for ts, total, up in con.execute(
                "SELECT hour_unix_timestamp, total_executions, successful_executions FROM endpoint_uptimes WHERE endpoint_id = ?", (eid,)
            ):
                day = dt.datetime.fromtimestamp(int(ts), TZ).strftime("%Y-%m-%d")
                bucket = legacy.setdefault((name, day), [0, 0])
                bucket[0] += int(up or 0)
                bucket[1] += int(total or 0)
        for (name, day), values in legacy.items():
            boundary = earliest_raw_day.get(name)
            if (name, day) not in totals or boundary is None or day <= boundary:
                totals[(name, day)] = values
    for (name, day), (up, total) in totals.items():
        con.execute(
            "INSERT INTO %s(endpoint_name, day, up, total) VALUES(?,?,?,?) "
            "ON CONFLICT(endpoint_name, day) DO UPDATE SET up = excluded.up, total = excluded.total" % ARCHIVE_TABLE,
            (name, day, up, total),
        )
    con.execute(
        "INSERT INTO %s(key, value) VALUES('archive_last_sync', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value" % META_TABLE,
        (now_local.isoformat(timespec="seconds"),),
    )
    con.commit()
    return {"rows": len(totals), "mode": "full" if full else "incremental"}


def read_daily_archive(con):
    """返回归档的 {days, dayEndpoints}（只读；表不存在时返回空结构）。"""
    days, day_endpoints = {}, {}
    try:
        rows = con.execute("SELECT endpoint_name, day, up, total FROM %s ORDER BY day, endpoint_name" % ARCHIVE_TABLE)
    except Exception:
        return days, day_endpoints
    for name, day, up, total in rows:
        up, total = int(up or 0), int(total or 0)
        bucket = days.setdefault(day, {"up": 0, "total": 0})
        bucket["up"] += up
        bucket["total"] += total
        day_endpoints.setdefault(day, {})[name] = {"up": up, "total": total}
    return days, day_endpoints


def cleanup_gatus(con, now=None):
    """自动清理超过 90 天的 Gatus 记录；返回删除行数。幂等，无副作用（只删超期记录）。"""
    now_local = _now(now)
    cutoff = now_local - dt.timedelta(days=RETENTION_DAYS)
    cutoff_text = _utc_prefix(cutoff)
    cutoff_epoch = int(cutoff.timestamp())
    cutoff_day = cutoff.date().isoformat()
    deleted = {"results": 0, "conditions": 0, "events": 0, "uptimes": 0, "daily": 0}
    endpoint_ids = [row[0] for row in con.execute("SELECT endpoint_id FROM endpoints")]
    for eid in endpoint_ids:
        cur = con.execute(
            "DELETE FROM endpoint_result_conditions WHERE endpoint_result_id IN "
            "(SELECT endpoint_result_id FROM endpoint_results WHERE endpoint_id = ? AND timestamp < ?)",
            (eid, cutoff_text),
        )
        deleted["conditions"] += max(0, cur.rowcount)
        cur = con.execute("DELETE FROM endpoint_results WHERE endpoint_id = ? AND timestamp < ?", (eid, cutoff_text))
        deleted["results"] += max(0, cur.rowcount)
        cur = con.execute("DELETE FROM endpoint_events WHERE endpoint_id = ? AND event_timestamp < ?", (eid, cutoff_text))
        deleted["events"] += max(0, cur.rowcount)
        cur = con.execute("DELETE FROM endpoint_uptimes WHERE endpoint_id = ? AND hour_unix_timestamp < ?", (eid, cutoff_epoch))
        deleted["uptimes"] += max(0, cur.rowcount)
    try:
        cur = con.execute("DELETE FROM %s WHERE day < ?" % ARCHIVE_TABLE, (cutoff_day,))
        deleted["daily"] += max(0, cur.rowcount)
    except Exception:
        pass  # 归档表尚未创建
    con.commit()
    return deleted


def prune_old_incidents(data, now=None):
    """原地删除已恢复且恢复时间早于 90 天前的工单记录，返回删除数量。未恢复工单永不自动删。"""
    now_local = _now(now)
    cutoff = now_local - dt.timedelta(days=RETENTION_DAYS)
    items = data.get("incidents")
    if not isinstance(items, list):
        return 0
    kept = []
    for inc in items:
        remove = False
        if isinstance(inc, dict) and inc.get("status") == "resolved":
            raw = inc.get("resolvedAt") or inc.get("updatedAt")
            if isinstance(raw, str):
                try:
                    stamp = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
                    if stamp.tzinfo is None:
                        stamp = stamp.replace(tzinfo=TZ)
                    remove = stamp < cutoff
                except ValueError:
                    remove = False
        if not remove:
            kept.append(inc)
    removed = len(items) - len(kept)
    if removed:
        data["incidents"] = kept
    return removed


# ---------------- 自定义节点每日记录（watcher 使用） ----------------

def load_custom_history(path):
    try:
        with open(path, encoding="utf-8") as fh:
            obj = json.load(fh)
        if isinstance(obj, dict) and isinstance(obj.get("nodes"), dict):
            return obj
    except (OSError, ValueError):
        pass
    return {"nodes": {}}


def record_custom_sample(history, node_id, timestamp, ok, now=None):
    """给自定义节点当日聚合加一次采样（原始采样仍只在 STATE_DIR/nodes.json 保留最近24h）。"""
    now_local = _now(now)
    day = dt.datetime.fromtimestamp(float(timestamp), TZ).strftime("%Y-%m-%d")
    node = history.setdefault("nodes", {}).setdefault(str(node_id), {})
    bucket = node.setdefault(day, {"up": 0, "total": 0})
    bucket["total"] += 1
    bucket["up"] += 1 if ok else 0


def prune_custom_history(history, now=None):
    """删除超过 90 个自然日的自定义节点每日记录（保留本地 cutoff 日及以后）。返回删除天数。"""
    now_local = _now(now)
    cutoff_day = (now_local - dt.timedelta(days=RETENTION_DAYS)).date().isoformat()
    removed = 0
    nodes = history.get("nodes") or {}
    for nid in list(nodes.keys()):
        days = nodes[nid]
        for day in list(days.keys()):
            if day < cutoff_day:
                del days[day]
                removed += 1
        if not days:
            del nodes[nid]
    return removed


def save_custom_history(path, history):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(history, fh, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)
