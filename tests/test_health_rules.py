# -*- coding: utf-8 -*-
"""健康分类、级别判定、collector 事故导出测试。"""
import datetime as dt
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "server"))
import health_rules as rules  # noqa: E402


def probe(success, status=200, ms=100, conditions=None, connected=True):
    return {"success": success, "status": status, "duration": ms * 1e6,
            "connected": connected, "conditionResults": conditions or []}


class ProbeClassificationTests(unittest.TestCase):
    def test_success_normal_vs_slow(self):
        self.assertEqual(rules.classify_probe(probe(True, ms=799.9), 800), rules.HEALTHY)
        self.assertEqual(rules.classify_probe(probe(True, ms=800), 800), rules.SLOW)
        self.assertEqual(rules.classify_probe(probe(True, ms=5000), 800), rules.SLOW)
        self.assertEqual(rules.classify_probe(probe(True, ms=5000), 0), rules.HEALTHY)

    def test_unavailable_connection_and_status(self):
        self.assertEqual(rules.classify_probe(probe(False, status=0, connected=False), 800), rules.UNAVAILABLE)
        self.assertEqual(rules.classify_probe(probe(False, status=503, connected=True), 800), rules.UNAVAILABLE)
        self.assertEqual(rules.classify_probe(
            probe(False, status=0, connected=False, conditions=[
                {"condition": "[STATUS] (0) == 200", "success": False},
                {"condition": "[RESPONSE_TIME] < 2000", "success": True}]), 800), rules.UNAVAILABLE)
        self.assertEqual(rules.classify_probe(probe(False, status=200, connected=False), 800), rules.UNAVAILABLE)
        self.assertEqual(rules.classify_probe(probe(False, status=200, connected=True), 800), rules.UNAVAILABLE)

    def test_degraded_latency_sla_breach(self):
        result = probe(False, status=200, ms=2500, conditions=[
            {"condition": "[STATUS] == 200", "success": True},
            {"condition": "[RESPONSE_TIME] (2500) < 2000", "success": False},
        ])
        self.assertEqual(rules.classify_probe(result, 800), rules.DEGRADED)
        self.assertEqual(rules.classify_probe(result, 0), rules.DEGRADED)

    def test_degraded_content_and_certificate(self):
        body = probe(False, status=200, conditions=[
            {"condition": "[STATUS] == 200", "success": True},
            {"condition": "[BODY] contains \"ok\"", "success": False},
        ])
        cert = probe(False, status=200, conditions=[
            {"condition": "[STATUS] == 200", "success": True},
            {"condition": "[CERTIFICATE_EXPIRATION] > 720h", "success": False},
        ])
        self.assertEqual(rules.classify_probe(body, 800), rules.DEGRADED)
        self.assertEqual(rules.classify_probe(cert, 800), rules.DEGRADED)

    def test_availability_failure_wins_over_latency(self):
        both = probe(False, status=500, conditions=[
            {"condition": "[STATUS] (500) == 200", "success": False},
            {"condition": "[RESPONSE_TIME] (2500) < 2000", "success": False},
        ])
        self.assertEqual(rules.classify_probe(both, 800), rules.UNAVAILABLE)


class StreakAndSeverityTests(unittest.TestCase):
    def test_trailing_states(self):
        slow = probe(True, ms=900)
        healthy = probe(True, ms=100)
        degraded = probe(False, status=200, conditions=[{"condition": "[BODY] == ok", "success": False}])
        down = probe(False, status=0, connected=False)
        results = [healthy, down, down, degraded, degraded, degraded]
        self.assertEqual(rules.trailing_streak(results, rules.DEGRADED, 800), 3)
        self.assertEqual(rules.trailing_streak(results, rules.UNAVAILABLE, 800), 0)
        self.assertEqual(rules.trailing_streak([healthy, down, down], rules.UNAVAILABLE, 800), 2)

    def test_availability_recovery_counts_slow_success_but_normal_recovery_does_not(self):
        healthy = probe(True, ms=100)
        slow = probe(True, ms=900)
        bad = probe(False, status=500)
        results = [bad, slow, slow, slow]
        self.assertEqual(rules.availability_success_streak(results), 3)
        self.assertEqual(rules.normal_speed_streak(results, 800), 0)
        results2 = [slow, bad, healthy, healthy, healthy]
        self.assertEqual(rules.normal_speed_streak(results2, 800), 3)

    def test_outage_severity_duration_boundary(self):
        self.assertEqual(rules.outage_severity(0, 90), "major")
        self.assertEqual(rules.outage_severity(89.9, 90), "major")
        self.assertEqual(rules.outage_severity(90, 90), "critical")
        self.assertEqual(rules.outage_severity(3600, 90), "critical")
        self.assertEqual(rules.outage_severity(None, 90), "major")

    def test_collector_severity(self):
        self.assertEqual(rules.collector_incident_severity(rules.DEGRADED, 9999, 90), "major")
        self.assertEqual(rules.collector_incident_severity(rules.UNAVAILABLE, 30, 90), "major")
        self.assertEqual(rules.collector_incident_severity(rules.UNAVAILABLE, 90, 90), "critical")


def gatus_ts(moment):
    return moment.strftime("%Y-%m-%d %H:%M:%S.000000 +0000 UTC")


class CollectorClassificationTests(unittest.TestCase):
    """用合成的 Gatus SQLite 跑真实的 collector/collect.py。"""

    def build_db(self, path):
        con = sqlite3.connect(path)
        con.executescript("""
            CREATE TABLE endpoints(endpoint_id INTEGER PRIMARY KEY, endpoint_name TEXT NOT NULL);
            CREATE TABLE endpoint_events(endpoint_event_id INTEGER PRIMARY KEY, endpoint_id INTEGER, event_type TEXT, event_timestamp TEXT);
            CREATE TABLE endpoint_results(endpoint_result_id INTEGER PRIMARY KEY, endpoint_id INTEGER, success INTEGER, connected INTEGER, status INTEGER, duration INTEGER, timestamp TEXT);
            CREATE TABLE endpoint_result_conditions(endpoint_result_condition_id INTEGER PRIMARY KEY, endpoint_result_id INTEGER, condition TEXT, success INTEGER);
            CREATE TABLE endpoint_uptimes(endpoint_uptime_id INTEGER PRIMARY KEY, endpoint_id INTEGER, hour_unix_timestamp INTEGER, total_executions INTEGER, successful_executions INTEGER, total_response_time INTEGER);
        """)
        base = dt.datetime(2026, 12, 29, 0, 0, tzinfo=dt.timezone.utc)
        rid = [0]

        def add_ep(eid, name):
            con.execute("INSERT INTO endpoints VALUES(?,?)", (eid, name))

        def add_event(eid, etype, sec):
            con.execute("INSERT INTO endpoint_events(endpoint_id,event_type,event_timestamp) VALUES(?,?,?)",
                        (eid, etype, gatus_ts(base + dt.timedelta(seconds=sec))))

        def add_result(eid, sec, success, connected, status, conditions, duration_ms=100):
            rid[0] += 1
            n = rid[0]
            con.execute("INSERT INTO endpoint_results(endpoint_result_id,endpoint_id,success,connected,status,duration,timestamp) VALUES(?,?,?,?,?,?,?)",
                        (n, eid, success, connected, status, int(duration_ms * 1e6), gatus_ts(base + dt.timedelta(seconds=sec))))
            for cond, ok in conditions:
                con.execute("INSERT INTO endpoint_result_conditions(endpoint_result_id,condition,success) VALUES(?,?,?)", (n, cond, 1 if ok else 0))

        # A：纯硬延迟降级 40s；B：不可用 30s；B 与 A 重叠 → 合并为 unavailable，总时长50s仍 major
        add_ep(1, "慢接口")
        add_event(1, "UNHEALTHY", 0)
        add_result(1, 0, 0, 1, 200, [("[STATUS] == 200", True), ("[RESPONSE_TIME] < 2000", False)], duration_ms=2600)
        add_result(1, 20, 0, 1, 200, [("[STATUS] == 200", True), ("[RESPONSE_TIME] < 2000", False)], duration_ms=2800)
        add_event(1, "HEALTHY", 40)
        add_result(1, 40, 1, 1, 200, [("[STATUS] == 200", True), ("[RESPONSE_TIME] < 2000", True)], duration_ms=50)
        add_ep(2, "业务接口")
        add_event(2, "UNHEALTHY", 20)
        add_result(2, 20, 0, 0, 0, [("[STATUS] == 200", False), ("[RESPONSE_TIME] < 2000", True)], duration_ms=15)
        add_event(2, "HEALTHY", 50)
        add_result(2, 50, 1, 1, 200, [("[STATUS] == 200", True), ("[RESPONSE_TIME] < 2000", True)], duration_ms=10)

        # C：与 B 首尾相接（00:50 开始）的短不可用，不应并入前一事故
        add_ep(3, "探针引擎")
        add_event(3, "UNHEALTHY", 50)
        add_result(3, 50, 0, 1, 503, [("[STATUS] == 200", False)])
        add_event(3, "HEALTHY", 80)
        add_result(3, 80, 1, 1, 200, [("[STATUS] == 200", True), ("[RESPONSE_TIME] < 2000", True)])

        # D：纯降级持续 30 分钟，仍是 major（不会升 critical）
        add_ep(4, "内容校验")
        add_event(4, "UNHEALTHY", 3600)
        add_result(4, 3600, 0, 1, 200, [("[STATUS] == 200", True), ("[BODY] == ok", False)])
        add_event(4, "HEALTHY", 3600 + 1800)
        add_result(4, 3600 + 1800, 1, 1, 200, [("[STATUS] == 200", True), ("[BODY] == ok", True)])

        # E：不可用持续 120s ≥ 90s → critical
        add_ep(5, "支付服务")
        add_event(5, "UNHEALTHY", 7200)
        add_result(5, 7200, 0, 0, 0, [("[STATUS] == 200", False)])
        add_event(5, "HEALTHY", 7320)
        add_result(5, 7320, 1, 1, 200, [("[STATUS] == 200", True)])

        # F：不可用 30s < 90s → major（不是重大）
        add_ep(6, "搜索服务")
        add_event(6, "UNHEALTHY", 10800)
        add_result(6, 10800, 0, 1, 500, [("[STATUS] == 200", False)])
        add_event(6, "HEALTHY", 10830)
        add_result(6, 10830, 1, 1, 200, [("[STATUS] == 200", True)])

        # G：只有旧事件，没有明细结果 → 保守按 unavailable（短时 major）
        add_ep(7, "历史服务")
        add_event(7, "UNHEALTHY", 14400)
        add_event(7, "HEALTHY", 14420)
        con.commit()
        con.close()

    def test_collector_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "data.db")
            out = os.path.join(tmp, "status.json")
            self.build_db(db)
            env = dict(os.environ, PYTHONUTF8="1")
            env.pop("CRITICAL_MIN_SEC", None)
            r = subprocess.run([sys.executable, os.path.join(ROOT, "collector", "collect.py"), db, out],
                               cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            with open(out, encoding="utf-8") as fh:
                data = json.load(fh)
            incs = data["incidents"]
            self.assertEqual(len(incs), 6, incs)

            first = incs[0]
            self.assertEqual(first["endpoints"], ["业务接口", "慢接口"])
            self.assertEqual(first["category"], "unavailable")
            self.assertEqual(first["severity"], "major")
            self.assertEqual(first["durationSec"], 50)
            self.assertTrue(first["start"].endswith("+08:00"))

            second = incs[1]
            self.assertEqual(second["endpoints"], ["探针引擎"])
            self.assertEqual(second["category"], "unavailable")
            self.assertEqual(second["severity"], "major")
            self.assertEqual(second["durationSec"], 30)

            degraded = incs[2]
            self.assertEqual(degraded["endpoints"], ["内容校验"])
            self.assertEqual(degraded["category"], "degraded")
            self.assertEqual(degraded["severity"], "major")
            self.assertEqual(degraded["durationSec"], 1800)

            critical = incs[3]
            self.assertEqual(critical["endpoints"], ["支付服务"])
            self.assertEqual(critical["severity"], "critical")
            self.assertEqual(critical["durationSec"], 120)

            short_down = incs[4]
            self.assertEqual(short_down["endpoints"], ["搜索服务"])
            self.assertEqual(short_down["severity"], "major")
            self.assertEqual(short_down["durationSec"], 30)

            legacy = incs[5]
            self.assertEqual(legacy["category"], "unavailable")
            self.assertEqual(legacy["severity"], "major")
            self.assertEqual(legacy["durationSec"], 20)

    def test_critical_threshold_env_is_respected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "data.db")
            out = os.path.join(tmp, "status.json")
            self.build_db(db)
            env = dict(os.environ, PYTHONUTF8="1", CRITICAL_MIN_SEC="20")
            r = subprocess.run([sys.executable, os.path.join(ROOT, "collector", "collect.py"), db, out],
                               cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            with open(out, encoding="utf-8") as fh:
                incs = json.load(fh)["incidents"]
            short_down = [i for i in incs if i["endpoints"] == ["搜索服务"]][0]
            self.assertEqual(short_down["severity"], "critical")  # 30s >= 20s 门槛
            legacy = [i for i in incs if i["endpoints"] == ["历史服务"]][0]
            self.assertEqual(legacy["severity"], "critical")  # 20s >= 20s


if __name__ == "__main__":
    unittest.main()
