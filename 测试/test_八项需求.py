# -*- coding: utf-8 -*-
"""八项需求改造回归 (2026-10-03, v2.4.45)

覆盖: #2 终态通知+音效 / #3 双失效标记 / #4 组装发布脚本 / #5 首次引导 /
#6 常显滚动条 / #7 远控局域网直连 / K37 死书弹窗 async 修复。
静态契约用例锁字符串防倒退; 行为用例经 _沙箱 隔离状态根。
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

import _沙箱  # noqa: F401  沙箱: LOCALAPPDATA → 一次性临时目录

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / '源码'


def _读(相对: str) -> str:
    return (_SRC / 相对).read_text(encoding='utf-8')


def _去整行注释(文本: str) -> str:
    """去掉**整行**注释后返回, 供静态契约断言使用。

    否则"注释里提到某函数名/某写法"会让断言误报 (2026-10-04 实际踩到:
    失败分支的说明注释里写了 `_写首次flag`, 被当成"失败分支调用了它")。
    只去整行注释 —— 行尾 `#` 不能碰: 代码里有颜色字面量 `'#AD5710'` 之类。
    """
    return '\n'.join(l for l in 文本.splitlines() if not l.strip().startswith('#'))


def _控件树含(根, 目标) -> bool:
    """递归遍历 Flet 控件树, 判断 `目标` 是否真的被挂载 (content / controls)。

    用途: "控件建了但没放进布局"是静默失败 —— 用户看不到、测试也只 `hasattr` 就过。
    这里真构建一次控件树再走一遍, 把这类孤儿控件钉死。
    """
    待查 = [根]
    已见 = set()
    while 待查:
        当前 = 待查.pop()
        if 当前 is None or id(当前) in 已见:
            continue
        已见.add(id(当前))
        if 当前 is 目标:
            return True
        for 子 in (getattr(当前, 'controls', None) or []):
            待查.append(子)
        内容 = getattr(当前, 'content', None)
        if 内容 is not None:
            待查.append(内容)
    return False


class Test终态通知行为(unittest.TestCase):
    """#2: _set_terminal 入队 + 音效静默 + 队列 FIFO 消费"""

    def setUp(self):
        from gui_components.task_manager import TaskManager
        self.mgr = TaskManager(page=None)

    def _任务(self, title='测试书'):
        from gui_components.task_manager import TaskInfo
        return TaskInfo(task_id='t1', url='https://example.com/book',
                        title=title)

    def test_completed入队成功通知(self):
        t = self._任务()
        self.mgr._set_terminal(t, 'completed')
        n = self.mgr.取一条待弹通知()
        self.assertIsNotNone(n)
        self.assertEqual(n['状态'], 'success')
        self.assertEqual(n['书名'], '测试书')
        self.assertEqual(n['原因'], '')

    def test_failed带error原因(self):
        t = self._任务()
        t.error = '目录页返回 404'
        self.mgr._set_terminal(t, 'failed')
        n = self.mgr.取一条待弹通知()
        self.assertEqual(n['状态'], 'fail')
        self.assertIn('404', n['原因'])

    def test_dead_pending带判定原因(self):
        t = self._任务()
        t.dead = {'类型': '书已删除', '原因': '目录 0 章节'}
        self.mgr._set_terminal(t, 'dead_pending')
        n = self.mgr.取一条待弹通知()
        self.assertEqual(n['状态'], 'fail')
        self.assertIn('书已删除', n['原因'])
        self.assertIn('0 章节', n['原因'])

    def test_stopped不通知(self):
        t = self._任务()
        self.mgr._set_terminal(t, 'stopped')
        self.assertIsNone(self.mgr.取一条待弹通知())

    def test_空队列返回None(self):
        self.assertIsNone(self.mgr.取一条待弹通知())

    def test_音效异常静默(self):
        # 非 Windows 无 winsound / 声音设备缺失: 不抛异常即通过
        t = self._任务()
        self.mgr._播放终态音效('completed')
        self.mgr._播放终态音效('failed')
        self.mgr._播放终态音效('stopped')

    def test_通知队列FIFO(self):
        a = self._任务('甲')
        b = self._任务('乙')
        self.mgr._set_terminal(a, 'completed')
        self.mgr._set_terminal(b, 'completed')
        self.assertEqual(self.mgr.取一条待弹通知()['书名'], '甲')
        self.assertEqual(self.mgr.取一条待弹通知()['书名'], '乙')


class Test通知队列与静音(unittest.TestCase):
    """#2 (2026-10-04 修复): 有界队列 / 相邻去重 / 幂等 / 状态白名单 / 静音开关

    旧实现的四个缺口: 队列无上限(集中结束会长时间连弹)、append 不持锁、
    `else` 把任何非 completed/stopped 都当失败通知、无静音入口。
    """

    def setUp(self):
        from gui_components.task_manager import TaskManager
        self.mgr = TaskManager(page=None)

    def _任务(self, tid, title):
        from gui_components.task_manager import TaskInfo
        return TaskInfo(task_id=tid, url='https://example.com/b', title=title)

    def test_队列有界_只留最近N条(self):
        上限 = self.mgr._通知上限
        for i in range(上限 + 7):
            self.mgr._入队通知({'书名': f'书{i}', '状态': 'success', '原因': ''})
        self.assertEqual(len(self.mgr._通知待弹), 上限)
        self.assertEqual(self.mgr._通知待弹[-1]['书名'], f'书{上限 + 6}',
                         '有界裁剪必须保留最新的那条')

    def test_相邻同书同状态合并为一条(self):
        self.mgr._入队通知({'书名': 'A', '状态': 'fail', '原因': '第一次'})
        self.mgr._入队通知({'书名': 'A', '状态': 'fail', '原因': '第二次'})
        self.assertEqual(len(self.mgr._通知待弹), 1, '相邻同书同状态应合并')
        self.assertEqual(self.mgr._通知待弹[0]['原因'], '第二次', '合并须保留最新原因')

    def test_未知状态不再被当失败通知(self):
        t = self._任务('t1', '书')
        self.mgr._set_terminal(t, 'queued')      # 未来新增的状态
        self.assertIsNone(self.mgr.取一条待弹通知(),
                          '非白名单状态不得走"失败"分支 (旧实现 else 通吃)')

    def test_重复置同终态幂等(self):
        t = self._任务('t1', '书')
        self.mgr._set_terminal(t, 'completed')
        self.mgr._set_terminal(t, 'completed')
        self.assertIsNotNone(self.mgr.取一条待弹通知())
        self.assertIsNone(self.mgr.取一条待弹通知(), '重复置同终态不得重复通知')

    def test_偏好往返与持久化(self):
        import 界面偏好
        界面偏好.清空缓存()
        self.assertTrue(界面偏好.设置('提示音', False))
        界面偏好.清空缓存()                      # 丢缓存, 强制重新读盘
        self.assertFalse(界面偏好.取('提示音', True), '偏好应真的落盘')

    def test_静音后不播放音效_开启后播放(self):
        import 界面偏好
        界面偏好.清空缓存()
        播放 = []
        假模块 = mock.MagicMock()
        假模块.MessageBeep = lambda *a, **k: 播放.append(a)
        with mock.patch.dict(sys.modules, {'winsound': 假模块}):
            界面偏好.设置('提示音', False)
            self.mgr._播放终态音效('completed')
            self.assertEqual(播放, [], '静音后不得播放提示音')
            界面偏好.设置('提示音', True)
            self.mgr._播放终态音效('completed')
            self.assertEqual(len(播放), 1, '开启后应播放提示音')

    def test_输入条有提示音开关且真的在布局里并能持久化(self):
        from gui_components.input_bar import InputBar
        import 界面偏好
        界面偏好.清空缓存()
        bar = InputBar(self.mgr)
        根 = bar.build()                     # 只建一次, 之后属性引用才有效
        self.assertTrue(hasattr(bar, '提示音_switch'), '输入条应提供静音入口')
        self.assertTrue(_控件树含(根, bar.提示音_switch),
                        '提示音开关必须真的挂进布局 —— 建了不挂=孤儿控件, 用户看不到')
        bar._on_提示音切换(mock.Mock(control=mock.Mock(value=False)))
        界面偏好.清空缓存()
        self.assertFalse(界面偏好.取('提示音', True), '开关切换应持久化')


class Test托盘终态气泡(unittest.TestCase):
    """#2 (2026-10-09 补): 窗口最小化/隐藏到托盘时 SnackBar 不可见,
    终态通知改走 pystray 系统气泡 —— 纯文案聚合与发送容错在此离线验证。"""

    def test_单条成功文案与SnackBar一致(self):
        from gui_components.tray import 终态气泡文本
        self.assertEqual(终态气泡文本([{'书名': '甲', '状态': 'success', '原因': ''}]),
                         '抓取完成: 《甲》')

    def test_单条失败带原因(self):
        from gui_components.tray import 终态气泡文本
        self.assertEqual(终态气泡文本([{'书名': '甲', '状态': 'fail', '原因': '超时'}]),
                         '抓取失败: 《甲》\n超时')

    def test_多条聚合成功失败分行(self):
        from gui_components.tray import 终态气泡文本
        t = 终态气泡文本([
            {'书名': '甲', '状态': 'success', '原因': ''},
            {'书名': '乙', '状态': 'success', '原因': ''},
            {'书名': '丙', '状态': 'fail', '原因': ''},
        ])
        self.assertIn('抓取完成 2 本', t)
        self.assertIn('《甲》、《乙》', t)
        self.assertIn('抓取失败 1 本', t)
        self.assertIn('《丙》', t)

    def test_超3本折叠为等(self):
        from gui_components.tray import 终态气泡文本
        items = [{'书名': c, '状态': 'success', '原因': ''} for c in 'ABCDE']
        t = 终态气泡文本(items)
        self.assertIn('抓取完成 5 本', t)
        self.assertNotIn('《D》', t, '超过 3 本须折叠, 不得全列')
        self.assertTrue(t.endswith('等'))

    def test_空列表返回空串(self):
        from gui_components.tray import 终态气泡文本
        self.assertEqual(终态气泡文本([]), '')

    def test_发气泡调用notify并带标题(self):
        from gui_components.tray import 发终态气泡

        class 假托盘:
            def __init__(self):
                self.calls = []

            def notify(self, msg, title=None):
                self.calls.append((msg, title))

        icon = 假托盘()
        self.assertTrue(发终态气泡(icon, [{'书名': '甲', '状态': 'success', '原因': ''}]))
        self.assertEqual(len(icon.calls), 1)
        self.assertEqual(icon.calls[0][1], '拾卷', '气泡须带应用标题')

    def test_无托盘返回假不抛(self):
        from gui_components.tray import 发终态气泡
        self.assertFalse(发终态气泡(None, [{'书名': '甲', '状态': 'success', '原因': ''}]))
        self.assertFalse(发终态气泡(None, []))

    def test_notify异常静默返回假(self):
        from gui_components.tray import 发终态气泡

        class 炸托盘:
            def notify(self, *a, **k):
                raise RuntimeError('后端不支持')

        self.assertFalse(发终态气泡(炸托盘(), [{'书名': '甲', '状态': 'fail', '原因': ''}]),
                         'notify 异常须吞掉并返回 False (调用方回退 SnackBar)')

    # ---- 自动去重片段 (2026-10-10): 下载完就已去重的通知呈现 ----

    def test_去重片段无动作返回空(self):
        from gui_components.tray import 去重片段
        self.assertEqual(去重片段(0, 0), '', '无去重动作时不打扰')

    def test_单条成功带自动去重片段(self):
        from gui_components.tray import 终态气泡文本
        t = 终态气泡文本([{'书名': '甲', '状态': 'success', '原因': '',
                         '去重清理': 2, '去重待确认': 1}])
        self.assertEqual(t, '抓取完成: 《甲》\n已自动去重 2 项，1 项疑似待确认')

    def test_多条聚合去重合计一行(self):
        from gui_components.tray import 终态气泡文本
        t = 终态气泡文本([
            {'书名': '甲', '状态': 'success', '原因': '', '去重清理': 2},
            {'书名': '乙', '状态': 'success', '原因': '', '去重待确认': 1},
        ])
        self.assertIn('已自动去重 2 项，1 项疑似待确认', t)


class Test异常路径顺序(unittest.TestCase):
    """#2 顺序修正: task.error 先于 _记死书 先于 _set_terminal。

    旧序 _set_terminal 先跑, 通知入队时 task.error 尚为空 → 失败原因恒 ''。
    """

    def test_异常路径顺序(self):
        # P9 阶段4: 异常收尾拆入 _任务异常收尾 —— 锚点从 'except' 字样改为
        # 方法名, 守护意图不变 (error → 记死书 → 置终态 + dead_pending 传参)
        文本 = _读('gui_components/task_manager.py')
        块 = 文本.split('def _任务异常收尾')[1][:2000]
        i_err = 块.find('task.error = str(e)')
        i_记 = 块.find('self._记死书(task, e)')
        i_ter = 块.find('self._set_terminal(')
        self.assertGreaterEqual(i_err, 0, '异常路径未找到 task.error 赋值')
        self.assertLess(i_err, i_记, 'task.error 必须先于 _记死书 (通知要展示原因)')
        self.assertLess(i_记, i_ter, '_记死书 必须先于 _set_terminal (dead 原因入通知)')
        self.assertIn("task.status if task.status == 'dead_pending'", 块,
                      '终态调用未按 dead_pending 传参 → 死书终态被改写为 failed')


class Test网站失效判定(unittest.TestCase):
    """#3: 是网站失效异常 特征判定 (纯函数, 双失效分支的数据信号)"""

    def test_DNS特征命中(self):
        from 死书处理 import 是网站失效异常
        self.assertTrue(是网站失效异常('[Errno 11001] getaddrinfo failed'))
        self.assertTrue(是网站失效异常(
            "NameResolutionError: Failed to resolve 'example.com'"))
        self.assertTrue(是网站失效异常('Temporary failure in name resolution'))
        self.assertTrue(是网站失效异常('no address associated with hostname'))

    def test_临时故障不命中(self):
        from 死书处理 import 是网站失效异常
        self.assertFalse(是网站失效异常('Service Temporarily Unavailable'))
        self.assertFalse(是网站失效异常('502 Bad Gateway'))
        self.assertFalse(是网站失效异常('目录无章节'))
        self.assertFalse(是网站失效异常(''))
        self.assertFalse(是网站失效异常(None))

    # ---- 2026-10-04 修复补充: 标志必须在**判定侧**算出并结构化带走 ----
    # 此前只测了纯函数, 没有任何用例验证"标志真的会置位、并被下游读到",
    # 于是该需求自上线起从未生效却一路绿灯 (见 文档/审查报告汇总.md 2026-10-04 条目)。

    def test_判定死书_域名死时置标志(self):
        from 死书处理 import 判定死书
        死 = 判定死书(页面为空=True, 书名='某书', 章节数=0,
                      网络异常文本="ConnectionError: HTTPSConnectionPool(host='x'): "
                                   '[Errno 11001] getaddrinfo failed')
        self.assertTrue(死['网站失效'])
        self.assertEqual(死['类型'], '站点不可达')

    def test_判定死书_临时5xx不置标志(self):
        from 死书处理 import 判定死书
        死 = 判定死书(页面为空=True, 书名='某书', 章节数=0,
                      网络异常文本='HTTP 502 服务器错误')
        self.assertFalse(死['网站失效'])

    def test_判定死书_非页面为空分支一律不置标志(self):
        from 死书处理 import 判定死书
        for kw in (dict(页面为空=False, 书名='占位值', 章节数=0),
                   dict(页面为空=False, 书名='502 Bad Gateway', 章节数=0),
                   dict(页面为空=False, 书名='正常书名', 章节数=0)):
            死 = 判定死书(网络异常文本='[Errno 11001] getaddrinfo failed', **kw)
            self.assertIsNotNone(死)
            self.assertFalse(死['网站失效'], f'{kw} 不应置位')

    def test_死书错误结构化携带标志(self):
        from 死书处理 import 死书错误
        e = 死书错误('站点不可达', '目录页三次重试均未取到内容 (页面为空), 站点不可达或网络受限',
                    'https://x.example.com/b', True)
        self.assertTrue(e.网站失效)
        self.assertFalse(
            死书错误('站点不可达', '原因', 'https://x.example.com/b').网站失效)


class Test双失效链路集成(unittest.TestCase):
    """#3 修复的**端到端**用例: 判定 → 死书错误 → _记死书 → 落盘 + 入待弹队列。

    这正是此前缺失的那一类测试 —— 只测纯函数与源码字符串存在性, 无法发现
    "标志在真实链路上永远不会被置位", 死代码因此长期潜伏。
    """

    def setUp(self):
        from gui_components.task_manager import TaskManager, TaskInfo
        self.mgr = TaskManager(page=None)
        self._TaskInfo = TaskInfo

    def _喂一次(self, url, 网络异常文本):
        from 死书处理 import 判定死书, 死书错误
        t = self._TaskInfo(task_id='td1', url=url, title='测试书')
        死 = 判定死书(页面为空=True, 书名='测试书', 章节数=0,
                      网络异常文本=网络异常文本)
        self.mgr._记死书(t, 死书错误(死['类型'], 死['原因'], url, 死['网站失效']))
        return t

    def test_域名死_标志贯通到task并落盘且入队(self):
        url = 'https://dead1.example.com/book'
        t = self._喂一次(url, "ConnectionError: [Errno 11001] getaddrinfo failed")
        self.assertTrue(t.dead['网站失效'], 'task.dead 应带标志 (GUI 据此分流补址弹窗)')
        self.assertEqual(t.status, 'dead_pending')
        self.assertEqual(self.mgr.取一条待弹死书(), t.task_id)
        from 死书处理 import 载入
        记录 = next(r for r in 载入() if r.get('网址') == url)
        self.assertTrue(记录['网站失效'], '标志应随记录落盘 (清单页/重启后仍可见)')

    def test_临时故障_标志为假不误弹(self):
        url = 'https://flaky2.example.com/book'
        t = self._喂一次(url, 'HTTP 502 服务器错误')
        self.assertFalse(t.dead.get('网站失效'))
        self.assertFalse(t.dead['网站失效'])


class Test远控局域网直连(unittest.TestCase):
    """#7: 默认 0.0.0.0 + 旧默认 127.0.0.1 迁移 + 展示地址解析"""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp(prefix='nc_rq7_')

    def _取配置(self, disk: dict):
        import json
        cfg_file = os.path.join(self.tmp, '远控配置.json')
        Path(cfg_file).resolve().write_text(
            json.dumps(disk, ensure_ascii=False), encoding='utf-8')
        from 远控 import 配置
        with mock.patch.object(配置, '_配置路径', lambda: cfg_file), \
                mock.patch.object(配置, '_CONFIG', None):
            return 配置.取配置(), cfg_file

    def test_首建默认绑定0_0_0_0(self):
        cfg, _ = self._取配置({'token': 'x' * 32})
        self.assertEqual(cfg['绑定'], '0.0.0.0')

    def test_旧默认127迁移为0_0_0_0并回写(self):
        import json
        cfg, cfg_file = self._取配置({'绑定': '127.0.0.1', 'token': 'x' * 32})
        self.assertEqual(cfg['绑定'], '0.0.0.0')
        with open(cfg_file, encoding='utf-8') as f:
            self.assertEqual(json.load(f)['绑定'], '0.0.0.0', '迁移未回写磁盘')

    def test_用户手改的其他绑定不受影响(self):
        cfg, _ = self._取配置({'绑定': '192.168.1.5', 'token': 'x' * 32})
        self.assertEqual(cfg['绑定'], '192.168.1.5')

    def test_展示地址0_0_0_0解析为局域网IP(self):
        from 远控 import 服务
        with mock.patch.object(服务, '取配置',
                               lambda: {'绑定': '0.0.0.0', '端口': 8760}), \
                mock.patch.object(服务, '局域网地址们',
                                  lambda: ['192.168.1.7', '10.0.0.3']):
            self.assertEqual(服务.展示地址(), 'http://192.168.1.7:8760/')

    def test_展示地址自定绑定原样(self):
        from 远控 import 服务
        with mock.patch.object(服务, '取配置',
                               lambda: {'绑定': '127.0.0.1', '端口': 9001}):
            self.assertEqual(服务.展示地址(), 'http://127.0.0.1:9001/')

    def test_局域网地址排除回环(self):
        from 远控 import 服务
        for ip in 服务.局域网地址们():
            self.assertFalse(ip.startswith('127.'), f'回环地址混入: {ip}')

    # ---- 2026-10-04 修 (#7 边界): 迁移一次性 + 地址可用性提示 ----

    def test_已迁移标记后_用户有意设回环不再被改(self):
        """迁移必须是一次性的: 否则用户日后有意只在本机开放会被每次启动改回 0.0.0.0

        (旧实现只比值不看历史 → 静默扩大暴露面, 见 文档/审查报告汇总.md 2026-10-04)
        """
        cfg, _ = self._取配置({'绑定': '127.0.0.1', '_绑定迁移v2': True, 'token': 'x' * 32})
        self.assertEqual(cfg['绑定'], '127.0.0.1', '已迁移过 → 应尊重用户当前选择')


class Test远控地址提示(unittest.TestCase):
    """#7 (2026-10-04): 地址"看着能用其实连不上"时必须给出原因"""

    def test_回环绑定给出提示(self):
        from 远控 import 服务
        with mock.patch.object(服务, '取配置',
                               lambda: {'绑定': '127.0.0.1', '端口': 8760}):
            self.assertIn('仅本机可访问', 服务.地址提示())

    def test_未探测到局域网地址给出提示(self):
        from 远控 import 服务
        with mock.patch.object(服务, '取配置', lambda: {'绑定': '0.0.0.0', '端口': 8760}), \
                mock.patch.object(服务, '局域网地址们', lambda: []):
            self.assertIn('未探测到局域网地址', 服务.地址提示())

    def test_一切正常时不提示(self):
        from 远控 import 服务
        with mock.patch.object(服务, '取配置', lambda: {'绑定': '0.0.0.0', '端口': 8760}), \
                mock.patch.object(服务, '局域网地址们', lambda: ['192.168.1.5']):
            self.assertEqual(服务.地址提示(), '')

    def test_远控页能真正显示提示(self):
        """真构建控件树: 提示行接错/漏接都会让这条断言失败 (非字符串检查)"""
        from gui_components.pages.remote_page import RemotePage

        class _TM:
            def get_all_tasks(self):
                return []

        p = RemotePage()
        p.build()                      # 控件树在 build() 里创建, 不在 __init__
        p.task_manager = _TM()
        p.取信息 = lambda: {'运行': True, '地址': 'http://192.168.1.5:8760/',
                          'token': 'x' * 32, '提示': '未探测到局域网地址: 测试'}
        p.refresh()
        self.assertEqual(p._hint.value, '未探测到局域网地址: 测试')
        self.assertTrue(p._hint.visible)

    def test_远控页无提示时隐藏该行(self):
        from gui_components.pages.remote_page import RemotePage

        class _TM:
            def get_all_tasks(self):
                return []

        p = RemotePage()
        p.build()
        p.task_manager = _TM()
        p.取信息 = lambda: {'运行': True, '地址': 'http://192.168.1.5:8760/',
                          'token': 'x' * 32, '提示': ''}
        p.refresh()
        self.assertFalse(p._hint.visible)

    def test_远控开关进行态显示真spinner(self):
        """#7 边界 (Phase 3 收尾): 进行态要是**真转圈**, 不能只有「启用中…」文案"""
        from gui_components.pages.remote_page import RemotePage
        p = RemotePage()
        p.build()
        self.assertTrue(hasattr(p, '_开关转圈'), '缺 spinner 控件')
        self.assertFalse(p._开关转圈.visible, '默认不该显示转圈')
        p._进入开关进行态()
        self.assertTrue(p._开关转圈.visible, '进入进行态应显示转圈')
        self.assertTrue(p._btn.disabled, '进行态必须禁用按钮 (防连点)')
        self.assertEqual(p._btn_lab.value, '启用中…')
        p._复位开关进行态()
        self.assertFalse(p._开关转圈.visible, '退出进行态应收起转圈')
        self.assertFalse(p._btn.disabled)


class Test静态契约(unittest.TestCase):
    """锁字符串防倒退: K37 async / 通知排空挂点 / 首次引导 / 滚动条 / 组装发布"""

    def test_K37_死书弹窗必须async(self):
        self.assertIn('async def _提示死书', _读('gui_app.py'),
                      'page.run_task 要求协程函数; 同步 def 会让死书弹窗永不弹出 (K37)')

    def test_通知排空已挂刷新循环(self):
        文本 = _读('gui_app.py')
        self.assertIn('def _排空通知', 文本)
        self.assertIn('_排空通知()', 文本.split('async def _tick_loop')[1],
                      '终态通知未接入 _tick_loop → 通知永不展示')

    def test_双失效弹窗分支存在(self):
        """八项需求 #3「双失效补址」—— 2026-10-06 起并入**统一两步补址流程**。

        旧断言锁的是 `def _弹双失效`(一个具体函数名)。该函数已删除, 因为用户
        2026-10-06 要求"所有死书都先问要不要补新网站, 没有则问是否删除",
        补址不再是"仅双失效"的专属分支 → 断言改为锁**契约**:
        ① 网站失效仍要分流到专用文案场景; ② 弹窗本体只有一处实现。
        """
        文本 = _读('gui_app.py')
        # 2026-10-13 (#3 三档): 分流改委托 `选场景()` —— 契约拆两半守:
        # gui_app 委托 + 补址弹窗内部把 网站失效 映射到专用场景。
        self.assertIn('补址弹窗.选场景(死)', 文本,
                      '双失效分流缺失 → 网站失效时走不到补址流程')
        弹窗 = _读('gui_components/补址弹窗.py')
        self.assertIn("记录.get('网站失效')", 弹窗,
                      '必须把 网站失效 映射到专用文案场景 (与"疑似"场景区分)')
        self.assertIn('场景_书籍失效', 弹窗,
                      '#3 三档: 必须存在 书籍失效 专用场景')
        self.assertIn('补址弹窗.打开补址弹窗', 文本,
                      '必须复用唯一补址弹窗实现 (gui_components/补址弹窗.py)')
        self.assertTrue((_SRC / 'gui_components' / '补址弹窗.py').is_file(),
                        '补址弹窗模块缺失')

    def test_首次引导存在且写flag(self):
        """#5 契约 (2026-10-13 服务化提取后改口径): 引导功能存在。

        原先是 gui_app.main() 闭包 (`_建桌面快捷方式`/`_写首次flag`), 现已提取到
        `gui_components/首次引导.py` (可单测) ⇒ 契约拆两半:
          · 入口仍在 gui_app (run_task 引导);
          · 实现在模块 (flag 名/建快捷方式函数)。
        行为契约 (失败不烧 flag/原子写) 由 `test_首次引导.py` 与下面一条守着。
        """
        入口 = _读('gui_app.py')
        self.assertIn('page.run_task(_首次引导)', 入口)
        self.assertIn('首次引导', 入口, 'gui_app 应调用首次引导模块')
        实现 = _读('gui_components/首次引导.py')
        self.assertIn('首次启动.flag', 实现)
        self.assertIn('def 建桌面快捷方式', 实现)
        self.assertIn('def 写首次flag', 实现)

    def test_滚动条常显覆盖全部主内容区(self):
        """#6 (2026-10-04 加固): 覆盖**全部 12 处**常显, 而不是只锁 4 个锚点。

        旧用例对 4 个锚点做"锚点后 800 字符内含 ALWAYS"的字符串检查 —— 其余 6 处
        (history_page / remote_page / log_tab / site_manage_page 的两处 / task_table 纵滚)
        无论回退成 AUTO 还是被删掉都不会被发现。
        现改为: ①逐文件统计 ALWAYS 数量下限 (新增不算回归, 变少即红);
        ②这 7 个文件内**禁止** AUTO/HIDDEN 残留 (主内容区必须常显)。
        """
        预期下限 = {
            'gui_components/detail_drawer.py': 3,
            'gui_components/log_tab.py': 1,
            'gui_components/task_table.py': 2,
            'gui_components/pages/dead_book_page.py': 1,
            'gui_components/pages/history_page.py': 1,
            'gui_components/pages/remote_page.py': 1,
            'gui_components/pages/site_manage_page.py': 2,
            'gui_components/pages/site_manage_heal.py': 2,
        }

        for 相对, 至少 in 预期下限.items():
            文本 = _读(相对)
            实际 = 文本.count('ScrollMode.ALWAYS')
            self.assertGreaterEqual(
                实际, 至少, f'{相对} 常显滚动条数量 {实际} < 预期 {至少} (有位置回退了)')
            for 禁 in ('ScrollMode.AUTO', 'ScrollMode.HIDDEN'):
                self.assertNotIn(禁, 文本, f'{相对} 出现 {禁} —— 主内容区不得回退')

    def test_滚动条主题全局兜底(self):
        """#6 (2026-10-13 补齐): Theme 级 scrollbar_theme —— 上面那条守"显式
        ALWAYS 的主内容区", 本条守"其余可滚动区域的**兜底可见性**"。

        为什么两条都要: 显式 ALWAYS 只覆盖 12 处主内容区; 弹窗/抽屉/将来新增
        页面若忘了设 scroll 参数, 桌面端默认**不显示**滑块 ⇒ 用户找不到内容。
        Theme 兜底 (`thumb_visibility=True`) 让所有可滚动区域默认可见, 且
        新增页面自动继承, 不会再漏。
        """
        import sys as _sys
        _根 = Path(__file__).resolve().parent.parent
        if str(_根 / '源码') not in _sys.path:
            _sys.path.insert(0, str(_根 / '源码'))
        from gui_components.ui_fluent import (make_morandi_theme,
                                              make_morandi_dark_theme)
        for 名, 工厂 in (('日间', make_morandi_theme), ('暗色', make_morandi_dark_theme)):
            with self.subTest(主题=名):
                st = 工厂().scrollbar_theme
                self.assertIsNotNone(st, f'{名}主题必须有 scrollbar_theme')
                self.assertTrue(st.thumb_visibility,
                                f'{名}主题必须默认显示滑块 (需求 #6 兜底)')
                self.assertTrue(st.interactive, '滚动条必须可拖动')
                self.assertGreaterEqual(st.thickness, 8, '桌面端滑块不能过细')
        # 日/暗必须不同色 (否则暗色主题下滑块看不见)
        self.assertNotEqual(make_morandi_theme().scrollbar_theme.thumb_color,
                            make_morandi_dark_theme().scrollbar_theme.thumb_color,
                            '暗色主题的滑块必须另取色')
    def test_首次引导失败不烧flag且flag原子写(self):
        """#5 (2026-10-04 修复): 一次瞬时失败不得让引导永久消失; 标记文件必须原子写"""
        文本 = _去整行注释(_读('gui_app.py'))   # 注释里提到函数名不算调用
        # 原子写契约已随实现移到模块 (由 test_首次引导.py 单测覆盖), 这里仍锁一眼
        模块 = _读('gui_components/首次引导.py')
        self.assertIn('os.replace', 模块, 'flag 写入必须是原子写 (tmp + os.replace)')
        # "创建成功才写 flag / 失败不烧 flag" 的编排仍在 gui_app 的 _创建 闭包里
        创段 = 文本.split('async def _创建', 1)[1].split('def _跳过', 1)[0]
        self.assertIn('首次引导.写首次flag(', 创段, '创建成功后应写 flag')
        # 失败分支 = except 之后到 `return` 之前; 其中不得出现写 flag
        失败段 = 创段.split('except Exception as e:', 1)[1].split('return', 1)[0]
        self.assertNotIn('首次引导.写首次flag', 失败段,
                         '失败分支不得写 flag —— 旧实现写在 finally, 一次瞬时失败就永久放弃引导')
        跳段 = 文本.split('def _跳过', 1)[1][:400]
        self.assertIn('首次引导.写首次flag(', 跳段, '用户明确拒绝也应写 flag (只问一次)')

    def test_组装发布脚本已改为默认清空私有适配(self):
        """静态锁: 私有适配目录必须挂在显式开关后面 (行为验证见 test_组装发布隐私.py)

        2026-10-04 改: 原用例只断言脚本文本里出现 '站点适配_本地' 等四个词 ——
        那**反而把"复制私有适配"锁成了契约**(脚本跑不跑都通过, 且不校验产物)。
        现改为锁定"必须由开关控制 + 必须有组装后自检", 真正的产物验证交给新行为测试。
        """
        脚本 = (_ROOT / '脚本' / '组装发布.py').read_text(encoding='utf-8')
        self.assertIn('--含本地适配器', 脚本, '私有适配必须由显式开关控制')
        self.assertIn('_隐私自检', 脚本, '组装后必须有隐私自检兜底')
        self.assertIn('_公开包禁入', 脚本, '公开包必须显式禁止私有适配目录')

    def test_发布目录已入gitignore(self):
        gi = (_ROOT / '.gitignore').read_text(encoding='utf-8')
        self.assertIn('/发布/', gi, '发布/ 目录必须忽略 (290MB EXE + 私有适配)')


if __name__ == '__main__':
    unittest.main()
