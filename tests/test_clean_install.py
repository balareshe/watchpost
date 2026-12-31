# -*- coding: utf-8 -*-
"""全新安装不应带任何默认监控节点/演示目标；空状态界面不能误报“全部正常”。"""
import os
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


class CleanInstallTests(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "config", "gatus", "config.yaml"), encoding="utf-8") as fh:
            self.config = fh.read()
        self.lines = self.config.splitlines()

    def active_endpoints(self):
        return [line.strip().split(":", 1)[1].strip() for line in self.lines if line.strip().startswith("- name:")]

    def test_fresh_config_has_no_enabled_default_probes(self):
        # 只允许已禁用的内部占位项（Gatus 要求配置至少一个 endpoint，它不探测也不入库）
        self.assertEqual(self.active_endpoints(), ["__watchpost_internal_placeholder"])
        idx = next(i for i, line in enumerate(self.lines) if line.strip() == "- name: __watchpost_internal_placeholder")
        block = "\n".join(self.lines[idx:idx + 5])
        self.assertIn("enabled: false", block)

    def test_no_builtin_selfcheck_or_demo_targets_active(self):
        active_text = "\n".join(line for line in self.lines if not line.lstrip().startswith("#"))
        for unwanted in ("状态页入口", "业务接口", "探针引擎", "主站", "应用", "根域", "静态资源", "源站", "example.com", "192.0.2.10"):
            self.assertNotIn(unwanted, active_text)
        # 示例只存在于注释中，新增真实探针需用户主动配置
        self.assertIn("#  - name: 我的主站", self.config)
        self.assertNotIn("enabled: true", active_text)

    def test_empty_state_copy_present(self):
        with open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8") as fh:
            app = fh.read()
        self.assertIn('headEl.textContent = "暂无监控节点"', app)
        self.assertIn("尚未添加任何监控节点", app)
        with open(os.path.join(ROOT, "admin-app", "src", "views", "Dashboard.vue"), encoding="utf-8") as fh:
            dashboard = fh.read()
        self.assertIn("尚未添加监控节点", dashboard)
        with open(os.path.join(ROOT, "admin-app", "src", "views", "Nodes.vue"), encoding="utf-8") as fh:
            nodes = fh.read()
        self.assertIn("暂无监控节点", nodes)
        self.assertIn("loaded", nodes)


if __name__ == "__main__":
    unittest.main()
