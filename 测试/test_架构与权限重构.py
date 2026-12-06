# -*- coding: utf-8 -*-
"""2A（site_manage_page 拆分子组件）与 2B（插件权限收窄）回归测试。"""
import json
import pathlib
import unittest

import _沙箱  # noqa: F401
from gui_components.pages import site_manage_page as smp
from gui_components.pages.site_manage_page import SiteManagePage

_ROOT = pathlib.Path(__file__).resolve().parents[1]


class Test站点管理拆分(unittest.TestCase):

    def test_主模块已瘦身且保留接口与辅助导出(self):
        src = (_ROOT / '源码' / 'gui_components' / 'pages' / 'site_manage_page.py').read_text(encoding='utf-8')
        self.assertLess(len(src.splitlines()), 1100)
        for name in ('_log', '_色文本', '_色图标', '_登记色', '_登记按钮底',
                     '_is_jsonable', '_json_clean', '_fmt_num', '_parse_speed_fields',
                     '_ADAPTER_TEMPLATE'):
            self.assertTrue(hasattr(smp, name), f'向后兼容导出缺失: {name}')

        p = SiteManagePage()
        for method in ('build', 'refresh', '_build_adapter_card', '_build_heal_card',
                       '_on_import_click', '_on_export_click', '_merge_configs',
                       '_on_delete_adapter', '_on_delete_site_by_domain'):
            self.assertTrue(callable(getattr(p, method, None)), f'方法缺失: {method}')

    def test_gui_app显式登记4个子模块供PyInstaller收集(self):
        gui_src = (_ROOT / '源码' / 'gui_app.py').read_text(encoding='utf-8')
        for mod in ('site_manage_helpers', 'site_manage_adapters',
                    'site_manage_heal', 'site_manage_io'):
            self.assertIn(f'import gui_components.pages.{mod}', gui_src)


class Test插件权限最小化(unittest.TestCase):

    def _check_manifest(self, m: dict):
        perms = m.get('permissions', [])
        self.assertIn('activeTab', perms)
        self.assertNotIn('tabs', perms)
        hosts = m.get('host_permissions', [])
        self.assertNotIn('<all_urls>', hosts)
        self.assertIn('http://127.0.0.1/*', hosts)
        opt = m.get('optional_host_permissions', [])
        self.assertIn('http://*/*', opt)
        self.assertIn('https://*/*', opt)

    def test_源码与构建产物manifest均为最小权限(self):
        root_m = json.loads((_ROOT / '插件' / 'manifest.json').read_text(encoding='utf-8'))
        self._check_manifest(root_m)
        for 版 in ('chrome', 'edge'):
            dist_p = _ROOT / '插件' / 'dist' / 版 / 'manifest.json'
            if dist_p.is_file():
                self._check_manifest(json.loads(dist_p.read_text(encoding='utf-8')))

    def test_popup按域名动态申请权限(self):
        js = (_ROOT / '插件' / 'popup.js').read_text(encoding='utf-8')
        self.assertIn('chrome.permissions.request', js)
        self.assertIn('申请站点权限', js)


if __name__ == '__main__':
    unittest.main(verbosity=2)
