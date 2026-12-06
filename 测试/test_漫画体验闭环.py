# -*- coding: utf-8 -*-
"""漫画体验闭环离线回归测试（优先级②）。

覆盖：
1. 书架多品类兼容（同 URL 小说/漫画共存、缺省回落小说、按品类过滤与移除）；
2. 漫画话级增量追更（.manga_state.json 状态持久化、完整话免请求跳过、残话/新话补抓、无状态历史目录兼容、爬取历史记录）；
3. 漫画任务执行器（incremental 透传、incremental_skipped 回填、完成自动登记书架、停止不登记）；
4. 桌面端闭环（一键更新书架多品类、InputBar 增量开关、TaskTable 行内追更按钮、DetailDrawer 漫画目录扫描与翻页预览）；
5. 远控 Web 端漫画闭环（POST /tasks 增量、GET /books 合并列表、/manga/{id}、/chapters、/chapter/{i}、/page/{i}/{p}、/progress、/cbz、/update 及 HTML/打包配置静态检查）。
"""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / '源码'))
sys.path.insert(0, str(_ROOT / '测试'))

import _沙箱  # noqa: E402,F401
import _path_utils  # noqa: E402
import 书架  # noqa: E402
import 漫画抓取 as M  # noqa: E402
import 漫画任务  # noqa: E402
import 爬取历史 as _hist  # noqa: E402


def _隔离状态根(case):
    tmp = tempfile.mkdtemp(prefix='manga_loop_state_')
    # 预建 empty 数据/日志目录，防止 _path_utils.get_state_root() 从仓库根复制书架数据
    (Path(tmp) / '拾卷' / '数据').mkdir(parents=True, exist_ok=True)
    (Path(tmp) / '拾卷' / '日志').mkdir(parents=True, exist_ok=True)
    old_env = os.environ.get('LOCALAPPDATA')
    old_root = getattr(_path_utils, '_STATE_ROOT', None)
    old_hist_inst = _hist.爬取历史._instance
    os.environ['LOCALAPPDATA'] = tmp
    _path_utils._STATE_ROOT = None
    _hist.爬取历史._instance = None

    def _cleanup():
        _hist.爬取历史._instance = old_hist_inst
        _path_utils._STATE_ROOT = old_root
        if old_env is None:
            os.environ.pop('LOCALAPPDATA', None)
        else:
            os.environ['LOCALAPPDATA'] = old_env
        shutil.rmtree(tmp, ignore_errors=True)

    case.addCleanup(_cleanup)
    return Path(tmp)


def _写测试图(path: Path, size: int = 2048):
    path.parent.mkdir(parents=True, exist_ok=True)
    # Minimal valid PNG header padded past 1KB坏图阈值
    path.write_bytes(b'\x89PNG\r\n\x1a\n' + (b'M' * max(1200, size)))


class Test书架多品类兼容(unittest.TestCase):

    def setUp(self):
        _隔离状态根(self)

    def test_同URL小说与漫画共存及筛选移除(self):
        url = 'https://example.invalid/work/10'
        书架.记录('示例小说', url, '/out/示例小说.txt')
        书架.记录('示例漫画', url, '/out/漫画/示例漫画',
                品类='漫画', 品类参数={'导出格式': 'cbz', '卷界': '1-2'})

        全部 = 书架.列出()
        self.assertEqual(len(全部), 2)
        self.assertEqual(len(书架.列出(品类='小说')), 1)
        self.assertEqual(len(书架.列出(品类='漫画')), 1)
        漫画项 = 书架.列出(品类='漫画')[0]
        self.assertEqual(漫画项['标题'], '示例漫画')
        self.assertEqual(漫画项['品类参数'], {'导出格式': 'cbz', '卷界': '1-2'})

        # 按品类移除只删漫画，不影响同名 URL 小说
        self.assertTrue(书架.移除(url, 品类='漫画'))
        self.assertEqual(len(书架.列出(品类='漫画')), 0)
        self.assertEqual(len(书架.列出(品类='小说')), 1)

        # 不传 品类 参数时移除所有匹配的 URL（兼容 死书处理）
        书架.记录('示例漫画2', url, '/out/漫画/示例漫画2', 品类='漫画')
        self.assertTrue(书架.移除(url))
        self.assertEqual(书架.列出(), [])

    def test_旧数据无品类字段回落小说(self):
        p = Path(书架.书架路径())
        p.write_text(json.dumps([{
            '标题': '旧小说', '目录URL': 'https://example.invalid/old',
            '输出文件': 'old.txt', '最后更新': '2026-01-01 00:00:00',
        }], ensure_ascii=False), encoding='utf-8')
        self.assertEqual(len(书架.列出(品类='小说')), 1)
        self.assertEqual(len(书架.列出(品类='漫画')), 0)


_图正则 = r'(?:src|data-src)="([^"]+\.(?:jpg|png|webp))"'
_假站表 = {
    'http站': M.站点(名='http站', 详情正则=r'/ch/(\d+)', 图片正则=_图正则,
                需渲染=False, 图选择器='', referer='manga.example.invalid'),
}
_详情URL = 'https://manga.example.invalid/book/88'


class _假Resp:
    def __init__(self, text='', content=b'', status_code=200):
        self.text = text
        self.content = content
        self.status_code = status_code


class Test漫画话级增量追更(unittest.TestCase):

    def setUp(self):
        _隔离状态根(self)
        self.out_root = Path(tempfile.mkdtemp(prefix='manga_inc_'))
        self.addCleanup(lambda: shutil.rmtree(self.out_root, ignore_errors=True))
        p = mock.patch.object(M, '_站点表', dict(_假站表))
        p.start()
        self.addCleanup(p.stop)

    def test_增量追更跳过完整话并补抓新话与残话(self):
        详情_2话 = '''
        <html><head><title>测试漫画_漫画网</title></head><body>
        <a href="/ch/1">第1话</a>
        <a href="/ch/2">第2话</a>
        </body></html>'''
        详情_3话 = '''
        <html><head><title>测试漫画_漫画网</title></head><body>
        <a href="/ch/1">第1话</a>
        <a href="/ch/2">第2话</a>
        <a href="/ch/3">第3话</a>
        </body></html>'''
        章HTML = {
            'https://manga.example.invalid/ch/1': '<img src="/img/1_1.jpg"><img src="/img/1_2.jpg">',
            'https://manga.example.invalid/ch/2': '<img src="/img/2_1.jpg"><img src="/img/2_2.jpg">',
            'https://manga.example.invalid/ch/3': '<img src="/img/3_1.jpg">',
        }
        请求日志 = []
        当前详情 = [详情_2话]

        def fake_get(_session, url, **kw):
            请求日志.append(url)
            if url == _详情URL:
                return _假Resp(text=当前详情[0])
            if url in 章HTML:
                return _假Resp(text=章HTML[url])
            return _假Resp(content=b'IMG' * 1000, status_code=200)

        with mock.patch('漫画抓取.requests.Session.get', fake_get):
            stat1 = M.抓整本(_详情URL, self.out_root, 间隔=0, 日志=lambda m: None)
        self.assertEqual(stat1['新下载'], 4)
        self.assertEqual(stat1['新增话数'], 2)
        书目录 = Path(stat1['目录'])
        self.assertTrue((书目录 / '.manga_state.json').is_file())
        # 验证爬取历史有记录
        统计 = _hist.取爬取历史().统计(域名='manga.example.invalid')
        self.assertEqual(统计['新增'], 2)

        # 破坏第2话里的第2张图片（模拟残话）+ 目录新增第3话
        (书目录 / '002_第2话' / '002.jpg').unlink()
        当前详情[0] = 详情_3话
        请求日志.clear()

        with mock.patch('漫画抓取.requests.Session.get', fake_get):
            stat2 = M.抓整本(_详情URL, self.out_root, 间隔=0, 日志=lambda m: None, 增量=True)

        self.assertEqual(stat2['跳过话数'], 1, '第1话完整应直接跳过')
        self.assertNotIn('https://manga.example.invalid/ch/1', 请求日志,
                         '完整话不应再发起章节 HTTP 请求')
        self.assertIn('https://manga.example.invalid/ch/2', 请求日志,
                      '缺页残话应重新检查补抓')
        self.assertIn('https://manga.example.invalid/ch/3', 请求日志,
                      '新增第3话应抓取')
        self.assertEqual(stat2['新下载'], 2, '第2话补下1张 + 第3话新下1张')
        self.assertEqual(stat2['新增话数'], 2)

    def test_无状态文件旧目录也能增量跳过(self):
        详情 = ('<html><head><title>历史漫画</title></head><body>'
              '<a href="/ch/1">第1话</a><a href="/ch/2">第2话</a></body></html>')
        书目录 = self.out_root / '历史漫画'
        _写测试图(书目录 / '001_第1话' / '001.jpg')
        请求日志 = []

        def fake_get(_session, url, **kw):
            请求日志.append(url)
            if url == _详情URL:
                return _假Resp(text=详情)
            if url.endswith('/ch/2'):
                return _假Resp(text='<img src="/img/2_1.jpg">')
            return _假Resp(content=b'IMG' * 1000, status_code=200)

        with mock.patch('漫画抓取.requests.Session.get', fake_get):
            stat = M.抓整本(_详情URL, self.out_root, 间隔=0, 日志=lambda m: None,
                          增量=True, 记历史=False)
        self.assertEqual(stat['跳过话数'], 1)
        self.assertNotIn('https://manga.example.invalid/ch/1', 请求日志)
        self.assertIn('https://manga.example.invalid/ch/2', 请求日志)


class Test漫画任务闭环接线(unittest.TestCase):

    def setUp(self):
        _隔离状态根(self)
        self.out_root = Path(tempfile.mkdtemp(prefix='manga_exec_'))
        self.addCleanup(lambda: shutil.rmtree(self.out_root, ignore_errors=True))

    def test_执行器透传增量且完成登记书架_停止不登记(self):
        from gui_components.task_manager import TaskInfo

        class 假管理器:
            def __init__(self):
                self.终态 = []

            def _set_terminal(self, task, status):
                task.status = status
                self.终态.append(status)

        t = TaskInfo(task_id='tm1', url='https://example.invalid/m/1',
                     品类='漫画', 品类参数={'导出格式': 'pages', '卷界': ''})
        mgr = 假管理器()
        统计 = {'书名': '测试漫画', '目录': str(self.out_root / '测试漫画'),
                '章节数': 5, '总页数': 50, '新下载': 10, '跳过': 40,
                '跳过话数': 4, '新增话数': 1, '已停止': False}
        with mock.patch('漫画抓取.抓整本', return_value=统计) as m_crawl:
            漫画任务.执行(mgr, t, {'输出目录': str(self.out_root), 'incremental': True})

        self.assertTrue(m_crawl.call_args.kwargs['增量'])
        self.assertEqual(t.metrics.incremental_skipped, 4)
        self.assertEqual(mgr.终态, ['completed'])
        comics = 书架.列出(品类='漫画')
        self.assertEqual(len(comics), 1)
        self.assertEqual(comics[0]['标题'], '测试漫画')

        # 停止时不登记书架
        t2 = TaskInfo(task_id='tm2', url='https://example.invalid/m/2',
                      品类='漫画', 品类参数={'导出格式': 'pages', '卷界': ''})
        统计2 = dict(统计, 目录=str(self.out_root / '漫画2'), 已停止=True)
        with mock.patch('漫画抓取.抓整本', return_value=统计2):
            漫画任务.执行(mgr, t2, {'输出目录': str(self.out_root)})
        self.assertEqual(len(书架.列出(品类='漫画')), 1)


class Test桌面端闭环(unittest.TestCase):

    def setUp(self):
        _隔离状态根(self)
        self.out_root = Path(tempfile.mkdtemp(prefix='manga_gui_'))
        self.addCleanup(lambda: shutil.rmtree(self.out_root, ignore_errors=True))

    def test_历史页一键更新同时覆盖小说与漫画(self):
        from gui_components.pages.history_page import HistoryPage

        书架.记录('测试小说', 'https://example.invalid/n/1', str(self.out_root / '测试小说.txt'))
        书架.记录('测试漫画', 'https://example.invalid/m/1', str(self.out_root / '漫画' / '测试漫画'),
                品类='漫画', 品类参数={'导出格式': 'cbz', '卷界': '1-2'})

        hp = HistoryPage()
        hp.task_manager = mock.Mock()
        hp._shelf_info = mock.Mock()
        hp.page = mock.Mock()
        hp._on_update_shelf(None)

        calls = hp.task_manager.create_task.call_args_list
        self.assertEqual(len(calls), 2)
        by_url = {c.args[0]: c.kwargs for c in calls}
        self.assertTrue(by_url['https://example.invalid/n/1']['incremental'])
        self.assertFalse(by_url['https://example.invalid/n/1']['unique_title'])
        m_kw = by_url['https://example.invalid/m/1']
        self.assertEqual(m_kw['品类'], '漫画')
        self.assertTrue(m_kw['incremental'])
        self.assertTrue(m_kw['unique_title'])
        self.assertEqual(m_kw['品类参数'], {'导出格式': 'cbz', '卷界': '1-2'})
        self.assertIn('小说 1 本 / 漫画 1 部', hp._shelf_info.value)

    def test_输入条漫画增量开关与任务表追更按钮(self):
        import flet as ft
        from gui_components.input_bar import InputBar
        from gui_components.task_manager import TaskInfo, TaskManager
        from gui_components.task_table import TaskTable

        mgr = TaskManager(page=None)
        bar = InputBar(mgr)
        bar.build()
        bar.设置品类('漫画')
        self.assertTrue(bar.漫画增量_switch.visible)
        bar.url_input.value = 'https://example.invalid/m/9'
        bar.漫画增量_switch.value = True
        with mock.patch.object(mgr, 'create_task', return_value='t1') as m_create, \
             mock.patch.object(mgr, 'select_task'):
            bar.on_start_click(None)
        self.assertTrue(m_create.call_args.kwargs['incremental'])
        self.assertEqual(m_create.call_args.kwargs['品类参数'],
                         {'导出格式': 'pages', '卷界': ''})

        tb = TaskTable(mgr)
        tb.notify = mock.Mock()
        mt = TaskInfo(task_id='t_m', url='https://example.invalid/m/9',
                      title='测试漫画', status='completed', 品类='漫画',
                      品类参数={'导出格式': 'cbz', '卷界': ''}, output_file=str(self.out_root))
        mgr.tasks['t_m'] = mt
        btns = tb._单元格_操作(mt, False).content.controls
        self.assertEqual(len(btns), 5)
        self.assertEqual(btns[2].icon, ft.Icons.SYNC)
        self.assertEqual((btns[2].width, btns[2].height, btns[2].icon_size), (36, 32, 16))
        with mock.patch.object(mgr, 'create_task', return_value='t_m2') as m_upd:
            btns[2].on_click(None)
        self.assertEqual(m_upd.call_args.kwargs['品类'], '漫画')
        self.assertTrue(m_upd.call_args.kwargs['incremental'])

    def test_右栏扫描与漫画图页预览翻页(self):
        import flet as ft
        from gui_components.detail_drawer import DetailDrawer
        from gui_components.task_manager import TaskInfo, TaskManager

        (self.out_root / '测试小说.txt').write_text('## 第1章\n内容\n', encoding='utf-8')
        manga_dir = self.out_root / '漫画' / '测试漫画'
        _写测试图(manga_dir / '001_第1话' / '001.jpg')
        _写测试图(manga_dir / '001_第1话' / '002.jpg')
        _写测试图(manga_dir / '002_第2话' / '001.png')
        # _单行本 目录无直接话子目录，应被跳过
        single_dir = self.out_root / '漫画' / '测试漫画_单行本'
        single_dir.mkdir(parents=True, exist_ok=True)
        (single_dir / '第01卷.cbz').write_bytes(b'PK\x05\x06' + b'\x00' * 18)

        mgr = TaskManager(page=None)
        t = TaskInfo(task_id='t_m', url='https://example.invalid/m/1',
                     title='测试漫画', status='completed', 品类='漫画',
                     output_file=str(manga_dir))
        mgr.tasks['t_m'] = t
        drawer = DetailDrawer(mgr)
        drawer.build()

        out_row = drawer._构建输出行(t)
        self.assertEqual(out_row.controls[2].icon, ft.Icons.PHOTO_LIBRARY_OUTLINED)

        with mock.patch('gui_components.detail_drawer.get_default_output_dir',
                        return_value=str(self.out_root)):
            drawer._scan_files()
        self.assertEqual(len(drawer._file_entries), 2)
        kinds = {e['kind']: e for e in drawer._file_entries}
        self.assertIn('manga', kinds)
        self.assertIn('novel', kinds)
        self.assertNotIn(str(single_dir), drawer._files)

        m_idx = next(i for i, e in enumerate(drawer._file_entries) if e['kind'] == 'manga')
        drawer._on_file_selected(m_idx)
        self.assertTrue(drawer._manga_preview.visible)
        self.assertFalse(drawer._text_preview_box.visible)
        self.assertEqual(drawer._manga_page_info.value, '第 1/2 页')
        self.assertTrue(drawer._manga_prev_btn.disabled)

        # 下一页 → 001话第2页；再下一页 → 跨到 002话第1页
        drawer._step_manga_page(1)
        self.assertEqual(drawer._manga_page_info.value, '第 2/2 页')
        drawer._step_manga_page(1)
        self.assertEqual(drawer._manga_ch_idx, 1)
        self.assertEqual(drawer._manga_page_info.value, '第 1/1 页')
        self.assertTrue(drawer._manga_next_btn.disabled)

        # 上一页 → 退回 001话第2页
        drawer._step_manga_page(-1)
        self.assertEqual(drawer._manga_ch_idx, 0)
        self.assertEqual(drawer._manga_page_idx, 1)

        # 目录直接作为 _open_folder 目标
        with mock.patch('os.startfile', create=True) as m_start:
            if os.name == 'nt':
                drawer._open_folder(str(manga_dir))
                self.assertEqual(os.path.normcase(m_start.call_args.args[0]),
                                 os.path.normcase(os.path.abspath(str(manga_dir))))


class Test远控漫画闭环(unittest.TestCase):

    def setUp(self):
        _隔离状态根(self)
        self.out_root = Path(tempfile.mkdtemp(prefix='manga_remote_'))
        self.addCleanup(lambda: shutil.rmtree(self.out_root, ignore_errors=True))
        from 远控 import 服务
        from fastapi.testclient import TestClient
        self.服务 = 服务
        服务._CONFIG = None
        p_cfg = mock.patch.object(服务, '取配置',
                                  return_value={'token': 'testtoken', '端口': 0, '绑定': '127.0.0.1'})
        p_cfg.start()
        self.addCleanup(p_cfg.stop)
        self.mgr = 服务._任务管理器()
        self.mgr.tasks.clear()
        self.client = TestClient(服务.app)

    def _建测试漫画(self, 登记=True):
        manga_dir = self.out_root / '漫画' / '测试漫画'
        _写测试图(manga_dir / '001_第1话' / '001.jpg')
        _写测试图(manga_dir / '001_第1话' / '002.png')
        _写测试图(manga_dir / '002_第2话' / '001.webp')
        if 登记:
            书架.记录('测试漫画', 'https://example.invalid/m/77', str(manga_dir),
                    品类='漫画', 品类参数={'导出格式': 'cbz', '卷界': ''})
        return manga_dir

    def test_远控漫画增量提交与书架看图cbz追更全链路(self):
        # 1) POST /api/v1/tasks 支持漫画 incremental=true
        with mock.patch.object(self.mgr, 'create_task', return_value='t_inc') as m_ct:
            r = self.client.post('/api/v1/tasks?k=testtoken', json={
                'url': 'https://example.invalid/m/77',
                'kind': '漫画',
                'incremental': True,
            })
        self.assertEqual(r.status_code, 200)
        self.assertIs(m_ct.call_args.kwargs['incremental'], True)

        # 2) /api/v1/books 合并小说与漫画且不泄露路径
        (self.out_root / '测试小说.txt').write_text('## 第一章\n你好\n', encoding='utf-8')
        self._建测试漫画(登记=True)

        with mock.patch.object(self.服务, 'get_default_output_dir',
                               return_value=str(self.out_root)):
            books = self.client.get('/api/v1/books?k=testtoken').json()['书籍']
            self.assertEqual(len(books), 2)
            manga_b = [b for b in books if b.get('品类') == '漫画'][0]
            self.assertEqual(manga_b['话数'], 2)
            self.assertEqual(manga_b['页数'], 3)
            self.assertTrue(manga_b['可追更'])
            for forbidden in ('路径', '目录URL', '品类参数'):
                self.assertNotIn(forbidden, manga_b)

            mid = manga_b['id']
            # 3) 阅读页 HTML
            r_html = self.client.get(f'/manga/{mid}?k=testtoken')
            self.assertEqual(r_html.status_code, 200)
            self.assertIn('text/html', r_html.headers.get('content-type', ''))
            self.assertEqual(self.client.get(f'/manga/{mid}').status_code, 401)

            # 4) 话列表 + 单话页列表 + 图片流 + 404
            ch_res = self.client.get(f'/api/v1/manga/{mid}/chapters?k=testtoken').json()
            self.assertEqual(ch_res['总话数'], 2)
            self.assertEqual(ch_res['章节'][0]['页数'], 2)

            p_res = self.client.get(f'/api/v1/manga/{mid}/chapter/0?k=testtoken').json()
            self.assertEqual(p_res['总页数'], 2)
            self.assertEqual(p_res['页s'][1]['文件名'], '002.png')

            img_r = self.client.get(p_res['页s'][1]['url'] + '?k=testtoken')
            self.assertEqual(img_r.status_code, 200)
            self.assertEqual(img_r.headers.get('content-type'), 'image/png')
            self.assertIn('max-age=3600', img_r.headers.get('cache-control', ''))
            self.assertEqual(
                self.client.get(f'/api/v1/manga/{mid}/page/0/99?k=testtoken').status_code, 404)

            # 5) 进度读写与非法序号 400
            self.assertEqual(
                self.client.post(f'/api/v1/manga/{mid}/progress?k=testtoken',
                                 json={'章节': 1}).status_code, 200)
            self.assertEqual(
                self.client.get(f'/api/v1/manga/{mid}/progress?k=testtoken').json(), {'章节': 1})
            self.assertEqual(
                self.client.post(f'/api/v1/manga/{mid}/progress?k=testtoken',
                                 json={'章节': -1}).status_code, 400)

            # 6) 单话 CBZ 下载
            cbz_r = self.client.get(f'/api/v1/manga/{mid}/chapter/0/cbz?k=testtoken')
            self.assertEqual(cbz_r.status_code, 200)
            with zipfile.ZipFile(io.BytesIO(cbz_r.content)) as zf:
                self.assertEqual(sorted(zf.namelist()), ['001.jpg', '002.png'])

            # 7) 一键追更 POST /update
            with mock.patch.object(self.mgr, 'create_task', return_value='t_upd') as m_upd:
                upd_r = self.client.post(f'/api/v1/manga/{mid}/update?k=testtoken')
            self.assertEqual(upd_r.status_code, 200)
            self.assertEqual(upd_r.json(), {'task_id': 't_upd'})
            self.assertEqual(m_upd.call_args.kwargs['品类'], '漫画')
            self.assertTrue(m_upd.call_args.kwargs['incremental'])
            self.assertEqual(m_upd.call_args.kwargs['品类参数'],
                             {'导出格式': 'cbz', '卷界': ''})

    def test_未登记URL的漫画追更返回404(self):
        self._建测试漫画(登记=False)
        with mock.patch.object(self.服务, 'get_default_output_dir',
                               return_value=str(self.out_root)):
            books = self.client.get('/api/v1/books?k=testtoken').json()['书籍']
            mid = books[0]['id']
            self.assertFalse(books[0]['可追更'])
            r = self.client.post(f'/api/v1/manga/{mid}/update?k=testtoken')
        self.assertEqual(r.status_code, 404)

    def test_静态检查_漫画阅读页与打包清单(self):
        m_html = (_ROOT / '源码' / '远控' / '漫画阅读.html').read_text(encoding='utf-8')
        self.assertIn('history.replaceState', m_html)
        self.assertIn("qs.delete('k')", m_html)
        self.assertGreaterEqual(m_html.count('if (!r.ok)'), 2)
        self.assertIn('切换模式', m_html)
        self.assertIn("e.key === 'ArrowRight'", m_html)

        panel_html = (_ROOT / '源码' / '远控' / '面板.html').read_text(encoding='utf-8')
        self.assertIn('id="漫画增量"', panel_html)
        self.assertIn("b.品类 === '漫画'", panel_html)
        self.assertIn('/api/v1/manga/', panel_html)

        build_py = (_ROOT / '脚本' / 'build_exe.py').read_text(encoding='utf-8')
        self.assertIn('"漫画阅读.html"', build_py)


if __name__ == '__main__':
    unittest.main(verbosity=2)
