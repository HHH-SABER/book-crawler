# -*- coding: utf-8 -*-
"""实盘缺陷修复回归测试 (2026-12-05)。

覆盖 2026-11-28 逐条抓取战役暴露的 3 个程序缺陷:
  ① 自动去重误杀区间/分段产物 + 支持 dedupe=False / --no-dedupe
  ② UA 跨端类 (桌面 ↔ 移动) 轮换 + ua_block / 503 / 断连重试刷新 headers
  ③ 5xx 错误页禁当书名与禁止建文件 (目录恢复时重取书名)
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _沙箱  # noqa: F401  隔离 %LOCALAPPDATA%

_根 = Path(__file__).resolve().parent.parent
_源码 = _根 / '源码'
for _p in (str(_根), str(_源码)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _造正文(章数=20):
    块 = []
    for i in range(1, 章数 + 1):
        块.append(f'## 第{i}章 测试标题{i}\n\n'
                  f'　　这是第{i}章的正文内容，里面包含足够多的文字用于指纹与质检验证。' * 8)
    return '\n\n'.join(块) + '\n'


class _FakeResp:
    def __init__(self, status_code=200, text='', content=None, headers=None):
        self.status_code = status_code
        self.text = text
        self.content = content if content is not None else text.encode('utf-8')
        self.headers = headers or {'Content-Type': 'text/html; charset=utf-8'}
        self.encoding = 'utf-8'
        self.apparent_encoding = 'utf-8'


class Test缺陷1_分段去重与开关(unittest.TestCase):

    def setUp(self):
        import 去重处理
        self.D = 去重处理
        self.D.保存([])
        self.tmpdir = tempfile.mkdtemp(prefix='nc_def1_')

    def tearDown(self):
        self.D.保存([])
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_分段产物不被同目录整本误杀(self):
        整本 = os.path.join(self.tmpdir, '长篇测试书.txt')
        分段 = os.path.join(self.tmpdir, '长篇测试书_第1-20章.txt')
        正文 = _造正文(25)
        Path(整本).write_text(正文, encoding='utf-8')
        Path(分段).write_text(_造正文(20), encoding='utf-8')

        r = self.D.自动去重新文件(分段)
        self.assertIn('分段', r['跳过'])
        self.assertEqual(r['清理'], [])
        self.assertTrue(os.path.isfile(分段), '分段产物必须保留在原位')
        self.assertFalse(os.path.exists(os.path.join(self.tmpdir, '_已去重')),
                         '不应创建隔离目录')

    def test_扫描带缓存跳过分段文件而手动扫描保留(self):
        整本 = os.path.join(self.tmpdir, '测试书A.txt')
        分段 = os.path.join(self.tmpdir, '测试书A_第601-900章.txt')
        Path(整本).write_text(_造正文(10), encoding='utf-8')
        Path(分段).write_text(_造正文(10), encoding='utf-8')

        自动条目 = self.D._扫描带缓存(self.tmpdir)
        self.assertEqual([e['名'] for e in 自动条目], ['测试书A.txt'])
        手动条目 = self.D.扫描(self.tmpdir)
        self.assertEqual(len(手动条目), 2)

    def test_CrawlOptions_dedupe与区间跳过自动去重(self):
        import 爬虫 as C
        import 去重处理 as D

        spider = C.NovelSpider('https://dedupe-test.example.com')
        self.addCleanup(spider.close)
        spider.get_novel_title = lambda u: '开关测试书'
        spider.get_chapter_list = lambda u, sort=True: [
            {'title': '第一章', 'url': 'https://dedupe-test.example.com/1.html'},
        ]
        spider._fetch_with_retry = lambda chap: '这是一段足够长的测试正文内容。' * 30

        with mock.patch.object(D, '自动去重新文件') as m_dedupe:
            spider.run('https://dedupe-test.example.com/book/1',
                       output_dir=self.tmpdir, show_progress=False,
                       threads=1, delay=0, dedupe=False)
            self.assertEqual(m_dedupe.call_count, 0, 'dedupe=False 时不得调用自动去重')

            spider.run('https://dedupe-test.example.com/book/1',
                       output_dir=self.tmpdir, show_progress=False,
                       chapter_range=(1, 1), threads=1, delay=0, dedupe=True)
            self.assertEqual(m_dedupe.call_count, 0, '区间模式不得调用自动去重')


class Test缺陷2_UA跨端轮换与重试头(unittest.TestCase):

    def test_轮换UA可切换桌面与移动端且尊重锁定(self):
        import 爬虫 as C
        s = C.NovelSpider('https://ua-switch.example.com')
        self.addCleanup(s.close)

        s._ua锁定 = False
        s._fixed_ua = C._DESKTOP_UA_POOL[0]
        s.session.headers['User-Agent'] = s._fixed_ua
        self.assertTrue(s._轮换UA(切换端类=True))
        self.assertTrue(C._是移动端UA(s._fixed_ua))
        self.assertEqual(s.session.headers['User-Agent'], s._fixed_ua)

        self.assertTrue(s._轮换UA(切换端类=True))
        self.assertFalse(C._是移动端UA(s._fixed_ua))

        s._ua锁定 = True
        锁定前 = s._fixed_ua
        self.assertFalse(s._轮换UA(切换端类=True))
        self.assertEqual(s._fixed_ua, 锁定前)

    def test_站点配置支持mobile与desktop语义(self):
        import 爬虫 as C
        with mock.patch.object(C, 'get_site_pattern', return_value={'ua': 'mobile'}):
            s = C.NovelSpider('https://m-only.example.com')
            self.addCleanup(s.close)
            self.assertTrue(C._是移动端UA(s._fixed_ua))
            self.assertFalse(s._ua锁定)

        with mock.patch.object(C, 'get_site_pattern', return_value={'ua': 'Custom-UA/1.0'}):
            s2 = C.NovelSpider('https://fixed-ua.example.com')
            self.addCleanup(s2.close)
            self.assertEqual(s2._fixed_ua, 'Custom-UA/1.0')
            self.assertTrue(s2._ua锁定)

    def test_ua_block重发使用轮换后的新UA(self):
        import 爬虫 as C
        s = C.NovelSpider('https://ua-block.example.com')
        self.addCleanup(s.close)
        s._fixed_ua = C._DESKTOP_UA_POOL[0]
        s.session.headers['User-Agent'] = s._fixed_ua

        seen_uas = []
        def fake_get(url, headers=None, timeout=15):
            seen_uas.append((headers or {}).get('User-Agent', ''))
            if len(seen_uas) == 1:
                return _FakeResp(403, '<html>Forbidden</html>')
            return _FakeResp(200, '<html><body>ok</body></html>')

        class _FakeResult:
            机制 = 'ua_block'
            置信度 = 0.9
            证据 = ['403']
            建议策略 = {}

        s._反爬检测器 = mock.Mock()
        s._反爬检测器.识别.side_effect = [_FakeResult(), mock.Mock(机制='none')]
        s.session.get = fake_get

        resp = s._get_with_js_challenge_impl(
            'https://ua-block.example.com/1',
            headers={'User-Agent': s._fixed_ua},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(seen_uas), 2)
        self.assertNotEqual(seen_uas[0], seen_uas[1])
        self.assertTrue(C._是移动端UA(seen_uas[1]))

    def test_检查页面503与断连时自动切端轮换UA(self):
        import 爬虫 as C
        import 页面抓取 as P
        s = C.NovelSpider('https://503-ua.example.com')
        self.addCleanup(s.close)
        s._fixed_ua = C._DESKTOP_UA_POOL[0]
        s._引擎管理器 = None

        seen_uas = []
        def fake_challenge(url, headers=None, timeout=15):
            seen_uas.append((headers or {}).get('User-Agent', ''))
            if len(seen_uas) == 1:
                return _FakeResp(503, '<html>503 Service Unavailable</html>')
            return _FakeResp(200, '<html><body><p>正常内容</p></body></html>')

        with mock.patch.object(P, '适配器策略', return_value=None), \
             mock.patch.object(P.time, 'sleep', return_value=None), \
             mock.patch.object(s, '_get_with_js_challenge', side_effect=fake_challenge):
            soup = P.检查页面(s, 'https://503-ua.example.com/b/1', polite_delay=False)

        self.assertIn('正常内容', str(soup))
        self.assertEqual(len(seen_uas), 2)
        self.assertTrue(C._是移动端UA(seen_uas[1]))

        # ConnectionResetError 分支
        s2 = C.NovelSpider('https://reset-ua.example.com')
        self.addCleanup(s2.close)
        s2._fixed_ua = C._DESKTOP_UA_POOL[0]
        seen_uas2 = []
        def fake_reset(url, headers=None, timeout=15):
            seen_uas2.append((headers or {}).get('User-Agent', ''))
            if len(seen_uas2) == 1:
                raise ConnectionResetError('Connection reset by peer')
            return _FakeResp(200, '<html><body><p>恢复内容</p></body></html>')

        with mock.patch.object(P, '适配器策略', return_value=None), \
             mock.patch.object(P.time, 'sleep', return_value=None), \
             mock.patch.object(s2, '_get_with_js_challenge', side_effect=fake_reset):
            soup2 = P.检查页面(s2, 'https://reset-ua.example.com/b/2', polite_delay=False)

        self.assertIn('恢复内容', str(soup2))
        self.assertEqual(len(seen_uas2), 2)
        self.assertTrue(C._是移动端UA(seen_uas2[1]))


class Test缺陷3_5xx错误页不当书(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix='nc_def3_')

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_502错误页不提取为书名(self):
        import 爬虫 as C
        s = C.NovelSpider('https://badgw.example.com')
        self.addCleanup(s.close)
        resp_502 = _FakeResp(502, '<html><head><title>502: Bad gateway</title></head><body>502</body></html>')
        with mock.patch.object(C.time, 'sleep', return_value=None), \
             mock.patch.object(s, '_get_with_js_challenge', return_value=resp_502):
            title = s.get_novel_title('https://badgw.example.com/book/1/')
        self.assertEqual(title, 'novel')
        self.assertEqual(s.last_status_code, 502)

    def test_目录502时进入死书判定且零文件落盘(self):
        import 爬虫 as C
        import 死书处理 as D
        s = C.NovelSpider('https://badgw-run.example.com')
        self.addCleanup(s.close)
        resp_502 = _FakeResp(502, '<html><head><title>502: Bad gateway</title></head><body>502</body></html>')

        with mock.patch.object(C.time, 'sleep', return_value=None), \
             mock.patch.object(s, '_get_with_js_challenge', return_value=resp_502), \
             mock.patch.object(s, '_驱动渲染目录页', return_value=[]), \
             mock.patch.object(s, 'get_chapter_list', return_value=[]):
            res = s.run('https://badgw-run.example.com/book/1/',
                        output_dir=self.tmpdir, show_progress=False)

        self.assertIsNone(res)
        self.assertIsNotNone(s.last_dead)
        self.assertEqual(s.last_dead['类型'], D.类型_站点不可达)
        self.assertEqual(os.listdir(self.tmpdir), [], '502 死书不得创建任何 txt 或质检报告')

    def test_标题502后目录恢复时重取真实书名(self):
        import 爬虫 as C
        s = C.NovelSpider('https://recover.example.com')
        self.addCleanup(s.close)
        resp_502 = _FakeResp(502, '<html><head><title>502: Bad gateway</title></head></html>')
        resp_ok = _FakeResp(200, '<html><head><title>恢复后的真实书名_最新章节</title></head></html>')

        # 前两次(含内部重试)返回502, 目录成功后第三次重取书名返回200
        s._get_with_js_challenge = mock.Mock(side_effect=[resp_502, resp_502, resp_ok])
        s.get_chapter_list = lambda u, sort=True: [
            {'title': '第1章 起步', 'url': 'https://recover.example.com/book/1/1.html'},
        ]
        s._fetch_with_retry = lambda chap: '这是一段正常恢复的正文内容。' * 30

        with mock.patch.object(C.time, 'sleep', return_value=None):
            out = s.run('https://recover.example.com/book/1/',
                        output_dir=self.tmpdir, show_progress=False,
                        threads=1, delay=0, dedupe=False)

        self.assertTrue(out and os.path.isfile(out))
        self.assertIn('恢复后的真实书名', os.path.basename(out))
        self.assertFalse(any('502' in f for f in os.listdir(self.tmpdir)))


if __name__ == '__main__':
    unittest.main(verbosity=2)
