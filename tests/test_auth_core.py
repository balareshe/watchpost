# -*- coding: utf-8 -*-
"""认证原语单元测试：python -m unittest discover -s tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))
import auth_core as auth  # noqa: E402
import mail_templates as mailtmpl  # noqa: E402
import app as watchpost_app  # noqa: E402


GOOD_PW = "Root-Admin-Pass-2026!AbCdEfGhIjKlMnOpQrStUvWx0123456789"


class PasswordPolicyTests(unittest.TestCase):
    def test_accepts_exact_boundaries(self):
        base = "Aa1"
        for length in (30, 128):
            pw = base + "b" * (length - len(base))
            self.assertEqual(len(pw), length)
            got, err = auth.validate_password(pw)
            self.assertEqual(err, "")
            self.assertEqual(got, pw)

    def test_rejects_outside_length(self):
        for length in (29, 129):
            pw = "Aa1" + "b" * (length - 3)
            _, err = auth.validate_password(pw)
            self.assertNotEqual(err, "")

    def test_requires_all_three_character_classes(self):
        # 长度都合法，但各缺一类
        for pw in ("A" * 15 + "1" * 20 + "X" * 9, "a" * 15 + "1" * 20 + "x" * 9, "A" * 15 + "a" * 20 + "x" * 9):
            self.assertEqual(len(pw), 44)
            _, err = auth.validate_password(pw)
            self.assertNotEqual(err, "", pw[:3])

    def test_does_not_trim_password_and_rejects_non_string(self):
        pw = " " + GOOD_PW + " "
        got, err = auth.validate_password(pw)
        self.assertEqual(err, "")
        self.assertEqual(got, pw)
        _, err = auth.validate_password(None)
        self.assertNotEqual(err, "")

    def test_checks_feedback(self):
        checks = auth.password_checks(GOOD_PW)
        self.assertTrue(all(checks.values()))


class UsernameAndEmailTests(unittest.TestCase):
    def test_username(self):
        self.assertEqual(auth.validate_username("  Root.Admin ")[0], "root.admin")
        for bad in ("ab", "_admin", "a" * 33, "ad min", "管理员"):
            self.assertNotEqual(auth.validate_username(bad)[1], "", bad)

    def test_email(self):
        self.assertEqual(auth.validate_email("Bob@Example.TEST")[0], "bob@example.test")
        for bad in ("", "no-at.example", "a@b", "a b@example.com", "x@example.test\r\nBcc: y@z.test"):
            self.assertNotEqual(auth.validate_email(bad)[1], "", bad)


class PasswordHashTests(unittest.TestCase):
    def test_scrypt_roundtrip_and_salt(self):
        first = auth.hash_password(GOOD_PW)
        second = auth.hash_password(GOOD_PW)
        self.assertTrue(first.startswith("scrypt$16384$8$1$"))
        self.assertNotEqual(first, second)  # 随机盐
        self.assertTrue(auth.verify_password(GOOD_PW, first))
        self.assertFalse(auth.verify_password(GOOD_PW + "x", first))
        self.assertFalse(auth.verify_password(GOOD_PW, "plain-text"))
        self.assertFalse(auth.verify_password(GOOD_PW, first.replace("$16384$", "$131072$")))


class TokenTests(unittest.TestCase):
    SECRET = "unit-test-service-secret-0123456789"

    def test_five_digits_and_server_bound_digest(self):
        seen = set()
        for _ in range(100):
            rec, code = auth.make_token(self.SECRET, "invite", "u1", 300)
            self.assertRegex(code, r"^[0-9]{5}$")
            self.assertTrue(auth.token_matches(rec, self.SECRET, code))
            self.assertFalse(auth.token_matches(rec, "another-secret", code))
            # 记录里不含明文：不能有 code 字段或任何字段值等于该码。
            # （旧断言用 `code not in str(rec)` 会被时间戳/哈希里偶然出现的5位子串误报，例如码17987撞上epoch前缀。）
            self.assertNotIn("code", rec)
            self.assertFalse(any(str(value) == code for value in rec.values()))
            seen.add(code)
        self.assertGreater(len(seen), 5)

    def test_purpose_and_user_are_bound(self):
        rec, code = auth.make_token(self.SECRET, "invite", "u1", 300)
        self.assertFalse(auth.token_matches({**rec, "purpose": "reset"}, self.SECRET, code))
        self.assertFalse(auth.token_matches({**rec, "userId": "u2"}, self.SECRET, code))
        self.assertFalse(auth.token_matches(rec, self.SECRET, "00000" if code != "00000" else "00001"))

    def test_active_prunes_expired(self):
        rec = {"id": "t1", "expiresAt": 100}
        self.assertEqual(auth.active_tokens([rec, {"id": "t2", "expiresAt": 200}], now=150), [{"id": "t2", "expiresAt": 200}])

    def test_bind_tag_unique_helper(self):
        self.assertEqual(len(auth.bind_tag(self.SECRET, "12345")), 64)
        self.assertNotEqual(auth.bind_tag(self.SECRET, "12345"), auth.bind_tag(self.SECRET, "12346"))

    def test_login_purpose_removed(self):
        with self.assertRaises(ValueError):
            auth.make_token(self.SECRET, "login", "u1", 300)


class TotpTests(unittest.TestCase):
    # RFC 6238 Appendix B 的 SHA1 测试密钥（ASCII "12345678901234567890" 的 Base32）
    RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"

    def test_rfc6238_sha1_vectors_8_digits(self):
        vectors = [(59, "94287082"), (1111111109, "07081804"), (1111111111, "14050471"),
                   (1234567890, "89005924"), (2000000000, "69279037"), (20000000000, "65353130")]
        for moment, expected in vectors:
            self.assertEqual(auth.totp_at(self.RFC_SECRET, for_time=moment, digits=8), expected)

    def test_default_six_digits(self):
        self.assertEqual(auth.totp_at(self.RFC_SECRET, for_time=59), "287082")
        self.assertEqual(auth.totp_at(self.RFC_SECRET, for_time=1111111109), "081804")

    def test_secret_generation_format_and_uri(self):
        secrets_seen = {auth.new_totp_secret() for _ in range(10)}
        self.assertEqual(len(secrets_seen), 10)
        secret = auth.new_totp_secret()
        self.assertEqual(len(secret), 32)  # 160 bit Base32
        self.assertRegex(secret, r"^[A-Z2-7]+$")
        self.assertEqual(auth.normalize_totp_secret(auth.format_totp_secret(secret)), secret)
        uri = auth.totp_uri("Watchpost", "admin", secret)
        self.assertTrue(uri.startswith("otpauth://totp/Watchpost%3Aadmin?"))
        self.assertIn("secret=" + secret, uri)
        self.assertIn("issuer=Watchpost", uri)
        self.assertIn("algorithm=SHA1", uri)
        self.assertIn("digits=6", uri)
        self.assertIn("period=30", uri)

    def test_verify_window_replay_and_next_code(self):
        secret = auth.new_totp_secret()
        now = 1_800_000_010.0
        step = int(now // 30)
        current = auth.totp_at(secret, for_time=now)
        ok, matched = auth.verify_totp(secret, current, now=now)
        self.assertTrue(ok)
        self.assertEqual(matched, step)
        # 同一时间步重放（即使还没到 30 秒）必须拒绝
        self.assertEqual(auth.verify_totp(secret, current, last_step=step, now=now + 10), (False, None))
        # 下一个 30 秒窗口的新码可用
        next_code = auth.totp_at(secret, for_time=now + 30)
        ok, matched = auth.verify_totp(secret, next_code, last_step=step, now=now + 30)
        self.assertTrue(ok)
        self.assertEqual(matched, step + 1)

    def test_clock_skew_window_and_wrong_code(self):
        secret = auth.new_totp_secret()
        now = 1_800_000_015.0
        previous = auth.totp_at(secret, for_time=now - 30)
        ok, matched = auth.verify_totp(secret, previous, last_step=None, now=now)
        self.assertTrue(ok)
        self.assertEqual(matched, int(now // 30) - 1)
        # 超过 ±1 个时间步的旧码不接受
        too_old = auth.totp_at(secret, for_time=now - 90)
        self.assertEqual(auth.verify_totp(secret, too_old, now=now), (False, None))
        self.assertEqual(auth.verify_totp(secret, "000000" if previous != "000000" else "111111", now=now), (False, None))
        self.assertEqual(auth.verify_totp(secret, "abcdef", now=now), (False, None))
        self.assertEqual(auth.verify_totp("not-base32!!", previous, now=now), (False, None))


class MailTemplateTests(unittest.TestCase):
    def test_code_email_is_responsive_and_has_plain_text(self):
        html, text = mailtmpl.verify_email_message("西木会馆 · 状态", "042817", 10)
        self.assertIn('name="viewport"', html)
        self.assertIn("@media only screen and (max-width:620px)", html)
        self.assertIn('role="presentation"', html)
        self.assertIn("042817", html)
        self.assertIn("042817", text)
        self.assertNotIn("<script", html.lower())
        self.assertNotIn("@font-face", html)
        self.assertNotIn("display:flex", html.replace(" ", ""))
        self.assertNotIn("display:grid", html.replace(" ", ""))
        self.assertIn("042817", html)

    def test_reset_email(self):
        html, text = mailtmpl.password_reset_message("哨塔", "123456", 10)
        self.assertIn("重置你的后台密码", html)
        self.assertIn("验证码：123456", text)

    def test_incident_email_escapes_dynamic_content(self):
        html, text = mailtmpl.incident_email(
            "站点状态", "<script>alert(1)</script>", "第一行\n<b>不应成为标签</b>",
            components="主站、<img src=x onerror=alert(1)>", severity_label="不可用", severity_key="critical",
            status_label="排查中", time_text="2026-12-30 12:00", url="https://example.test/i?id=1&x=2")
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertNotIn("<b>不应成为标签</b>", html)
        self.assertNotIn("<img src=x", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("第一行<br>&lt;b&gt;", html)
        self.assertIn("https://example.test/i?id=1&amp;x=2", html)
        self.assertIn("查看事件详情", html)
        self.assertIn("查看事件详情：https://example.test/i?id=1&x=2", text)

    def test_resolved_and_test_emails(self):
        html, text = mailtmpl.incident_email("站点状态", "主站 已恢复", "已连续成功。", "主站", "已恢复", "critical",
                                              "已恢复", "2026-12-30 12:30", "https://localhost/i", resolved=True)
        self.assertIn("服务恢复通知", html)
        self.assertIn("已恢复", text)
        html, text = mailtmpl.incident_email("站点状态", "主站 无法访问", "不可用状态已持续约 2 分钟，升级为重大。",
                                              "主站", "不可用", "critical", "排查中", "2026-12-30 12:32",
                                              "https://localhost/i", escalated=True)
        self.assertIn("服务异常升级", html)
        self.assertIn("升级为重大", html)
        self.assertIn("服务异常升级", text)
        html, text = mailtmpl.test_email("站点状态", "2026-12-30 12:00", "https://localhost/admin/")
        self.assertIn("邮件通道测试成功", html)
        self.assertIn("打开管理后台", html)
        self.assertIn("Watchpost 哨塔", text)

    def test_escalation_notification_rendering(self):
        incident = {"id": "inc-escalate", "title": "主站 无法访问", "severity": "critical",
                    "status": "investigating", "affected": ["主站"], "summary": "持续不可用。"}
        subject, plain, html = watchpost_app.render_incident_mail(
            "站点状态", incident, "escalated", "[{site}] {title}", "{site} 检测到异常：{title}\n\n{summary}\n\n查看详情：{url}")
        self.assertTrue(subject.startswith("[升级为重大] "))
        self.assertIn("主站 无法访问", subject)
        self.assertIn("服务异常升级", html)
        self.assertIn("升级为重大", html)
        self.assertIn("服务异常升级", plain)
        self.assertIn("inc-escalate", plain)
        # 创建/恢复原有行为不受影响
        subject_new, _, html_new = watchpost_app.render_incident_mail(
            "站点状态", dict(incident, severity="major"), "new", "[{site}] {title}", "{summary}")
        self.assertFalse(subject_new.startswith("[升级为重大]"))
        self.assertIn("服务异常通知", html_new)


if __name__ == "__main__":
    unittest.main()
