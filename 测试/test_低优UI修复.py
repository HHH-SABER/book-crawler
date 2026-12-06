# -*- coding: utf-8 -*-
"""低优先级 UI / 页面 / 交互打磨回归测试 (L1–L5)。"""
import pathlib
import unittest

import _沙箱  # noqa: F401
from gui_components.task_manager import TaskInfo, TaskManager
from gui_components.task_table import TaskTable

_ROOT = pathlib.Path(__file__).resolve().parents[1]


class Test桌面低优打磨(unittest.TestCase):

    def test_L1_主程序头部注释已反映现行布局(self):
        src = (_ROOT / '源码' / 'gui_app.py').read_text(encoding='utf-8')
        self.assertNotIn('待办: 底部常驻日志条', src)

    def test_L2_任务表与抽屉小按钮热区与图标放大(self):
        mgr = TaskManager(page=None)
        t = TaskInfo(task_id='t1', url='https://a.test/1', title='书1', status='completed')
        tb = TaskTable(mgr)
        btns = tb._单元格_操作(t, False).content.controls
        for btn in btns:
            self.assertEqual(btn.width, 36)
            self.assertEqual(btn.height, 32)
            self.assertEqual(btn.icon_size, 16)

        drawer_src = (_ROOT / '源码' / 'gui_components' / 'detail_drawer.py').read_text(encoding='utf-8')
        self.assertIn('icon=ft.Icons.IMPORT_CONTACTS, icon_size=16,', drawer_src)
        self.assertIn('icon=ft.Icons.FOLDER_OPEN, icon_size=16,', drawer_src)


class TestWeb与插件低优打磨(unittest.TestCase):

    def test_L3_L4_面板防连点与可访问性与触控高度(self):
        html = (_ROOT / '源码' / '远控' / '面板.html').read_text(encoding='utf-8')
        self.assertIn('min-height:40px', html)
        self.assertIn('id="提交按钮"', html)
        self.assertIn('if (提交中) return;', html)
        self.assertIn("btn.disabled = true; btn.textContent = '提交中…';", html)
        for aria in ('aria-label="小说目录页或漫画详情页 URL"',
                     'aria-label="抓取模式"',
                     'aria-label="起始话"',
                     'aria-label="结束话"'):
            self.assertIn(aria, html)

    def test_L5_阅读页夜间记忆与滚动记忆与键盘翻章与可访问性(self):
        html = (_ROOT / '源码' / '远控' / '阅读.html').read_text(encoding='utf-8')
        self.assertIn('--dim:#665c4c', html)
        self.assertIn('--dim:#94a3b8', html)
        self.assertIn("aria-label=\"打开目录\"", html)
        self.assertIn("aria-label=\"减小字号\"", html)
        self.assertIn("aria-label=\"增大字号\"", html)
        self.assertIn("aria-label=\"切换夜间模式\"", html)
        self.assertIn("aria-label', '关闭目录'", html)
        self.assertIn("var 夜间键 = '阅读夜间';", html)
        self.assertIn('(prefers-color-scheme: dark)', html)
        self.assertIn("var 滚动键 = '滚动_' + bookId;", html)
        self.assertIn('var 渲染序号 = 0;', html)
        self.assertIn('if (本次 !== 渲染序号) return;', html)
        self.assertIn("e.key === 'ArrowLeft'", html)
        self.assertIn("e.key === 'ArrowRight'", html)
        self.assertIn("e.key === 'Escape'", html)
        self.assertIn("scrollIntoView({ block: 'center' })", html)

    def test_L3_L4_插件防连点与表单可访问性与构建同步(self):
        popup_html = (_ROOT / '插件' / 'popup.html').read_text(encoding='utf-8')
        popup_js = (_ROOT / '插件' / 'popup.js').read_text(encoding='utf-8')
        build_py = (_ROOT / '插件' / '构建两版.py').read_text(encoding='utf-8')
        for label_for in ('for="mode"', 'for="start"', 'for="port"', 'for="token"'):
            self.assertIn(label_for, popup_html)
        self.assertIn('id="token" type="password"', popup_html)
        self.assertIn('if (el.disabled) return;', popup_js)
        self.assertIn('el.disabled = false;', popup_js)
        self.assertIn('每 2 分钟', build_py)


if __name__ == '__main__':
    unittest.main(verbosity=2)
