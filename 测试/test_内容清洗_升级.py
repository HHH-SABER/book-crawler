# -*- coding: utf-8 -*-
"""清洗升级回归测试 (2026-11-14)。

背景: 实盘审阅一本 107 章 / 18.7 万字的转载书时, 暴露出五类原清洗**完全漏网**的
寄生型污染, 本测试把它们逐条钉死 (全部用例均已使用虚构占位标题/人名脱敏):

  ① 章标题内嵌平台字段  "84…（1700珠珠的加更。）" / "77…⒏mobi" / "31…高h32"
  ② 正文首段重复章名 (45 章), 重复章还顶着**上一章**的章名
  ③ 段内水印          "…没有安全感吗？小说+影视在线：『po18mobi』"
  ④ 引号方向错        "说：“我也去喝一杯。“" / 漏收尾引号
  ⑤ 字词错写          "叁十" / "参杂" / "梳理台"

运行: python -m unittest discover -s 测试
"""
import sys
import unittest
from pathlib import Path

_根 = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_根 / '源码'))


class Test章标题清洗(unittest.TestCase):

    def setUp(self):
        from 内容清洗 import 清洗章标题
        self.清 = 清洗章标题

    def test_括号内加更标记(self):
        self.assertEqual(self.清('## 84月夜重逢（1700珠珠的加更。）'), '月夜重逢')
        self.assertEqual(self.清('## 36雨夜归途（600珠珠加更）'), '雨夜归途')

    def test_裸加更标记(self):
        self.assertEqual(self.清('## 11暗巷中的微光100珠珠加更'), '暗巷中的微光')
        self.assertEqual(self.清('## 45风雪夜归人（700珠珠的加更）'), '风雪夜归人')

    def test_平台域名token(self):
        self.assertEqual(self.清('## 77晨光微亮⒏mobi'), '晨光微亮')
        self.assertEqual(self.清('## 71找个安静的角落说话「po18uip」'),
                         '找个安静的角落说话')

    def test_尾部粘连章号(self):
        self.assertEqual(self.清('## 31山谷夜雨高h32'),
                         '山谷夜雨高h')

    def test_字数与剧情标注(self):
        self.assertEqual(self.清('## 88长夜漫漫（3000字大肥章）'), '长夜漫漫')
        self.assertEqual(self.清('## 103坦白（3200字，剧情）'), '坦白')

    def test_正常标题不动(self):
        for t in ('## 3旧日往事', '## 41雨夜送药', '## 107正文完结'):
            出 = self.清(t)
            self.assertTrue(出 and '##' not in 出, t)
            self.assertNotIn('（', 出)

    def test_标题自带序号保留(self):
        """'山顶露营1/野外考察2/深度访谈1' 的数字是标题组成部分, 不得当粘连章号剥掉"""
        self.assertEqual(self.清('## 89山顶露营1'), '山顶露营1')
        self.assertEqual(self.清('## 75野外考察2'), '野外考察2')
        self.assertEqual(self.清('## 85深夜长谈1'), '深夜长谈1')

    def test_全污染时回退原值(self):
        self.assertTrue(self.清('## 100珠珠加更'))


class Test段内水印(unittest.TestCase):

    def setUp(self):
        from 内容清洗 import 清洗
        self.清 = 清洗

    def test_段内水印剥离但保留正文(self):
        出, 统计 = self.清('他好一会才想明白，对方刚刚会说这些话，'
                         '是因为他没有安全感吗？小说+影视在线：『po18mobi』')
        self.assertIn('没有安全感吗', 出)
        self.assertNotIn('po18mobi', 出)
        self.assertNotIn('影视在线', 出)
        self.assertGreaterEqual(统计['水印'], 1)

    def test_整行水印删除(self):
        出, _ = self.清('正文第一段完整的句子。\n首-发：（po18uip）\n正文第二段完整的句子。')
        self.assertIn('正文第一段', 出)
        self.assertIn('正文第二段', 出)
        self.assertNotIn('po18uip', 出)

    def test_无水印正文不被误伤(self):
        原文 = '陈默把书合上，说：“回去再说。”然后起身走向门口。'
        出, _ = self.清(原文)
        self.assertEqual(出.replace('\n', ''), 原文)


class Test重复章名(unittest.TestCase):

    def setUp(self):
        from 内容清洗 import 去重章名段落
        self.删 = 去重章名段落

    def test_完全重复的章名段(self):
        段, n = self.删('雨夜送药', ['41雨夜送药', '林远推开窗，院子里一片寂静。'])
        self.assertEqual(n, 1)
        self.assertEqual(段, ['林远推开窗，院子里一片寂静。'])

    def test_上一章章名残留(self):
        段, n = self.删('雨后初晴', ['4，后花园的旧事'])
        self.assertEqual(段, [])

    def test_粘连正文的分割(self):
        段, n = self.删('旧屋秘密被发现',
                        ['6、旧屋秘密被发陈默不着痕迹地收回视线，侧身将门拉开。'])
        self.assertEqual(n, 1)
        self.assertTrue(段[0].startswith('陈默不着痕迹'))

    def test_近似章名(self):
        段, n = self.删('别走请留步', ['44别走，请留步'])
        self.assertEqual(段, [])

    def test_正常首段不动(self):
        段, n = self.删('第一章 开端', ['那年夏天，他第一次见到海。'])
        self.assertEqual(n, 0)
        self.assertEqual(段, ['那年夏天，他第一次见到海。'])


class Test引号与截断(unittest.TestCase):

    def setUp(self):
        from 内容清洗 import 修正引号方向, 检测截断行
        self.修 = 修正引号方向
        self.检 = 检测截断行

    def test_左引号收尾修正(self):
        出, n = self.修('他呼出口气，说：“我也去喝一杯。“')
        self.assertTrue(出.endswith('”'))
        self.assertEqual(n, 1)

    def test_右引号开头修正(self):
        出, n = self.修('对他说：”那你帮我拿一下。”')
        self.assertIn('：“那你帮我拿一下。”', 出)
        self.assertEqual(n, 1)

    def test_漏收尾引号补齐(self):
        出, n = self.修('她说：“我怎么知道会这样。')
        self.assertTrue(出.endswith('”'))

    def test_截断行识别(self):
        命中 = self.检('完整的一句。\n她心里发酸，要是她这会能\n然后他走了……')
        self.assertEqual(len(命中), 1)
        self.assertIn('要是她这会能', 命中[0][1])

    def test_省略号收尾不算截断(self):
        self.assertEqual(self.检('他说：“别走……”'), [])


class Test字词补充(unittest.TestCase):

    def setUp(self):
        from 内容清洗 import 清洗
        self.清 = 清洗

    def test_叁改三(self):
        出, _ = self.清('那年他叁十多岁，住在叁楼，这是第叁次见她。')
        self.assertIn('三十多岁', 出)
        self.assertIn('三楼', 出)
        self.assertIn('第三次', 出)
        self.assertNotIn('叁', 出)

    def test_参杂与梳理台(self):
        出, _ = self.清('声音参杂着一点笑意，她靠在梳理台边。')
        self.assertIn('掺杂', 出)
        self.assertIn('流理台', 出)


class Test附言与章名残片(unittest.TestCase):

    def setUp(self):
        from 内容清洗 import 疑似作者附言, 疑似章名残片
        self.附言 = 疑似作者附言
        self.残片 = 疑似章名残片

    def test_加更说明判为附言(self):
        self.assertTrue(self.附言('100珠珠的加更，今晚12点还有一章，下次加更是200珠珠哦！'))
        self.assertTrue(self.附言('这章是作者自己想加更，不算900珠珠的加更。'))

    def test_对白不算附言(self):
        self.assertFalse(self.附言('“今晚12点还有一章。”他笑着说。'))

    def test_正文段落不算附言(self):
        self.assertFalse(self.附言('林远看了一眼手机，已经是半夜两点多了。'))

    def test_章名残片(self):
        self.assertTrue(self.残片('35山道风声呼啸3100字'))
        self.assertTrue(self.残片('88长夜漫漫（3000字大肥章）'))

    def test_正常数字开头短句不算残片(self):
        self.assertFalse(self.残片('3个人走进来，把灯打开了'))
        self.assertFalse(self.残片('1999年的夏天，他出生了。'))

    def test_整行附言被清洗删除(self):
        from 内容清洗 import 清洗
        出, 统计 = 清洗('正文第一段完整的句子。\n100珠珠的加更，今晚12点还有一章。\n正文第二段完整的句子。')
        self.assertIn('正文第一段', 出)
        self.assertIn('正文第二段', 出)
        self.assertNotIn('加更', 出)
        self.assertGreaterEqual(统计.get('附言行', 0), 1)


class Test排版集成(unittest.TestCase):

    def test_排版剥掉重复章名(self):
        from 目录链接工具 import _排版章节文本
        出 = _排版章节文本('41雨夜送药', '41雨夜送药\n林远推开窗户。', 缩进=True)
        self.assertEqual(出.count('雨夜送药'), 1)
        self.assertIn('林远推开窗户。', 出)


if __name__ == '__main__':
    unittest.main(verbosity=2)
