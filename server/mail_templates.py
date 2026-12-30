# Copyright (C) 2026 balareshe（摆烂人生） <https://github.com/balareshe/watchpost>. All rights reserved.
# Licensed under the Watchpost Non-Commercial Source License 1.0 (see LICENSE).
"""Watchpost 事务邮件模板（纯标准库）。

设计约束（为了在手机与多端邮件客户端里稳定显示）：
  * 只用 table 布局，不用 flex / grid / position；Outlook 桌面端也能渲染
  * 关键样式内联；移动端增强放在 <style> 的媒体查询里，作为渐进增强
  * 宽度流式：width:100%; max-width:600px + MSO 条件注释固定 600px
  * 不加载外部图片 / 字体 / 脚本；深色文字在浅色底上，不依赖暗黑模式反色
  * 每封邮件都带纯文本替代版本（由调用方用 *text() 函数生成）
"""
import html

# ---- 设计 token（邮件客户端不支持 CSS 变量，统一在这里定义后内联） ----
PALETTE = {
    "page": "#f3f4f1",
    "card": "#ffffff",
    "ink": "#1b1f23",
    "ink2": "#4b5563",
    "ink3": "#77808b",
    "line": "#e3e6e3",
    "soft": "#f6f7f4",
    "dark": "#1f2328",
    "on_dark": "#ffffff",
    "on_dark_soft": "#b8c0c8",
    "accent": "#15803d",
    "accent_text": "#ffffff",
    "ok_bg": "#eef7f0",
    "ok_fg": "#166534",
    "ok_line": "#b7dcc2",
    "warn_bg": "#fff7ed",
    "warn_fg": "#9a4a0b",
    "warn_line": "#f2d1a8",
    "bad_bg": "#fef2f2",
    "bad_fg": "#b42318",
    "bad_line": "#f5c2bd",
    "info_bg": "#eff6ff",
    "info_fg": "#1d4ed8",
    "info_line": "#bfdbfe",
}
FONT_SANS = ("-apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC',"
             "'Hiragino Sans GB','Microsoft YaHei',Arial,sans-serif")
FONT_MONO = "ui-monospace,SFMono-Regular,Consolas,'Liberation Mono',Menlo,monospace"


def _e(value):
    return html.escape(str(value if value is not None else ""), quote=True)


def _multiline(value):
    return _e(value).replace("\r\n", "\n").replace("\n", "<br>")


def _style_sheet(p):
    return (
        "<style>"
        "html,body{margin:0 !important;padding:0 !important;width:100% !important;}"
        "body{-webkit-text-size-adjust:100%;-ms-text-size-adjust:100%;}"
        "table{border-collapse:collapse !important;mso-table-lspace:0pt;mso-table-rspace:0pt;}"
        "img{border:0;line-height:100%;outline:none;text-decoration:none;-ms-interpolation-mode:bicubic;}"
        "a{text-decoration:none;}"
        "@media only screen and (max-width:620px){"
        ".wp-page{padding:16px 8px !important;}"
        ".wp-card{border-radius:14px !important;}"
        ".wp-head{padding:18px 20px !important;}"
        ".wp-pad{padding:26px 20px 24px !important;}"
        ".wp-title{font-size:22px !important;line-height:1.35 !important;}"
        ".wp-lead{font-size:15px !important;}"
        ".wp-code{font-size:32px !important;letter-spacing:7px !important;padding-left:7px !important;}"
        ".wp-btn{display:block !important;width:auto !important;text-align:center !important;}"
        ".wp-detail-label{width:88px !important;}"
        ".wp-hide-mobile{display:none !important;}"
        ".wp-foot{padding:18px 8px 0 !important;}"
        "}"
        "</style>"
    )


def _shell(preheader, header_tag, body_html):
    """所有模板共用的外框：浅中性背景 + 深色品牌头 + 白色内容卡 + 页脚。"""
    p = PALETTE
    doc = (
        "<!DOCTYPE html>"
        "<html lang=\"zh-CN\" xmlns=\"http://www.w3.org/1999/xhtml\">"
        "<head>"
        "<meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
        "<meta http-equiv=\"X-UA-Compatible\" content=\"IE=edge\">"
        "<meta name=\"x-apple-disable-message-reformatting\">"
        "<meta name=\"format-detection\" content=\"telephone=no,address=no,email=no,date=no\">"
        "<meta name=\"color-scheme\" content=\"light\">"
        "<meta name=\"supported-color-schemes\" content=\"light\">"
        "<title>Watchpost 哨塔</title>"
        "<!--[if mso]><style>table,td,a,h1,p{font-family:Arial,'Microsoft YaHei',sans-serif !important;}</style><![endif]-->"
        "@@WP_STYLE@@"
        "</head>"
        "<body style=\"margin:0;padding:0;background-color:%(page)s;-webkit-text-size-adjust:100%%;\">"
        "<div style=\"display:none;font-size:1px;line-height:1px;max-height:0;max-width:0;opacity:0;overflow:hidden;mso-hide:all;color:%(page)s;\">%(pre)s</div>"
        "<table role=\"presentation\" width=\"100%%\" cellpadding=\"0\" cellspacing=\"0\" border=\"0\" bgcolor=\"%(page)s\" style=\"background-color:%(page)s;\">"
        "<tr><td align=\"center\" class=\"wp-page\" style=\"padding:32px 12px;\">"
        "<!--[if mso | IE]><table role=\"presentation\" width=\"600\" align=\"center\" cellpadding=\"0\" cellspacing=\"0\" border=\"0\"><tr><td><![endif]-->"
        "<table role=\"presentation\" class=\"wp-card\" width=\"100%%\" cellpadding=\"0\" cellspacing=\"0\" border=\"0\" style=\"width:100%%;max-width:600px;background-color:%(card)s;border:1px solid %(line)s;border-radius:18px;overflow:hidden;\">"
        # 品牌头
        "<tr><td class=\"wp-head\" bgcolor=\"%(dark)s\" style=\"background-color:%(dark)s;padding:20px 32px;\">"
        "<table role=\"presentation\" width=\"100%%\" cellpadding=\"0\" cellspacing=\"0\" border=\"0\"><tr>"
        "<td style=\"font-family:%(sans)s;font-size:16px;line-height:24px;font-weight:700;color:%(on_dark)s;letter-spacing:.02em;\">"
        "Watchpost&nbsp;<span style=\"font-weight:400;color:%(on_dark_soft)s;\">/ 哨塔</span></td>"
        "<td class=\"wp-hide-mobile\" align=\"right\" style=\"font-family:%(sans)s;font-size:11px;line-height:16px;font-weight:600;color:%(on_dark_soft)s;letter-spacing:.12em;text-transform:uppercase;\">%(tag)s</td>"
        "</tr></table></td></tr>"
        # 正文
        "<tr><td class=\"wp-pad\" style=\"padding:32px 32px 30px;\">%(body)s</td></tr>"
        "</table>"
        "<!--[if mso | IE]></td></tr></table><![endif]-->"
        # 页脚
        "<table role=\"presentation\" class=\"wp-foot\" width=\"100%%\" cellpadding=\"0\" cellspacing=\"0\" border=\"0\" style=\"width:100%%;max-width:600px;\">"
        "<tr><td align=\"center\" class=\"wp-foot\" style=\"padding:20px 16px 0;font-family:%(sans)s;font-size:12px;line-height:20px;color:%(ink3)s;\">"
        "此邮件由 <span style=\"color:%(ink2)s;font-weight:600;\">Watchpost 哨塔</span> 自动发送，请勿直接回复。<br>"
        "如需帮助，请联系站点管理员。"
        "</td></tr></table>"
        "</td></tr></table></body></html>"
    ) % {
        "page": p["page"], "card": p["card"], "line": p["line"], "dark": p["dark"],
        "on_dark": p["on_dark"], "on_dark_soft": p["on_dark_soft"], "sans": FONT_SANS,
        "ink2": p["ink2"], "ink3": p["ink3"], "pre": _e(preheader), "tag": _e(header_tag),
        "body": body_html,
    }
    # 样式表最后替换进去：CSS 里的 % 不参与上面的 %-格式化
    return doc.replace("@@WP_STYLE@@", _style_sheet(p))


def _eyebrow(text, color_key="ink2"):
    p = PALETTE
    return (
        "<div style=\"font-family:%s;font-size:12px;line-height:18px;font-weight:700;"
        "letter-spacing:.1em;color:%s;margin:0 0 12px;\">%s</div>"
        % (FONT_SANS, p[color_key], _e(text))
    )


def _title(text):
    p = PALETTE
    return (
        "<h1 class=\"wp-title\" style=\"margin:0 0 16px;font-family:%s;font-size:26px;line-height:34px;"
        "font-weight:700;color:%s;letter-spacing:-.01em;\">%s</h1>"
        % (FONT_SANS, p["ink"], _e(text))
    )


def _paragraph(text, color_key="ink2", size=15, margin_bottom=16):
    p = PALETTE
    return (
        "<p class=\"wp-lead\" style=\"margin:0 0 %dpx;font-family:%s;font-size:%dpx;line-height:26px;color:%s;\">%s</p>"
        % (margin_bottom, FONT_SANS, size, p[color_key], text)
    )


def _button(url, label):
    p = PALETTE
    if not url or not (str(url).startswith("https://") or str(url).startswith("http://")):
        return ""
    return (
        "<table role=\"presentation\" cellpadding=\"0\" cellspacing=\"0\" border=\"0\" style=\"margin:24px 0 0;\">"
        "<tr><td align=\"center\" bgcolor=\"%s\" style=\"background-color:%s;border-radius:10px;\">"
        "<a class=\"wp-btn\" href=\"%s\" target=\"_blank\" rel=\"noopener\" "
        "style=\"display:inline-block;padding:13px 24px;font-family:%s;font-size:14px;line-height:20px;"
        "font-weight:700;color:%s;text-decoration:none;border-radius:10px;\">%s&nbsp;&nbsp;→</a>"
        "</td></tr></table>"
        % (p["accent"], p["accent"], _e(url), FONT_SANS, p["accent_text"], _e(label))
    )


def _notice(text):
    p = PALETTE
    return (
        "<table role=\"presentation\" width=\"100%%\" cellpadding=\"0\" cellspacing=\"0\" border=\"0\" style=\"margin:24px 0 0;\">"
        "<tr><td style=\"background-color:%s;border:1px solid %s;border-radius:10px;padding:13px 16px;"
        "font-family:%s;font-size:13px;line-height:22px;color:%s;\">%s</td></tr></table>"
        % (p["soft"], p["line"], FONT_SANS, p["ink2"], text)
    )


def _details(rows):
    """rows: [(label, value_html)]；value_html 是已转义的可信 HTML 片段。"""
    p = PALETTE
    cells = []
    count = len(rows)
    for index, (label, value_html) in enumerate(rows):
        border = "" if index == count - 1 else "border-bottom:1px solid %s;" % p["line"]
        cells.append(
            "<tr>"
            "<td class=\"wp-detail-label\" valign=\"top\" style=\"width:104px;padding:11px 12px 11px 0;%s"
            "font-family:%s;font-size:13px;line-height:22px;color:%s;white-space:nowrap;\">%s</td>"
            "<td valign=\"top\" style=\"padding:11px 0;%sfont-family:%s;font-size:14px;line-height:22px;color:%s;font-weight:600;word-break:break-word;\">%s</td>"
            "</tr>" % (border, FONT_SANS, p["ink3"], _e(label), border, FONT_SANS, p["ink"], value_html)
        )
    return (
        "<table role=\"presentation\" width=\"100%%\" cellpadding=\"0\" cellspacing=\"0\" border=\"0\" "
        "style=\"width:100%%;margin:22px 0 0;background-color:%s;border:1px solid %s;border-radius:12px;\">"
        "<tr><td style=\"padding:8px 16px;\">"
        "<table role=\"presentation\" width=\"100%%\" cellpadding=\"0\" cellspacing=\"0\" border=\"0\" style=\"width:100%%;\">%s</table>"
        "</td></tr></table>" % (p["card"], p["line"], "".join(cells))
    )


def _pill(text, bg_key, fg_key, line_key):
    p = PALETTE
    return (
        "<span style=\"display:inline-block;padding:2px 10px;border-radius:999px;background-color:%s;"
        "border:1px solid %s;color:%s;font-size:12px;line-height:20px;font-weight:600;\">%s</span>"
        % (p[bg_key], p[line_key], p[fg_key], _e(text))
    )


# ---------------- 验证码类邮件（邮箱绑定 / 密码重置） ----------------

_CODE_COPY = {
    "verify_email": {
        "tag": "Security · 邮箱验证",
        "eyebrow": "账号安全 / 邮箱验证",
        "title": "验证你的邮箱地址",
        "lead": "你正在为 <strong style=\"color:%s;\">%s</strong> 的后台账号绑定邮箱。请在验证页面输入下面的 6 位验证码：",
        "expiry": "验证码 %d 分钟内有效，仅可使用一次。",
        "notice": "请勿将验证码转发或告诉他人。如果不是你本人操作，忽略这封邮件即可，你的账号不会被更改。",
        "plain_lead": "你正在为 %s 的后台账号绑定邮箱。请在验证页面输入下面的 6 位验证码：",
    },
    "reset_password": {
        "tag": "Security · 密码重置",
        "eyebrow": "账号安全 / 密码重置",
        "title": "重置你的后台密码",
        "lead": "我们收到了重置 <strong style=\"color:%s;\">%s</strong> 后台密码的请求。请在重置页面输入下面的 6 位验证码：",
        "expiry": "验证码 %d 分钟内有效，仅可使用一次。",
        "notice": "如果你没有申请重置密码，请忽略这封邮件，你的密码不会被修改。切勿把验证码透露给任何人。",
        "plain_lead": "我们收到了重置 %s 后台密码的请求。请在重置页面输入下面的 6 位验证码：",
    },
}


def code_email(site_name, purpose, code, expires_minutes=10):
    """返回 (html, plain_text)。purpose: verify_email | reset_password。"""
    cfg = _CODE_COPY[purpose]
    p = PALETTE
    site = str(site_name or "Watchpost").strip() or "Watchpost"
    minutes = int(expires_minutes)
    lead_html = cfg["lead"] % (p["ink"], _e(site))
    code_html = (
        "<table role=\"presentation\" width=\"100%%\" cellpadding=\"0\" cellspacing=\"0\" border=\"0\" style=\"margin:22px 0 12px;\">"
        "<tr><td align=\"center\" bgcolor=\"%s\" style=\"background-color:%s;border:1px solid %s;border-radius:12px;padding:24px 12px;\">"
        "<div class=\"wp-code\" style=\"font-family:%s;font-size:38px;line-height:44px;font-weight:700;color:%s;"
        "letter-spacing:12px;padding-left:12px;mso-line-height-rule:exactly;\">%s</div>"
        "</td></tr></table>" % (p["soft"], p["soft"], p["line"], FONT_MONO, p["ink"], _e(code))
    )
    expiry_html = (
        "<p style=\"margin:0 0 0;text-align:center;font-family:%s;font-size:13px;line-height:22px;color:%s;\">%s</p>"
        % (FONT_SANS, p["ink3"], _e(cfg["expiry"] % minutes))
    )
    body = (
        _eyebrow(cfg["eyebrow"]) + _title(cfg["title"]) + _paragraph(lead_html) +
        code_html + expiry_html + _notice(_e(cfg["notice"]))
    )
    html_doc = _shell("%s：你的验证码是 %s（%d 分钟内有效）" % (cfg["title"], code, minutes), cfg["tag"], body)
    plain = "\n".join([
        "Watchpost 哨塔 · %s" % cfg["title"],
        "",
        cfg["plain_lead"] % site,
        "",
        "验证码：%s" % code,
        "",
        cfg["expiry"] % minutes,
        cfg["notice"],
        "",
        "——",
        "此邮件由 %s 的 Watchpost 哨塔自动发送，请勿直接回复。" % site,
    ])
    return html_doc, plain


def verify_email_message(site_name, code, expires_minutes=10):
    return code_email(site_name, "verify_email", code, expires_minutes)


def password_reset_message(site_name, code, expires_minutes=10):
    return code_email(site_name, "reset_password", code, expires_minutes)


# ---------------- 事件通知邮件 ----------------

_SEVERITY = {
    "critical": ("不可用", "bad_bg", "bad_fg", "bad_line"),
    "major": ("严重", "bad_bg", "bad_fg", "bad_line"),
    "minor": ("一般异常", "warn_bg", "warn_fg", "warn_line"),
    "info": ("提示", "info_bg", "info_fg", "info_line"),
    "maintenance": ("维护", "info_bg", "info_fg", "info_line"),
    "resolved": ("已恢复", "ok_bg", "ok_fg", "ok_line"),
}


def severity_badge(label, key="minor"):
    _, bg, fg, line = _SEVERITY.get(key, _SEVERITY["minor"])
    return _pill(label or _SEVERITY.get(key, _SEVERITY["minor"])[0], bg, fg, line)


def incident_email(site_name, title, message_text, components="—", severity_label="一般异常",
                   severity_key="minor", status_label="", time_text="", url="", resolved=False, escalated=False):
    """返回 (html, plain_text)。message_text 是模板替换后的纯文本正文。"""
    p = PALETTE
    site = str(site_name or "Watchpost").strip() or "Watchpost"
    if resolved:
        eyebrow, tag = "服务恢复通知", "Status · 恢复通知"
    elif escalated:
        eyebrow, tag = "服务异常升级", "Status · 升级为重大"
    else:
        eyebrow, tag = "服务异常通知", "Status · 异常通知"
    sev = severity_badge(severity_label, "resolved" if resolved else severity_key)
    rows = [
        ("受影响服务", _e(components or "—")),
        ("严重程度", sev),
        ("当前状态", _e(status_label or "—")),
        ("记录时间", _e(time_text or "—")),
    ]
    message_html = (
        "<table role=\"presentation\" width=\"100%%\" cellpadding=\"0\" cellspacing=\"0\" border=\"0\" style=\"margin:0 0 4px;\">"
        "<tr><td style=\"font-family:%s;font-size:15px;line-height:27px;color:%s;\">%s</td></tr></table>"
        % (FONT_SANS, p["ink2"], _multiline(message_text))
    )
    body = (
        _eyebrow(eyebrow, "ok_fg" if resolved else ("bad_fg" if escalated else "ink2")) + _title(title) + message_html +
        _details(rows) + _button(url, "查看事件详情")
    )
    plain_lines = [
        "Watchpost 哨塔 · %s" % eyebrow,
        "",
        title,
        "",
        message_text,
        "",
        "受影响服务：%s" % (components or "—"),
        "严重程度：%s" % severity_label,
        "当前状态：%s" % (status_label or "—"),
        "记录时间：%s" % (time_text or "—"),
    ]
    if url:
        plain_lines += ["", "查看事件详情：%s" % url]
    plain_lines += ["", "——", "此邮件由 %s 的 Watchpost 哨塔自动发送，请勿直接回复。" % site]
    html_doc = _shell("%s｜%s" % (eyebrow, title), tag, body)
    return html_doc, "\n".join(plain_lines)


# ---------------- 测试邮件 ----------------

def test_email(site_name, time_text="", url=""):
    p = PALETTE
    site = str(site_name or "Watchpost").strip() or "Watchpost"
    body = (
        _eyebrow("邮件服务 / SMTP 测试") +
        _title("邮件通道测试成功") +
        _paragraph("如果你看到这封邮件，说明后台的 SMTP 配置可用。事件告警、邮箱验证与密码重置都将通过这套响应式模板送达。") +
        _details([
            ("发件站点", _e(site)),
            ("发送时间", _e(time_text or "—")),
            ("模板特性", "响应式布局 · 纯文本兼容"),
        ]) +
        _button(url, "打开管理后台") +
        _notice("这是一封由管理员手动触发的测试邮件，无需回复。")
    )
    plain = "\n".join([
        "Watchpost 哨塔 · 邮件通道测试成功",
        "",
        "如果你看到这封邮件，说明后台的 SMTP 配置可用。",
        "发件站点：%s" % site,
        "发送时间：%s" % (time_text or "—"),
        "",
        "管理后台：%s" % url if url else "",
        "",
        "——",
        "此邮件由 Watchpost 哨塔自动发送，请勿直接回复。",
    ])
    return _shell("邮件通道测试成功｜%s" % site, "Mail · 配置测试", body), plain
