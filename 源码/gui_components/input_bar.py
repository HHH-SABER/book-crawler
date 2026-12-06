# -*- coding: utf-8 -*-
"""单行紧凑输入条：URL + 模式 + 开始/停止 + 批量 + 输出目录

从原 crawl_tab 的输入区 (多行卡片) 压缩为两行:
  第一行: URL 输入(自适应拉伸) | 抓取模式 | 开始 | 停止
  第二行: 批量导入 | 粘贴网址 | 章节区间(range时) | 断点续传 | 输出目录 | 打开文件夹
批量导入面板按需在下方展开 (沿用原交互逻辑)。

速度不提供手动选项: 由 速度自适应 模块依据设备能力/任务规模/站点状况
自动选档并在运行中动态升降 (threads/delay 传 None 即全自动)。
"""
import flet as ft
import os
import sys
import subprocess

from .task_manager import TaskManager

_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
import sys as _sys; _sys.path.insert(0, _HERE)  # noqa: E402
from _path_utils import resolve_output_dir  # noqa: E402

try:
    import 日志 as app_log
except Exception:
    app_log = None

from .ui_theme import (make_card, filled_btn, tonal_btn, outline_btn,
                       text_btn, danger_btn)
from .ui_fluent import (FONT_STACK, SIZE_LABEL, SIZE_BODY, SIZE_SMALL,
                          SIZE_TINY, WEIGHT_BODY, open_dialog, 提示条)


def _log(source: str, message: str):
    if app_log is not None:
        try:
            app_log.info(source, message)
        except Exception:
            pass  # 刻意静默: try 块本身在写日志, 再加日志会递归 (日志链路兜底)
try:
    import 日志 as _app_log          # 批2B: 统一留痕通道 (容错导入, 同 input_bar 桥模式)
except Exception:
    _app_log = None


from _调试 import _dbg  # noqa: E402  统一实现 (G1)
def _validate_url(url: str):
    """校验小说 URL: 仅 http/https 公网地址 (拒绝 localhost/内网, 防 SSRF)"""
    try:
        from sites_config import validate_public_url
        validate_public_url(url)
        return None
    except Exception as e:
        return str(e)


class InputBar:
    """单行紧凑输入条组件"""

    def __init__(self, task_manager: TaskManager):
        self.task_manager = task_manager
        self.page = None
        self.file_picker = None  # 由 gui_app 注册的 FilePicker (导入网址用)
        self.on_task_created = None   # 任务创建后回调 callback(品类) (供表格刷新/切筛选)
        # 内容品类 (2026-11-10): 与任务表筛选解耦 —— 筛选=漫画时仍可新建小说
        self.品类 = "小说"
        self.品类条 = None
        self.导出格式_dd = None
        self.卷界_input = None
        self.漫画增量_switch = None
        self._导入_btn = None
        self._粘贴_btn = None
        self._pending_urls = []
        self._pending_invalid = []
        # 点击响应 (2026-11-10): 防重入 + 局部子树刷新, 避免每次点击都整页 diff
        self._根控件 = None
        self._提交中 = False
        self.start_btn = None
        # UI 引用
        self.url_input = None
        self.mode_dropdown = None
        self.start_chapter = None
        self.end_chapter = None
        self.segment_size_input = None
        self.resume_switch = None
        self.output_dir_input = None
        self.stop_btn = None
        self.batch_panel = None
        self.batch_input = None
        self.batch_hint = None
        self.batch_parse_btn = None
        self.batch_confirm_btn = None
        self.batch_cancel_btn = None

    # ------------------------------------------------------------------ UI
    def build(self) -> ft.Control:
        """构建输入条（分段构建见 _构建*，装配顺序与原实现一致）"""
        self._构建输入字段()
        主操作行 = self._构建主操作行()
        次操作行 = self._构建次操作行()
        self._构建批量面板()
        self._根控件 = make_card(
            ft.Column([
                # 第一行: 主操作 (URL 拉伸填充; 速度由程序自适应, 无手动选项)
                主操作行,
                # 第二行: 次操作 (自动换行)
                次操作行,
                self.batch_panel,
            ], spacing=6),
            padding=10,
        )
        return self._根控件

    def _局部刷(self, e=None):
        """输入条内部状态变化: 只 patch 输入条子树。

        旧实现一律 self.page.update() —— 四页 Stack 常驻, 隐藏页也参与 diff,
        一次点击要等整棵树序列化完才有视觉反馈, 主观就是「点了没反应」。
        控件尚未挂载 (构建期/单测) 时回退整页, 保证状态不丢。
        """
        根 = getattr(self, '_根控件', None)
        if 根 is not None:
            try:
                根.update()
                return
            except Exception:
                pass  # 刻意静默: 未挂载时回退整页, 下面兜底
        p = getattr(self, 'page', None) or getattr(e, 'page', None)
        if p is not None:
            try:
                p.update()
            except Exception:
                pass  # 刻意静默: 构建期尚未挂载 page, 可见性以属性为准

    def _构建输入字段(self):
        """URL / 模式 / 章节区间 三个输入控件"""
        self.url_input = ft.TextField(
            label="小说目录页URL",
            hint_text="如: https://m.example.com/book/123/ml.html",
            expand=True,
            dense=True,
            text_style=ft.TextStyle(size=SIZE_LABEL, font_family=FONT_STACK),
            on_submit=self.on_start_click,  # 回车直接开始
        )

        self.mode_dropdown = ft.Dropdown(
            label="模式",
            width=140, dense=True,
            text_style=ft.TextStyle(size=SIZE_LABEL, font_family=FONT_STACK),
            value="full",
            options=[
                ft.dropdown.Option("full", "完整抓取"),
                ft.dropdown.Option("list", "仅看目录"),
                ft.dropdown.Option("test", "测试首章"),
                ft.dropdown.Option("range", "章节区间"),
                ft.dropdown.Option("segmented", "分段抓取"),
            ],
            on_select=self._on_mode_change,
        )

        self.start_chapter = ft.TextField(
            label="起始章", width=80, dense=True, visible=False,
            text_style=ft.TextStyle(size=SIZE_LABEL, font_family=FONT_STACK),
            input_filter=ft.NumbersOnlyInputFilter(),
        )
        self.end_chapter = ft.TextField(
            label="结束章", width=80, dense=True, visible=False,
            text_style=ft.TextStyle(size=SIZE_LABEL, font_family=FONT_STACK),
            input_filter=ft.NumbersOnlyInputFilter(),
        )
        self.segment_size_input = ft.TextField(
            label="每段章数", width=90, dense=True, value="300", visible=False,
            text_style=ft.TextStyle(size=SIZE_LABEL, font_family=FONT_STACK),
            input_filter=ft.NumbersOnlyInputFilter(),
            tooltip="超长书按段抓取并自动合并与补缺 (默认 300)",
        )

    def _构建主操作行(self) -> ft.Row:
        """第一行：URL + 模式 + 开始/停止"""
        self.start_btn = filled_btn("开始", icon=ft.Icons.PLAY_ARROW,
                                    on_click=self.on_start_click,
                                    tooltip="按所选模式开始抓取 (URL框内回车也可)")
        self.stop_btn = danger_btn("停止", icon=ft.Icons.STOP,
                                   on_click=self.on_stop_click, disabled=True,
                                   tooltip="停止当前选中任务")
        from .筛选栏 import 胶囊组
        self.品类条 = 胶囊组([('小说', '小说'), ('漫画', '漫画')],
                             当前=self.品类, on_change=self.设置品类)
        return ft.Row([self.品类条.build(), self.url_input, self.mode_dropdown,
                       self.start_btn, self.stop_btn], spacing=6)
    def _构建次操作行(self) -> ft.Row:
        """第二行：导入/粘贴 + 章节区间 + 三个开关 + 输出目录"""
        import_btn = tonal_btn("导入网址", icon=ft.Icons.UPLOAD_FILE,
                              on_click=self.on_import_click,
                              tooltip="从 txt 清单文件导入网址批量抓取")
        paste_btn = tonal_btn("粘贴网址", icon=ft.Icons.CONTENT_PASTE,
                             on_click=self.on_paste_click,
                             tooltip="粘贴多个网址批量抓取")

        self.resume_switch = ft.Switch(
            label="断点续传", value=True,
            label_position=ft.LabelPosition.LEFT,
            label_text_style=ft.TextStyle(size=SIZE_TINY, font_family=FONT_STACK),
            scale=0.9,   # 批 2 密度对齐: 设计稿 .switch = 40x20
        )
        self.epub_switch = ft.Switch(
            label="导出EPUB", value=False,
            label_position=ft.LabelPosition.LEFT,
            tooltip="抓取完成后同时生成 .epub 电子书 (可选)",
            label_text_style=ft.TextStyle(size=SIZE_TINY, font_family=FONT_STACK),
            scale=0.9,
        )
        # 2026-10-04 (八项需求 #2 修复): 终态**提示音开关** —— 夜间挂机不想被吵时关掉;
        # 关掉后通知 SnackBar 照常弹, 只是不响。偏好持久化到 状态根/数据/界面偏好.json。
        try:
            import 界面偏好 as _偏好
            _提示音初值 = bool(_偏好.取('提示音', True))
        except Exception as _e偏好:
            _dbg('输入条', f'提示音偏好读取失败, 按默认(开): {type(_e偏好).__name__}')
            _提示音初值 = True
        self.提示音_switch = ft.Switch(
            label="提示音", value=_提示音初值,
            label_position=ft.LabelPosition.LEFT,
            tooltip="任务成功/失败的提示音开关 (关掉后仍会弹通知)",
            on_change=self._on_提示音切换,
            label_text_style=ft.TextStyle(size=SIZE_TINY, font_family=FONT_STACK),
            scale=0.9,
        )
        # 漫画专属: 导出格式 + 卷界（小说时隐藏）
        self.导出格式_dd = ft.Dropdown(
            label="导出格式", width=110, dense=True, value="逐页", visible=False,
            text_style=ft.TextStyle(size=SIZE_LABEL, font_family=FONT_STACK),
            options=[ft.dropdown.Option("逐页", "逐页图片"),
                     ft.dropdown.Option("CBZ", "CBZ"),
                     ft.dropdown.Option("PDF", "PDF")],
            on_select=lambda e: self._刷品类可见性(),
        )
        self.卷界_input = ft.TextField(
            label="卷界", width=150, dense=True, visible=False,
            hint_text="如 8,16,24；留空=按话",
            text_style=ft.TextStyle(size=SIZE_LABEL, font_family=FONT_STACK),
        )
        self.漫画增量_switch = ft.Switch(
            label="增量追更", value=False,
            label_position=ft.LabelPosition.LEFT,
            tooltip="跳过本地已完整话，仅补抓新话或残话",
            visible=False,
            label_text_style=ft.TextStyle(size=SIZE_TINY, font_family=FONT_STACK),
            scale=0.9,
        )
        self._导入_btn = import_btn
        self._粘贴_btn = paste_btn

        self.output_dir_input = ft.TextField(
            label="输出目录", width=150, dense=True,
            text_style=ft.TextStyle(size=SIZE_LABEL, font_family=FONT_STACK),
            value="抓取结果",
        )
        open_folder_btn = outline_btn("文件夹", icon=ft.Icons.FOLDER_OPEN,
                                      on_click=self.on_open_folder_click,
                                      tooltip="打开结果输出文件夹")

        return ft.Row([import_btn, paste_btn, self.start_chapter,
                       self.end_chapter, self.segment_size_input,
                       self.resume_switch, self.epub_switch,
                       self.导出格式_dd, self.卷界_input, self.漫画增量_switch,
                       self.提示音_switch, self.output_dir_input, open_folder_btn],
                      # 批 2 密度对齐: spacing 6→4, 使该行在 1265 逻辑宽下一行排完
                      # (设计稿这行 CSS 允许 wrap, 但画布宽度下是一行)
                      wrap=True, spacing=4)

    def _构建批量面板(self):
        """批量导入内嵌面板 (粘贴/导入网址确认区, 默认隐藏)"""
        self.batch_input = ft.TextField(
            multiline=True, min_lines=4, max_lines=10,
            hint_text="每行一个小说目录页URL，# 开头的行为注释",
            text_style=ft.TextStyle(size=SIZE_BODY, font_family=FONT_STACK),
            expand=True,
        )
        self.batch_hint = ft.Text("", size=SIZE_SMALL, weight=WEIGHT_BODY,
                                  color=ft.Colors.ON_SURFACE_VARIANT,
                                  font_family=FONT_STACK)
        self.batch_parse_btn = tonal_btn("解析网址", icon=ft.Icons.FACT_CHECK,
                                         on_click=self._on_batch_parse,
                                         visible=False)
        self.batch_confirm_btn = filled_btn("开始批量抓取",
                                            icon=ft.Icons.PLAYLIST_PLAY,
                                            on_click=lambda e: self._start_batch(self._pending_urls),
                                            visible=False)
        self.batch_cancel_btn = text_btn("取消", on_click=self._hide_batch_panel,
                                         visible=False)
        self.batch_panel = make_card(
            ft.Column([
                ft.Row([self.batch_input], expand=True),
                ft.Row([self.batch_hint], expand=True),
                ft.Row([self.batch_parse_btn, self.batch_confirm_btn,
                        self.batch_cancel_btn]),
            ]),
            padding=10,
            bgcolor=ft.Colors.SECONDARY_CONTAINER,
            visible=False,
        )
        return self.batch_panel

    # --------------------------------------------------------------- 回调
    def _on_提示音切换(self, e):
        """提示音开关 → 持久化界面偏好 (八项需求 #2 修复: 提供静音入口)"""
        try:
            import 界面偏好
            self.提示音_switch.value = bool(e.control.value)
            if not 界面偏好.设置('提示音', bool(e.control.value)):
                _log('输入条', '提示音偏好写入失败 (仅本次会话生效)')
        except Exception as _ex:
            _log('输入条', f'提示音偏好保存异常: {type(_ex).__name__}: {_ex}')

    # ------------------------------------------------------ 品类切换 (2026-11-10)
    def 设置品类(self, 品类: str):
        """切换内容品类: 换表单字段与文案（不影响任务表的筛选状态）。"""
        if 品类 not in ("小说", "漫画") or 品类 == self.品类:
            return
        self.品类 = 品类
        self._刷品类可见性()

    def _刷品类可见性(self):
        """按当前品类切换控件可见性/文案（单一函数, 避免散落多处判断）。"""
        漫画 = self.品类 == "漫画"
        self.mode_dropdown.visible = not 漫画
        self.resume_switch.visible = not 漫画
        self.epub_switch.visible = not 漫画
        if self._导入_btn is not None:
            self._导入_btn.visible = not 漫画
        if self._粘贴_btn is not None:
            self._粘贴_btn.visible = not 漫画
        self.导出格式_dd.visible = 漫画
        self.卷界_input.visible = 漫画 and self.导出格式_dd.value in ("CBZ", "PDF")
        if self.漫画增量_switch is not None:
            self.漫画增量_switch.visible = 漫画

        if 漫画:
            # 漫画的"区间"就是话范围: 复用同一对输入框, 只换文案
            self.start_chapter.visible = True
            self.end_chapter.visible = True
            if self.segment_size_input is not None:
                self.segment_size_input.visible = False
            self.start_chapter.label = "起始话"
            self.end_chapter.label = "结束话"
            self.url_input.label = "漫画详情页URL"
            self.url_input.hint_text = "如: https://…/book/123"
            if (self.output_dir_input.value or "").strip() in ("", "抓取结果"):
                self.output_dir_input.value = "抓取结果/漫画"
        else:
            self.start_chapter.visible = self.mode_dropdown.value == "range"
            self.end_chapter.visible = self.mode_dropdown.value == "range"
            if self.segment_size_input is not None:
                self.segment_size_input.visible = self.mode_dropdown.value == "segmented"
            self.start_chapter.label = "起始章"
            self.end_chapter.label = "结束章"
            self.url_input.label = "小说目录页URL"
            self.url_input.hint_text = "如: https://m.example.com/book/123/ml.html"
            if (self.output_dir_input.value or "").strip() == "抓取结果/漫画":
                self.output_dir_input.value = "抓取结果"
        self._局部刷()

    def _on_mode_change(self, e):
        """模式切换时显示/隐藏章节区间或每段章数输入"""
        is_range = self.mode_dropdown.value == "range"
        is_seg = self.mode_dropdown.value == "segmented"
        self.start_chapter.visible = is_range
        self.end_chapter.visible = is_range
        if self.segment_size_input is not None:
            self.segment_size_input.visible = is_seg
        self._局部刷(e)

    def _notify(self, msg: str):
        """轻提示 (通过日志系统 + 控制台, 无 snackbar 依赖)"""
        _log("GUI", msg)
        try:
            open_dialog(self.page, 提示条(msg))
        except Exception as _e:
            _dbg("输入栏", f'裸 except 吞异常: {type(_e).__name__}: {_e}')

    # --------------------------------------------------------- 单任务启动
    def on_start_click(self, e):
        """开始抓取入口 (URL 框内回车或点击按钮均可触发)。

        点击响应修复: 入口先防重入 + 立即把「开始」按钮置灰 (单控件 update,
        不等整页 diff), 让用户在 create_task / 落盘 / 弹提示这几步执行前就
        看到「点中了」; finally 恢复按钮。旧实现在这段同步工作期间界面零变化,
        主观就是「点击没有反馈」, 连点还会重复创建任务。
        """
        if getattr(self, '_提交中', False):
            return
        self._提交中 = True
        self._设开始忙碌(True)
        try:
            return self._执行开始(e)
        finally:
            self._提交中 = False
            self._设开始忙碌(False)

    def _设开始忙碌(self, 忙: bool):
        btn = getattr(self, 'start_btn', None)
        if btn is None:
            return
        try:
            btn.disabled = 忙
            btn.update()
        except Exception:
            pass  # 刻意静默: 构建期/未挂载时 update 会抛, 不影响创建任务

    def _刷停止按钮(self):
        """「停止」按钮启用态原本靠新建任务后的整页 page.update() 带出。

        那次整页刷新已改成表格子树级, 这里必须自己局部刷, 否则任务已经
        跑起来了按钮还是灰的 —— 又一处「点击没反馈」。
        """
        btn = getattr(self, 'stop_btn', None)
        if btn is None:
            return
        try:
            btn.update()
        except Exception:
            pass  # 刻意静默: 构建期/未挂载时 update 会抛, 不影响任务创建

    def _执行开始(self, e):
        """原 on_start_click 主体: 校验参数 → 创建/复用任务 → 通知。"""
        品类 = self.品类
        url = (self.url_input.value or '').strip()
        if not url:
            self._notify("请输入漫画详情页URL" if 品类 == "漫画"
                         else "请输入小说目录页URL")
            return

        品类参数 = None
        mode = self.mode_dropdown.value
        chapter_range = None
        if 品类 == "漫画":
            # 漫画恒为"整本抓取", 区间语义是话范围（复用一个字段, 见 TaskInfo 注释）
            mode = "full"
            起 = (self.start_chapter.value or "").strip()
            止 = (self.end_chapter.value or "").strip()
            if 起 or 止:
                try:
                    起号 = int(起) if 起 else 1
                    止号 = int(止) if 止 else 10 ** 6
                except (ValueError, TypeError):
                    self._notify("请输入有效的话号")
                    return
                if 起号 < 1 or 止号 < 起号:
                    self._notify("起始话必须 ≥1 且不大于结束话")
                    return
                chapter_range = (起号, 止号)
            格式 = self.导出格式_dd.value or "逐页"
            品类参数 = {"导出格式": {"逐页": "pages", "CBZ": "cbz",
                                    "PDF": "pdf"}.get(格式, "pages"),
                        "卷界": (self.卷界_input.value or "").strip()}
        elif mode == "range":
            try:
                start = int(self.start_chapter.value)
                end = int(self.end_chapter.value)
                if start < 1 or end < 1:
                    self._notify("章节号必须是正整数")
                    return
                if start > end:
                    self._notify("起始章不能大于结束章")
                    return
                chapter_range = (start, end)
            except (ValueError, TypeError):
                self._notify("请输入有效的章节号")
                return
        elif mode == "segmented":
            raw_seg = (getattr(self.segment_size_input, 'value', '') or '').strip()
            try:
                每段 = int(raw_seg) if raw_seg else 300
                if 每段 < 1:
                    self._notify("每段章数必须是正整数")
                    return
            except (ValueError, TypeError):
                self._notify("请输入有效的每段章数")
                return
            品类参数 = {"每段章数": 每段}

        # 速度自适应: 不传线程/间隔, 由程序评估设备与站点后自动选档
        threads, delay = None, None
        output_dir = (self.output_dir_input.value or '').strip() or None

        err = _validate_url(url)
        if err:
            _log("GUI", f"URL 校验失败: {url} 原因: {err}")
            self._notify(f"网址无效: {err}")
            return

        # 同 URL 已有任务: 复用重启而非新建 (避免重复创建任务; range 模式因区间可
        # 变不查重, 其余模式重跑同一网址时直接在原任务内重新开始)
        if 品类 == "漫画" or mode != "range":
            existing = self.task_manager.find_task_by_url(url, mode, 品类)
            if existing is not None:
                if existing.status == "running":
                    self._notify("该网址已有任务在运行")
                    return
                # M2: 重启前把输入条当前选项同步进任务字段 — 旧实现直接复用旧值
                # 且 resume 恒为 False, 用户刚勾选的 续传/导出EPUB/输出目录 被静默丢弃
                if 品类 == "漫画":
                    existing.chapter_range = chapter_range
                    existing.品类参数 = 品类参数
                    existing.incremental = bool(getattr(self.漫画增量_switch, 'value', False))
                else:
                    existing.resume = self.resume_switch.value
                    existing.export_epub = self.epub_switch.value
                    existing.品类参数 = 品类参数
                if (self.output_dir_input.value or '').strip():
                    existing.output_dir = self.output_dir_input.value.strip()
                if self.task_manager.restart_task(existing.task_id):
                    self.task_manager.select_task(existing.task_id)
                    self.stop_btn.disabled = False
                    self._刷停止按钮()
                    _log("GUI", f"重新开始 (复用原任务 {existing.task_id}): {url}")
                    self._notify(f"已重新开始原任务: {existing.task_id}")
                    if self.on_task_created:
                        self.on_task_created(self.品类)
                    return
                self._notify("原任务正在收尾，请稍后重试")
                return

        漫画增量 = (bool(getattr(self.漫画增量_switch, 'value', False))
                  if 品类 == "漫画" else False)
        task_id = self.task_manager.create_task(
            url=url, mode=mode, chapter_range=chapter_range,
            threads=threads, delay=delay,
            resume=(True if 品类 == "漫画" else self.resume_switch.value),
            output_dir=output_dir,
            export_epub=(False if 品类 == "漫画" else self.epub_switch.value),
            incremental=漫画增量,
            品类=品类, 品类参数=品类参数,
        )
        self.task_manager.select_task(task_id)
        self.stop_btn.disabled = False
        self._刷停止按钮()
        _log("GUI", f"开始抓取: {url} 模式={mode} 区间={chapter_range} "
                    f"速度=自适应 续传={self.resume_switch.value} → {task_id}")
        self._notify(f"任务已创建: {task_id}")
        if self.page is None and getattr(e, 'page', None) is not None:
            self.page = e.page
        if self.on_task_created:
            self.on_task_created(self.品类)

    def on_stop_click(self, e):
        """停止当前选中任务"""
        tid = self.task_manager.selected_task_id
        if tid:
            self.task_manager.stop_task(tid)
            _log("GUI", f"用户停止任务: {tid}")
            self._notify("任务已停止")

    def on_open_folder_click(self, e):
        """打开结果输出文件夹 (EXE 相对路径契约)"""
        output_dir = (self.output_dir_input.value or '').strip() or None
        abs_dir = resolve_output_dir(output_dir)
        try:
            if os.name == 'nt':
                os.startfile(abs_dir)
            elif sys.platform == 'darwin':
                subprocess.Popen(['open', abs_dir])
            else:
                subprocess.Popen(['xdg-open', abs_dir])
        except Exception as ex:
            self._notify(f"无法打开文件夹: {ex}")

    # ----------------------------------------------------------- 批量导入
    async def on_import_click(self, e):
        """导入 txt 清单文件 (每行一个URL, # 注释)"""
        if self.file_picker is None:
            self._notify("文件选择器未就绪")
            return
        try:
            files = await self.file_picker.pick_files(
                allow_multiple=False,
                allowed_extensions=["txt"],
                dialog_title="选择小说网址清单 (每行一个URL, # 开头为注释)",
            )
        except Exception as ex:
            self._notify(f"打开文件选择器失败: {ex}")
            return
        if not files:
            return
        path = files[0].path
        raw = None
        for enc in ('utf-8-sig', 'gbk'):   # utf-8-sig 兼容记事本带 BOM 的 UTF-8
            try:
                with open(path, encoding=enc) as f:
                    raw = f.read()
                break
            except UnicodeDecodeError:
                continue
            except Exception as ex:
                self._notify(f"读取文件失败: {ex}")
                return
        if raw is None:
            self._notify("读取文件失败: 编码无法识别")
            return
        urls, invalid = self._parse_urls(raw)
        self._show_batch_panel(urls, invalid, source=path)

    def on_paste_click(self, e):
        """粘贴网址: 展开内嵌面板"""
        if self.page is None and getattr(e, 'page', None) is not None:
            self.page = e.page
        self.batch_input.value = ""
        self.batch_input.visible = True
        self.batch_hint.visible = False
        self.batch_parse_btn.visible = True
        self.batch_confirm_btn.visible = False
        self.batch_cancel_btn.visible = True
        self.batch_panel.visible = True
        self._pending_urls = []
        self._pending_invalid = []
        self._局部刷()

    def _on_batch_parse(self, e):
        raw = self.batch_input.value or ""
        urls, invalid = self._parse_urls(raw)
        self._show_batch_panel(urls, invalid)

    def _hide_batch_panel(self, e=None):
        """隐藏批量导入面板"""
        self.batch_panel.visible = False
        self.batch_input.visible = True
        self.batch_hint.visible = False
        self.batch_parse_btn.visible = False
        self.batch_confirm_btn.visible = False
        self.batch_cancel_btn.visible = False
        self._局部刷()

    def _parse_urls(self, raw_text):
        """解析并校验 URL 列表, 返回 (有效列表, 无效列表[(url, 原因)])"""
        urls, invalid = [], []
        for line in (raw_text or '').splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            err = _validate_url(line)
            if err:
                invalid.append((line, err))
            else:
                urls.append(line)
        return urls, invalid

    def _show_batch_panel(self, urls, invalid, source=""):
        """展示解析结果, 用户确认后创建批量任务"""
        if not urls:
            tip = f"未解析到有效网址 (无效 {len(invalid)} 条)"
            if invalid:
                tip += f"，首条原因: {invalid[0][1]}"
            self._notify(tip)
            return
        self._pending_urls = urls
        invalid_tip = f"，{len(invalid)} 条无效已忽略" if invalid else ""
        preview = '\n'.join(f"  {u}" for u in urls[:5])
        if len(urls) > 5:
            preview += f"\n  ... 等 {len(urls)} 条"
        self.batch_hint.value = (f"解析到 {len(urls)} 个有效网址{invalid_tip}，"
                                 f"确认后开始批量抓取:\n{preview}")
        self.batch_input.visible = False
        self.batch_hint.visible = True
        self.batch_parse_btn.visible = False
        self.batch_confirm_btn.visible = True
        self.batch_cancel_btn.visible = True
        self.batch_panel.visible = True
        self._局部刷()

    def _start_batch(self, urls, ev=None):
        if self.品类 != "小说":
            self._notify("漫画请逐个详情页创建（批量导入仅支持小说目录页）")
            return
        """批量创建抓取任务: 每个 URL 一个独立任务 (速度自适应, 无手动选项)"""
        output_dir = (self.output_dir_input.value or '').strip() or None
        resume = self.resume_switch.value

        # 同域并发提示 (仅提示, 不阻断)
        from urllib.parse import urlparse
        running_domains = {}
        for t in self.task_manager.get_all_tasks():
            if t.status in ("running", "pending"):
                d = urlparse(t.url).netloc
                running_domains[d] = running_domains.get(d, 0) + 1
        dup_domains = [d for d, n in running_domains.items() if n >= 2]
        if dup_domains:
            self._notify(
                f"提示: 站点 {dup_domains[0]} 已有 {running_domains[dup_domains[0]]} "
                f"个任务在跑, 同站并发可能触发验证码")

        created = 0
        for url in urls:
            self.task_manager.create_task(
                url=url, mode="full", threads=None, delay=None,
                resume=resume, output_dir=output_dir,
                export_epub=self.epub_switch.value,
            )
            created += 1

        self.stop_btn.disabled = False
        self._hide_batch_panel()
        _log("GUI", f"批量抓取启动: {created} 个网址 (速度=自适应 "
                    f"续传={resume})\n  网址列表: {urls}")
        self._notify(f"已创建 {created} 个抓取任务 (每本书独立进度)")
        if self.on_task_created:
            self.on_task_created(self.品类)
