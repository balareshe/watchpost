# -*- coding: utf-8 -*-
"""用户 → 可管理节点范围：后端强制读写范围、旧用户兼容、管理员分配/回收与真实 HTTP 集成。"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
TOKEN = "test-node-scope-service-token-0123456789"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def account(uid, username, role, managed="MISSING", enabled=True):
    user = {
        "id": uid, "username": username, "name": "", "email": "", "emailVerified": True,
        "pendingEmail": "", "passwordHash": "scrypt$16384$8$1$fake$hash", "passwordUpdatedAt": None,
        "mfaEnabled": True, "totpEnabled": True, "totpSecret": "JBSWY3DPEHPK3PXP", "totpLastStep": 1,
        "totpBoundAt": "2026-12-31T10:00:00+08:00", "state": "active", "role": role,
        "enabled": enabled, "createdAt": "2026-12-31T10:00:00+08:00", "lastLoginAt": None,
        "lastEmailReminderAt": None,
    }
    if managed != "MISSING":
        user["managedNodes"] = managed
    return user


class NodePermissionHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.port = free_port()
        now = time.time()
        sid_map = {"admin": "u-admin", "alice": "u-alice", "bob": "u-bob", "carol": "u-carol", "dave": "u-dave"}
        data = {
            "authSchema": 3, "authTokens": [], "mfaEnrollments": [], "incidents": [], "announcements": [], "maintenance": [],
            "settings": {},
            "nodes": [
                {"id": "n1", "name": "主站", "url": "https://main.example.test/health", "interval": 30, "order": 10, "slowMs": 500, "builtin": False, "enabled": True},
                {"id": "n2", "name": "API", "url": "https://api.example.test/health", "interval": 60, "order": 20, "slowMs": None, "builtin": False, "enabled": True},
            ],
            "users": [
                account("u-admin", "admin", "admin"),
                account("u-alice", "alice", "maintainer", ["n1"]),
                account("u-bob", "bob", "maintainer"),                 # 旧数据缺少 managedNodes：兼容为全部节点
                account("u-carol", "carol", "viewer", ["n2"]),         # 只读、仅显示授权节点
                account("u-dave", "dave", "maintainer", []),           # 新维护人员默认未分配：无节点权限
            ],
        }
        self.data_file = os.path.join(self.tmp.name, "status-data.json")
        with open(self.data_file, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        sessions = {}
        for name, uid in sid_map.items():
            sessions["sid-" + name] = {"uid": uid, "username": name, "role": "admin" if name == "admin" else "x", "exp": now + 3600, "at": now}
        with open(os.path.join(self.tmp.name, "sessions.json"), "w", encoding="utf-8") as fh:
            json.dump(sessions, fh)
        env = dict(os.environ, PYTHONUTF8="1", PORT=str(self.port), DATA_FILE=self.data_file, ADMIN_TOKEN=TOKEN,
                   SITE_URL="http://127.0.0.1:%d" % self.port, WATCHPOST_RUNTIME_DIR=self.tmp.name)
        for k in ("ADMIN_EMAILS", "SMTP_HOST", "SMTP_USER"):
            env.pop(k, None)
        self.proc = subprocess.Popen([sys.executable, os.path.join(ROOT, "server", "app.py")], cwd=os.path.join(ROOT, "server"),
                                     env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.time() + 12
        while time.time() < deadline:
            try:
                if self.call("GET", "/api/health")[0] == 200:
                    return
            except Exception:
                pass
            if self.proc.poll() is not None:
                raise RuntimeError("status-api exited early: %s" % self.proc.returncode)
            time.sleep(0.1)
        self.fail("status-api did not become healthy")

    def tearDown(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.tmp.cleanup()

    def call(self, method, path, body=None, user=None, bearer=None):
        headers = {"Accept": "application/json"}
        raw = None
        if body is not None:
            raw = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if user:
            headers["Cookie"] = "sid=sid-" + user
        if bearer:
            headers["Authorization"] = "Bearer " + bearer
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path), data=raw, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=6) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    def test_read_scope_me_and_public_urls(self):
        code, pub = self.call("GET", "/api/nodes")
        self.assertEqual(code, 200)
        self.assertEqual([n["id"] for n in pub["nodes"]], ["n1", "n2"])
        self.assertTrue(all("url" not in n for n in pub["nodes"]))  # 匿名仍不泄露目标 URL

        code, got = self.call("GET", "/api/nodes", user="alice")
        self.assertEqual(code, 200)
        self.assertEqual([n["id"] for n in got["nodes"]], ["n1"])
        self.assertIn("url", got["nodes"][0])

        self.assertEqual([n["id"] for n in self.call("GET", "/api/nodes", user="bob")[1]["nodes"]], ["n1", "n2"])  # 旧版不限
        self.assertEqual([n["id"] for n in self.call("GET", "/api/nodes", user="carol")[1]["nodes"]], ["n2"])     # 只读授权显示
        self.assertEqual(self.call("GET", "/api/nodes", user="dave")[1]["nodes"], [])
        self.assertEqual([n["id"] for n in self.call("GET", "/api/nodes", user="admin")[1]["nodes"]], ["n1", "n2"])
        self.assertEqual([n["id"] for n in self.call("GET", "/api/nodes", bearer=TOKEN)[1]["nodes"]], ["n1", "n2"])

        me = self.call("GET", "/api/auth/me", user="alice")[1]
        self.assertFalse(me["allNodes"])
        self.assertEqual(me["managedNodeIds"], ["n1"])
        bob = self.call("GET", "/api/auth/me", user="bob")[1]
        self.assertTrue(bob["allNodes"])
        self.assertEqual(bob["managedNodeIds"], [])
        self.assertTrue(self.call("GET", "/api/auth/me", user="admin")[1]["allNodes"])
        users = self.call("GET", "/api/users", user="admin")[1]["users"]
        by_name = {u["username"]: u for u in users}
        self.assertEqual(by_name["alice"]["managedNodeIds"], ["n1"])
        self.assertTrue(by_name["bob"]["allNodes"])
        self.assertEqual(by_name["dave"]["managedNodeIds"], [])
        self.assertEqual(self.call("GET", "/api/users", user="alice")[0], 403)

    def test_write_operations_enforced_on_assigned_nodes_only(self):
        code, out = self.call("PATCH", "/api/nodes/n1", {"slowMs": 950, "order": 7}, user="alice")
        self.assertEqual(code, 200)
        self.assertEqual(out["node"]["slowMs"], 950)
        self.assertEqual(out["node"]["order"], 7)
        code, err = self.call("PATCH", "/api/nodes/n2", {"slowMs": 123}, user="alice")
        self.assertEqual(code, 403)
        self.assertIn("无权管理该节点", err["error"])
        self.assertEqual(self.call("DELETE", "/api/nodes/n2", user="alice")[0], 403)
        code, err = self.call("POST", "/api/nodes", {"name": "越权新增", "url": "https://x.test/"}, user="alice")
        self.assertEqual(code, 403)
        self.assertIn("不能新增节点", err["error"])

        # 旧版未限制维护人员仍可操作全部；新维护人员空权限无任何操作；只读即使被分配也不能写
        self.assertEqual(self.call("PATCH", "/api/nodes/n2", {"slowMs": 700}, user="bob")[0], 200)
        self.assertEqual(self.call("PATCH", "/api/nodes/n1", {"slowMs": 100}, user="dave")[0], 403)
        self.assertEqual(self.call("POST", "/api/nodes", {"name": "dave新增", "url": "https://x.test/"}, user="dave")[0], 403)
        self.assertEqual(self.call("PATCH", "/api/nodes/n2", {"slowMs": 100}, user="carol")[0], 403)
        # 管理员与服务令牌不受节点范围限制
        code, created = self.call("POST", "/api/nodes", {"name": "新节点", "url": "https://new.example.test/"}, user="admin")
        self.assertEqual(code, 201)
        new_id = created["node"]["id"]
        self.assertEqual(self.call("PATCH", "/api/nodes/" + new_id, {"slowMs": 800}, bearer=TOKEN)[0], 200)

    def test_assign_reassign_and_delete_cleans_references(self):
        code, out = self.call("PATCH", "/api/users/u-alice", {"managedNodeIds": ["n1", "n2"]}, user="admin")
        self.assertEqual(code, 200)
        self.assertEqual(out["user"]["managedNodeIds"], ["n1", "n2"])
        self.assertFalse(out["user"]["allNodes"])
        # 后端实时回查：alice 立刻可以使用新授权的 n2，会话无需重登
        self.assertEqual(self.call("PATCH", "/api/nodes/n2", {"slowMs": 888}, user="alice")[0], 200)
        self.assertEqual(self.call("GET", "/api/auth/me", user="alice")[1]["managedNodeIds"], ["n1", "n2"])
        # 不存在的节点 ID 被拒绝，原权限不变
        code, err = self.call("PATCH", "/api/users/u-alice", {"managedNodeIds": ["n1", "no-such-node"]}, user="admin")
        self.assertEqual(code, 400)
        self.assertIn("不存在", err["error"])
        self.assertEqual(self.call("GET", "/api/auth/me", user="alice")[1]["managedNodeIds"], ["n1", "n2"])
        # 收窄为仅 n1，随后删除 n1：分配引用自动清理，alice 立即失去 n1 操作权
        self.call("PATCH", "/api/users/u-alice", {"managedNodeIds": ["n1", "n2"]}, user="admin")
        self.assertEqual(self.call("DELETE", "/api/nodes/n1", user="admin")[0], 200)
        users = {u["username"]: u for u in self.call("GET", "/api/users", user="admin")[1]["users"]}
        self.assertEqual(users["alice"]["managedNodeIds"], ["n2"])
        self.assertEqual(self.call("PATCH", "/api/nodes/n1", {"slowMs": 1}, user="alice")[0], 404)
        # 旧版未限制用户可由管理员显式收窄为具体节点
        code, out = self.call("PATCH", "/api/users/u-bob", {"managedNodeIds": ["n2"]}, user="admin")
        self.assertEqual(code, 200)
        self.assertFalse(out["user"]["allNodes"])
        self.assertEqual([n["id"] for n in self.call("GET", "/api/nodes", user="bob")[1]["nodes"]], ["n2"])
        # 新建维护人员时可直接带权限列表；不存在的节点被拒绝
        code, created = self.call("POST", "/api/users", {"username": "eve", "role": "maintainer", "managedNodeIds": ["n2"]}, user="admin")
        self.assertEqual(code, 201)
        self.assertEqual(created["user"]["managedNodeIds"], ["n2"])
        self.assertFalse(created["user"]["allNodes"])
        self.assertEqual(self.call("POST", "/api/users", {"username": "mallory", "role": "maintainer", "managedNodeIds": ["fake"]}, user="admin")[0], 400)
        # 最后把 alice 升为管理员：角色优先，全部节点权限自动恢复
        code, out = self.call("PATCH", "/api/users/u-alice", {"role": "admin"}, user="admin")
        self.assertEqual(code, 200)
        self.assertTrue(out["user"]["allNodes"])
        self.assertEqual(self.call("PATCH", "/api/nodes/n2", {"slowMs": 777}, user="alice")[0], 200)


if __name__ == "__main__":
    unittest.main()
