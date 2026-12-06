# -*- coding: utf-8 -*-
"""中优先级 UI / 交互修复回归测试 (M1–M10)。"""
import asyncio
import pathlib
import tempfile
import unittest
from unittest import mock

import flet as ft

import _沙箱  # noqa: F401
import gui_app
import 界面偏好
from gui_components.pages.dead_book_page import DeadBookPage
from gui_components.pages.history_page import HistoryPage
from gui_components.pages.site_manage_page import SiteManagePage

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_GUI_SRC = (_ROOT / '源码' / 'gui_app.py').read_text(encoding='utf-8')


class Test桌面中优修复(unittest.TestCase):

    def test_M1_窗口尺寸防抖走异步不启Timer线程(self):
        块 = _GUI_SRC.split('def _on_page_resize(e=None):')[1].split('page.on_resize')[0]
        self.assertIn('page.run_task', 块)
        self.assertIn('asyncio.sleep(0.12)', 块)
        self.assertNotIn('threading.Timer', 块)

    def test_M2_历史页与死书页异步刷新不阻塞主线程(self):
        h = HistoryPage()
        h.build()
        with mock.patch.object(h, '_查询数据', return_value={
            'domains': [], 'eff_domain': None, 'stats': {},
            'sites': None, 'rows': [], 'start': None, 'end': None, 'result': None,
        }) as q_mock:
            asyncio.run(h.refresh_async())
            q_mock.assert_called_once()
        self.assertFalse(h._异步刷新中)

        d = DeadBookPage()
        d.build()
        with mock.patch.object(d, '_取记录', return_value=[
            {'键': 'k1', '状态': '待确认', '类型': '书已删除', '网址': 'https://a.test/1', '书名': '书A'}
        ]) as r_mock:
            asyncio.run(d.refresh_async())
            r_mock.assert_called_once()
        self.assertFalse(d._异步刷新中)
        self.assertEqual(len(d._列表.controls), 1)

    def test_M3_主题偏好默认与往返持久化(self):
        self.assertEqual(界面偏好._默认.get('主题'), 'light')
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch('界面偏好._路径', return_value=str(pathlib.Path(tmp) / '界面偏好.json')):
                界面偏好.清空缓存()
                self.assertEqual(界面偏好.取('主题', 'light'), 'light')
                self.assertTrue(界面偏好.设置('主题', 'dark'))
                界面偏好.清空缓存()
                self.assertEqual(界面偏好.取('主题', 'light'), 'dark')
                界面偏好.清空缓存()
        self.assertIn("_启动主题偏好.取('主题', 'light')", _GUI_SRC)

    def test_M4_全局快捷键解析(self):
        页 = ['crawl', 'history', 'deadbook', 'sites', 'log', 'remote']
        self.assertEqual(gui_app.解析快捷键('1', ctrl=True, 页键列表=页), ('nav', 'crawl'))
        self.assertEqual(gui_app.解析快捷键('6', ctrl=True, 页键列表=页), ('nav', 'remote'))
        self.assertIsNone(gui_app.解析快捷键('7', ctrl=True, 页键列表=页))
        self.assertEqual(gui_app.解析快捷键('l', ctrl=True, 页键列表=页), ('focus_url', None))
        self.assertEqual(gui_app.解析快捷键('L', ctrl=True, 页键列表=页), ('focus_url', None))
        self.assertIsNone(gui_app.解析快捷键('Delete', ctrl=False, 页键列表=页))
        self.assertIsNone(gui_app.解析快捷键('1', ctrl=True, alt=True, 页键列表=页))
        self.assertIsNone(gui_app.解析快捷键('1', ctrl=True, shift=True, 页键列表=页))

    def test_M5_M6_状态栏文案与tick限流记错(self):
        self.assertIn('疑似失效 {dead} 项 · 待确认', _GUI_SRC)
        self.assertNotIn('书已删除 {dead} 项 · 待确认', _GUI_SRC)
        tick块 = _GUI_SRC.split('async def _tick_loop():')[1].split('page.run_task(_tick_loop)')[0]
        self.assertIn("_限流记错('刷新', _e)", tick块)
        self.assertIn("_限流记错('状态栏', _e)", tick块)

    def test_M7_站点管理页字号令牌与小按钮热区(self):
        src = (_ROOT / '源码' / 'gui_components' / 'pages' / 'site_manage_page.py').read_text(encoding='utf-8')
        self.assertNotIn('size=12', src)
        p = SiteManagePage()
        p._adword_view = ft.Column()
        p._adword_info = ft.Text('')
        p._adword_busy = set()
        with mock.patch.dict('sys.modules', {'广告词自学习': mock.Mock(
            列出待审广告词=lambda: {'a.test': [{'词': '广告', '次数': 3}]},
            待审词条=lambda d: [{'词': '广告', '次数': 3}],
        )}):
            p._render_adword_suggestions()
        行 = p._adword_view.controls[-1].content
        按钮们 = [c for c in 行.controls if isinstance(c, ft.IconButton)]
        self.assertEqual(len(按钮们), 2)
        for btn in 按钮们:
            self.assertGreaterEqual(btn.width, 32)
            self.assertGreaterEqual(btn.height, 32)
            self.assertEqual(btn.icon_size, 16)


class TestWeb与插件中优修复(unittest.TestCase):

    def test_M8_M9_面板增量重绘与后台暂停与状态检查(self):
        html = (_ROOT / '源码' / '远控' / '面板.html').read_text(encoding='utf-8')
        self.assertIn("document.addEventListener('visibilitychange'", html)
        self.assertIn('var 签名 = JSON.stringify(j.任务);', html)
        self.assertIn('if (签名 === 上次任务签名) return;', html)
        self.assertIn("'/api/v1/books/' + b.id + '/epub?k=' + encodeURIComponent(token)", html)
        self.assertGreaterEqual(html.count('if (!r.ok)'), 5)

    def test_M9_阅读页清除URL中k参数并校验响应(self):
        html = (_ROOT / '源码' / '远控' / '阅读.html').read_text(encoding='utf-8')
        self.assertIn('history.replaceState', html)
        self.assertIn("qs.delete('k')", html)
        self.assertGreaterEqual(html.count('if (!r.ok)'), 2)

    def test_M10_插件文档同步周期与代码一致(self):
        readme = (_ROOT / '插件' / 'README.md').read_text(encoding='utf-8')
        bg = (_ROOT / '插件' / 'background.js').read_text(encoding='utf-8')
        self.assertIn('periodInMinutes: 2', bg)
        self.assertIn('每 2 分钟', readme)


if __name__ == '__main__':
    unittest.main(verbosity=2)
