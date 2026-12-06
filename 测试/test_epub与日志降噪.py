# -*- coding: utf-8 -*-
"""EPUB 成品度（P8-C12）与日志洪水降噪（P8-C9）离线回归测试。"""
import io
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
import epub_exporter as ex  # noqa: E402
import 日志 as log_mod  # noqa: E402

try:
    from ebooklib import ITEM_COVER, ITEM_DOCUMENT, epub
except Exception:  # pragma: no cover
    ITEM_COVER = 10
    ITEM_DOCUMENT = 9
    epub = None


@unittest.skipUnless(ex.is_available(), 'ebooklib 未安装则跳过')
class TestEPUB成品度升级(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='epub_c12_'))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))

    def _写书(self, text: str, name: str = '测试小说.txt') -> str:
        p = self.tmp / name
        p.write_text(text, encoding='utf-8')
        return str(p)

    def test_自动封面嵌入且不破坏文档项数契约(self):
        txt = self._写书(
            '## 第一章 初入江湖\n正文段落一。\n\n'
            '## 第二章 风起云涌\n正文段落二。\n\n'
            '## 第三章 破晓\n正文段落三。\n'
        )
        ep = ex.txt_to_epub(txt, title='示例小说', author='示例作者')
        self.assertIsNotNone(ep)
        book = epub.read_epub(ep)
        doc_items = [i for i in book.get_items() if i.get_type() == ITEM_DOCUMENT]
        cover_items = [i for i in book.get_items() if i.get_type() == ITEM_COVER]
        self.assertEqual(len(doc_items), 4, '3章+1 nav，封面 create_page=False 不得新增 document')
        self.assertGreaterEqual(len(cover_items), 1)
        self.assertTrue(any('cover' in (i.get_name() or '').lower() for i in cover_items))

        # auto_cover=False 不生成封面
        ep_no_cov = str(self.tmp / '无封面.epub')
        ex.txt_to_epub(txt, epub_path=ep_no_cov, title='无封面书', auto_cover=False)
        book_nc = epub.read_epub(ep_no_cov)
        self.assertEqual([i for i in book_nc.get_items() if i.get_type() == ITEM_COVER], [])

    def test_自定义封面优先于默认封面(self):
        from PIL import Image
        cov_path = self.tmp / 'my_cover.jpg'
        buf = io.BytesIO()
        Image.new('RGB', (120, 180), (200, 30, 40)).save(buf, format='JPEG')
        cov_bytes = buf.getvalue()
        cov_path.write_bytes(cov_bytes)

        txt = self._写书('## 第一章 开端\n正文内容。\n')
        ep = ex.txt_to_epub(txt, title='自定义封面书', cover_path=str(cov_path))
        book = epub.read_epub(ep)
        covers = [i for i in book.get_items() if i.get_type() == ITEM_COVER]
        self.assertTrue(covers)
        self.assertEqual(covers[0].get_content(), cov_bytes)

    def test_独立卷标与前缀分卷生成双层nav和ncx目录(self):
        # 规则 A：独立卷标章（正文为空或极短）
        txt_a = self._写书(
            '## 第一卷 启程\n\n'
            '## 第一章 出发\n第一卷第一章内容。\n\n'
            '## 第二章 遇险\n第一卷第二章内容。\n\n'
            '## 第二卷 归途\n\n'
            '## 第三章 决战\n第二卷第三章内容。\n',
            name='独立卷标.txt',
        )
        ep_a = ex.txt_to_epub(txt_a, title='独立卷标书')
        book_a = epub.read_epub(ep_a)
        self.assertEqual(len(book_a.toc), 2)
        self.assertEqual(book_a.toc[0][0].title, '第一卷 启程')
        self.assertEqual(len(book_a.toc[0][1]), 2)
        self.assertEqual(book_a.toc[1][0].title, '第二卷 归途')
        self.assertEqual(len(book_a.toc[1][1]), 1)

        with zipfile.ZipFile(ep_a) as zf:
            names = zf.namelist()
            ncx = next(n for n in names if n.endswith('.ncx'))
            nav = next(n for n in names if 'nav' in n.lower() and n.endswith('.xhtml'))
            ncx_txt = zf.read(ncx).decode('utf-8')
            nav_txt = zf.read(nav).decode('utf-8')
            for marker in ('第一卷 启程', '第二卷 归途', '第一章 出发', '第三章 决战'):
                self.assertIn(marker, ncx_txt)
                self.assertIn(marker, nav_txt)

        # 规则 B：章节标题内嵌卷前缀
        txt_b = self._写书(
            '## 第一卷 崛起 第1章 初试锋芒\n正文A。\n\n'
            '## 第一卷 崛起 第2章 名动四方\n正文B。\n\n'
            '## 第二卷 远征 第3章 踏破山河\n正文C。\n',
            name='前缀分卷.txt',
        )
        ep_b = ex.txt_to_epub(txt_b, title='前缀分卷书')
        book_b = epub.read_epub(ep_b)
        self.assertEqual([sec.title for sec, _ in book_b.toc], ['第一卷 崛起', '第二卷 远征'])

    def test_显式分卷与来源声明扉页(self):
        txt = self._写书(
            '## 楔子\n序言内容。\n\n'
            '## 第一章 风起\n正文一。\n\n'
            '## 第二章 云涌\n正文二。\n\n'
            '## 第三章 终章\n正文三。\n'
        )
        ep = ex.txt_to_epub(
            txt,
            title='典藏版测试书',
            author='示例作者',
            source_url='https://example.invalid/book/999',
            include_jacket=True,
            volumes=[('上卷', 2, 3), ('下卷', 4, 4)],
        )
        book = epub.read_epub(ep)
        sources = book.get_metadata('DC', 'source')
        self.assertEqual(sources[0][0], 'https://example.invalid/book/999')

        docs = {i.get_name(): i.get_content().decode('utf-8', errors='replace')
                for i in book.get_items() if i.get_type() == ITEM_DOCUMENT}
        jacket_key = next(k for k in docs if k.endswith('jacket.xhtml'))
        self.assertIn('典藏版测试书', docs[jacket_key])
        self.assertIn('示例作者', docs[jacket_key])
        self.assertIn('https://example.invalid/book/999', docs[jacket_key])
        self.assertIn('仅供个人离线阅读备份', docs[jacket_key])
        # 顶层目录顺序: jacket + 楔子 + 上卷 + 下卷
        self.assertEqual(book.toc[0].title, '书籍信息')
        self.assertEqual(book.toc[1].title, '楔子')
        self.assertEqual(book.toc[2][0].title, '上卷')
        self.assertEqual(book.toc[3][0].title, '下卷')

        # 导出单篇透传来源声明与扉页
        ep2 = ex.导出单篇(
            txt, title='单篇书', author='作者乙',
            source_url='https://example.invalid/single/1',
            include_jacket=True,
        )
        book2 = epub.read_epub(ep2)
        self.assertEqual(book2.get_metadata('DC', 'source')[0][0],
                         'https://example.invalid/single/1')


class Test日志洪水降噪(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='log_c9_'))
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.logger = log_mod.AppLogger()
        self._saved = {
            k: getattr(self.logger, k, None)
            for k in ('_file', '_file_path', '_cur_date', '_cur_size',
                      '_level', '_stack_seen')
        }
        self._saved_seen_copy = dict(getattr(self.logger, '_stack_seen', {}) or {})
        self._saved_console = log_mod._console_enabled
        try:
            if self.logger._file is not None:
                self.logger._file.close()
        except Exception:
            pass
        self.logger._file = None
        self.logger._file_path = None
        self.logger._cur_date = None
        self.logger._cur_size = 0
        self.logger._level = log_mod.DEBUG
        self.logger._stack_seen = {}
        log_mod._console_enabled = False
        self._p = mock.patch.object(log_mod, 'get_log_dir', return_value=str(self.tmp))
        self._p.start()
        self.addCleanup(self._restore)

    def _restore(self):
        try:
            self._p.stop()
        finally:
            try:
                if self.logger._file is not None:
                    self.logger._file.close()
            except Exception:
                pass
            for k, v in self._saved.items():
                if k == '_stack_seen':
                    self.logger._stack_seen = self._saved_seen_copy
                else:
                    setattr(self.logger, k, v)
            log_mod._console_enabled = self._saved_console

    def _读日志(self) -> str:
        logs = sorted(self.tmp.glob('*.log'))
        return '\n'.join(p.read_text(encoding='utf-8') for p in logs)

    @staticmethod
    def _造异常(msg='连接超时'):
        try:
            raise TimeoutError(msg)
        except TimeoutError as exc:
            return exc

    def test_提取日志键规范化域名(self):
        self.assertEqual(
            log_mod.提取日志键('https://www.Example.Invalid:8443/book/1'),
            'example.invalid')
        self.assertEqual(log_mod.提取日志键('  site_x  '), 'site_x')
        self.assertEqual(log_mod.提取日志键(''), '')

    def test_exc_debug同站点抑制重复堆栈与窗口过期汇总(self):
        bl = log_mod.get('抓取测试')
        fake_now = [100.0]
        with mock.patch('日志.time.monotonic', side_effect=lambda: fake_now[0]):
            for i in range(1, 6):
                exc = self._造异常(f'timeout #{i}')
                expanded = bl.exc_debug(
                    f'请求失败({i}/5)', exc,
                    key=f'https://a.example.invalid/chap/{i}',
                    summary_level='INFO', window=60.0)
                self.assertEqual(expanded, i == 1)

            # 第 1 次为 1 个 Traceback，第 2 次起抑制，仅打印 1 次抑制提示
            txt1 = self._读日志()
            self.assertEqual(txt1.count('Traceback (most recent call last):'), 1)
            self.assertEqual(txt1.count('[日志降噪] 重复异常栈已抑制'), 1)
            for i in range(1, 6):
                self.assertIn(f'[INFO] [抓取测试] 请求失败({i}/5)', txt1)
            # 堆栈行一律为 DEBUG 级，不得以 INFO 刷屏
            tb_lines = [ln for ln in txt1.splitlines()
                        if 'Traceback (most recent call last):' in ln]
            self.assertTrue(all('[DEBUG]' in ln for ln in tb_lines))

            # 不同站点互不抑制
            exc_b = self._造异常('timeout B')
            self.assertTrue(
                bl.exc_debug('B站失败', exc_b, key='https://b.example.invalid/1', window=60.0))

            # 窗口过期后重新展开，并报告此前抑制次数（第2-5次共4次）
            fake_now[0] = 200.0
            exc_after = self._造异常('timeout after window')
            self.assertTrue(
                bl.exc_debug('窗口后重试', exc_after,
                             key='https://a.example.invalid/chap/99', window=60.0))
            txt2 = self._读日志()
            self.assertIn('此前已抑制 4 次', txt2)

    def test_error_exc保留ERROR摘要且堆栈降DEBUG并抑制(self):
        exc = self._造异常('fatal read')
        r1 = log_mod.error_exc('任务1', '任务异常: fatal read', exc,
                               key='https://c.example.invalid/book/1')
        r2 = log_mod.error_exc('任务1', '任务异常: fatal read again', exc,
                               key='https://c.example.invalid/book/2')
        self.assertTrue(r1)
        self.assertFalse(r2)
        content = self._读日志()
        self.assertIn('[ERROR] [任务1] 任务异常: fatal read', content)
        self.assertIn('[ERROR] [任务1] 任务异常: fatal read again', content)
        for ln in content.splitlines():
            if 'Traceback (most recent call last):' in ln or 'raise TimeoutError' in ln:
                self.assertIn('[DEBUG]', ln)

    def test_源码不再直接调用traceback_print_exc(self):
        for rel in ('源码/页面抓取.py', '源码/爬虫.py'):
            src = (_ROOT / rel).read_text(encoding='utf-8')
            self.assertNotIn('traceback.print_exc()', src,
                             f'{rel} 仍有未降噪的裸 traceback.print_exc()')


if __name__ == '__main__':
    unittest.main(verbosity=2)
