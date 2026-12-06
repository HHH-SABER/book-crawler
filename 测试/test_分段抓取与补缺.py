# -*- coding: utf-8 -*-
"""长书分段抓取、全本合并、缺口审计与自动补缺测试 (2026-12-06)。"""
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import _沙箱  # noqa: F401

_根 = Path(__file__).resolve().parent.parent
_源码 = _根 / '源码'
for _p in (str(_根), str(_源码)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


class Test纯函数(unittest.TestCase):

    def setUp(self):
        import 分段抓取 as S
        self.S = S

    def test_规划分段_整除与余数与自定义区间(self):
        self.assertEqual(self.S.规划分段(600, 300), [(1, 300), (301, 600)])
        self.assertEqual(self.S.规划分段(650, 300), [(1, 300), (301, 600), (601, 650)])
        self.assertEqual(self.S.规划分段(1000, 200, 250, 620),
                         [(250, 449), (450, 620)])
        with self.assertRaises(ValueError):
            self.S.规划分段(100, 0)
        with self.assertRaises(ValueError):
            self.S.规划分段(100, 50, 80, 10)

    def test_提取章号_阿拉伯与中文与无号(self):
        self.assertEqual(self.S.提取章号('第12章 初遇'), 12)
        self.assertEqual(self.S.提取章号('## 第 305 话 风起'), 305)
        self.assertEqual(self.S.提取章号('第十二章 重逢'), 12)
        self.assertEqual(self.S.提取章号('第一百零五章 决战'), 105)
        self.assertEqual(self.S.提取章号('第二千零二十章 终局'), 2020)
        self.assertEqual(self.S.提取章号('41、雨夜送药'), 41)
        self.assertIsNone(self.S.提取章号('序言：山雨欲来'))

    def test_聚类缺口窗口(self):
        self.assertEqual(self.S.聚类缺口窗口([]), [])
        self.assertEqual(
            self.S.聚类缺口窗口([5, 6, 8, 20, 22, 35], 最大跨度=10, 合并间隔=3),
            [(5, 8), (20, 22), (35, 35)],
        )
        # 间隔虽小但超过最大跨度则切分
        self.assertEqual(
            self.S.聚类缺口窗口([1, 3, 5, 7, 9, 11], 最大跨度=6, 合并间隔=3),
            [(1, 5), (7, 11)],
        )


class Test合并与缺口审计(unittest.TestCase):

    def setUp(self):
        import 分段抓取 as S
        self.S = S
        self.tmpdir = tempfile.mkdtemp(prefix='nc_seg_')

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_合并保留最长有效正文且生成缺口报告(self):
        p1 = Path(self.tmpdir) / '长书_第1-3章.txt'
        p2 = Path(self.tmpdir) / '长书_第4-5章.txt'
        patch = Path(self.tmpdir) / '_已去重' / '长书_第2-2章.txt'
        patch.parent.mkdir(parents=True, exist_ok=True)

        p1.write_text(
            '## 第1章 开端\n\n　　第一章正文较长内容。\n\n'
            '## 第2章 失落\n\n'
            '## 第3章 转折\n\n　　第三章完整正文。\n',
            encoding='utf-8',
        )
        p2.write_text('## 第5章 结局\n\n　　第五章完整正文。\n', encoding='utf-8')
        patch.write_text('## 第2章 失落\n\n　　第二章补回来的较长正文内容。\n', encoding='utf-8')

        files = self.S.扫描分段文件(self.tmpdir, 书名='长书', 含隔离区=True)
        self.assertEqual(len(files), 3)

        out = Path(self.tmpdir) / '长书.txt'
        res = self.S.合并分段(files, str(out), 书名='长书', 期望总章数=5, 缩进=True)
        self.assertEqual(res['有正文'], 4)
        self.assertEqual(res['缺章'], [4])
        self.assertEqual(res['空章'], [])
        txt = out.read_text(encoding='utf-8')
        self.assertIn('第二章补回来的较长正文内容', txt)
        self.assertTrue(Path(res['缺口报告']).is_file())

        audit = self.S.审计缺口(str(out), 期望总章数=5)
        self.assertEqual(audit['缺章'], [4])
        self.assertEqual(audit['缺口合并'], [(4, 4)])

    def test_无数字标题分段按文件名偏移对齐(self):
        p1 = Path(self.tmpdir) / '散文集_第1-2章.txt'
        p2 = Path(self.tmpdir) / '散文集_第3-4章.txt'
        p1.write_text('## 春风\n\n　　第一篇内容。\n\n## 夏雨\n\n　　第二篇内容。\n', encoding='utf-8')
        p2.write_text('## 秋月\n\n　　第三篇内容。\n\n## 冬雪\n\n　　第四篇内容。\n', encoding='utf-8')

        files = self.S.扫描分段文件(self.tmpdir, 书名='散文集')
        out = Path(self.tmpdir) / '散文集.txt'
        res = self.S.合并分段(files, str(out), 书名='散文集', 期望总章数=4, 缩进=True)
        self.assertEqual(res['有正文'], 4)
        self.assertEqual(res['缺章'], [])


class Test分段编排与补缺集成(unittest.TestCase):

    def setUp(self):
        import 分段抓取 as S
        self.S = S
        self.tmpdir = tempfile.mkdtemp(prefix='nc_seg_run_')

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_运行分段抓取_含段级续跑与自动补缺与EPUB(self):
        import 爬虫 as C

        # 预先写入第 1-2 章完整分段，验证 resume=True 会跳过该段
        seg_dir = Path(self.tmpdir) / '_分段_测试长书'
        seg_dir.mkdir(parents=True, exist_ok=True)
        (seg_dir / '测试长书_第1-2章.txt').write_text(
            '## 第1章 起\n\n　　第一段足够长的内容。\n\n## 第2章 承\n\n　　第二段足够长的内容。\n',
            encoding='utf-8',
        )

        run_calls = []

        class _FakeSpider:
            def __init__(self, base_url):
                self.last_aborted = False
                self._目录页为空 = False
                self.last_request_error = ''
                self.last_status_code = 200

            def get_novel_title(self, url):
                return '测试长书'

            def get_chapter_list(self, url, sort=True):
                return [{'title': f'第{i}章 标题{i}', 'url': f'{url}/{i}'} for i in range(1, 5)]

            def run(self, url, **kw):
                sr, er = kw['chapter_range']
                run_calls.append((sr, er, kw.get('resume')))
                out_dir = Path(kw['output_dir'])
                out_file = out_dir / f'测试长书_第{sr}-{er}章.txt'
                if (sr, er) == (3, 4) and len(run_calls) == 1:
                    # 首次第 3-4 段故意留第 4 章为空正文，触发自动补缺
                    out_file.write_text(
                        '## 第3章 转\n\n　　第三章正文。\n\n## 第4章 合\n\n',
                        encoding='utf-8',
                    )
                else:
                    blocks = []
                    for n in range(sr, er + 1):
                        blocks.append(f'## 第{n}章 标题{n}\n\n　　补全后的第{n}章正文。')
                    out_file.write_text('\n\n'.join(blocks) + '\n', encoding='utf-8')
                return str(out_file)

            def close(self):
                pass

        with mock.patch.object(C, 'validate_public_url', return_value=None), \
             mock.patch.object(C, 'NovelSpider', _FakeSpider), \
             mock.patch('书架.记录') as m_shelf, \
             mock.patch('网站清单.记录') as m_ledger, \
             mock.patch('epub_exporter.txt_to_epub') as m_epub:
            res = self.S.运行分段抓取(
                'https://seg.example.com/book/1',
                每段=2, 段间等待=0, 输出目录=self.tmpdir,
                自动合并=True, 自动补缺=True, 补缺轮次=1,
                export_epub=True, resume=True,
            )

        # 第 1-2 段被跳过，仅抓取 (3,4) 和补缺窗口 (4,4)
        self.assertEqual(run_calls, [(3, 4, True), (4, 4, False)])
        self.assertEqual(res['补缺窗口数'], 1)
        self.assertEqual(res['合并']['有正文'], 4)
        self.assertEqual(res['合并']['缺章'], [])
        self.assertEqual(res['合并']['空章'], [])
        self.assertTrue(Path(res['输出文件']).is_file())
        m_shelf.assert_called_once()
        m_ledger.assert_called_once()
        m_epub.assert_called_once()

    def test_运行分段抓取_停止信号可中断(self):
        import 爬虫 as C
        ev = threading.Event()
        ev.set()

        class _FakeSpider:
            def __init__(self, base_url):
                pass

            def get_novel_title(self, url):
                return '测试中断书'

            def get_chapter_list(self, url, sort=True):
                return [{'title': f'第{i}章', 'url': f'{url}/{i}'} for i in range(1, 5)]

            def close(self):
                pass

        with mock.patch.object(C, 'validate_public_url', return_value=None), \
             mock.patch.object(C, 'NovelSpider', _FakeSpider):
            res = self.S.运行分段抓取(
                'https://seg-stop.example.com/book/1',
                每段=2, 段间等待=0, 输出目录=self.tmpdir, stop_event=ev,
            )
        self.assertTrue(res['已停止'])
        self.assertEqual(res['成功段数'], 0)

    def test_补缺全本原地回填(self):
        import 爬虫 as C
        full_file = Path(self.tmpdir) / '残缺测试书.txt'
        blocks = ['## 第1章 一\n\n　　第一章正文。\n', '## 第2章 二\n\n']
        for n in range(3, 10):
            blocks.append(f'## 第{n}章 第{n}节\n\n　　第{n}章正文。\n')
        full_file.write_text('\n'.join(blocks), encoding='utf-8')

        class _FakeSpider:
            def __init__(self, base_url):
                pass

            def run(self, url, **kw):
                sr, er = kw['chapter_range']
                out_file = Path(kw['output_dir']) / f'残缺测试书_第{sr}-{er}章.txt'
                if sr == 2:
                    out_file.write_text(
                        '## 第2章 二\n\n　　第二章补抓成功正文。\n',
                        encoding='utf-8',
                    )
                else:
                    out_file.write_text(
                        '## 第10章 十\n\n　　第十章补抓成功正文。\n',
                        encoding='utf-8',
                    )
                return str(out_file)

            def close(self):
                pass

        with mock.patch.object(C, 'validate_public_url', return_value=None), \
             mock.patch.object(C, 'NovelSpider', _FakeSpider):
            res = self.S.补缺全本(
                str(full_file), 'https://gap.example.com/book/1',
                期望总章数=10, 最大跨度=10, 间隔秒=0,
            )

        # 第2章(空) 与 第4-10章(缺) 超过最大跨度10会切分为2个补抓窗口
        self.assertEqual(res['补抓窗口数'], 2)
        body = full_file.read_text(encoding='utf-8')
        self.assertIn('第二章补抓成功正文', body)
        self.assertIn('第十章补抓成功正文', body)

    def test_CLI_merge与fill_gaps与run_crawl分段分发(self):
        import 爬虫 as C
        seg_dir = Path(self.tmpdir) / 'segs'
        seg_dir.mkdir(parents=True, exist_ok=True)
        (seg_dir / 'CLI测试_第1-2章.txt').write_text(
            '## 第1章 A\n\n　　内容A。\n\n## 第2章 B\n\n　　内容B。\n',
            encoding='utf-8',
        )
        out_txt = Path(self.tmpdir) / 'CLI合并.txt'
        rc = C._cli_merge_segments([
            '爬虫.py', '--merge', str(seg_dir),
            '--title', 'CLI测试', '--total', '2', '--output', str(out_txt),
        ])
        self.assertEqual(rc, 0)
        self.assertTrue(out_txt.is_file())

        with mock.patch.object(C, 'validate_public_url', return_value=None), \
             mock.patch('分段抓取.运行分段抓取', return_value={'输出文件': str(out_txt)}) as m_run:
            got = C.run_crawl('https://cli-seg.example.com/book/1',
                              opt=C.CrawlOptions(mode='segmented', segment_size=150))
        self.assertEqual(got, str(out_txt))
        self.assertEqual(m_run.call_args.kwargs['每段'], 150)

    def test_GUI表单与TaskManager与远控API接线(self):
        from gui_components.input_bar import InputBar
        from gui_components.task_manager import TaskInfo, TaskManager

        mgr = TaskManager(page=None)
        bar = InputBar(mgr)
        bar.build()
        bar.url_input.value = 'https://seg-gui.example.com/book/1'
        bar.mode_dropdown.value = 'segmented'
        bar._on_mode_change(None)
        self.assertTrue(bar.segment_size_input.visible)
        bar.segment_size_input.value = '250'

        with mock.patch.object(mgr, 'create_task', return_value='t_seg') as m_create, \
             mock.patch.object(mgr, 'select_task'):
            bar.on_start_click(None)
        m_create.assert_called_once()
        kw = m_create.call_args.kwargs
        self.assertEqual(kw['mode'], 'segmented')
        self.assertEqual(kw['品类参数'], {'每段章数': 250})

        # TaskManager._执行抓取 透传 segment_size
        import 爬虫 as C
        t = TaskInfo(task_id='t_seg', url='https://seg-gui.example.com/book/1',
                     mode='segmented', 品类='小说', 品类参数={'每段章数': 250})
        with mock.patch.object(C, 'run_crawl', return_value='out.txt') as m_rc:
            mgr._执行抓取(t, t.url, 'segmented', None, None, None, True, None, False, False)
        self.assertEqual(m_rc.call_args.kwargs['opt'].mode, 'segmented')
        self.assertEqual(m_rc.call_args.kwargs['opt'].segment_size, 250)

        # 远控 API 支持 mode='segmented' + segment_size
        from fastapi.testclient import TestClient
        from 远控 import 服务 as R
        with mock.patch.object(R, '_要求鉴权', return_value=None), \
             mock.patch.object(R, '_任务管理器', return_value=mgr), \
             mock.patch.object(C, 'validate_public_url', return_value=None), \
             mock.patch.object(mgr, 'create_task', return_value='t_rc') as m_rc2:
            client = TestClient(R.app)
            r_ok = client.post('/api/v1/tasks', json={
                'url': 'https://seg-rc.example.com/book/1',
                'mode': 'segmented',
                'segment_size': 400,
            })
            self.assertEqual(r_ok.status_code, 200)
            self.assertEqual(m_rc2.call_args.kwargs['mode'], 'segmented')
            self.assertEqual(m_rc2.call_args.kwargs['品类参数'], {'每段章数': 400})

            r_bad = client.post('/api/v1/tasks', json={
                'url': 'https://seg-rc.example.com/book/1',
                'mode': 'segmented',
                'segment_size': 0,
            })
            self.assertEqual(r_bad.status_code, 400)


if __name__ == '__main__':
    unittest.main(verbosity=2)
