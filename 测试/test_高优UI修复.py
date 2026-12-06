# -*- coding: utf-8 -*-
"""高优先级 UI 修复回归测试 (H2/H3/H4/H5)。"""
import pathlib
import shutil
import tempfile
import unittest
from unittest.mock import Mock

import flet as ft

import _沙箱  # noqa: F401
import _path_utils as _pu
import sites_config as _sc
from gui_components.pages import site_manage_page as _smp
from gui_components.pages.site_manage_page import SiteManagePage

_ROOT = pathlib.Path(__file__).resolve().parents[1]


class Test站点管理删除安全(unittest.TestCase):

    def setUp(self):
        self._tmp = pathlib.Path(tempfile.mkdtemp(prefix='shijuan_ui_'))
        (self._tmp / '站点适配').mkdir(parents=True, exist_ok=True)
        self._原基 = [_smp.get_app_base_dir, _pu.get_app_base_dir]
        _pu.get_app_base_dir = lambda: str(self._tmp)
        _smp.get_app_base_dir = lambda: str(self._tmp)
        self.addCleanup(self._清理)

        self.页 = SiteManagePage()
        self.页._adapter_info = ft.Text('')
        self.页._info_text = ft.Text('')
        self.页._adapter_view = ft.Column()
        self.页._table_view = ft.Column()
        self.页._save_configs = lambda: True

    def _清理(self):
        _smp.get_app_base_dir, _pu.get_app_base_dir = self._原基
        _sc.reload_adapters()
        shutil.rmtree(self._tmp, ignore_errors=True)

    def test_删除适配器带确认框并移入回收站(self):
        适配器 = self._tmp / '站点适配' / 'demo_site.py'
        适配器.write_text("SITE = {'domain': 'demo.example'}\n", encoding='utf-8')

        mock_page = Mock()
        self.页.page = mock_page
        self.页._on_delete_adapter('demo_site.py')
        mock_page.show_dialog.assert_called_once()
        dlg = mock_page.show_dialog.call_args[0][0]
        self.assertIsInstance(dlg, ft.AlertDialog)
        self.assertTrue(适配器.exists(), '仅点删除按钮时不得直接删文件')

        # 确认后移入 _回收站 且目录扫描忽略 _回收站
        self.页._confirm_delete_adapter(dlg, 'demo_site.py')
        self.assertFalse(适配器.exists(), '确认后原文件应被移走')
        回收站 = list((self._tmp / '站点适配' / '_回收站').glob('demo_site.py.*'))
        self.assertEqual(len(回收站), 1, '适配器应移至 站点适配/_回收站/')
        self.assertEqual(_sc._扫描适配器目录(str(self._tmp), '站点适配'), [],
                         '_扫描适配器目录 必须忽略 _回收站')

    def test_按域名删除站点不受序号漂移影响且带确认框(self):
        self.页.configs = [
            {'domain': 'a.example', 'pattern': 'a', 'enabled': True},
            {'domain': 'b.example', 'pattern': 'b', 'enabled': True},
            {'domain': 'c.example', 'pattern': 'c', 'enabled': True},
        ]
        # 模拟渲染后列表前面被插入/重排, 但旧按钮绑定的仍是域名 b.example
        self.页.configs.insert(0, {'domain': 'new.example', 'pattern': 'n', 'enabled': True})

        mock_page = Mock()
        self.页.page = mock_page
        self.页._on_delete_site_by_domain('b.example')
        mock_page.show_dialog.assert_called_once()
        dlg = mock_page.show_dialog.call_args[0][0]
        self.assertIsInstance(dlg, ft.AlertDialog)
        self.assertEqual([c['domain'] for c in self.页.configs],
                         ['new.example', 'a.example', 'b.example', 'c.example'])

        self.页._confirm_delete_site(dlg, 'b.example')
        self.assertEqual([c['domain'] for c in self.页.configs],
                         ['new.example', 'a.example', 'c.example'],
                         '确认删除后应精确移除 b.example')

        # 再次删除不存在的域名时不得误删其他站点
        mock_page.reset_mock()
        self.页._on_delete_site_by_domain('b.example')
        mock_page.show_dialog.assert_not_called()
        self.assertIn('已不存在', self.页._info_text.value)
        self.assertEqual(len(self.页.configs), 3)

    def test_删除按钮命中尺寸达标(self):
        按钮组 = self.页._站点操作组(0, 'a.example').controls
        self.assertEqual(len(按钮组), 3)
        for btn in 按钮组:
            self.assertGreaterEqual(btn.width, 32)
            self.assertGreaterEqual(btn.height, 32)
            self.assertGreaterEqual(btn.icon_size, 16)


class Test远控Web修复(unittest.TestCase):

    def test_阅读页api透传opt与headers(self):
        html = (_ROOT / '源码' / '远控' / '阅读.html').read_text(encoding='utf-8')
        self.assertIn('function api(path, opt)', html)
        self.assertIn('Object.assign({}, opt, { headers: headers })', html)

    def test_面板401停止轮询且不重复清空登录框(self):
        html = (_ROOT / '源码' / '远控' / '面板.html').read_text(encoding='utf-8')
        self.assertIn('function 停止刷新()', html)
        self.assertIn('clearInterval(定时任务)', html)
        self.assertIn('clearInterval(定时日志)', html)
        self.assertIn('clearInterval(定时书架)', html)
        self.assertIn("if (box.style.display === 'flex') return;", html)


if __name__ == '__main__':
    unittest.main(verbosity=2)
