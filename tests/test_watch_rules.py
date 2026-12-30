# -*- coding: utf-8 -*-
"""watcher 判定状态机测试：用内存假后端 + 假 Gatus 状态驱动真实的 watch.tick()。"""
import copy
import datetime as dt
import importlib.util
import os
import sys
import time
import unittest
import urllib.parse

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "server"))

spec = importlib.util.spec_from_file_location("watchpost_watch", os.path.join(ROOT, "server", "watch.py"))
watch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(watch)

TZ = watch.TZ


def now_dt():
    return dt.datetime.now(TZ)


def iso_ago(seconds):
    return (now_dt() - dt.timedelta(seconds=seconds)).isoformat(timespec="seconds")


def gatus_result(success=True, ms=50, status=200, ago=0, degraded=False, unavailable=False, body_fail=False):
    conditions = [
        {"condition": "[STATUS] %s == 200" % ("(200)" if status == 200 else "(%s)" % status), "success": status == 200},
        {"condition": "[RESPONSE_TIME] (%.0f) < 2000" % ms, "success": ms < 2000},
    ]
    if body_fail:
        conditions.append({"condition": "[BODY] == ok", "success": False})
    if degraded:
        # 可连通、有 HTTP 200，仅硬延迟超限
        conditions = [
            {"condition": "[STATUS] == 200", "success": True},
            {"condition": "[RESPONSE_TIME] (%.0f) < 2000" % max(ms, 2500), "success": False},
        ]
        success, status, ms = False, 200, max(ms, 2500)
    if unavailable:
        success, status, ms = False, 0, 0
        conditions = [
            {"condition": "[STATUS] (0) == 200", "success": False},
            {"condition": "[RESPONSE_TIME] < 2000", "success": True},
        ]
    return {
        "success": success, "status": status, "duration": int(ms * 1e6),
        "timestamp": iso_ago(ago), "conditionResults": conditions,
    }


class FakeBackend:
    def __init__(self):
        self.statuses = []
        self.incidents = []
        self.nodes = []
        self.maintenance = []
        self.settings = {"siteName": "测试站点", "slowMs": 800, "slowStreak": 3, "templates": {}}
        self.local_state = {}
        self.confirm_result = True
        self.confirm_calls = []
        self.created_alerts = []   # API 在创建非 silent 事件时会发起的"新事件通知"
        self.notifications = []    # watcher 显式调 /api/notify（升级）
        self.counter = 0

    def endpoint(self, name, results):
        return {"name": name, "group": "测试", "key": name, "results": results}

    def handle(self, url, method="GET", body=None, auth=False):
        path = urllib.parse.urlparse(url).path
        body = copy.deepcopy(body) if body is not None else None
        if path == "/api/v1/endpoints/statuses":
            return copy.deepcopy(self.statuses)
        if path == "/api/incidents" and method == "GET":
            return {"incidents": copy.deepcopy(self.incidents)}
        if path == "/api/incidents" and method == "POST":
            self.counter += 1
            stamp = now_dt().isoformat(timespec="seconds")
            item = {
                "id": "inc-%d" % self.counter, "status": body.get("status", "investigating"),
                "severity": body.get("severity", "minor"), "kind": body.get("kind", ""),
                "auto": bool(body.get("auto")), "silent": bool(body.get("silent")),
                "title": body.get("title", ""), "titleEn": body.get("titleEn", ""),
                "affected": body.get("affected", []), "owner": body.get("owner", ""),
                "summary": body.get("summary", ""), "startedAt": body.get("startedAt") or stamp,
                "resolvedAt": None, "createdAt": stamp, "updates": [],
            }
            if body.get("firstUpdate"):
                item["updates"].append({"at": stamp, "status": item["status"], "text": body["firstUpdate"], "author": item["owner"]})
            self.incidents.insert(0, item)
            if not item["silent"]:
                self.created_alerts.append(copy.deepcopy(item))
            return {"incident": copy.deepcopy(item)}
        if path.startswith("/api/incidents/") and path.endswith("/updates") and method == "POST":
            inc_id = path.split("/")[3]
            inc = next(i for i in self.incidents if i["id"] == inc_id)
            stamp = now_dt().isoformat(timespec="seconds")
            inc["updates"].append({"at": stamp, "status": body.get("status", ""), "text": body.get("text", ""), "textEn": body.get("textEn", ""), "author": body.get("author", "")})
            if body.get("status"):
                inc["status"] = body["status"]
                inc["resolvedAt"] = stamp if body["status"] == "resolved" else None
            return {"incident": copy.deepcopy(inc)}
        if path.startswith("/api/incidents/") and method == "PATCH":
            inc_id = path.split("/")[3]
            inc = next(i for i in self.incidents if i["id"] == inc_id)
            for key in ("severity", "kind", "title", "titleEn", "status", "summary", "owner"):
                if key in body:
                    inc[key] = body[key]
            if inc.get("status") == "resolved" and not inc.get("resolvedAt"):
                inc["resolvedAt"] = now_dt().isoformat(timespec="seconds")
            return {"incident": copy.deepcopy(inc)}
        if path == "/api/notify" and method == "POST":
            self.notifications.append(copy.deepcopy(body))
            return {"sent": 1, "failed": 0, "skipped": 0}
        if path == "/api/settings/full":
            return copy.deepcopy(self.settings)
        if path == "/api/settings":
            return {"siteName": self.settings["siteName"]}
        if path == "/api/announcements":
            return {"announcements": []}
        if path == "/api/maintenance":
            return {"maintenance": copy.deepcopy(self.maintenance)}
        if path == "/api/nodes":
            return {"nodes": copy.deepcopy(self.nodes)}
        raise AssertionError("unexpected request %s %s" % (method, path))


class WatcherRulesTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeBackend()
        self._orig = {name: getattr(watch, name) for name in (
            "http_json", "confirm_failure", "load_probe_urls", "sync_nodes", "write_feed", "load_site_name", "load_state")}
        watch.http_json = self.fake.handle
        def fake_confirm(url):
            self.fake.confirm_calls.append(url)
            return self.fake.confirm_result, []
        watch.confirm_failure = fake_confirm
        watch.load_probe_urls = lambda: {ep["name"]: "http://probe.invalid/" + ep["name"] for ep in self.fake.statuses}
        watch.sync_nodes = lambda nodes=None: None
        watch.write_feed = lambda *a, **k: None
        watch.load_site_name = lambda: "测试站点"
        watch.load_state = lambda: self.fake.local_state
        watch.FAIL_THRESHOLD = 1
        watch.RECOVER_THRESHOLD = 3
        watch.RETRY_TIMES = 3
        watch.SLOW_MS = 800
        watch.SLOW_STREAK = 3
        watch.DEGRADED_THRESHOLD = 2
        watch.CRITICAL_MIN_SEC = 90

    def tearDown(self):
        for name, value in self._orig.items():
            setattr(watch, name, value)

    def tick_with(self, results, name="主站"):
        self.fake.statuses = [self.fake.endpoint(name, results)]
        watch.tick()
        return [i for i in self.fake.incidents if i["affected"] == [name]]

    def test_healthy_no_ticket(self):
        incs = self.tick_with([gatus_result(ago=60), gatus_result(ago=30), gatus_result(ago=0)])
        self.assertEqual(incs, [])
        self.assertEqual(self.fake.confirm_calls, [])

    def test_short_outage_opens_major_then_escalates_and_recovers(self):
        incs = self.tick_with([gatus_result(ago=15), gatus_result(unavailable=True, ago=0)])
        self.assertEqual(len(incs), 1)
        inc = incs[0]
        self.assertEqual((inc["kind"], inc["severity"], inc["status"]), ("outage", "major", "investigating"))
        self.assertEqual(len(self.fake.created_alerts), 1)
        self.assertEqual(len(self.fake.notifications), 0)
        # 持续超过门槛：同一张工单升 critical，补发一次升级通知
        self.fake.incidents[0]["startedAt"] = iso_ago(95)
        watch.tick()
        self.assertEqual(len(self.fake.incidents), 1)
        inc = self.fake.incidents[0]
        self.assertEqual((inc["kind"], inc["severity"]), ("outage", "critical"))
        self.assertEqual(len(self.fake.notifications), 1)
        self.assertEqual(self.fake.notifications[0]["kind"], "escalated")
        self.assertEqual(self.fake.notifications[0]["incident"]["severity"], "critical")
        self.assertTrue(any("自动从「严重」升级为「重大」" in u["text"] for u in inc["updates"]))
        # 再次 tick 不重复升级/通知
        watch.tick()
        self.assertEqual(len(self.fake.notifications), 1)
        # 连续 3 次成功才恢复（1 次/2 次不够）
        self.fake.statuses = [self.fake.endpoint("主站", [gatus_result(ago=60), gatus_result(unavailable=True, ago=20), gatus_result(ago=10), gatus_result(ago=0)])]
        watch.tick()
        self.assertEqual(self.fake.incidents[0]["status"], "investigating")
        self.fake.statuses = [self.fake.endpoint("主站", [gatus_result(unavailable=True, ago=40), gatus_result(ago=20), gatus_result(ago=10), gatus_result(ago=0)])]
        watch.tick()
        self.assertEqual(self.fake.incidents[0]["status"], "resolved")
        self.assertEqual(len(self.fake.notifications), 1)  # 恢复不新增通知（创建/升级口径保持唯一）

    def test_outage_already_old_is_created_as_critical_without_duplicate_escalation(self):
        incs = self.tick_with([gatus_result(ago=130), gatus_result(unavailable=True, ago=100), gatus_result(unavailable=True, ago=0)])
        self.assertEqual(len(incs), 1)
        self.assertEqual((incs[0]["kind"], incs[0]["severity"]), ("outage", "critical"))
        self.assertEqual(len(self.fake.created_alerts), 1)
        self.assertEqual(len(self.fake.notifications), 0)

    def test_confirmation_success_ignores_blip(self):
        self.fake.confirm_result = False
        incs = self.tick_with([gatus_result(unavailable=True, ago=0)])
        self.assertEqual(incs, [])
        self.assertEqual(len(self.fake.confirm_calls), 1)
        self.assertEqual(self.fake.created_alerts, [])

    def test_degraded_requires_streak_then_major_ticket(self):
        incs = self.tick_with([gatus_result(ago=60), gatus_result(degraded=True, ago=0)])
        self.assertEqual(incs, [])
        incs = self.tick_with([gatus_result(degraded=True, ago=60), gatus_result(degraded=True, ago=30), gatus_result(degraded=True, ago=0)])
        self.assertEqual(len(incs), 1)
        inc = incs[0]
        self.assertEqual((inc["kind"], inc["severity"], inc["auto"], inc["silent"]), ("degraded", "major", True, False))
        self.assertIn("可连通", inc["summary"])
        self.assertEqual(len(self.fake.created_alerts), 1)
        self.assertEqual(self.fake.confirm_calls, [])  # 降级不走断服重试，避免把可达误判为波动忽略
        # 恢复：连续 3 次成功
        self.fake.statuses = [self.fake.endpoint("主站", [gatus_result(degraded=True, ago=60), gatus_result(ago=20), gatus_result(ago=10), gatus_result(ago=0)])]
        watch.tick()
        self.assertEqual(self.fake.incidents[0]["status"], "resolved")

    def test_degraded_never_upgrades_to_critical_by_duration(self):
        incs = self.tick_with([gatus_result(degraded=True, ago=300), gatus_result(degraded=True, ago=200), gatus_result(degraded=True, ago=100)])
        self.assertEqual(len(incs), 1)
        self.assertEqual(incs[0]["severity"], "major")
        self.fake.incidents[0]["startedAt"] = iso_ago(7200)
        watch.tick()
        self.assertEqual(self.fake.incidents[0]["severity"], "major")
        self.assertEqual(self.fake.notifications, [])

    def test_degraded_upgrades_same_ticket_when_unavailable(self):
        incs = self.tick_with([gatus_result(degraded=True, ago=20), gatus_result(degraded=True, ago=10)])
        self.assertEqual(len(incs), 1)
        original_id = incs[0]["id"]
        # 再连续一次不可用：同一张工单降级→不可用，不新建
        incs = self.tick_with([gatus_result(degraded=True, ago=20), gatus_result(degraded=True, ago=10), gatus_result(unavailable=True, ago=0)])
        self.assertEqual(len(incs), 1)
        inc = incs[0]
        self.assertEqual(inc["id"], original_id)
        self.assertEqual((inc["kind"], inc["severity"], inc["status"]), ("outage", "major", "investigating"))
        self.assertIn("无法访问", inc["title"])
        self.assertTrue(any("从降级变为不可用" in u["text"] for u in inc["updates"]))
        self.assertEqual(len(self.fake.created_alerts), 1)
        self.assertEqual(len(self.fake.notifications), 0)
        # 整个异常段达到重大门槛 → 直接升级 critical 并通知一次
        self.fake.incidents[0]["startedAt"] = iso_ago(100)
        self.fake.statuses = [self.fake.endpoint("主站", [gatus_result(degraded=True, ago=20), gatus_result(degraded=True, ago=10), gatus_result(unavailable=True, ago=0)])]
        watch.tick()
        inc = self.fake.incidents[0]
        self.assertEqual((inc["id"], inc["kind"], inc["severity"]), (original_id, "outage", "critical"))
        self.assertEqual(len(self.fake.notifications), 1)
        self.assertEqual(self.fake.notifications[0]["kind"], "escalated")

    def test_slow_is_minor_silent_and_uses_normal_recovery_hysteresis(self):
        slow = lambda ago: gatus_result(success=True, ms=950, ago=ago)
        normal = lambda ago: gatus_result(success=True, ms=100, ago=ago)
        incs = self.tick_with([slow(60), slow(30)])  # 2 次 < SLOW_STREAK=3
        self.assertEqual(incs, [])
        incs = self.tick_with([slow(90), slow(60), slow(30), slow(0)])
        self.assertEqual(len(incs), 1)
        inc = incs[0]
        self.assertEqual((inc["kind"], inc["severity"], inc["silent"], inc["auto"]), ("slow", "minor", True, True))
        self.assertEqual(self.fake.created_alerts, [])  # silent 不发信
        self.assertEqual(self.fake.confirm_calls, [])
        # 只有 2 次正常速度，不够恢复；中间夹 1 次慢也不行
        self.fake.statuses = [self.fake.endpoint("主站", [slow(60), normal(30), normal(20), slow(10), normal(0)])]
        watch.tick()
        self.assertEqual(self.fake.incidents[0]["status"], "investigating")
        # 连续 3 次低于阈值才关闭
        self.fake.statuses = [self.fake.endpoint("主站", [slow(60), normal(30), normal(20), normal(10), normal(0)])]
        watch.tick()
        self.assertEqual(self.fake.incidents[0]["status"], "resolved")
        self.assertIn("延迟已恢复正常", self.fake.incidents[0]["updates"][-1]["text"])

    def test_slow_record_does_not_block_outage_and_is_closed(self):
        slow = gatus_result(success=True, ms=950, ago=10)
        incs = self.tick_with([gatus_result(success=True, ms=950, ago=40), slow, slow, slow])
        self.assertEqual(len(incs), 1)
        self.assertEqual(incs[0]["kind"], "slow")
        # 服务变不可用：仍必须新建高优先级 outage 工单，并关闭旧慢记录
        incs = self.tick_with([gatus_result(success=True, ms=950, ago=40), slow, slow, gatus_result(unavailable=True, ago=0)])
        slow_inc = [i for i in self.fake.incidents if i["kind"] == "slow"][0]
        outage_inc = [i for i in self.fake.incidents if i["kind"] == "outage"][0]
        self.assertEqual(slow_inc["status"], "resolved")
        self.assertIn("慢响应记录自动关闭", slow_inc["updates"][-1]["text"])
        self.assertEqual((outage_inc["severity"], outage_inc["status"]), ("major", "investigating"))
        self.assertEqual(len(self.fake.created_alerts), 1)

    def test_maintenance_window_suppresses_new_tickets(self):
        start = iso_ago(60)
        end = (now_dt() + dt.timedelta(hours=1)).isoformat(timespec="seconds")
        self.fake.maintenance = [{"title": "计划维护", "startAt": start, "endAt": end}]
        incs = self.tick_with([gatus_result(unavailable=True, ago=0)])
        self.assertEqual(incs, [])
        self.assertEqual(self.fake.confirm_calls, [])
        incs = self.tick_with([gatus_result(success=True, ms=950, ago=10), gatus_result(success=True, ms=950, ago=0)])
        self.assertEqual(incs, [])

    def test_custom_node_outage_and_recovery(self):
        self.fake.statuses = [self.fake.endpoint("主站", [gatus_result(ago=0)])]
        self.fake.nodes = [{"id": "n1", "name": "自定义节点", "url": "https://custom.invalid/", "enabled": True, "builtin": False}]
        now = time.time()
        self.fake.local_state = {"n1": [[now - 60, 0, 0, 0], [now, 0, 0, 503]]}
        watch.tick()
        incs = [i for i in self.fake.incidents if i["affected"] == ["自定义节点"]]
        self.assertEqual(len(incs), 1)
        self.assertEqual((incs[0]["kind"], incs[0]["severity"], incs[0]["auto"]), ("outage", "major", True))
        self.assertIn("HTTP 503", incs[0]["updates"][0]["text"])
        self.assertEqual(len(self.fake.created_alerts), 1)
        # 连续 3 次成功才恢复
        self.fake.local_state = {"n1": [[now - 180, 0, 0, 0], [now - 60, 1, 20, 200], [now - 30, 1, 21, 200], [now, 1, 22, 200]]}
        watch.tick()
        self.assertEqual(self.fake.incidents[0]["status"], "resolved")


if __name__ == "__main__":
    unittest.main()
