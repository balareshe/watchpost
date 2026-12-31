# -*- coding: utf-8 -*-
"""系统更新：检测逻辑单元测试 + （Windows 原生）独立 worker 真 git 快进/回滚集成测试。"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "server"))
import updater  # noqa: E402
import update_worker  # noqa: E402


def git(repo, *args):
    r = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(r.stderr or r.stdout)
    return (r.stdout or "").strip()


def make_repo(tmp):
    repo = os.path.join(tmp, "repo")
    os.makedirs(repo)
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "Updater Test")
    git(repo, "config", "user.email", "updater@example.test")
    with open(os.path.join(repo, "VERSION"), "w", encoding="utf-8") as fh:
        fh.write("1.0.0\n")
    with open(os.path.join(repo, "tracked.txt"), "w", encoding="utf-8") as fh:
        fh.write("old\n")
    git(repo, "add", "VERSION", "tracked.txt")
    git(repo, "commit", "-m", "v1.0.0 baseline")
    return repo


class UpdateCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = make_repo(self.tmp.name)
        self.orig_json, self.orig_text, self.orig_remote = updater._http_json, updater._http_text, updater._remote_commit
        updater._cache.update(at=0.0, repo="", data=None)

    def tearDown(self):
        updater._http_json, updater._http_text, updater._remote_commit = self.orig_json, self.orig_text, self.orig_remote
        self.tmp.cleanup()

    def test_local_info(self):
        info = updater.local_info(self.repo)
        self.assertEqual(info["version"], "1.0.0")
        self.assertEqual(len(info["commit"]), 40)
        self.assertEqual(info["branch"], "main")
        self.assertFalse(info["dirty"])
        self.assertEqual(info["subject"], "v1.0.0 baseline")

    def test_update_available_and_up_to_date_with_remote_api(self):
        local_sha = updater.local_info(self.repo)["commit"]
        fake = {"sha": "a" * 40, "html_url": "https://github.com/balareshe/watchpost/commit/" + "a" * 40,
                "commit": {"message": "feat: new version\n\nbody", "author": {"date": "2026-12-30T12:00:00Z", "name": "balareshe"}}}
        updater._http_json = lambda url, timeout=8: fake
        updater._http_text = lambda url, headers=None, timeout=8: "0.5.0\n"
        state = updater.check_updates(self.repo, None, refresh=True)
        self.assertTrue(state["ok"])
        self.assertEqual(state["status"], "update_available")
        self.assertTrue(state["updateAvailable"])
        self.assertEqual(state["remote"]["version"], "0.5.0")
        self.assertEqual(state["remote"]["short"], "aaaaaaa")
        self.assertEqual(state["current"]["commit"], local_sha)
        self.assertFalse(state["applySupported"])
        self.assertEqual(state["applyMode"], "manual")
        # 远端与本地一致 → up_to_date
        fake["sha"] = local_sha
        state = updater.check_updates(self.repo, None, refresh=True)
        self.assertTrue(state["ok"])
        self.assertEqual(state["status"], "up_to_date")
        self.assertFalse(state["updateAvailable"])

    def test_remote_failure_is_reported_not_crash(self):
        updater._remote_commit = lambda: (None, "network down")
        state = updater.check_updates(self.repo, None, refresh=True)
        self.assertFalse(state["ok"])
        self.assertEqual(state["status"], "error")
        self.assertIn("network down", state["error"])

    def test_local_ahead_is_not_offered_as_downgrade(self):
        old = updater.local_info(self.repo)["commit"]
        with open(os.path.join(self.repo, "tracked.txt"), "w", encoding="utf-8") as fh:
            fh.write("local commit not pushed\n")
        git(self.repo, "add", "tracked.txt")
        git(self.repo, "commit", "-m", "local ahead")
        updater._remote_commit = lambda: ({"sha": old, "short": old[:7], "message": "", "date": "", "author": "",
                                            "htmlUrl": "", "source": "test", "version": "1.0.0"}, "")
        state = updater.check_updates(self.repo, None, refresh=True)
        self.assertTrue(state["ok"])
        self.assertEqual(state["status"], "local_ahead")
        self.assertFalse(state["updateAvailable"])
        self.assertTrue(state.get("localAhead"))

    def test_cache_and_refresh(self):
        calls = {"n": 0}

        def fake_remote():
            calls["n"] += 1
            return {"sha": "b" * 40, "short": "bbbbbbb", "message": "", "date": "", "author": "", "htmlUrl": "", "source": "test", "version": ""}, ""
        updater._remote_commit = fake_remote
        updater.check_updates(self.repo, None, refresh=True)
        updater.check_updates(self.repo, None, refresh=False)
        self.assertEqual(calls["n"], 1)
        updater.check_updates(self.repo, None, refresh=True)
        self.assertEqual(calls["n"], 2)

    def test_start_update_rejects_non_update_or_manual(self):
        status = {"ok": True, "updateAvailable": False, "current": {"commit": "a" * 40}, "remote": {"sha": "b" * 40}}
        with self.assertRaises(RuntimeError) as ctx:
            updater.start_update(self.repo, None, status)
        self.assertIn("最新版本", str(ctx.exception))
        status.update(updateAvailable=True)
        with self.assertRaises(RuntimeError) as ctx:
            updater.start_update(self.repo, None, status)
        self.assertTrue("容器" in str(ctx.exception) or "原生" in str(ctx.exception))

    def test_project_info_links(self):
        self.assertEqual(updater.PROJECT_INFO["repository"], "https://github.com/balareshe/watchpost")
        self.assertEqual(updater.PROJECT_INFO["blog"], "https://blog.umrc.cn")
        self.assertEqual(updater.PROJECT_INFO["owner"], "balareshe（摆烂人生）")

    def test_backend_worker_command_uses_parser_old_flag(self):
        # v0.5.0 的真实故障回归：后端曾传 --from，而 worker 只定义了 --old，子进程 argparse 直接退出。
        cmd = updater.worker_command("python", "worker.py", "repo", "runtime", "state", "target", "oldsha")
        self.assertIn("--old", cmd)
        self.assertNotIn("--from", cmd)
        self.assertEqual(cmd[cmd.index("--old") + 1], "oldsha")

    def test_worker_parser_accepts_old_and_legacy_from_alias(self):
        base = ["--repo", "r", "--runtime", "rt", "--state", "s", "--target", "t"]
        args = update_worker.build_parser().parse_args(base + ["--old", "oldsha"])
        self.assertEqual(args.old, "oldsha")
        args = update_worker.build_parser().parse_args(base + ["--from", "oldsha2"])
        self.assertEqual(args.old, "oldsha2")


class FakeHealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        version = self.server.version_provider()
        body = json.dumps({"ok": True, "version": version}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "自动应用仅支持 Windows 原生运行时")
class UpdateWorkerIntegrationTests(unittest.TestCase):
    """临时 git 仓库 + 裸远端 + 假健康接口，真实执行 update_worker（不接触本机部署）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = self.tmp.name
        self.remote = os.path.join(base, "remote.git")
        os.makedirs(self.remote)
        git(self.remote, "init", "--bare")
        self.repo = make_repo(base)
        git(self.repo, "remote", "add", "origin", self.remote)
        git(self.repo, "push", "-u", "origin", "main")
        self.old = git(self.repo, "rev-parse", "HEAD")
        # 远端新增提交 v2.0.0，然后把本地留在旧提交（真实“有新版本”场景）
        with open(os.path.join(self.repo, "VERSION"), "w", encoding="utf-8") as fh:
            fh.write("2.0.0\n")
        with open(os.path.join(self.repo, "tracked.txt"), "w", encoding="utf-8") as fh:
            fh.write("new\n")
        git(self.repo, "add", "VERSION", "tracked.txt")
        git(self.repo, "commit", "-m", "v2.0.0 update")
        self.target = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "push", "origin", "main")
        git(self.repo, "reset", "--hard", self.old)
        # 运行时与记录型启停脚本
        self.runtime = os.path.join(base, "runtime")
        for d in ("scripts", "run", "data", "logs"):
            os.makedirs(os.path.join(self.runtime, d), exist_ok=True)
        with open(os.path.join(self.runtime, "data", "status-data.json"), "w", encoding="utf-8") as fh:
            json.dump({"users": [], "settings": {}}, fh)
        for name in ("stop", "start"):
            script = os.path.join(self.runtime, "scripts", name + "-watchpost.ps1")
            with open(script, "w", encoding="utf-8") as fh:
                fh.write('$p = Join-Path $PSScriptRoot "..\\run\\events.txt"\n')
                fh.write('Add-Content -LiteralPath $p -Value "%s" -Encoding utf8\n' % name)
        self.state_path = os.path.join(self.runtime, "run", "update-state.json")
        self.server = None
        self.thread = None

    def tearDown(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
        if self.thread:
            self.thread.join(timeout=3)
        self.tmp.cleanup()

    def start_health(self, broken_new=False):
        repo = self.repo
        def provider():
            with open(os.path.join(repo, "VERSION"), encoding="utf-8") as fh:
                v = fh.read().strip()
            if broken_new and v == "2.0.0":
                return "broken"
            return v
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeHealthHandler)
        self.server.version_provider = provider
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return "http://127.0.0.1:%d/api/health" % self.server.server_address[1]

    def write_state(self, job_id):
        with open(self.state_path, "w", encoding="utf-8") as fh:
            json.dump({"jobId": job_id, "phase": "queued", "fromCommit": self.old, "fromVersion": "1.0.0",
                       "targetCommit": self.target, "targetVersion": "2.0.0", "steps": []}, fh)

    def run_worker(self, health_url, timeout=12):
        args = SimpleNamespace(repo=self.repo, runtime=self.runtime, state=self.state_path, target=self.target,
                               old=self.old, target_version="2.0.0", health_url=health_url, health_timeout=1.5)
        result = update_worker.Worker(args).run()
        with open(self.state_path, encoding="utf-8") as fh:
            return result, json.load(fh)

    def events(self):
        p = os.path.join(self.runtime, "run", "events.txt")
        if not os.path.isfile(p):
            return []
        with open(p, encoding="utf-8-sig") as fh:
            return [x.strip() for x in fh if x.strip()]

    def test_fast_forward_update_success(self):
        url = self.start_health()
        self.write_state("upd_success")
        # 走真实 CLI/main（包含 --old 参数解析），与后端子进程调用路径一致
        code = update_worker.main(["--repo", self.repo, "--runtime", self.runtime, "--state", self.state_path,
                                   "--target", self.target, "--old", self.old, "--target-version", "2.0.0",
                                   "--health-url", url, "--health-timeout", "1.5"])
        with open(self.state_path, encoding="utf-8") as fh:
            state = json.load(fh)
        self.assertEqual(code, 0, state)
        self.assertEqual(state["phase"], "success")
        self.assertEqual(state["newVersion"], "2.0.0")
        self.assertIn("更新成功", state["message"])
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.target)
        with open(os.path.join(self.repo, "VERSION"), encoding="utf-8") as fh:
            self.assertEqual(fh.read().strip(), "2.0.0")
        self.assertEqual(self.events(), ["stop", "start"])
        phases = [s["phase"] for s in state["steps"]]
        self.assertIn("preparing", phases)
        self.assertIn("merging", phases)
        self.assertIn("restarting", phases)
        self.assertIn("verifying", phases)
        self.assertEqual(phases[-1], "success")
        backup = state["backupDir"]
        self.assertTrue(os.path.isfile(os.path.join(backup, "status-data.json")))
        self.assertTrue(os.path.isfile(os.path.join(backup, "MANIFEST.json")))
        self.assertTrue(os.path.isfile(os.path.join(self.runtime, "logs", "update.log")))

    def test_failed_new_version_rolls_back(self):
        url = self.start_health(broken_new=True)
        self.write_state("upd_rollback")
        code, state = self.run_worker(url)
        self.assertEqual(code, 1)
        self.assertEqual(state["phase"], "rolled_back", state)
        self.assertTrue(state.get("rolledBack"))
        self.assertIn("回滚", state["message"])
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.old)
        with open(os.path.join(self.repo, "VERSION"), encoding="utf-8") as fh:
            self.assertEqual(fh.read().strip(), "1.0.0")
        self.assertEqual(self.events(), ["stop", "start", "stop", "start"])
        phases = [s["phase"] for s in state["steps"]]
        self.assertIn("rolling_back", phases)
        self.assertEqual(phases[-1], "rolled_back")

    def test_refuses_when_remote_advanced_again(self):
        url = self.start_health(broken_new=True)
        # 目标不再是远端 main 当前提交（远端又前进）→ fetch 后校验直接失败，不改代码、不重启
        with open(os.path.join(self.repo, "VERSION"), "w", encoding="utf-8") as fh:
            fh.write("1.0.0\n")
        self.write_state("upd_stale")
        # 用另一个仓库推进远端：直接在临时 repo 推新提交，再硬回旧提交
        tmpclone = os.path.join(self.tmp.name, "other")
        git(self.tmp.name, "clone", "-b", "main", self.remote, tmpclone)
        git(tmpclone, "config", "user.name", "Other")
        git(tmpclone, "config", "user.email", "other@example.test")
        with open(os.path.join(tmpclone, "VERSION"), "w", encoding="utf-8") as fh:
            fh.write("2.0.1\n")
        git(tmpclone, "add", "VERSION")
        git(tmpclone, "commit", "-m", "newer")
        git(tmpclone, "push", "origin", "main")
        code, state = self.run_worker(url)
        self.assertEqual(code, 1)
        self.assertEqual(state["phase"], "error")
        self.assertIn("远端 main 已更新", state["message"])
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.old)
        self.assertEqual(self.events(), [])  # 没有重启

    def test_start_update_detects_immediate_worker_exit_and_captures_stderr(self):
        """回归：v0.5.0 子进程参数错误立即退出却无日志、任务永挂 queued。"""
        real_repo = os.path.abspath(ROOT)
        original = updater.worker_command
        updater.worker_command = lambda *a, **k: [sys.executable, "-c", "import sys; sys.stderr.write('probe: bad worker argument\\n'); sys.exit(2)"]
        try:
            status = {"updateAvailable": True, "current": {"commit": "c" * 40, "version": "0.5.1", "dirty": False},
                      "remote": {"sha": "a" * 40, "version": "0.5.2"}}
            with self.assertRaises(RuntimeError) as ctx:
                updater.start_update(real_repo, self.runtime, status)
            self.assertIn("退出码 2", str(ctx.exception))
        finally:
            updater.worker_command = original
        with open(self.state_path, encoding="utf-8") as fh:
            job = json.load(fh)
        self.assertEqual(job["phase"], "error")
        self.assertEqual(job["workerExitCode"], 2)
        self.assertIsNotNone(job["finishedAt"])
        self.assertIn("未改动代码", job["message"])
        with open(os.path.join(self.runtime, "logs", "update-worker.log"), encoding="utf-8") as fh:
            self.assertIn("probe: bad worker argument", fh.read())


if __name__ == "__main__":
    unittest.main()
