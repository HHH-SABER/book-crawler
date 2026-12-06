# -*- coding: utf-8 -*-
"""右侧常驻栏 + 底部常驻日志条 (设计稿 界面设计预览/index.html)

2026-10-06 (Phase 4 批 2) 由"单抽屉三视图切换"改为**两处常驻**:
  - 右侧常驻栏: 任务详情 (默认) ↔ 抓取结果文件预览
  - 底部常驻日志条 (.log-strip): 实时日志, 深色终端风 + ▲/▼ 折叠
理由: 设计稿把「任务详情/输出文件」放右栏常驻、把「实时日志」放底部常驻;
此前两者共用一个"点行才开"的抽屉, 与设计稿的呈现形态不符。

历史沿革: 实时日志 (默认) / 任务详情 / 文件预览 三视图切换

- 宽度固定 320px, 始终展开
- 实时日志视图 (默认): 跟随选中任务的实时日志, 深色终端风 + 语义着色
- 任务详情视图: 大进度环 + 指标卡 (引擎/反爬/质检/增量) + 输出文件
- 文件预览视图: 抓取结果目录文件列表 + 内容预览
- 行内 📄 按钮切到详情/预览, × 按钮返回实时日志
"""
import flet as ft
import os
import sys
import glob
import threading

from .task_manager import TaskManager
from .ui_theme import (status_chip, status_color, tonal_btn,
                       LOG_TERMINAL_BG, LOG_TERMINAL_FONT, log_line_color)
from .ui_fluent import (FONT_STACK, SIZE_LABEL, SIZE_SMALL, SIZE_TINY,
                          WEIGHT_SUBTITLE, WEIGHT_BODY, 提示条,
                          open_dialog, close_dialog)
# Phase 3 (2026-10-04): 颜色一律走令牌 —— 直接 import MORANDI_* 绑到的是
# **构建期求值**的字符串对象, 切夜间主题后本地引用不会被更新 (见
# phase3_迁移规范.md / log_tab.py 样例)。取色() 只在构建期取值 → 配 登记重刷()。
from .ui_tokens import 取色, 登记重刷
from . import states
from . import 布局档位
from . import ui_motion          # 2026-10-14: 右栏视图切换进场动效 (与页面切换同一套令牌)

_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
import sys as _sys; _sys.path.insert(0, _HERE)  # noqa: E402
from _path_utils import get_default_output_dir  # noqa: E402
try:
    import 日志 as _app_log          # 批2B: 统一留痕通道 (容错导入, 同 input_bar 桥模式)
except Exception:
    _app_log = None


from _调试 import _dbg  # noqa: E402  统一实现 (G1)
def _令牌色(控件, 键: str):
    """给控件上令牌色并登记主题重刷 (Phase 3), 返回该控件。

    为什么必须两件事一起做: 取色() 是**构建期**求值, 只写取色不登记 = 切主题
    依然不变色 (半迁移等于白干); 登记后由 ui_tokens.设置主题 统一回调重设属性。
    """
    控件.color = 取色(键)
    return 登记重刷(控件, lambda c, k=键: setattr(c, 'color', 取色(k)))


# 面板宽度 (常驻): 常规 320px; 窄窗口(≤1200px) 收到 260px (2026-10-04 UX 改进)
_WIDTH_OPEN = 320
_WIDTH_NARROW = 260


class DetailDrawer:
    """右侧常驻面板 (实时日志 / 任务详情 / 文件预览)"""

    def __init__(self, task_manager: TaskManager):
        self.task_manager = task_manager
        self.page = None
        self._view = "detail"     # 右栏视图: detail (默认) / preview
        self._日志条展开 = True      # 底部日志条折叠态 (设计稿 ▲)
        self._视图已建 = False       # 幂等: 两个构建入口共用一套视图控件
        self._窄档 = False        # 窄窗口(≤1200px)档: 宽度 320 → 260
        self._log_sig = None      # 日志视图渲染签名 (task_id, len(logs))
        self._detail_sig = None   # 详情视图渲染签名 (无变化跳过重建)
        # 脏视图集合: 只有真的改过控件树的视图才需要 update 子树。
        # tick 每秒调 update_views(), 空集合时直接返回 → 空闲零 patch。
        self._dirty = set()
        self._files = []
        self._file_entries = []
        self._selected_file = None
        # 漫画预览状态
        self._manga_chapters = []
        self._manga_pages = []
        self._manga_ch_idx = 0
        self._manga_page_idx = 0
        self._manga_dir = ""
        # UI 引用
        self.container = None
        self._title_text = None
        self._log_view = None
        self._log_list = None
        self._detail_view = None
        self._preview_view = None
        self._file_list = None
        self._file_content = None
        self._text_preview_box = None
        self._manga_preview = None
        self._manga_ch_dd = None
        self._manga_prev_btn = None
        self._manga_next_btn = None
        self._manga_page_info = None
        self._manga_image = None
        self._file_info = None

    # ------------------------------------------------------------------ UI
    # 底部日志条展开高度 (设计稿 .log-strip 在 940 画布上约 220px;
    # 本机实际逻辑视口 725 → 取 180, 保证日志条 + 任务表都能看见)
    _日志条高 = 180

    def _构建视图(self):
        """构建三块视图控件 (**幂等**: build() 与 build_log_strip() 都会调用)。"""
        if getattr(self, '_视图已建', False):
            return
        # ---- 实时日志 (现居底部常驻日志条) ----
        # scroll=ALWAYS: 常显滚动条 (2026-09-29 二轮反馈"实时日志也加滚动条")
        self._log_list = ft.ListView(expand=True, spacing=1, auto_scroll=True,
                                     scroll=ft.ScrollMode.ALWAYS)
        self._log_view = ft.Container(
            content=self._log_list,
            expand=True,
            bgcolor=LOG_TERMINAL_BG,
            border_radius=8,
            padding=8,
        )

        # ---- 任务详情 (现居右侧常驻栏) ----
        # scroll+tight: 指标卡多时栏内滚, 不再被裁掉 (2026-10-03 改 ALWAYS 常显滚动条)
        self._detail_view = ft.Column(spacing=8, scroll=ft.ScrollMode.ALWAYS,
                                      tight=True)

        # ---- 文件预览 (右栏切换视图) ----
        self._file_list = ft.ListView(expand=True, spacing=2, auto_scroll=True,
                                      scroll=ft.ScrollMode.ALWAYS)
        self._file_content = ft.TextField(
            multiline=True, expand=True, read_only=True, dense=True,
            text_style=ft.TextStyle(size=SIZE_SMALL, font_family=FONT_STACK),
            border_color=ft.Colors.OUTLINE_VARIANT,
        )
        self._text_preview_box = ft.Container(content=self._file_content,
                                              expand=True, visible=True)
        self._manga_ch_dd = ft.Dropdown(
            label="选择话", dense=True, expand=True,
            text_style=ft.TextStyle(size=SIZE_TINY, font_family=FONT_STACK),
            on_select=lambda e: self._on_manga_chapter_change(),
        )
        self._manga_prev_btn = ft.IconButton(
            icon=ft.Icons.CHEVRON_LEFT, icon_size=16, tooltip="上一页",
            on_click=lambda e: self._step_manga_page(-1),
            style=ft.ButtonStyle(padding=4, shape=ft.RoundedRectangleBorder(radius=6)),
        )
        self._manga_next_btn = ft.IconButton(
            icon=ft.Icons.CHEVRON_RIGHT, icon_size=16, tooltip="下一页",
            on_click=lambda e: self._step_manga_page(1),
            style=ft.ButtonStyle(padding=4, shape=ft.RoundedRectangleBorder(radius=6)),
        )
        self._manga_page_info = ft.Text(
            "0/0 页", size=SIZE_TINY, font_family=FONT_STACK,
            color=ft.Colors.ON_SURFACE_VARIANT,
        )
        self._manga_image = ft.Image(
            src="",
            fit=ft.BoxFit.CONTAIN if hasattr(ft, 'BoxFit') else 'contain',
            expand=True,
        )
        _manga_open_dir_btn = ft.IconButton(
            icon=ft.Icons.FOLDER_OPEN, icon_size=16, tooltip="打开漫画目录",
            on_click=lambda e: self._open_folder(self._manga_dir) if self._manga_dir else None,
            style=ft.ButtonStyle(padding=4, shape=ft.RoundedRectangleBorder(radius=6)),
        )
        self._manga_preview = ft.Column([
            ft.Row([self._manga_ch_dd, _manga_open_dir_btn], spacing=4),
            ft.Row([
                self._manga_prev_btn,
                self._manga_page_info,
                self._manga_next_btn,
            ], alignment=ft.MainAxisAlignment.CENTER, spacing=8),
            ft.Container(content=self._manga_image, expand=True,
                         alignment=ft.Alignment(0, 0)),
        ], spacing=4, expand=True, visible=False)
        self._file_info = ft.Text("选择文件预览", size=SIZE_TINY,
                                  color=ft.Colors.ON_SURFACE_VARIANT,
                                  font_family=FONT_STACK, max_lines=1,
                                  overflow=ft.TextOverflow.ELLIPSIS)
        refresh_btn = tonal_btn("刷新", icon=ft.Icons.REFRESH,
                                on_click=lambda e: self._scan_files())
        # 查重入口 (2026-10-07): 右栏只有 ~300px, 放不下第二个文字按钮 →
        # 用图标按钮 + tooltip。扫描在工作线程, 结果走弹窗 (见 _检测重复)。
        查重_btn = ft.IconButton(icon=ft.Icons.FIND_REPLACE_OUTLINED, icon_size=16,
                                 tooltip="检测重复文件 (同一本书被抓了多份)",
                                 on_click=lambda e: self._检测重复())
        登记重刷(查重_btn, lambda c: setattr(c, 'icon_color', 取色('text-secondary')))
        # Phase 3: 令牌色 + 登记重刷 (旧写法绑的字符串常量切夜间不变色)
        抓取结果图标 = _令牌色(
            ft.Icon(ft.Icons.FOLDER_OPEN_OUTLINED, size=16), 'status-success')
        self._preview_view = ft.Column([
            ft.Row([
                抓取结果图标,
                ft.Text("抓取结果", size=SIZE_SMALL, weight=WEIGHT_SUBTITLE,
                        font_family=FONT_STACK),
                ft.Container(expand=True),
                refresh_btn,
                查重_btn,
            ], spacing=4),
            ft.Container(content=self._file_list, height=180),
            self._file_info,
            self._text_preview_box,
            self._manga_preview,
        ], spacing=6)
        self._视图已建 = True

    def build(self) -> ft.Control:
        """构建**右侧常驻栏**: 任务详情 (默认) ↔ 抓取结果文件预览。

        设计稿: 右栏常驻「任务详情」(进度环 + 指标卡 + 降级链 + 输出文件卡);
        实时日志改由 build_log_strip() 放在**底部常驻**。
        """
        self._构建视图()
        self._title_text = ft.Text("任务详情", size=SIZE_SMALL,
                                   weight=WEIGHT_SUBTITLE, font_family=FONT_STACK)
        self._toggle_btn = ft.IconButton(
            icon=ft.Icons.FOLDER_OPEN_OUTLINED, icon_size=16,
            tooltip="查看抓取结果文件",
            on_click=lambda e: self._on_toggle_click(),
            style=ft.ButtonStyle(
                padding=4, shape=ft.RoundedRectangleBorder(radius=4)),
        )
        self._view = "detail"
        self._detail_view.visible = True
        self._preview_view.visible = False
        self.container = ft.Container(
            content=ft.Column([
                ft.Row([
                    self._title_text,
                    ft.Container(expand=True),
                    self._toggle_btn,
                ], spacing=4),
                ft.Divider(height=1),
                self._detail_view,
                self._preview_view,
            ], spacing=6, expand=True),
            # 宽度跟随布局档位 (设置档位 可反复切换, 见文件末尾)。
            # 批 4: 按档取值 (基准/中档 320, 窄档 280), 构建时读"当前档"。
            width=int(布局档位.取参数(布局档位.当前档())['抽屉宽']),
            padding=ft.Padding.symmetric(horizontal=10, vertical=10),
            bgcolor=ft.Colors.SURFACE,
            border=ft.Border(left=ft.BorderSide(1, ft.Colors.OUTLINE_VARIANT)),
            # 注意: 不能再设 expand=True — 工作台 Row 中左列与面板都是
            # expand 时会 50/50 平分, 内容区被压剩一半 (列错位的真正根因)
        )
        try:
            self.refresh()      # 详情视图立即填充
        except Exception as _e:
            _dbg("详情面板", f'裸 except 吞异常: {type(_e).__name__}: {_e}')
        return self.container

    def build_log_strip(self) -> ft.Control:
        """构建**底部常驻日志条** (设计稿 `.log-strip`): 深色终端风 + ▲/▼ 折叠。"""
        self._构建视图()
        # 标题走令牌色 + 登记重刷 (Phase 3 约定: 构建期取色必须登记, 否则切主题不换色;
        # 也让"日志条"这棵树里有令牌色控件, 主题重刷验收不是空测试)
        # 用 text-secondary 而非 text-primary: 后者日间值 #1B1B1B 与夜间
        # on-brand/btn-primary-fg 同值, 是主题重刷"值集合判据"的固有盲区
        # (见 测试/test_主题重刷.py::test_值集合判据的已知盲区) ——
        # 用真正仅日间的令牌色, 才能让日志条这棵树的主题校验不是空测试。
        self._日志条标题 = ft.Text("实时日志", size=SIZE_SMALL,
                                  weight=WEIGHT_SUBTITLE,
                                  color=取色('text-secondary'),
                                  font_family=FONT_STACK)
        登记重刷(self._日志条标题, lambda c: setattr(c, 'color', 取色('text-secondary')))
        self._日志条体 = ft.Container(content=self._log_view, height=self._日志条高)
        self._日志条箭头 = ft.IconButton(
            icon=ft.Icons.KEYBOARD_ARROW_DOWN, icon_size=18,
            tooltip="收起日志",
            on_click=lambda e: self.切换日志条(),
            style=ft.ButtonStyle(
                padding=4, shape=ft.RoundedRectangleBorder(radius=4)),
        )
        self._日志条 = ft.Container(
            content=ft.Column([
                ft.Row([self._日志条标题, ft.Container(expand=True),
                        self._日志条箭头], spacing=4),
                self._日志条体,
            ], spacing=2, tight=True),
            padding=ft.Padding.symmetric(horizontal=10, vertical=6),
            bgcolor=ft.Colors.SURFACE,
            border=ft.Border.all(1, ft.Colors.OUTLINE_VARIANT),
            border_radius=8,
        )
        self._日志条展开 = True
        try:
            self.refresh_log()   # 日志立即填充
        except Exception as _e:
            _dbg("详情面板", f'裸 except 吞异常: {type(_e).__name__}: {_e}')
        return self._日志条

    def 切换日志条(self):
        """折叠/展开底部日志条 (设计稿日志条右上角 ▲ 的语义)。"""
        self._日志条展开 = not getattr(self, '_日志条展开', True)
        self._应用日志条展开()
        self._update()

    def _应用日志条展开(self):
        """把 _日志条展开 落到控件属性上 (只改属性, 不 update)。"""
        try:
            self._日志条体.visible = getattr(self, '_日志条展开', True)
            self._日志条箭头.icon = (ft.Icons.KEYBOARD_ARROW_DOWN
                                    if self._日志条展开
                                    else ft.Icons.KEYBOARD_ARROW_UP)
            self._日志条箭头.tooltip = ("收起日志" if self._日志条展开 else "展开日志")
        except Exception as _e:
            _dbg("详情面板", f'日志条折叠失败: {type(_e).__name__}: {_e}')

    # ------------------------------------------------------------- 视图路由
    def open(self, view: str = "detail", task_id: str = ""):
        """切换右栏视图 / 选中任务 (主线程)。

        Args:
            view: "detail" (任务详情, 默认) / "preview" (抓取结果文件) /
                  "log" —— **历史 API 兼容**: 日志条已常驻底部, 此值只表示
                  "选中该任务并确保日志条展开", 不再切换可见性。
            task_id: 可选, 指定任务 (默认用当前选中任务)
        """
        if task_id:
            self.task_manager.select_task(task_id)
        if view == "log":
            self._日志条展开 = True
            self._应用日志条展开()
            self.refresh_log()
            self._update()
            return
        self._view = view if view in ("detail", "preview") else "detail"
        self._detail_view.visible = (self._view == "detail")
        self._preview_view.visible = (self._view == "preview")
        # 视图切换进场动效 (2026-10-14): 右栏内容整体换掉, 淡入 + 轻微上移,
        # 比硬切更容易看清"内容换了"。用与页面切换同一套令牌 (ui_motion),
        # 关掉「动效」偏好时自动降级为硬切, 行为与改动前一致。
        # 注意: 这里不做淡出 —— 两个视图同在 Column 里, 淡出的那个仍占位。
        进场目标 = self._detail_view if self._view == "detail" else self._preview_view
        try:
            ui_motion.进场(进场目标, ui_motion.MOTION_中, self.page)
        except Exception as _e:
            _dbg("详情面板", f'视图切换动效失败(已降级): {type(_e).__name__}')
        self._title_text.value = {"detail": "任务详情", "preview": "文件预览"}[self._view]
        self._toggle_btn.icon = (ft.Icons.CLOSE if self._view == "preview"
                                 else ft.Icons.FOLDER_OPEN_OUTLINED)
        self._toggle_btn.tooltip = ("返回任务详情" if self._view == "preview"
                                    else "查看抓取结果文件")
        if self._view == "preview":
            self._scan_files()
            _cur_tid = task_id or self.task_manager.selected_task_id
            _cur_task = self.task_manager.get_task(_cur_tid) if _cur_tid else None
            _out = getattr(_cur_task, 'output_file', '') if _cur_task else ''
            if _out and self._files:
                _targets = [os.path.normcase(os.path.abspath(_out))]
                if _out.endswith('_单行本'):
                    _targets.append(os.path.normcase(os.path.abspath(_out[:-4])))
                for idx, fp in enumerate(self._files):
                    if os.path.normcase(os.path.abspath(fp)) in _targets:
                        self._on_file_selected(idx)
                        break
        else:
            self.refresh()
        self._update()

    def close(self):
        """返回右栏详情视图 (历史 API 兼容: 日志已常驻底部条, 无"收起抽屉"语义)"""
        self.open("detail")

    def _on_toggle_click(self):
        """右栏按钮: 任务详情 ↔ 抓取结果文件 (日志已常驻底部条, 不参与切换)"""
        self.open("preview" if self._view == "detail" else "detail")

    def _update(self):
        try:
            self.page.update()
        except Exception:
            pass  # 刻意静默: 高频路径(_update(), 逐行/每秒级), 补日志会刷屏

    # ----------------------------------------------------------- 实时日志视图
    # 语义着色: [引擎]/[反爬]/[质检]/[增量]/[速度] 等前缀着不同颜色
    _SEMANTIC_COLORS = [
        ('[引擎]', '#4CC2FF'),      # 引擎: 亮蓝
        ('[反爬]', '#FCE100'),      # 反爬: 黄
        ('[质检]', '#6CCB5F'),      # 质检: 绿
        ('[增量]', '#9CD8F7'),      # 增量: 浅蓝
        ('[速度自适应]', '#4CC2FF'),
        ('[并发]', '#9CD8F7'),
        ('[缓存]', '#9D9D9D'),
    ]

    def refresh_log(self) -> bool:
        """刷新实时日志视图 (主线程, 由刷新循环驱动; 仅日志视图可见时渲染)

        H5 修复: 旧实现每秒 clear + 重建 100 条控件, 导致 selectable 文本
        永远无法选中复制 + 每秒全量 patch。改为签名比对 + 增量追加
        (task.logs 只追加; 换任务/截断/堆积超限时回退全量重建)。

        返回 True=控件树变了; 变化登记进 _dirty, 由 update_views() 一次性
        patch 出去 —— 空闲时连 log_list.update() 都不发。
        """
        # 日志条常驻: 折叠时不渲染 (省开销); 旧实现判的是抽屉视图可见性
        if self._log_list is None or not getattr(self, '_日志条展开', True):
            return False

        def _改标题(值):
            控件 = getattr(self, '_日志条标题', None)
            if 控件 is not None and 控件.value != 值:
                控件.value = 值
                self._dirty.add('title')

        tid = self.task_manager.selected_task_id
        if not tid:
            _改标题("实时日志")
            self._log_sig = None
            # 批 4 (2026-10-07): 旧实现只 clear() → 底部常驻日志条**一片纯空白**
            # (整条控件树里什么都没有)。补空态告诉用户为什么空 + 怎么让它有内容。
            # 本方法每秒被调 → 已建过就不重建, 否则每秒换控件白白 patch。
            if getattr(self, '_日志条无选中', False):
                return False
            self._日志条无选中 = True
            self._log_list.controls.clear()
            self._log_list.controls.append(states.空态(
                图标=ft.Icons.TOUCH_APP_OUTLINED, 标题='未选中任务',
                说明='点击上方任务表的任意一行, 这里会显示它的实时日志。',
                填满=False))
            self._dirty.add('log')
            return True
        self._日志条无选中 = False      # 有选中任务了 → 允许下次再建空态
        task = self.task_manager.get_task(tid)
        if not task:
            return False
        _改标题(f"实时日志 · {task.title[:24]}")

        from .task_manager import snapshot_task_logs
        previous = getattr(self, '_log_sig', None)
        prev_count = previous[1] if previous and previous[0] == tid else 0
        snapshot = snapshot_task_logs(task, prev_count)
        sig = (tid, snapshot['total'], snapshot['epoch'])
        if previous == sig:
            return False
        if (not previous or previous[0] != tid or previous[2] != snapshot['epoch']
                or snapshot['截断'] or len(snapshot['entries']) > 60):
            self._log_list.controls.clear()
            for log in snapshot_task_logs(task)['entries'][-100:]:
                self._log_list.controls.append(self._log_line(log))
        else:
            for log in snapshot['entries']:
                self._log_list.controls.append(self._log_line(log))
            if len(self._log_list.controls) > 120:
                self._log_list.controls = self._log_list.controls[-100:]
        self._log_sig = sig
        self._dirty.add('log')
        return True

    @staticmethod
    def _日志行色(msg: str):
        """日志行文字色 → (颜色, 令牌键或 None)。

        Phase 3: 令牌键非空 = 该色随主题变, 调用方**必须**登记重刷, 否则
        切夜间后这行字还是日间色 (旧写法 import 的字符串常量就栽在这里)。
        语义前缀色/终端级别色是恒深色 (日=夜), 令牌键返回 None 不必登记。
        """
        if '[错误]' in msg or '失败' in msg:
            return 取色('status-error'), 'status-error'
        if '成功' in msg or '完成' in msg:
            return 取色('status-success'), 'status-success'
        for prefix, color in DetailDrawer._SEMANTIC_COLORS:
            if prefix in msg:
                return color, None
        return log_line_color(msg), None

    @staticmethod
    def _log_line(log):
        """单条日志控件 (级别色 + 设计稿语义前缀色)"""
        msg = log['msg']
        色, 令牌键 = DetailDrawer._日志行色(msg)
        控件 = ft.Text(f"[{log['time']}] {msg}",
                       size=SIZE_TINY,
                       font_family=LOG_TERMINAL_FONT,
                       color=色,
                       selectable=True)
        if 令牌键:
            登记重刷(控件, lambda c, k=令牌键: setattr(c, 'color', 取色(k)))
        return 控件

    def update_views(self):
        """子树级刷新收口: **只 patch 本 tick 真的改过的视图**。

        旧实现每秒无条件 update 四块子树 (100+ 条日志 Text / 详情 / 文件列表 /
        预览正文), 哪怕一行日志、一个字段都没变 —— 空闲期也在做整子树
        序列化 + IPC + 客户端 diff, 这是「整体卡顿」的主要来源。
        现在 refresh() / refresh_log() 把变化登记进 _dirty, 这里消费并清空。
        """
        脏 = getattr(self, '_dirty', None) or set()
        self._dirty = set()
        if not 脏:
            return  # 空闲 tick: 零 patch
        # 各子树独立 try: 一块尚未挂载 (update 抛错) 不得连带漏刷其它块
        if 'title' in 脏 and getattr(self, '_日志条标题', None) is not None:
            try:
                self._日志条标题.update()
            except Exception:
                pass  # 刻意静默: 每秒级高频路径, 补日志会刷屏
        # 批 2: 日志条与右栏**都常驻**, 不再是二选一
        if 'log' in 脏 and getattr(self, '_日志条展开', True):
            try:
                self._log_list.update()
            except Exception:
                pass  # 刻意静默: 每秒级高频路径, 补日志会刷屏
        if 'detail' in 脏:
            try:
                if self._view == "detail":
                    self._detail_view.update()
                elif self._view == "preview":
                    self._file_list.update()
                    self._file_content.update()
            except Exception:
                pass  # 刻意静默: 每秒级高频路径, 补日志会刷屏

    # ----------------------------------------------------------- 详情刷新
    def refresh(self) -> bool:
        """刷新任务详情视图 (主线程, 由刷新 Timer 驱动)

        P9 #4 (2026-10-24): 原 125 行单函数按「概览 / 指标 / 降级链 / 输出 / 错误」
        拆成 6 段，本函数只负责守卫与装配，控件树与拆分前逐节点等价。

        性能修复: 旧实现**每秒无条件 clear + 重建**整个详情视图 (进度环、
        指标区、降级链、输出行、错误行共几十个控件), 再由 update_views()
        全量 patch 出去。改为签名比对: 数据没变就不重建、不 patch。
        """
        if self._detail_view is None or not self._detail_view.visible:
            return False
        tid = self.task_manager.selected_task_id
        task = self.task_manager.get_task(tid) if tid else None
        if not task:
            if self._detail_sig == ('__none__',):
                return False
            self._detail_sig = ('__none__',)
            self._显示未选中空态()
            self._dirty.add('detail')
            return True

        import time
        mt = task.metrics
        # 5 秒桶兜底: 详情里的耗时/速度类动态文本即使漏进签名, 最多 5 秒
        # 也会重建一次, 不会像纯静态签名那样永久冻结。
        sig = (tid, task.status, task.progress_current, task.progress_total,
               task.title, task.url, task.output_file, bool(task.error),
               mt.engine, mt.anti_spider_type, round(mt.quality_score),
               mt.quality_passed, mt.incremental_skipped,
               tuple(mt.engine_fallback_chain or ()),
               (int((time.time() - mt.start_time) // 5)
                if (task.status == "running" and mt.start_time) else 0))
        if sig == self._detail_sig:
            return False
        self._detail_sig = sig
        self._detail_view.controls.clear()
        self._detail_view.controls.append(self._构建概览行(task))
        self._detail_view.controls.extend(self._构建指标区(mt))
        # 降级链 (有才显示)
        if mt.engine_fallback_chain:
            self._detail_view.controls.append(self._构建降级链(mt))
        # 输出文件 + 操作 (打开文件夹 / 导出 EPUB 单篇导出)
        if task.output_file:
            self._detail_view.controls.append(self._构建输出行(task))
        if task.error:
            self._detail_view.controls.append(self._构建错误行(task))
        self._dirty.add('detail')
        return True

    def _显示未选中空态(self):
        """批 4: 手写单行 → 统一状态组件。
        填满=False 是必须的: _detail_view 是 scroll=ALWAYS 的 Column,
        可滚动容器主轴无界, 子控件再 expand 会被算成 0 高 → 空态看不见。"""
        self._detail_view.controls.clear()
        self._detail_view.controls.append(states.空态(
            图标=ft.Icons.TOUCH_APP_OUTLINED, 标题='未选中任务',
            说明='点击上方任务表的任意一行查看详情。', 填满=False))

    def _构建概览行(self, task) -> ft.Row:
        """大进度环 + 书名 + 状态胶囊 + 进度数值"""
        ring_value = None
        if task.progress_total > 0:
            ring_value = min(1.0, task.progress_current / task.progress_total)
        elif task.status == "completed":
            ring_value = 1.0
        elif task.status != "running":
            ring_value = 0.0
        ring = ft.ProgressRing(
            width=56, height=56, stroke_width=6, value=ring_value,
            color=status_color(task.status),
            bgcolor=ft.Colors.SURFACE_CONTAINER_HIGHEST,
        )
        # Phase 3: status_color() 同属构建期取色 (ui_theme 侧未登记重刷),
        # 不补登记大进度环切夜间后仍停在日间色。
        登记重刷(ring, lambda c, s=task.status:
                 setattr(c, 'color', status_color(s)))
        return ft.Row([
            ring,
            ft.Column([
                ft.Text(task.title, size=SIZE_LABEL, weight=WEIGHT_SUBTITLE,
                        font_family=FONT_STACK, max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS),
                ft.Row([status_chip(task.status),
                        ft.Text(f"{task.progress_current}/{task.progress_total}",
                                size=SIZE_TINY, font_family=FONT_STACK,
                                color=ft.Colors.ON_SURFACE_VARIANT)], spacing=6),
            ], spacing=4, expand=True),
        ], spacing=10)

    def _指标格(self, label, value, color=None, 色键: str = None) -> ft.Container:
        """指标格 (Phase 3: 色键非空 = 令牌色 + 登记重刷, 否则用 M3 别名)"""
        值控件 = ft.Text(value, size=SIZE_SMALL, weight=WEIGHT_SUBTITLE,
                        color=(取色(色键) if 色键
                               else (color or ft.Colors.ON_SURFACE)),
                        font_family=FONT_STACK, max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS)
        if 色键:
            登记重刷(值控件, lambda c, k=色键: setattr(c, 'color', 取色(k)))
        return ft.Container(
            content=ft.Column([
                ft.Text(label, size=SIZE_TINY, weight=WEIGHT_BODY,
                        color=ft.Colors.ON_SURFACE_VARIANT,
                        font_family=FONT_STACK),
                值控件,
            ], spacing=1),
            padding=ft.Padding.symmetric(horizontal=10, vertical=6),
            bgcolor=ft.Colors.SURFACE_CONTAINER_LOW,
            border_radius=8, expand=True,
        )

    def _构建指标区(self, mt) -> list:
        """2×2 指标卡：引擎 / 反爬 / 质检 / 增量跳过"""
        qs = mt.quality_score
        return [
            ft.Row([
                self._指标格("引擎", mt.engine or "requests",
                           色键='status-success' if mt.engine else None),
                self._指标格("反爬", mt.anti_spider_type or "无",
                           色键='status-warning' if mt.anti_spider_type else None),
            ], spacing=6),
            ft.Row([
                self._指标格("质检",
                           f"{qs:.0f}分" if qs >= 0 else "—",
                           色键=(('status-success' if mt.quality_passed
                                 else 'status-error') if qs >= 0 else None)),
                self._指标格("增量跳过", f"{mt.incremental_skipped} 章",
                           色键='accent-fg' if mt.incremental_skipped else None),
            ], spacing=6),
        ]

    def _构建降级链(self, mt) -> ft.Text:
        """引擎降级链：requests → cloudscraper → … → 当前引擎"""
        chain = " → ".join(mt.engine_fallback_chain + [mt.engine or "…"])
        return ft.Text(
            f"降级链: {chain}", size=SIZE_TINY, font_family=FONT_STACK,
            color=ft.Colors.ON_SURFACE_VARIANT)

    def _构建输出行(self, task) -> ft.Row:
        """输出文件行：文件名 + 导出 EPUB(漫画时为预览图页) + 打开文件夹"""
        文件图标 = _令牌色(
            ft.Icon(ft.Icons.DESCRIPTION_OUTLINED, size=14), 'status-success')
        if getattr(task, '品类', '小说') == '漫画':
            动作按钮 = ft.IconButton(
                icon=ft.Icons.PHOTO_LIBRARY_OUTLINED, icon_size=16,
                width=32, height=32,
                tooltip="预览漫画图页",
                on_click=lambda e, tid=task.task_id: self.open("preview", tid),
                style=ft.ButtonStyle(
                    padding=4, shape=ft.RoundedRectangleBorder(radius=6)),
            )
        else:
            动作按钮 = ft.IconButton(
                icon=ft.Icons.IMPORT_CONTACTS, icon_size=16,
                width=32, height=32,
                tooltip="导出 EPUB (单篇导出, 与全局导出同格式)",
                on_click=lambda e: self._export_epub(task),
                style=ft.ButtonStyle(
                    padding=4, shape=ft.RoundedRectangleBorder(radius=6)),
            )
        return ft.Row([
            文件图标,
            ft.Text(os.path.basename(task.output_file) or task.output_file,
                    size=SIZE_TINY, font_family=FONT_STACK,
                    color=ft.Colors.ON_SURFACE_VARIANT, expand=True,
                    max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
            动作按钮,
            ft.IconButton(
                icon=ft.Icons.FOLDER_OPEN, icon_size=16,
                width=32, height=32,
                tooltip="打开所在文件夹",
                on_click=lambda e: self._open_folder(task.output_file),
                style=ft.ButtonStyle(
                    padding=4, shape=ft.RoundedRectangleBorder(radius=6)),
            ),
        ], spacing=4)

    def _构建错误行(self, task) -> ft.Text:
        """错误信息（截断 150 字，令牌错误色）"""
        # Phase 3: 令牌色 + 登记重刷 (旧写法绑的字符串常量切夜间不变色)
        return _令牌色(ft.Text(
            f"错误: {task.error[:150]}", size=SIZE_TINY,
            font_family=FONT_STACK), 'status-error')

    def _open_folder(self, filepath: str):
        """打开文件所在目录（若传入本身是目录，则直接打开该目录）"""
        try:
            import subprocess
            target = os.path.abspath(filepath)
            d = target if os.path.isdir(target) else os.path.dirname(target)
            if os.name == 'nt':
                os.startfile(d)
            elif sys.platform == 'darwin':
                subprocess.Popen(['open', d])
            else:
                subprocess.Popen(['xdg-open', d])
        except Exception as _e:
            _dbg("详情面板", f'裸 except 吞异常: {type(_e).__name__}: {_e}')

    def _export_epub(self, task):
        """单篇 EPUB 导出 (2026-09-29): 对已完成书籍手动触发, 主线程执行"""
        try:
            from epub_exporter import 导出单篇
            epub_path = 导出单篇(task.output_file, title=task.title,
                             source_url=getattr(task, 'url', ''))
            self._toast(f'✅ EPUB 已导出: {os.path.basename(epub_path)}')
            _dbg("详情面板", f'[单篇EPUB] {task.title}: {epub_path}')
        except Exception as _e:
            self._toast(f'❌ EPUB 导出失败: {_e}')
            _dbg("详情面板", f'[单篇EPUB] 失败: {type(_e).__name__}: {_e}')

    def _toast(self, msg: str):
        """SnackBar 轻提示 (flet 0.86 兼容, 经 ui_fluent.open_dialog)"""
        try:
            from .ui_fluent import open_dialog
            if self.page is not None:
                open_dialog(self.page, 提示条(msg, 时长=4000))
        except Exception as _e:
            _dbg("详情面板", f'裸 except 吞异常: {type(_e).__name__}: {_e} (toast={msg[:40]})')

    # ----------------------------------------------------------- 文件预览
    def _scan_files(self):
        """扫描输出目录 txt 文件与 抓取结果/漫画/* 目录 (主线程)"""
        if self._file_list is None:
            return
        from pathlib import Path as _Path
        self._file_list.controls.clear()
        self._files = []
        self._file_entries = []
        output_dir = get_default_output_dir()
        entries = []
        for fp in glob.glob(os.path.join(output_dir, "*.txt")):
            if not os.path.isfile(fp):
                continue
            entries.append({
                'kind': 'novel',
                'path': fp,
                'title': os.path.basename(fp),
                'subtitle': f"{os.path.getsize(fp) / 1024:.1f} KB",
                'mtime': os.path.getmtime(fp),
            })
        manga_root = _Path(output_dir) / '漫画'
        if manga_root.is_dir():
            try:
                import 漫画导出
                for sub in manga_root.iterdir():
                    if not sub.is_dir():
                        continue
                    话s = 漫画导出.找话目录(sub)
                    if not 话s:
                        continue
                    总页 = sum(len(漫画导出.列页(h)) for h in 话s)
                    if 总页 <= 0:
                        continue
                    latest = max([sub.stat().st_mtime] + [h.stat().st_mtime for h in 话s])
                    entries.append({
                        'kind': 'manga',
                        'path': str(sub),
                        'title': f"[漫画] {sub.name}",
                        'subtitle': f"{len(话s)} 话 · {总页} 页",
                        'mtime': latest,
                    })
            except Exception as _e:
                _dbg("详情面板", f'漫画目录扫描失败(忽略): {type(_e).__name__}: {_e}')
        entries.sort(key=lambda x: x['mtime'], reverse=True)
        if not entries:
            # 批 4: 手写小字 → 统一空态, 并**把输出目录写出来** ——
            # "没有结果"最常见的真实原因是用户改了输出目录, 不说清就查不出来。
            self._file_list.controls.append(states.空态(
                图标=ft.Icons.FOLDER_OFF_OUTLINED, 标题='暂无抓取结果',
                说明=f'输出目录里还没有 .txt 或漫画产物:\n{output_dir}', 填满=False))
            self._update()
            return
        for i, ent in enumerate(entries):
            item = ft.Container(
                content=ft.Column([
                    ft.Text(ent['title'], size=SIZE_SMALL,
                            weight=WEIGHT_SUBTITLE, font_family=FONT_STACK,
                            max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Text(ent['subtitle'], size=SIZE_TINY,
                            color=ft.Colors.ON_SURFACE_VARIANT,
                            font_family=FONT_STACK),
                ], spacing=1),
                padding=ft.Padding.symmetric(horizontal=8, vertical=4),
                border_radius=6,
                bgcolor=ft.Colors.SURFACE_CONTAINER_LOW,
                ink=True,
                on_click=lambda e, idx=i: self._on_file_selected(idx),
            )
            self._files.append(ent['path'])
            self._file_entries.append(ent)
            self._file_list.controls.append(item)
        self._update()

    def _on_file_selected(self, idx: int):
        """选中文件或漫画目录 → 预览内容

        M11 修复: 旧实现全量 read() 后才截断, 几十 MB 的书会冻结 UI 数秒;
        改为只读前 20 万字符。
        """
        if not (0 <= idx < len(self._files)):
            return
        ent = (self._file_entries[idx]
               if idx < len(getattr(self, '_file_entries', [])) else None)
        if ent and ent.get('kind') == 'manga':
            self._show_manga_preview(ent['path'])
            return
        if self._text_preview_box is not None:
            self._text_preview_box.visible = True
        if self._manga_preview is not None:
            self._manga_preview.visible = False
        fp = self._files[idx]
        self._selected_file = fp
        content = ""
        for enc in ('utf-8', 'gbk', 'gb2312', 'utf-16'):
            try:
                with open(fp, 'r', encoding=enc) as f:
                    content = f.read(200000)   # 只读前 20 万字符 (预览上限的 4 倍)
                break
            except Exception:
                continue
        # 抽屉空间有限, 预览前 5 万字符
        if len(content) > 50000:
            content = content[:50000] + "\n\n… (仅预览前 5 万字符)"
        self._file_content.value = content
        size_kb = os.path.getsize(fp) / 1024
        chapter_count = max(content.count('\n第'), content.count('\n## '))
        self._file_info.value = (f"{os.path.basename(fp)} | {size_kb:.1f}KB "
                                 f"| 约{chapter_count}章")
        self._update()

    def _show_manga_preview(self, manga_dir: str):
        """切换右栏预览为漫画图页浏览器"""
        from pathlib import Path as _Path
        import 漫画导出
        self._selected_file = manga_dir
        self._manga_dir = manga_dir
        话s = 漫画导出.找话目录(_Path(manga_dir))
        self._manga_chapters = [(h, 漫画导出.列页(h)) for h in 话s]
        self._manga_chapters = [(h, ps) for h, ps in self._manga_chapters if ps]
        if self._text_preview_box is not None:
            self._text_preview_box.visible = False
        if self._manga_preview is not None:
            self._manga_preview.visible = True
        if self._manga_ch_dd is not None:
            self._manga_ch_dd.options = [
                ft.dropdown.Option(str(i), f"{漫画导出.话序(h.name)[1]} ({len(ps)}页)")
                for i, (h, ps) in enumerate(self._manga_chapters)
            ]
        self._manga_ch_idx = 0
        self._manga_page_idx = 0
        if self._manga_chapters:
            if self._manga_ch_dd is not None:
                self._manga_ch_dd.value = "0"
            self._manga_pages = self._manga_chapters[0][1]
            总页 = sum(len(ps) for _, ps in self._manga_chapters)
            self._file_info.value = (
                f"[漫画] {os.path.basename(manga_dir)} | "
                f"{len(self._manga_chapters)} 话 | 共 {总页} 页"
            )
        else:
            self._manga_pages = []
            self._file_info.value = f"[漫画] {os.path.basename(manga_dir)} | 暂无有效图片"
        self._render_manga_page()
        self._update()

    def _on_manga_chapter_change(self):
        if not self._manga_chapters or self._manga_ch_dd is None:
            return
        try:
            idx = int(self._manga_ch_dd.value or "0")
        except (ValueError, TypeError):
            idx = 0
        idx = max(0, min(len(self._manga_chapters) - 1, idx))
        self._manga_ch_idx = idx
        self._manga_pages = self._manga_chapters[idx][1]
        self._manga_page_idx = 0
        self._render_manga_page()
        self._update()

    def _step_manga_page(self, delta: int):
        """漫画翻页（支持末页自动进下一话、首页向前切上一话末页）"""
        if not self._manga_chapters:
            return
        新页 = self._manga_page_idx + delta
        if 0 <= 新页 < len(self._manga_pages):
            self._manga_page_idx = 新页
        elif delta > 0 and self._manga_ch_idx + 1 < len(self._manga_chapters):
            self._manga_ch_idx += 1
            self._manga_pages = self._manga_chapters[self._manga_ch_idx][1]
            self._manga_page_idx = 0
            if self._manga_ch_dd is not None:
                self._manga_ch_dd.value = str(self._manga_ch_idx)
        elif delta < 0 and self._manga_ch_idx > 0:
            self._manga_ch_idx -= 1
            self._manga_pages = self._manga_chapters[self._manga_ch_idx][1]
            self._manga_page_idx = max(0, len(self._manga_pages) - 1)
            if self._manga_ch_dd is not None:
                self._manga_ch_dd.value = str(self._manga_ch_idx)
        self._render_manga_page()
        self._update()

    def _render_manga_page(self):
        if not self._manga_pages:
            if self._manga_image is not None:
                self._manga_image.src = ""
            if self._manga_page_info is not None:
                self._manga_page_info.value = "0/0 页"
            if self._manga_prev_btn is not None:
                self._manga_prev_btn.disabled = True
            if self._manga_next_btn is not None:
                self._manga_next_btn.disabled = True
            return
        self._manga_page_idx = max(0, min(len(self._manga_pages) - 1, self._manga_page_idx))
        页路径 = self._manga_pages[self._manga_page_idx]
        if self._manga_image is not None:
            self._manga_image.src = str(页路径)
        if self._manga_page_info is not None:
            self._manga_page_info.value = f"第 {self._manga_page_idx + 1}/{len(self._manga_pages)} 页"
        在第一话首页 = (self._manga_ch_idx == 0 and self._manga_page_idx == 0)
        在末话末页 = (self._manga_ch_idx >= len(self._manga_chapters) - 1
                      and self._manga_page_idx >= len(self._manga_pages) - 1)
        if self._manga_prev_btn is not None:
            self._manga_prev_btn.disabled = 在第一话首页
        if self._manga_next_btn is not None:
            self._manga_next_btn.disabled = 在末话末页

    # --------------------------------------------------------- 窄窗口档
    # ------------------------------------------------------ 查重 (去重, 2026-10-07)
    def _dispatch(self, fn):
        """提交 UI 更新到主线程 (flet 控件只能在主线程改)。"""
        if self.page is None:
            return
        try:
            async def _runner():
                fn()
                try:
                    self.page.update()
                except Exception as _e:
                    _dbg("详情栏", f'裸 except 吞异常: {type(_e).__name__}: {_e}')
            self.page.run_task(_runner)
        except Exception as _e:
            _dbg("详情栏", f'裸 except 吞异常: {type(_e).__name__}: {_e}')

    def _检测重复(self):
        """扫描抓取结果目录里的重复书籍 → 结果弹窗。

        扫描要读全部正文算句子指纹, 大目录可达数秒, 故放工作线程;
        扫描结果同时写入去重清单 (状态根 数据/去重清单.json)。
        """
        if getattr(self, '_查重中', False):
            self._toast("正在检测重复文件, 请稍候")
            return
        self._查重中 = True
        self._toast("正在检测重复文件…")

        def _worker():
            组, 错误 = [], ''
            try:
                import 去重处理
                组 = 去重处理.扫描重复()
                去重处理.写出清单(组)
            except Exception as e:  # noqa: BLE001 — 必须留痕
                _dbg("详情栏", f'查重异常: {type(e).__name__}: {e}')
                错误 = f'{type(e).__name__}: {e}'
            self._查重中 = False
            self._dispatch(lambda: self._显示查重结果(组, 错误))

        threading.Thread(target=_worker, daemon=True, name='dedupe-scan').start()

    @staticmethod
    def _取去重记录() -> list:
        """读去重清单 (C10)。

        清单很小 (几十条), 但**读不到绝不能让弹窗挂掉** —— 一律当空处理。
        """
        try:
            import 去重处理
            return 去重处理.载入() or []
        except Exception as e:  # noqa: BLE001 — 必须留痕
            _dbg("详情栏", f'去重清单读取失败: {type(e).__name__}: {e}')
            return []

    @staticmethod
    def _分拣去重记录(记录: list) -> tuple:
        """把去重清单分成「可还原的已清理项」与「待点名批准的灰区项」(C10)。

        **两类必须给不同动作** —— 这是本函数存在的理由:
          - `已清理` 项的文件**已经被移走**到 `_已去重/`, 所以给「还原」;
          - `待确认`(灰区) 项的文件**还在结果目录里**(从未移动), 给它「还原」是错的,
            该给「隔离」—— 即 2026-10-07 补的「点名批准」路径
            (`执行清理(…, 额外确认项=[名])`), 灰区绝不自动处理。

        返回三元组 ([可还原…], [可隔离灰区…], [仅提示的同名不同文…])
        """
        try:
            import 去重处理
            状态_已清理 = 去重处理.状态_已清理
            状态_待确认 = 去重处理.状态_待确认
            仅提示判定 = tuple(getattr(去重处理, '仅提示判定', ()))
        except Exception as e:  # noqa: BLE001
            _dbg("详情栏", f'去重状态常量不可用: {type(e).__name__}: {e}')
            return [], [], []
        可还原, 灰区, 仅提示项 = [], [], []
        for r in 记录 or []:
            状态 = r.get('状态') or ''
            键 = r.get('键') or ''
            if 状态 == 状态_已清理:
                for x in (r.get('可自动清理') or []):
                    可还原.append({'键': 键, '名': x.get('名') or '',
                               '字数': x.get('字数') or 0})
            elif 状态 == 状态_待确认:
                for x in (r.get('待确认') or []):
                    条目 = {'键': 键, '名': x.get('名') or '',
                          '字数': x.get('字数') or 0,
                          '理由': x.get('理由') or ''}
                    # C8: 「同名不同文」**只提示** —— 两份都该留, 不能给「隔离」。
                    if (x.get('判定') or '') in 仅提示判定:
                        仅提示项.append(条目)
                    else:
                        灰区.append(条目)
        return 可还原, 灰区, 仅提示项

    def _显示查重结果(self, 组: list, 错误: str, 记录: list = None):
        """查重结果弹窗: 每组列出保留项 + 可清理项 + 待确认项。

        ⚠️ EXE 文字必须显式 color (v2.4.19 G-H1 教训: 缺色渲染成不可见)。
        """
        if self.page is None:
            return
        块 = []
        if 错误:
            块.append(ft.Text(f"检测失败: {错误}", size=SIZE_SMALL,
                              color=ft.Colors.ERROR, font_family=FONT_STACK))
        elif not 组:
            块.append(ft.Text("未发现重复文件。", size=SIZE_SMALL,
                              color=ft.Colors.ON_SURFACE, font_family=FONT_STACK))
        else:
            可清理 = sum(len(g['可自动清理']) for g in 组)
            待确认 = sum(len(g['待确认']) for g in 组)
            块.append(ft.Text(
                f"发现 {len(组)} 组重复: 可自动清理 {可清理} 个, 待人工确认 {待确认} 个",
                size=SIZE_SMALL, weight=WEIGHT_SUBTITLE,
                color=ft.Colors.ON_SURFACE, font_family=FONT_STACK))
            for g in 组[:20]:
                行 = [ft.Text(f"保留: {g['代表']['名']}  ({g['代表']['字数']:,} 字)",
                              size=SIZE_TINY, color=ft.Colors.ON_SURFACE,
                              font_family=FONT_STACK, max_lines=1,
                              overflow=ft.TextOverflow.ELLIPSIS)]
                for x in g['可自动清理']:
                    行.append(ft.Text(f"清理[{x['判定']}] {x['名']}",
                                      size=SIZE_TINY, max_lines=1,
                                      color=ft.Colors.ON_SURFACE_VARIANT,
                                      font_family=FONT_STACK,
                                      overflow=ft.TextOverflow.ELLIPSIS))
                for x in g['待确认']:
                    行.append(ft.Text(f"待确认 {x['名']} (差异较大, 未自动处理)",
                                      size=SIZE_TINY, max_lines=1,
                                      color=ft.Colors.ON_SURFACE_VARIANT,
                                      font_family=FONT_STACK,
                                      overflow=ft.TextOverflow.ELLIPSIS))
                块.append(ft.Container(content=ft.Column(行, spacing=1, tight=True),
                                       # flet 0.86 无 padding.symmetric →
                                       # 用 ft.Padding(left, top, right, bottom)
                                       padding=ft.Padding(0, 4, 0, 4)))
            if len(组) > 20:
                块.append(ft.Text(f"…另有 {len(组) - 20} 组未显示",
                                  size=SIZE_TINY,
                                  color=ft.Colors.ON_SURFACE_VARIANT,
                                  font_family=FONT_STACK))

        # ---- C10: 自动去重记录 (已清理) + 灰区待确认 ----
        # 这两类**不在"本次扫描"结果里**: 已清理的文件已被移走(扫描不到), 灰区项当时未处理。
        # 不给用户看 = 自动去重"在跑但看不见", 隔离的文件也**无处可还原**。
        可还原, 灰区, 仅提示项 = self._分拣去重记录(
            记录 if 记录 is not None else self._取去重记录())
        if 可还原:
            块.append(ft.Text(f"已自动去重 {len(可还原)} 个 (已移入隔离区, 可逐项还原)",
                              size=SIZE_SMALL, weight=WEIGHT_SUBTITLE,
                              color=ft.Colors.ON_SURFACE, font_family=FONT_STACK))
            for x in 可还原[:20]:
                块.append(ft.Row([
                    ft.Text(f"已隔离 {x['名']}", size=SIZE_TINY, max_lines=1,
                            color=ft.Colors.ON_SURFACE_VARIANT,
                            font_family=FONT_STACK, expand=True,
                            overflow=ft.TextOverflow.ELLIPSIS),
                    # 默认参数绑定当前的 键/名: 防闭包晚绑定导致所有按钮都作用于最后一项
                    ft.TextButton("还原",
                                  on_click=lambda _, 键=x['键'], 名=x['名']:
                                      self._还原副本(键, 名, dialog)),
                ], spacing=4))
            if len(可还原) > 20:
                块.append(ft.Text(f"…另有 {len(可还原) - 20} 个未显示",
                                  size=SIZE_TINY, color=ft.Colors.ON_SURFACE_VARIANT,
                                  font_family=FONT_STACK))
        if 灰区:
            块.append(ft.Text(f"待确认 {len(灰区)} 个 (差异较大, 需逐项批准才隔离)",
                              size=SIZE_SMALL, weight=WEIGHT_SUBTITLE,
                              color=ft.Colors.ON_SURFACE, font_family=FONT_STACK))
            for x in 灰区[:20]:
                块.append(ft.Row([
                    ft.Text(f"待确认 {x['名']}", size=SIZE_TINY, max_lines=1,
                            color=ft.Colors.ON_SURFACE_VARIANT,
                            font_family=FONT_STACK, expand=True,
                            overflow=ft.TextOverflow.ELLIPSIS),
                    ft.TextButton("隔离",
                                  on_click=lambda _, 键=x['键'], 名=x['名']:
                                      self._隔离确认项(键, 名, dialog)),
                ], spacing=4))
            if len(灰区) > 20:
                块.append(ft.Text(f"…另有 {len(灰区) - 20} 个未显示",
                                  size=SIZE_TINY, color=ft.Colors.ON_SURFACE_VARIANT,
                                  font_family=FONT_STACK))

        # ---- C8: 同名不同文 (换字/防盗版副本) —— **只提示, 不能动文件** ----
        # 两份都该留 (是不同版本), 所以这里既没有「隔离」也没有「还原」, 只有「忽略」。
        if 仅提示项:
            块.append(ft.Text(
                f"疑似同名不同文 {len(仅提示项)} 个 (正文几乎不重合, 两份都保留)",
                size=SIZE_SMALL, weight=WEIGHT_SUBTITLE,
                color=ft.Colors.ON_SURFACE, font_family=FONT_STACK))
            for x in 仅提示项[:20]:
                块.append(ft.Row([
                    ft.Text(f"{x['名']} ({x['字数']:,} 字)", size=SIZE_TINY,
                            max_lines=1, color=ft.Colors.ON_SURFACE_VARIANT,
                            font_family=FONT_STACK, expand=True,
                            overflow=ft.TextOverflow.ELLIPSIS),
                    ft.TextButton("忽略",
                                  on_click=lambda _, 键=x['键']:
                                      self._忽略提示项(键, dialog)),
                ], spacing=4))
            if len(仅提示项) > 20:
                块.append(ft.Text(f"…另有 {len(仅提示项) - 20} 个未显示",
                                  size=SIZE_TINY, color=ft.Colors.ON_SURFACE_VARIANT,
                                  font_family=FONT_STACK))

        有可清理 = any(g['可自动清理'] for g in 组)
        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("重复文件检测", color=ft.Colors.ON_SURFACE,
                          font_family=FONT_STACK),
            content=ft.Container(
                content=ft.Column(块, spacing=2, tight=True,
                                  scroll=ft.ScrollMode.ALWAYS),
                width=520, height=360),
            actions=[
                ft.TextButton("关闭",
                              on_click=lambda _: close_dialog(self.page, dialog)),
                ft.TextButton("移入隔离区并清理", disabled=not 有可清理,
                              on_click=lambda _: self._执行查重清理(组, dialog)),
            ],
        )
        open_dialog(self.page, dialog)

    def _执行查重清理(self, 组: list, dialog):
        """把各组「可自动清理」项**移入隔离目录** (可反悔)。

        绝不删组内保留项 —— 编排层 (去重处理.执行清理) 也有同样的硬保护。
        """
        try:
            close_dialog(self.page, dialog)
        except Exception as _e:
            _dbg("详情栏", f'关窗失败: {type(_e).__name__}: {_e}')
        self._toast("正在移入隔离区…")

        def _worker():
            清理数, 失败 = 0, []
            try:
                import 去重处理
                for g in 组:
                    if not g['可自动清理']:
                        continue
                    r = 去重处理.执行清理(g['键'], '隔离')
                    清理数 += len(r['清理'])
                    失败.extend(名 for 名, _ in r['失败'])
            except Exception as e:  # noqa: BLE001 — 必须留痕
                _dbg("详情栏", f'清理异常: {type(e).__name__}: {e}')
                失败.append(f'{type(e).__name__}: {e}')

            def _ui():
                if 失败:
                    self._toast(f"⚠️ 已隔离 {清理数} 个, {len(失败)} 个失败")
                else:
                    self._toast(f"✅ 已隔离 {清理数} 个重复文件 (可反悔)")
                self._scan_files()
            self._dispatch(_ui)

        threading.Thread(target=_worker, daemon=True, name='dedupe-clean').start()

    def _还原副本(self, 键: str, 名: str, dialog=None):
        """把**已隔离**的副本移回结果目录 (C10)。走工作线程, 不在主线程做文件 IO。"""
        try:
            close_dialog(self.page, dialog)
        except Exception as _e:  # noqa: BLE001 — 必须留痕
            _dbg("详情栏", f'关窗失败: {type(_e).__name__}: {_e}')
        self._toast(f"正在还原 {名}…")

        def _worker():
            try:
                import 去重处理
                r = 去重处理.还原副本(键, 名)
            except Exception as e:  # noqa: BLE001 — 必须留痕
                _dbg("详情栏", f'还原异常: {type(e).__name__}: {e}')
                r = {'失败': f'{type(e).__name__}: {e}'}

            def _ui():
                if r.get('失败'):
                    self._toast(f"⚠️ 还原失败: {r['失败']}")
                else:
                    self._toast(f"✅ 已还原 {名}")
                self._scan_files()
            self._dispatch(_ui)

        threading.Thread(target=_worker, daemon=True, name='dedupe-restore').start()

    def _隔离确认项(self, 键: str, 名: str, dialog=None):
        """灰区(待确认)项**逐项点名批准**后隔离 (C10)。

        ⚠️ 灰区项**从不自动处理** —— 这里也必须由用户逐个点「隔离」才动,
        走的是 `执行清理(…, 额外确认项=[名])` 这条点名批准路径。
        """
        try:
            close_dialog(self.page, dialog)
        except Exception as _e:  # noqa: BLE001 — 必须留痕
            _dbg("详情栏", f'关窗失败: {type(_e).__name__}: {_e}')
        self._toast(f"正在隔离 {名}…")

        def _worker():
            try:
                import 去重处理
                r = 去重处理.执行清理(键, '隔离', 额外确认项=[名])
            except Exception as e:  # noqa: BLE001 — 必须留痕
                _dbg("详情栏", f'隔离确认项异常: {type(e).__name__}: {e}')
                r = {'清理': [], '失败': [(名, f'{type(e).__name__}: {e}')]}

            def _ui():
                清理 = r.get('清理') or []
                失败 = r.get('失败') or []
                if 失败 and not 清理:
                    self._toast(f"⚠️ 隔离失败: {失败[0][1]}")
                elif 失败:
                    self._toast(f"⚠️ 已隔离 {len(清理)} 个, {len(失败)} 个失败")
                else:
                    self._toast(f"✅ 已隔离 {名} (可反悔, 可还原)")
                self._scan_files()
            self._dispatch(_ui)

        threading.Thread(target=_worker, daemon=True, name='dedupe-approve').start()

    def _忽略提示项(self, 键: str, dialog=None):
        """把「同名不同文」提示标记为已忽略 (C8)。

        ⚠️ 这是这类项**唯一**的动作 —— 它们的两份文件都该保留 (不同版本),
        所以既不能隔离也不能还原。忽略后 `写出清单` 的状态继承会一直保持
        (与"别再管这组"同语义), 下次扫描不再打扰。
        """
        try:
            close_dialog(self.page, dialog)
        except Exception as _e:  # noqa: BLE001 — 必须留痕
            _dbg("详情栏", f'关窗失败: {type(_e).__name__}: {_e}')

        def _worker():
            try:
                import 去重处理
                好 = 去重处理.设状态(键, 去重处理.状态_已忽略)
            except Exception as e:  # noqa: BLE001 — 必须留痕
                _dbg("详情栏", f'忽略提示项异常: {type(e).__name__}: {e}')
                好 = False

            def _ui():
                self._toast("✅ 已忽略该提示" if 好 else "⚠️ 忽略失败 (清单未更新)")
            self._dispatch(_ui)

        threading.Thread(target=_worker, daemon=True, name='dedupe-ignore').start()

    def 设置档位(self, 档: str, 参数: dict = None):
        """按布局档位调整抽屉宽度 + 底部日志条 (批 4)。

        设计稿依据:
          - `.detail-drawer width:320px`, ≤960 档收窄到 280px;
          - `.log-body max-height:160px`, 展开态 400px, 而 ≤960 档展开态限到 260px
            (设计稿原注: 「展开态在小屏限高, 避免吃掉整屏」)。
        程序现状: 我们的"折叠"是**显示/隐藏**日志条体 (不是 160↔400 换高), 所以
        设计稿的"展开态限高"在本实现里退化为基础高 160 —— 窄档再额外**自动收起**,
        理由见下方注释 (实测会把任务表挤没)。
        """
        try:
            参数 = 参数 or 布局档位.取参数(档)
            宽 = int(参数.get('抽屉宽') or _WIDTH_OPEN)
            self._档 = 档
            self._窄档 = (档 == 布局档位.窄)      # 兼容字段
            if self.container is not None and self.container.width != 宽:
                self.container.width = 宽
                try:
                    self.container.update()
                except Exception as _e:
                    _dbg("详情面板", f'抽屉宽度 update 跳过: {type(_e).__name__}: {_e}')
            # 日志条体高度按档 (设计稿 .log-body max-height:160px)。
            # ⚠️ 不能引用 build_log_strip() 里的局部 `_日志条高` (那是局部量,
            # check_undefined_refs.py 会当场报未定义引用) → 用档位表的值, 兜底 160。
            体 = getattr(self, '_日志条体', None)
            if 体 is not None:
                高 = int(参数.get('日志基础高') or 160)
                if 体.height != 高:
                    体.height = 高
            # ⚠️ 窄档自动收起日志条 —— 2026-10-07 EXE 实测: 逻辑 952px 时左列只剩
            # ~430px 宽, 输入卡换行后变得很高, 日志条再占 160-180px 会把
            # **任务表挤到 0 高 (整张表看不见)**。设计稿对同一个小屏问题的处理是
            # "展开态限高, 避免吃掉整屏" → 本实现直接收起, 是同一意图的更强形式。
            if self._窄档 and getattr(self, '_日志条展开', False):
                self._日志条展开 = False
                self._应用日志条展开()
                _dbg("详情面板", '窄档: 已自动收起底部日志条, 把高度让给任务表')
            self._update()
        except Exception as _e:
            _dbg("详情面板", f'档位切换失败: {type(_e).__name__}: {_e}')

    def 设置窄档(self, 窄: bool):
        """兼容旧接口 (窄 → 窄档参数)。原文如下, 供对照:

        窄窗口(≤1200px)模式: 抽屉宽度 320 → 260, 把省下的宽度让给任务表。

        (2026-10-04 UX 改进: 960px 窗宽下任务表横向溢出 538px, 抽屉收窄
        与 task_table.设置窄档 配合使用。)
        幂等 + 可在 page.on_resize 里反复调用: 只改 container.width, 不重建
        控件树; 构造后 (未 build) 调用也安全; 异常一律留痕吞掉, 不向调用方抛。
        """
        try:
            self._窄档 = bool(窄)
            if self.container is not None:
                self.container.width = (_WIDTH_NARROW if self._窄档
                                        else _WIDTH_OPEN)
                try:
                    self.container.update()
                except Exception:
                    pass  # 刻意静默: 尚未挂到 page 上时 update 会抛 (构造后自测场景)
        except Exception as _e:
            _dbg("详情面板", f'窄档切换失败: {type(_e).__name__}: {_e}')
