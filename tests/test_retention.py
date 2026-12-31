# -*- coding: utf-8 -*-
"""90 天自动保留：Gatus 原始明细/事件/聚合、每日归档、已恢复工单、自定义节点日记录。"""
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
import retention  # noqa: E402

TZ = dt.timezone(dt.timedelta(hours=8))
NOW = dt.datetime(2026, 12, 31, 12, 0, 0, tzinfo=TZ)


def gts(moment):
    return moment.astimezone(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S.1234567 +0000 UTC")


class GatusRetentionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "data.db")
        self.con = sqlite3.connect(self.db)
        self.con.executescript("""
            CREATE TABLE endpoints(endpoint_id INTEGER PRIMARY KEY, endpoint_name TEXT NOT NULL);
            CREATE TABLE endpoint_results(endpoint_result_id INTEGER PRIMARY KEY, endpoint_id INTEGER, success INTEGER, timestamp TEXT);
            CREATE TABLE endpoint_result_conditions(endpoint_result_condition_id INTEGER PRIMARY KEY, endpoint_result_id INTEGER, condition TEXT, success INTEGER);
            CREATE TABLE endpoint_events(endpoint_event_id INTEGER PRIMARY KEY, endpoint_id INTEGER, event_type TEXT, event_timestamp TEXT);
            CREATE TABLE endpoint_uptimes(endpoint_uptime_id INTEGER PRIMARY KEY, endpoint_id INTEGER, hour_unix_timestamp INTEGER, total_executions INTEGER, successful_executions INTEGER, total_response_time INTEGER);
        """)
        self.con.executemany("INSERT INTO endpoints VALUES(?,?)", [(1, "主站"), (2, "API")])
        self.names = {1: "主站", 2: "API"}

        def add_result(rid, eid, success, moment, with_conditions=False):
            self.con.execute("INSERT INTO endpoint_results VALUES(?,?,?,?)", (rid, eid, success, gts(moment)))
            if with_conditions:
                self.con.execute("INSERT INTO endpoint_result_conditions(endpoint_result_id,condition,success) VALUES(?,?,?)", (rid, "[STATUS] == 200", 0))
                self.con.execute("INSERT INTO endpoint_result_conditions(endpoint_result_id,condition,success) VALUES(?,?,?)", (rid, "[RESPONSE_TIME] < 2000", 1))

        # 主站：91 天前的失败（应清理，含2条条件明细）+ 89 天前的成功（保留）+ 1小时前失败（保留）
        add_result(1, 1, 0, NOW - dt.timedelta(days=91), True)
        add_result(2, 1, 1, NOW - dt.timedelta(days=89))
        add_result(3, 1, 0, NOW - dt.timedelta(hours=1))
        # API：91天前的旧事件/小时聚合/结果应清理；近期事件/聚合保留
        add_result(4, 2, 0, NOW - dt.timedelta(days=91))
        add_result(5, 2, 1, NOW - dt.timedelta(hours=2))
        self.con.execute("INSERT INTO endpoint_events(endpoint_id,event_type,event_timestamp) VALUES(?,?,?)", (1, "UNHEALTHY", gts(NOW - dt.timedelta(days=91))))
        self.con.execute("INSERT INTO endpoint_events(endpoint_id,event_type,event_timestamp) VALUES(?,?,?)", (1, "HEALTHY", gts(NOW - dt.timedelta(hours=1))))
        self.con.execute("INSERT INTO endpoint_uptimes(endpoint_id,hour_unix_timestamp,total_executions,successful_executions,total_response_time) VALUES(?,?,?,?,?)",
                         (1, int((NOW - dt.timedelta(days=91)).timestamp()), 10, 9, 100))
        self.con.execute("INSERT INTO endpoint_uptimes(endpoint_id,hour_unix_timestamp,total_executions,successful_executions,total_response_time) VALUES(?,?,?,?,?)",
                         (1, int((NOW - dt.timedelta(hours=1)).timestamp()), 5, 4, 50))
        # 只有 Gatus uptime、没有原始结果的较早历史（约31天前，仍在90天内）：首次归档应补种保留
        self.con.execute("INSERT INTO endpoint_uptimes(endpoint_id,hour_unix_timestamp,total_executions,successful_executions,total_response_time) VALUES(?,?,?,?,?)",
                         (2, int((NOW - dt.timedelta(days=31)).timestamp()), 20, 19, 200))
        self.con.commit()

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def test_archive_before_cleanup_and_exact_90_day_prune(self):
        now = NOW + dt.timedelta(seconds=5)
        info = retention.sync_daily_archive(self.con, self.names, now)
        self.assertEqual(info["mode"], "full")
        # 归档先保存了 91 天前的日记录，但 cleanup 会按90天边界把它清掉
        cleaned = retention.cleanup_gatus(self.con, now)
        self.assertEqual(cleaned["results"], 2)
        self.assertEqual(cleaned["conditions"], 2)
        self.assertEqual(cleaned["events"], 1)
        self.assertEqual(cleaned["uptimes"], 1)
        self.assertEqual(cleaned["daily"], 2)  # 主站与 API 在91天前的归档日各一行
        # 原始表只保留 90 天内的3条结果与相关明细
        remaining = [r[0] for r in self.con.execute("SELECT endpoint_result_id FROM endpoint_results ORDER BY endpoint_result_id")]
        self.assertEqual(remaining, [2, 3, 5])
        orphan = self.con.execute("SELECT count(*) FROM endpoint_result_conditions WHERE endpoint_result_id=1").fetchone()[0]
        self.assertEqual(orphan, 0)
        self.assertEqual(self.con.execute("SELECT count(*) FROM endpoint_events").fetchone()[0], 1)
        self.assertEqual(self.con.execute("SELECT count(*) FROM endpoint_uptimes").fetchone()[0], 2)  # 近期 + 31天前的历史
        # 幂等：再次运行不会误删任何未超期的记录
        again = retention.cleanup_gatus(self.con, now)
        self.assertEqual(sum(again.values()), 0)
        self.assertEqual(self.con.execute("SELECT count(*) FROM endpoint_results").fetchone()[0], 3)

        days, day_ends = retention.read_daily_archive(self.con)
        old_day = (NOW - dt.timedelta(days=91)).date().isoformat()
        recent_day = (NOW - dt.timedelta(days=89)).date().isoformat()
        today = NOW.date().isoformat()
        legacy_day = (NOW - dt.timedelta(days=31)).date().isoformat()
        self.assertNotIn(old_day, days)
        self.assertIn(recent_day, days)
        self.assertEqual(day_ends[legacy_day]["API"], {"up": 19, "total": 20})
        self.assertEqual(day_ends[recent_day]["主站"], {"up": 1, "total": 1})
        self.assertEqual(day_ends[today]["主站"], {"up": 0, "total": 1})
        self.assertEqual(day_ends[today]["API"], {"up": 1, "total": 1})
        self.assertEqual(days[today], {"up": 1, "total": 2})

    def test_incremental_archive_overwrites_not_double_counts(self):
        retention.sync_daily_archive(self.con, self.names, NOW)
        self.con.execute("INSERT INTO endpoint_results(endpoint_result_id,endpoint_id,success,timestamp) VALUES(6,1,1,?)", (gts(NOW + dt.timedelta(minutes=1)),))
        self.con.commit()
        info = retention.sync_daily_archive(self.con, self.names, NOW + dt.timedelta(minutes=1))
        self.assertEqual(info["mode"], "incremental")
        _, day_ends = retention.read_daily_archive(self.con)
        today = NOW.date().isoformat()
        # 今天原有1次失败，再加1次成功：增量覆盖为 up=1,total=2，而不是累加成3/4
        self.assertEqual(day_ends[today]["主站"], {"up": 1, "total": 2})
        self.assertEqual(day_ends[today]["API"], {"up": 1, "total": 1})

    def test_collector_exports_archive_days_and_auto_cleans(self):
        from tests.test_health_rules import CollectorClassificationTests
        with tempfile.TemporaryDirectory() as tmp:
            db = os.path.join(tmp, "data.db")
            out = os.path.join(tmp, "status.json")
            CollectorClassificationTests().build_db(db)
            env = dict(os.environ, PYTHONUTF8="1")
            r = subprocess.run([sys.executable, os.path.join(ROOT, "collector", "collect.py"), db, out],
                               cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            self.assertIn("retention: archive=", r.stdout)
            with open(out, encoding="utf-8") as fh:
                data = json.load(fh)
            # 原 fixture 的 endpoint_uptimes 全空；现在 days/dayEndpoints 来自原始结果的90天归档
            self.assertTrue(data["days"], "daily archive should produce availability days")
            self.assertTrue(data["dayEndpoints"])
            con = sqlite3.connect(db)
            rows = con.execute("SELECT count(*) FROM watchpost_daily_uptime").fetchone()[0]
            self.assertGreater(rows, 0)
            con.close()


class IncidentAndCustomHistoryRetentionTests(unittest.TestCase):
    def test_prune_only_resolved_older_than_90_days(self):
        old = (NOW - dt.timedelta(days=91)).isoformat(timespec="seconds")
        keep = (NOW - dt.timedelta(days=89)).isoformat(timespec="seconds")
        data = {"incidents": [
            {"id": "old-auto", "status": "resolved", "resolvedAt": old, "auto": True},
            {"id": "old-manual", "status": "resolved", "resolvedAt": old, "auto": False},
            {"id": "recent", "status": "resolved", "resolvedAt": keep},
            {"id": "still-open", "status": "investigating", "startedAt": old},
            {"id": "legacy-open", "status": "resolved", "startedAt": old},  # 缺恢复时间：保守保留
        ], "announcements": [{"id": "a"}], "users": [{"id": "u"}], "nodes": [{"id": "n"}]}
        removed = retention.prune_old_incidents(data, NOW)
        self.assertEqual(removed, 2)
        self.assertEqual([i["id"] for i in data["incidents"]], ["recent", "still-open", "legacy-open"])
        # 其他业务数据完全不受清理影响
        self.assertEqual(len(data["announcements"]), 1)
        self.assertEqual(len(data["users"]), 1)
        self.assertEqual(len(data["nodes"]), 1)
        self.assertEqual(retention.prune_old_incidents(data, NOW), 0)

    def test_custom_node_history_90_days_roundtrip(self):
        hist = {"nodes": {}}
        old_ts = (NOW - dt.timedelta(days=91)).timestamp()
        recent_ts = (NOW - dt.timedelta(hours=2)).timestamp()
        retention.record_custom_sample(hist, "node1", old_ts, True, NOW)
        retention.record_custom_sample(hist, "node1", recent_ts, True, NOW)
        retention.record_custom_sample(hist, "node1", recent_ts + 60, False, NOW)
        self.assertEqual(retention.prune_custom_history(hist, NOW), 1)
        days = hist["nodes"]["node1"]
        self.assertEqual(list(days.keys()), [NOW.date().isoformat()])
        self.assertEqual(days[NOW.date().isoformat()], {"up": 1, "total": 2})
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "nodes-history.json")
            retention.save_custom_history(path, hist)
            self.assertEqual(retention.load_custom_history(path), hist)


if __name__ == "__main__":
    unittest.main()
