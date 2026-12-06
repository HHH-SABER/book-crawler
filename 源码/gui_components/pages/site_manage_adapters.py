# -*- coding: utf-8 -*-
"""站点管理页 · 适配器插件区组件 (_AdapterSectionMixin)。"""
import os
import re
import shutil
import time
from pathlib import Path
import flet as ft

from ..ui_theme import filled_btn, tonal_btn
from ..ui_fluent import (open_dialog, close_dialog,
                          FONT_STACK, SIZE_SUBTITLE, SIZE_SMALL, SIZE_TINY, SIZE_BODY,
                          WEIGHT_TITLE, WEIGHT_SUBTITLE)
from ..ui_tokens import 取色, 登记重刷
from .. import states
from .site_manage_helpers import _log, _dbg, _色文本, _色图标, _ADAPTER_TEMPLATE


class _AdapterSectionMixin:
    """适配器插件管理区 (列表渲染 / 新建 / 打开目录 / 刷新 / 移入回收站)。"""

    def _build_adapter_card(self) -> ft.Control:
        """站点适配插件卡: 列表 + 新建/打开目录/刷新"""
        new_btn = filled_btn("新建适配器", icon=ft.Icons.ADD_BOX_OUTLINED,
                             on_click=self._on_new_adapter_click,
                             tooltip="生成一个适配器模板 .py (免重新打包)")
        open_btn = tonal_btn("打开目录", icon=ft.Icons.FOLDER_OPEN,
                             on_click=self._on_open_adapter_dir,
                             tooltip="打开 站点适配/ 文件夹")
        refresh_btn = tonal_btn("刷新", icon=ft.Icons.REFRESH,
                                on_click=self._on_refresh_adapters,
                                tooltip="重新加载插件列表")
        self._adapter_info = ft.Text("", size=SIZE_SMALL,
                                     color=ft.Colors.ON_SURFACE_VARIANT,
                                     font_family=FONT_STACK)
        self._adapter_view = ft.Column(spacing=4)
        # 批 3(4) 对齐设计稿: 插件卡奶油底 (设计稿 .adapter-card 的 warning 浅底),
        # 行内白底小卡
        self._adapter_card = ft.Container(
            ft.Column([
                ft.Row([
                    _色图标(ft.Icons.EXTENSION_OUTLINED, 'accent-fg', size=18),
                    ft.Text("站点适配插件 (免重新打包)", size=SIZE_SUBTITLE,
                            weight=WEIGHT_TITLE, font_family=FONT_STACK),
                    ft.Container(expand=True),
                    new_btn, open_btn, refresh_btn,
                ], spacing=6),
                self._adapter_info,
                self._adapter_view,
            ], spacing=8),
            padding=12,
            bgcolor=取色('status-warning-bg'),
            border_radius=8,
        )
        登记重刷(self._adapter_card,
                 lambda c: setattr(c, 'bgcolor', 取色('status-warning-bg')))
        self._render_adapters()
        return self._adapter_card

    def _adapter_status(self) -> list:
        """返回适配器状态列表 [{file, domain, catalog, content, paginate, error}]"""
        out = []
        adapter_dir = os.path.join(self._取基目录(), "站点适配")
        if not os.path.isdir(adapter_dir):
            return out
        try:
            from sites_config import load_adapters
            import sites_config as _sc
            load_adapters()
            files = sorted(f for f in os.listdir(adapter_dir)
                           if f.endswith('.py') and not f.startswith('_'))
            for fn in files:
                domain, catalog, content, paginate, error = '', False, False, False, ''
                # 修复(v2.4.20): 必须读 sites_config.ADAPTERS 的**当前属性** ——
                # 旧写法 `from sites_config import ADAPTERS` 按值绑定加载前的
                # 旧 dict, 而 load_adapters() 是整体换引用 (M3), 结果页面永远
                # 看到空表 -> 全部插件误报"加载失败或未注册" (EXE 新会话必现)
                for d, entry in _sc.ADAPTERS.items():
                    if entry.get('source', '').replace('\\', '/').endswith('/' + fn):
                        domain = d
                        catalog = bool(entry.get('parse_catalog'))
                        content = bool(entry.get('extract_content'))
                        paginate = bool(entry.get('paginate'))
                        break
                if not domain:
                    error = '加载失败或未注册'
                out.append({'file': fn, 'domain': domain, 'catalog': catalog,
                            'content': content, 'paginate': paginate, 'error': error})
        except Exception as ex:
            _log("站点管理", f"读取插件状态失败: {ex}")
            # 批 4: 失败要能被界面认出来 —— 否则"读失败"与"目录里真没插件"
            # 都显示同一句"暂无站点适配插件", 用户以为插件被删了。
            self._适配器读取失败 = f'{type(ex).__name__}: {ex}'
        return out

    def _render_adapters(self, force: bool = False):
        """重建插件列表 (签名比对跳过无变化重建)"""
        if self._adapter_view is None:
            return
        self._适配器读取失败 = ''      # 批 4: 每轮重读前清账, 免得拿上一轮的错当本轮
        statuses = self._adapter_status()
        sig = tuple((s['file'], s['domain'], s['catalog'], s['content'],
                     s['paginate']) for s in statuses)
        if not force and sig == getattr(self, '_adapter_sig', None):
            return
        self._adapter_sig = sig
        self._adapter_view.controls.clear()
        if not statuses:
            # 批 4: 统一空态; 并把"读取失败"与"目录为空"分开 —— 旧实现
            # 插件读取失败只 _log 与真没插件同形, 都显示这句话。
            _读失败 = getattr(self, '_适配器读取失败', '')
            if _读失败:
                self._adapter_view.controls.append(states.错误态(
                    '适配器读取失败', _读失败, 填满=False))
            else:
                self._adapter_view.controls.append(states.空态(
                    图标=ft.Icons.EXTENSION_OFF_OUTLINED, 标题='暂无站点适配插件',
                    说明='点「新建适配器」创建, 或点「打开目录」查看 站点适配/ 文件夹。',
                    填满=False))
            return
        for st in statuses:
            caps = []
            if st['catalog']:
                caps.append("目录")
            if st['content']:
                caps.append("正文")
            if st['paginate']:
                caps.append("分页")
            ok = bool(st['domain'])
            del_btn = ft.IconButton(
                icon=ft.Icons.DELETE_OUTLINE, icon_size=16,
                width=32, height=32,
                tooltip=f"移入回收站 {st['file']}",
                on_click=lambda e, f=st['file']: self._on_delete_adapter(f),
                style=ft.ButtonStyle(
                    padding=6, shape=ft.RoundedRectangleBorder(radius=6),
                    bgcolor=ft.Colors.ERROR_CONTAINER,
                    color=ft.Colors.ON_ERROR_CONTAINER))

            # 批 3(4) 对齐设计稿: 能力徽章 = 独立小 pill (设计稿 .badge 规格:
            # 高 20 · 胶囊 · 11px/500 · warning 浅底深字)
            能力徽章 = [ft.Container(
                content=ft.Text(cap, size=SIZE_TINY, weight=WEIGHT_SUBTITLE,
                                color=取色('status-warning'), font_family=FONT_STACK),
                padding=ft.Padding.symmetric(horizontal=8, vertical=0),
                height=20, border_radius=999,
                alignment=ft.Alignment(0, 0),
                bgcolor=取色('status-warning-bg')) for cap in caps]

            self._adapter_view.controls.append(ft.Container(
                content=ft.Row([
                    _色图标(ft.Icons.TERMINAL if ok else ft.Icons.ERROR_OUTLINE,
                            'status-success' if ok else 'status-error',
                            size=14),
                    # 设计稿: 文件名(加粗) 与 域名(小字灰色) 两行
                    ft.Column([
                        _色文本(st['file'],
                                'status-success' if ok else 'status-error',
                                size=SIZE_SMALL, weight=WEIGHT_SUBTITLE,
                                font_family=FONT_STACK, max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS),
                        ft.Text(st['domain'] or (st['error'] or '—'),
                                size=SIZE_TINY, color=ft.Colors.ON_SURFACE_VARIANT,
                                font_family=FONT_STACK),
                    ], spacing=1, tight=True),
                    ft.Container(expand=True),
                    *能力徽章,
                    del_btn,
                ], spacing=8),
                padding=ft.Padding.symmetric(horizontal=8, vertical=5),
                border_radius=6,
                bgcolor=ft.Colors.SURFACE,
            ))

    def _on_new_adapter_click(self, e):
        """新建适配器: 弹窗输入域名, 生成模板 .py"""
        if self.page is None:
            return
        domain_field = ft.TextField(label="域名 (如 example.com)", dense=True, width=280,
                                    text_style=ft.TextStyle(size=SIZE_BODY,
                                                            font_family=FONT_STACK,
                                                            color=ft.Colors.ON_SURFACE))
        dialog = ft.AlertDialog(
            modal=True,
            # G-H1 (GUI 专项审查): 打包 EXE 中 dialog 文字缺显式 color 会渲染成不可见
            title=ft.Text("新建适配器模板", color=ft.Colors.ON_SURFACE,
                          font_family=FONT_STACK),
            content=ft.Column([domain_field], spacing=6, tight=True, width=320),
            actions=[
                ft.TextButton("取消",
                              on_click=lambda _: close_dialog(self.page, dialog)),
                ft.TextButton("生成",
                              on_click=lambda _: self._do_create_adapter(dialog, domain_field)),
            ],
        )
        open_dialog(self.page, dialog)

    def _do_create_adapter(self, dialog, field):
        """生成适配器模板文件 (按域名命名)"""
        if self.page is not None:
            try:
                close_dialog(self.page, dialog)
            except Exception as _e:
                _dbg("站点管理", f'裸 except 吞异常: {type(_e).__name__}: {_e}')
        domain = (field.value or '').strip().lower()
        if not domain:
            self._adapter_info.value = "域名不能为空"
            self._page_update()
            return
        fname = re.sub(r'[^\w.-]', '_', domain) + '.py'
        adapter_dir = os.path.join(self._取基目录(), "站点适配")
        try:
            os.makedirs(adapter_dir, exist_ok=True)
            # pathlib 锚定适配器目录, 防路径穿越 (domain 已清洗, 双保险)
            path = Path(adapter_dir).resolve() / fname
            if not str(path).startswith(str(Path(adapter_dir).resolve())):
                raise ValueError("路径越界")
            if path.exists():
                self._adapter_info.value = f"已存在: {fname}"
                self._page_update()
                return
            logname = domain.replace('.', '_')
            path.write_text(
                _ADAPTER_TEMPLATE.format(domain=domain, logname=logname),
                encoding='utf-8')
            self._adapter_info.value = f"已生成 {fname} (请编辑函数, 点“刷新”生效)"
            _log("站点管理", f"新建适配器: {path}")
        except Exception as ex:
            self._adapter_info.value = f"生成失败: {ex}"
        self._render_adapters(force=True)
        self._page_update()

    def _on_open_adapter_dir(self, e):
        """打开 站点适配/ 文件夹 (Windows 资源管理器)"""
        adapter_dir = os.path.join(self._取基目录(), "站点适配")
        try:
            os.makedirs(adapter_dir, exist_ok=True)
            os.startfile(adapter_dir)
        except Exception as ex:
            self._info_text.value = f"打开目录失败: {ex}"
            self._page_update()

    def _on_refresh_adapters(self, e):
        """重新加载插件 (清缓存 + 重扫目录)"""
        try:
            from sites_config import reload_adapters, reload_runtime_config
            reload_adapters()
            reload_runtime_config()   # H7: 同步重放 站点配置.json (启用/禁用立即生效)
            self._adapter_info.value = "插件已刷新"
        except Exception as ex:
            self._adapter_info.value = f"刷新失败: {ex}"
        self._render_adapters(force=True)
        self._page_update()

    def _on_delete_adapter(self, fname: str):
        """删除适配器文件 (带确认弹窗; 无页面上下文时直接执行)"""
        if self.page is None:
            self._do_delete_adapter(fname)
            return
        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("删除适配器", color=ft.Colors.ON_SURFACE,
                          font_family=FONT_STACK),
            content=ft.Text(
                f"确定将适配器 {fname} 移入回收站吗？\n\n"
                "文件将移至 站点适配/_回收站/，可随时手动恢复。",
                size=SIZE_SMALL, font_family=FONT_STACK,
                color=ft.Colors.ON_SURFACE),
            actions=[
                ft.TextButton("取消",
                              on_click=lambda _: close_dialog(self.page, dialog)),
                ft.TextButton("移入回收站",
                              on_click=lambda _: self._confirm_delete_adapter(dialog, fname)),
            ],
        )
        open_dialog(self.page, dialog)

    def _confirm_delete_adapter(self, dialog, fname: str):
        try:
            close_dialog(self.page, dialog)
        except Exception as _e:
            _dbg("站点管理", f'关闭适配器删除弹窗失败: {type(_e).__name__}: {_e}')
        self._do_delete_adapter(fname)

    def _do_delete_adapter(self, fname: str):
        """将适配器移入 站点适配/_回收站/（不直接永久删除）"""
        adapter_dir = os.path.join(self._取基目录(), "站点适配")
        path = os.path.join(adapter_dir, fname)
        try:
            if os.path.exists(path):
                trash_dir = os.path.join(adapter_dir, "_回收站")
                os.makedirs(trash_dir, exist_ok=True)
                stamp = time.strftime("%Y%m%d-%H%M%S")
                dst_name = f"{fname}.{stamp}"
                dst = os.path.join(trash_dir, dst_name)
                seq = 1
                while os.path.exists(dst):
                    dst_name = f"{fname}.{stamp}.{seq}"
                    dst = os.path.join(trash_dir, dst_name)
                    seq += 1
                shutil.move(path, dst)
                self._adapter_info.value = f"已移至回收站: _回收站/{dst_name}"
                _log("站点管理", f"适配器已移至回收站: {path} -> {dst}")
            else:
                self._adapter_info.value = f"文件不存在: {fname}"
        except Exception as ex:
            self._adapter_info.value = f"移入回收站失败: {ex}"
        self._render_adapters(force=True)
        self._page_update()
