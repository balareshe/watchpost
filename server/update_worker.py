#!/usr/bin/env python3
# Copyright (C) 2026 balareshe（摆烂人生） <https://github.com/balareshe/watchpost>. All rights reserved.
# Licensed under the Watchpost Non-Commercial Source License 1.0 (see LICENSE).
"""Watchpost 自动更新执行器（独立进程，仅由 status-api 在管理员确认后启动）。

流程：备份运行时数据/配置 → git fetch origin main → 校验目标提交 → 工作区干净与 fast-forward →
git merge --ff-only → 调运行时 stop/start 脚本重启服务 → 轮询新版本 /api/health →
成功写 success；任一步失败且代码已变更则 git reset --hard 回滚到旧提交并重启旧版本。

只操作本机 git 检出的已跟踪文件；不覆盖未跟踪的 .env、运行时数据、上传物；不 push。
"""
import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request

TZ = dt.timezone(dt.timedelta(hours=8))
ACTIVE = ("queued", "preparing", "fetching", "merging", "restarting", "verifying", "rolling_back")


def now_iso():
    return dt.datetime.now(TZ).isoformat(timespec="seconds")


class Worker:
    def __init__(self, args):
        self.repo = os.path.abspath(args.repo)
        self.runtime = os.path.abspath(args.runtime)
        self.state_path = args.state
        self.target = args.target
        self.old = args.old
        self.target_version_arg = args.target_version or ""
        self.health_url = args.health_url
        self.health_timeout = float(getattr(args, "health_timeout", 50) or 50)
        self.log_path = os.path.join(self.runtime, "logs", "update.log")
        os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
        try:
            with open(self.state_path, encoding="utf-8") as fh:
                self.state = json.load(fh)
        except (OSError, ValueError):
            self.state = {"jobId": "upd_unknown", "startedAt": now_iso()}
        self.state.setdefault("steps", [])

    def log(self, text):
        line = "[%s] %s" % (now_iso(), text)
        try:
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass

    def update(self, phase, message, **extra):
        stamp = now_iso()
        self.state.update(extra)
        self.state["phase"] = phase
        self.state["message"] = message
        self.state["updatedAt"] = stamp
        if phase not in ACTIVE:
            self.state["finishedAt"] = stamp
        self.state["steps"].append({"at": stamp, "phase": phase, "message": message})
        self.state["steps"] = self.state["steps"][-30:]
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(self.state, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, self.state_path)
        self.log("%s: %s" % (phase, message))

    def git(self, *args, timeout=120):
        r = subprocess.run(["git", "-C", self.repo] + list(args), capture_output=True, text=True,
                           timeout=timeout, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            detail = (r.stderr or r.stdout or "").strip().splitlines()
            raise RuntimeError("git %s 失败：%s" % (args[0], (" ".join(detail[-2:]) if detail else "exit %s" % r.returncode)[:300]))
        return (r.stdout or "").strip()

    def head(self):
        return self.git("rev-parse", "HEAD")

    def read_version(self):
        try:
            with open(os.path.join(self.repo, "VERSION"), encoding="utf-8") as fh:
                return fh.read().strip()
        except OSError:
            return ""

    def pwsh(self, script_name, timeout=90):
        script = os.path.join(self.runtime, "scripts", script_name)
        if not os.path.isfile(script):
            raise RuntimeError("缺少运行时脚本 %s" % script_name)
        exe = shutil.which("pwsh") or shutil.which("powershell") or shutil.which("powershell.exe")
        if not exe:
            raise RuntimeError("找不到 PowerShell，无法调用运行时启停脚本")
        r = subprocess.run([exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script],
                           capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
        self.log("script %s exit=%s output=%s" % (script_name, r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()[-400:]))
        if r.returncode != 0:
            raise RuntimeError("%s 返回 %s：%s" % (script_name, r.returncode, ((r.stderr or r.stdout or "").strip()[-200:] or "失败")))

    def health(self, expected, timeout=None):
        timeout = self.health_timeout if timeout is None else timeout
        deadline = time.time() + timeout
        last = ""
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        while time.time() < deadline:
            try:
                with opener.open(self.health_url, timeout=2) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                if data.get("ok") and (not expected or data.get("version") == expected):
                    return True, str(data.get("version") or "")
                last = "健康接口返回 %s，期望版本 %s" % (data.get("version"), expected or "任意")
            except Exception as exc:
                last = str(exc)[:120]
            time.sleep(1)
        return False, last

    def backup(self):
        stamp = dt.datetime.now(TZ).strftime("%Y%m%d-%H%M%S")
        folder = os.path.join(self.runtime, "update-backups", "%s-%s" % (stamp, str(self.state.get("jobId") or "job")[-6:]))
        os.makedirs(folder, exist_ok=True)
        items = [
            (os.path.join(self.runtime, "data", "status-data.json"), "status-data.json", True),
            (os.path.join(self.runtime, "data", "sessions.json"), "sessions.json", False),
            (os.path.join(self.runtime, "config", "Caddyfile"), "Caddyfile", False),
            (os.path.join(self.runtime, "config", "gatus", "config.yaml"), "gatus-config.yaml", False),
            (os.path.join(self.repo, ".env"), "env.bak", False),
        ]
        copied = []
        for src, name, required in items:
            if os.path.isfile(src):
                shutil.copy2(src, os.path.join(folder, name))
                copied.append(name)
            elif required:
                raise RuntimeError("缺少需要备份的文件 %s" % src)
        manifest = {"createdAt": now_iso(), "fromCommit": self.old, "fromVersion": self.state.get("fromVersion"),
                    "files": copied}
        with open(os.path.join(folder, "MANIFEST.json"), "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, ensure_ascii=False, indent=1)
        return folder

    def run(self):
        merged = False
        new_version = self.target_version_arg
        try:
            self.update("preparing", "正在备份运行时数据与配置…")
            backup = self.backup()
            self.update("preparing", "备份完成，正在检查本地仓库状态…", backupDir=backup)
            head_now = self.head()
            if head_now != self.old:
                raise RuntimeError("本地提交在确认后发生变化，请重新检查更新")
            dirty = self.git("status", "--porcelain", "--untracked-files=no")
            if dirty:
                raise RuntimeError("仓库存在未提交的已跟踪修改，拒绝覆盖")
            self.update("fetching", "正在从 GitHub 获取 main 最新提交…")
            self.git("fetch", "origin", "main", timeout=150)
            remote_tip = self.git("rev-parse", "origin/main")
            if remote_tip != self.target:
                raise RuntimeError("远端 main 已更新为 %s，请重新检查更新" % remote_tip[:7])
            # 目标必须是当前 HEAD 的后代，只做 fast-forward
            r = subprocess.run(["git", "-C", self.repo, "merge-base", "--is-ancestor", self.old, self.target], capture_output=True)
            if r.returncode != 0:
                raise RuntimeError("远端提交不是本地提交的后代（分支分叉/本地有未推送提交），无法自动快进更新")
            self.update("merging", "正在快进合并到 %s…" % self.target[:7])
            self.git("merge", "--ff-only", self.target)
            merged = True
            new_head = self.head()
            if new_head != self.target:
                raise RuntimeError("合并后 HEAD 与目标提交不一致")
            new_version = self.read_version() or self.target_version_arg
            self.update("restarting", "代码已更新到 %s，正在重启本机服务…" % (("v" + new_version) if new_version else self.target[:7]),
                        newVersion=new_version, newCommit=new_head)
            self.pwsh("stop-watchpost.ps1")
            time.sleep(1)
            self.pwsh("start-watchpost.ps1")
            expected = new_version or self.target_version_arg
            self.update("verifying", "服务已拉起，正在校验新版本健康状态…")
            ok, detail = self.health(expected)
            if not ok:
                raise RuntimeError("新版本健康校验失败：%s" % detail)
            self.update("success", "更新成功：v%s（%s）。请刷新后台页面以使用新版本。" % (detail, self.target[:7]),
                        newVersion=detail, newCommit=self.target, backupDir=backup)
            return 0
        except Exception as exc:
            self.log("ERROR %r" % (exc,))
            if merged:
                current = ""
                try:
                    current = self.head()
                except Exception:
                    pass
                if current and current != self.old:
                    self.update("rolling_back", "更新失败，正在回滚到 %s…" % self.old[:7], error=str(exc)[:500])
                    try:
                        try:
                            self.pwsh("stop-watchpost.ps1")
                        except Exception:
                            pass
                        time.sleep(1)
                        self.git("reset", "--hard", self.old)
                        self.pwsh("start-watchpost.ps1")
                        old_ver = self.state.get("fromVersion") or ""
                        ok, detail = self.health(old_ver)
                        if ok:
                            self.update("rolled_back", "自动更新失败，已回滚到 v%s（%s）：%s" % (detail or old_ver, self.old[:7], str(exc)[:240]),
                                        rolledBack=True)
                        else:
                            self.update("error", "自动更新失败且回滚后健康校验未通过（%s）：%s" % (detail, str(exc)[:220]), rolledBack=False)
                    except Exception as rb_exc:
                        self.update("error", "自动更新失败，回滚也失败：%s；原错误：%s" % (str(rb_exc)[:200], str(exc)[:200]), rolledBack=False)
                    return 1
            self.update("error", "自动更新失败：%s" % str(exc)[:400])
            return 1


def build_parser():
    parser = argparse.ArgumentParser(description="Watchpost 自动更新执行器")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--runtime", required=True)
    parser.add_argument("--state", required=True)
    parser.add_argument("--target", required=True)
    parser.add_argument("--old", "--from", dest="old", required=True, help="更新前本地提交（--from 为兼容别名）")
    parser.add_argument("--target-version", default="")
    parser.add_argument("--health-timeout", type=float, default=50)
    parser.add_argument("--health-url", default=os.environ.get("WATCHPOST_UPDATE_HEALTH_URL") or "http://127.0.0.1:8099/api/health")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    return Worker(args).run()


if __name__ == "__main__":
    sys.exit(main())
