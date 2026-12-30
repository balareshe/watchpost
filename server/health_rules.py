# Copyright (C) 2026 balareshe（摆烂人生） <https://github.com/balareshe/watchpost>. All rights reserved.
# Licensed under the Watchpost Non-Commercial Source License 1.0 (see LICENSE).
"""Watchpost 健康判定规则（watcher / collector 共用的唯一口径，纯标准库）。

把一次探测结果分成四类，而不是简单「成功 / 失败」：

  healthy      正常：满足全部条件，且耗时低于慢响应预警阈值
  slow         慢响应：满足全部条件（可用），但耗时达到慢响应预警阈值
  degraded     降级：服务可连通、有 HTTP 响应，但未通过非可用性条件
               （例如硬性响应时间上限、正文/响应头断言、证书/域名临期）
  unavailable  不可用：无法连通、无 HTTP 响应、DNS 失败，或 STATUS / CONNECTED 条件失败

事故级别（工单与日历共用）：

  * 不可用（outage）先开「严重 major」工单；持续达到 CRITICAL_MIN_SEC 后升级为「重大 critical」。
  * 可连通但硬条件失败的降级（degraded）在连续达到 DEGRADED_THRESHOLD 次后开「严重 major」。
  * 仅耗时达到 soft 阈值、仍满足全部条件的慢响应，连续达到 SLOW_STREAK 次只记「一般 minor」
    silent 记录，不发邮件。
  * 短时不可用未达到 CRITICAL_MIN_SEC：日历里是「严重 major」（橙色），不是「重大」（红色）；
    只有持续达到门槛才是 critical（红色）。

所有函数无 I/O、无全局状态，方便单元测试和两处服务共用。
"""
import re

HEALTHY = "healthy"
SLOW = "slow"
DEGRADED = "degraded"
UNAVAILABLE = "unavailable"
STATES = (HEALTHY, SLOW, DEGRADED, UNAVAILABLE)

# 证明「服务不可用」的条件类型：连不上、DNS 解析失败、状态码不符合预期
AVAILABILITY_TOKENS = {"STATUS", "CONNECTED", "DNS_RCODE"}
_TOKEN_RE = re.compile(r"\[([A-Z][A-Z0-9_]*)\]")


def _to_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def duration_ms(result):
    """Gatus 的 duration 是纳秒；接受 dict 或直接纳秒值。"""
    raw = result.get("duration") if isinstance(result, dict) else result
    try:
        return max(0.0, float(raw or 0) / 1e6)
    except (TypeError, ValueError):
        return 0.0


def failed_conditions(result):
    """返回未通过的条件原文列表。兼容 API 的 conditionResults 与 DB 映射的 conditions。"""
    raw = result.get("conditionResults")
    if raw is None:
        raw = result.get("conditions")
    out = []
    for item in raw or []:
        if isinstance(item, dict):
            cond = str(item.get("condition") or "")
            ok = bool(item.get("success"))
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            cond, ok = str(item[0] or ""), bool(item[1])
        else:
            continue
        if not ok and cond:
            out.append(cond)
    return out


def condition_tokens(condition):
    return set(_TOKEN_RE.findall(str(condition or "").upper()))


def is_latency_condition(condition):
    return any(token.startswith("RESPONSE_TIME") for token in condition_tokens(condition))


def classify_probe(result, slow_ms=0):
    """把单次探测分类为 healthy / slow / degraded / unavailable。

    slow_ms<=0 关闭慢响应软预警；此时成功探测一律 healthy。
    """
    if not isinstance(result, dict):
        return UNAVAILABLE
    ms = duration_ms(result)
    if bool(result.get("success")):
        if slow_ms and slow_ms > 0 and ms >= slow_ms:
            return SLOW
        return HEALTHY

    status = _to_int(result.get("status"), 0)
    connected = result.get("connected")
    reachable = connected is not False and status > 0
    if not reachable:
        return UNAVAILABLE

    failed = failed_conditions(result)
    tokens = set()
    for cond in failed:
        tokens |= condition_tokens(cond)
    if tokens & AVAILABILITY_TOKENS:
        return UNAVAILABLE
    if failed:
        # 有 HTTP 响应，失败项仅涉及响应时间硬阈值 / 正文 / 头 / 证书等非可用性条件
        return DEGRADED
    # 没有条件明细的旧结果：无法证明可连通以外的降级，保守归为不可用
    return UNAVAILABLE


def states_of(results, slow_ms=0):
    return [classify_probe(item, slow_ms) for item in (results or [])]


def trailing_streak(results, wanted, slow_ms=0):
    """从最新往回数连续 wanted 状态的次数。"""
    count = 0
    for item in reversed(results or []):
        if classify_probe(item, slow_ms) == wanted:
            count += 1
        else:
            break
    return count


def availability_success_streak(results, threshold_ms=1):
    """恢复判定：连续「可用」次数（成功探测，含高于软阈值的慢响应）。"""
    count = 0
    for item in reversed(results or []):
        if bool(item.get("success")):
            count += 1
        else:
            break
    return count


def normal_speed_streak(results, threshold_ms):
    """慢响应恢复判定：连续成功且耗时低于阈值的次数。"""
    count = 0
    for item in reversed(results or []):
        ok = bool(item.get("success"))
        ms = duration_ms(item)
        if ok and threshold_ms and ms < threshold_ms:
            count += 1
        else:
            break
    return count


def outage_severity(duration_sec, critical_min_sec):
    """不可用工单的级别：达到持续门槛才是重大，否则为严重。"""
    try:
        duration = float(duration_sec or 0)
        threshold = max(1.0, float(critical_min_sec or 90))
    except (TypeError, ValueError):
        duration, threshold = 0.0, 90.0
    return "critical" if duration >= threshold else "major"


def collector_incident_severity(category, duration_sec, critical_min_sec):
    """状态页日历/历史事故的级别。

    category: degraded（可连通但硬条件失败）→ 总是 major（严重）
              unavailable（不可用）→ 按持续时间 critical / major
    """
    if category == DEGRADED:
        return "major"
    if category == UNAVAILABLE:
        return outage_severity(duration_sec, critical_min_sec)
    # 未知分类不升级为重大
    return "major"
