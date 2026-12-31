# Copyright (C) 2026 balareshe（摆烂人生） <https://github.com/balareshe/watchpost>. All rights reserved.
# Licensed under the Watchpost Non-Commercial Source License 1.0 (see LICENSE).
"""Watchpost 系统更新：检测 GitHub 仓库更新并启动本机自动更新任务（纯标准库）。

只做两个动作：
  * check_updates()  读取当前 git 检出与本仓库 GitHub main 最新提交比较（30 秒缓存，可强制刷新）
  * start_update()   管理员确认后，以独立进程启动 update_worker.py 执行备份→快进合并→重启→健康校验

安全边界：
  * 只允许更新到 GitHub origin/main 的实际提交（40 位 SHA 白名单校验），只接受 fast-forward，
    不覆盖本地已跟踪修改，不强制 push，不执行任意命令；
  * 自动应用只在 Windows 原生 git 部署（watchpost-local 运行时脚本存在）启用；
    Docker 镜像部署只能检测，页面会给出 `docker compose pull && docker compose up -d` 的指引；
  * 任务状态写入运行时 run/update-state.json，状态接口/更新页轮询它；worker 独立于 status-api 进程，
    status-api 被重启终止后 worker 仍继续。
"""
import datetime as dt
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

TZ = dt.timezone(dt.timedelta(hours=8))
REPO_SLUG = (os.environ.get("WATCHPOST_UPDATE_REPO") or "balareshe/watchpost").strip().strip("/")
GITHUB_API = "https://api.github.com"
CACHE_SEC = 30
ACTIVE_PHASES = ("queued", "preparing", "fetching", "merging", "restarting", "verifying", "rolling_back")

# 作者/仓库信息（只读展示；所有人为 GitHub 仓库 owner，作者为仓库提交作者）
PROJECT_INFO = {
    "name": "Watchpost（哨塔）",
    "repository": "https://github.com/balareshe/watchpost",
    "repositoryLabel": "github.com/balareshe/watchpost",
    "owner": "balareshe（摆烂人生）",
    "ownerUrl": "https://github.com/balareshe",
    "author": "balareshe（摆烂人生）",
    "authorUrl": "https://github.com/balareshe",
    "blog": "https://blog.umrc.cn",
    "blogLabel": "blog.umrc.cn",
    "license": "Watchpost 非商业源代码许可协议 1.0（源代码开放，非商业使用）",
}

_cache = {"at": 0.0, "repo": "", "data": None}


def now_iso():
    return dt.datetime.now(TZ).isoformat(timespec="seconds")


def _run(repo, args, timeout=20, text=True):
    return subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=text,
                          timeout=timeout, encoding="utf-8" if text else None, errors="replace" if text else None)


def _git_out(repo, args, timeout=20):
    try:
        r = _run(repo, args, timeout=timeout)
    except Exception as exc:
        return None, str(exc)
    if r.returncode != 0:
        return None, (r.stderr or r.stdout or "").strip()[:300]
    return (r.stdout or "").strip(), ""


def local_info(repo):
    version = "dev"
    try:
        with open(os.path.join(repo, "VERSION"), encoding="utf-8") as fh:
            version = fh.read().strip() or "dev"
    except OSError:
        pass
    sha, err = _git_out(repo, ["rev-parse", "HEAD"])
    info = {"version": version, "commit": sha or "", "short": (sha or "")[:7], "branch": "",
            "subject": "", "date": "", "author": "", "dirty": False, "git": bool(sha)}
    if not sha:
        info["gitError"] = err or "not a git worktree"
        return info
    branch, _ = _git_out(repo, ["rev-parse", "--abbrev-ref", "HEAD"])
    if branch and branch != "HEAD":
        info["branch"] = branch
    raw, _ = _git_out(repo, ["log", "-1", "--format=%s%x1f%cs%x1f%an"])
    if raw:
        parts = raw.split("\x1f")
        info["subject"] = parts[0] if len(parts) > 0 else ""
        info["date"] = parts[1] if len(parts) > 1 else ""
        info["author"] = parts[2] if len(parts) > 2 else ""
    status, _ = _git_out(repo, ["status", "--porcelain", "--untracked-files=no"])
    info["dirty"] = bool(status)
    return info


def _http_text(url, headers=None, timeout=8):
    req = urllib.request.Request(url, headers={"User-Agent": "Watchpost-Updater/1.0", "Accept": "application/vnd.github+json"})
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def _http_json(url, timeout=8):
    return json.loads(_http_text(url, timeout=timeout))


def runtime_mode(repo, runtime_dir):
    """返回 (applySupported, mode, hint)。"""
    runtime_dir = runtime_dir or ""
    scripts = os.path.join(runtime_dir, "scripts") if runtime_dir else ""
    worker = os.path.join(repo, "server", "update_worker.py")
    if os.name == "nt" and runtime_dir and os.path.isdir(scripts) \
            and os.path.isfile(os.path.join(scripts, "stop-watchpost.ps1")) \
            and os.path.isfile(os.path.join(scripts, "start-watchpost.ps1")) and os.path.isfile(worker):
        return True, "native-windows", "确认后将自动备份数据、拉取并快进合并代码、重启本机服务并校验健康；失败自动回滚。"
    return False, "manual", "当前为容器/非 Windows 原生部署：可在此检测更新，但请手动执行 docker compose pull && docker compose up -d 升级镜像（或按你的部署方式更新）。"


def job_file(runtime_dir):
    return os.path.join(runtime_dir, "run", "update-state.json") if runtime_dir else ""


def read_job(runtime_dir):
    path = job_file(runtime_dir)
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            job = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(job, dict):
        return None
    if job.get("phase") in ACTIVE_PHASES:
        try:
            updated = dt.datetime.fromisoformat(job.get("updatedAt") or job.get("startedAt") or "")
            if updated.tzinfo is None:
                updated = updated.replace(tzinfo=TZ)
            if (dt.datetime.now(TZ) - updated).total_seconds() > 900:
                job = dict(job)
                job["phase"] = "error"
                job["message"] = "更新任务超过 15 分钟没有进展，可能已中断；请查看服务器日志并重新检查更新。"
                job["stale"] = True
        except (TypeError, ValueError):
            pass
    return job


def write_job(runtime_dir, job):
    path = job_file(runtime_dir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(job, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _remote_commit():
    """优先 GitHub API 获取 main 最新提交；失败退回 git ls-remote（仅 sha）。"""
    url = "%s/repos/%s/commits/main" % (GITHUB_API, REPO_SLUG)
    try:
        d = _http_json(url, timeout=8)
        sha = str(d.get("sha") or "")
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise ValueError("GitHub API returned invalid sha")
        commit = d.get("commit") or {}
        author = commit.get("author") or {}
        remote = {"sha": sha, "short": sha[:7], "message": (commit.get("message") or "").strip(),
                  "date": author.get("date") or "", "author": (author.get("name") or ""),
                  "htmlUrl": d.get("html_url") or "%s/%s/commit/%s" % ("https://github.com", REPO_SLUG, sha),
                  "source": "github-api"}
        try:
            v = _http_text("https://raw.githubusercontent.com/%s/%s/VERSION" % (REPO_SLUG, sha), timeout=5).strip()
            remote["version"] = v if re.fullmatch(r"[0-9A-Za-z._+-]{1,32}", v) else ""
        except Exception:
            remote["version"] = ""
        return remote, ""
    except Exception as api_exc:
        # 回退到 git ls-remote（只读、不修改本地仓库）
        try:
            r = subprocess.run(["git", "ls-remote", "https://github.com/%s.git" % REPO_SLUG, "refs/heads/main"],
                               capture_output=True, text=True, timeout=12, encoding="utf-8", errors="replace")
            if r.returncode == 0 and r.stdout.strip():
                sha = r.stdout.strip().split()[0]
                if re.fullmatch(r"[0-9a-f]{40}", sha):
                    return {"sha": sha, "short": sha[:7], "message": "", "date": "", "author": "",
                            "htmlUrl": "https://github.com/%s/commit/%s" % (REPO_SLUG, sha), "source": "git-ls-remote", "version": ""}, ""
            raise RuntimeError((r.stderr or r.stdout or "ls-remote failed").strip()[:200])
        except Exception as git_exc:
            return None, "无法连接 GitHub 检查更新（%s；%s）" % (str(api_exc)[:120], str(git_exc)[:120])


def check_updates(repo, runtime_dir=None, refresh=False):
    cache_key = os.path.abspath(repo)
    now = time.time()
    if not refresh and _cache["data"] and _cache["repo"] == cache_key and now - _cache["at"] < CACHE_SEC:
        return _cache["data"]
    local = local_info(repo)
    supported, mode, hint = runtime_mode(repo, runtime_dir)
    job = read_job(runtime_dir)
    result = {
        "ok": True, "checkedAt": now_iso(), "current": local, "remote": None,
        "updateAvailable": False, "status": "up_to_date",
        "applySupported": supported, "applyMode": mode, "applyHint": hint,
        "job": job, "project": dict(PROJECT_INFO, repoSlug=REPO_SLUG),
    }
    if not local.get("git"):
        result.update(ok=False, status="error", error="当前部署不是 git 检出或有未提交的已跟踪改动，无法自动检测版本。")
        _cache.update(at=now, repo=cache_key, data=result)
        return result
    remote, err = _remote_commit()
    if not remote:
        result.update(ok=False, status="error", error=err or "检查更新失败")
        result["current"]["dirty"] = local.get("dirty", False)
        _cache.update(at=now, repo=cache_key, data=result)
        return result
    result["remote"] = remote
    if remote["sha"] == local["commit"]:
        result["status"] = "up_to_date"
    else:
        # 若远端提交已经是本地 HEAD 的祖先，说明只是本地有尚未推送的提交，绝不提示“降级更新”
        behind = _run(repo, ["merge-base", "--is-ancestor", remote["sha"], local["commit"]], timeout=10)
        if behind.returncode == 0:
            result["status"] = "local_ahead"
            result["localAhead"] = True
        else:
            result["status"] = "update_available"
            result["updateAvailable"] = True
    if local.get("dirty"):
        result["applySupported"] = False
        result["applyHint"] = "检测到仓库有未提交的已跟踪修改；为避免覆盖本地改动，自动更新已停用，请先自行提交/还原。"
    _cache.update(at=now, repo=cache_key, data=result)
    return result


def start_update(repo, runtime_dir, status):
    """status 为刚检查的结果；只允许快进到远端 main 当前提交。返回初始 job。"""
    local = status.get("current") or {}
    remote = status.get("remote") or {}
    if not status.get("updateAvailable") or not remote.get("sha"):
        raise RuntimeError("当前已是最新版本，无需更新。")
    supported, mode, hint = runtime_mode(repo, runtime_dir)
    if not supported:
        raise RuntimeError(hint)
    if local.get("dirty"):
        raise RuntimeError("仓库有未提交的已跟踪修改，拒绝自动更新。")
    old = read_job(runtime_dir)
    if old and old.get("phase") in ACTIVE_PHASES:
        try:
            stamp = dt.datetime.fromisoformat(old.get("updatedAt") or old.get("startedAt") or "")
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=TZ)
            if (dt.datetime.now(TZ) - stamp).total_seconds() <= 900:
                raise RuntimeError("已有更新任务正在进行，请等待完成。")
        except (TypeError, ValueError):
            pass
    target = remote["sha"]
    if not re.fullmatch(r"[0-9a-f]{40}", target):
        raise RuntimeError("远端提交标识无效。")
    worker = os.path.join(repo, "server", "update_worker.py")
    if not os.path.isfile(worker):
        raise RuntimeError("缺少更新执行器 server/update_worker.py")
    state_path = job_file(runtime_dir)
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    job = {
        "jobId": "upd_" + secrets.token_hex(8), "phase": "queued", "message": "已收到确认，正在启动更新任务…",
        "fromCommit": local.get("commit") or "", "fromVersion": local.get("version") or "",
        "targetCommit": target, "targetVersion": remote.get("version") or "",
        "startedAt": now_iso(), "updatedAt": now_iso(), "finishedAt": None, "steps": [],
    }
    write_job(runtime_dir, job)
    cmd = worker_command(sys.executable, worker, repo, runtime_dir, state_path, target,
                         local.get("commit") or "", remote.get("version") or "")
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    # 保留 worker 的启动错误输出：参数错误/导入异常等发生在 worker 自己写 update.log 之前，
    # 必须落到 update-worker.log，否则任务会停在 queued 且没有诊断信息。
    logs_dir = os.path.join(runtime_dir, "logs")
    os.makedirs(logs_dir, exist_ok=True)
    worker_log = os.path.join(logs_dir, "update-worker.log")
    log_fh = open(worker_log, "a", encoding="utf-8", buffering=1)
    kwargs = {"cwd": repo, "env": env, "stdin": subprocess.DEVNULL, "stdout": log_fh,
              "stderr": subprocess.STDOUT, "close_fds": True}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(cmd, **kwargs)
    except Exception as exc:
        job["phase"] = "error"
        job["message"] = "无法启动更新进程：%s" % exc
        job["updatedAt"] = now_iso()
        job["finishedAt"] = job["updatedAt"]
        write_job(runtime_dir, job)
        raise RuntimeError(job["message"])
    finally:
        log_fh.close()
    # 立即退出的子进程（例如参数/导入错误）不再让任务永久停在 queued。
    time.sleep(0.25)
    exit_code = proc.poll()
    if exit_code is not None:
        latest = read_job(runtime_dir)
        if exit_code != 0:
            message = "更新进程启动后立即退出（退出码 %s），未改动代码；详情见 logs/update-worker.log。" % exit_code
            job.update(phase="error", message=message, updatedAt=now_iso(), finishedAt=now_iso(),
                       workerExitCode=exit_code, workerLog="logs/update-worker.log")
            job["steps"].append({"at": job["updatedAt"], "phase": "error", "message": message})
            write_job(runtime_dir, job)
            raise RuntimeError(message)
        if latest and latest.get("jobId") == job["jobId"]:
            return latest
    _cache.update(at=0.0, repo="", data=None)
    return read_job(runtime_dir) or job


def worker_command(python_exe, worker, repo, runtime_dir, state_path, target, old, target_version=""):
    """构造 worker 命令行（独立函数供测试确认参数名与后端一致）。"""
    return [python_exe, "-u", worker, "--repo", repo, "--runtime", runtime_dir, "--state", state_path,
            "--target", target, "--old", old, "--target-version", target_version]
