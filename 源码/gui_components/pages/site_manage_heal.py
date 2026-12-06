# -*- coding: utf-8 -*-
"""站点管理页 · 自愈建议与广告词候选审核区组件 (_HealAndAdwordMixin)。"""
import os
import threading
import flet as ft

from ..ui_theme import make_card, tonal_btn
from ..ui_fluent import (FONT_STACK, SIZE_SUBTITLE, SIZE_SMALL, SIZE_TINY,
                          WEIGHT_TITLE, WEIGHT_SUBTITLE, WEIGHT_BODY)
from ..ui_tokens import 取色
from .. import states
from .site_manage_helpers import _色文本, _色图标, _登记按钮底


class _HealAndAdwordMixin:
    """选择器自愈建议审核 + 广告词自学习候选审核。"""

    def _build_heal_card(self) -> ft.Control:
        """自愈建议审核卡: 选择器自愈建议 + 广告词自学习候选, 一键采纳/忽略。

        两个数据源 (同卡片两个区, 共用刷新): 选择器自愈 (站点改版容器) 与
        广告词自学习 (C6/P2, 高频删除行) —— 都是"机器产建议, 人工拍板"
        (方案 A), 合并一卡少占一处版面。
        """
        self._heal_view = ft.ListView(spacing=4, scroll=ft.ScrollMode.ALWAYS)
        self._heal_info = ft.Text("", size=SIZE_TINY,
                                  color=ft.Colors.ON_SURFACE_VARIANT,
                                  font_family=FONT_STACK)
        self._adword_view = ft.ListView(spacing=4, scroll=ft.ScrollMode.ALWAYS)
        self._adword_info = ft.Text("", size=SIZE_TINY,
                                    color=ft.Colors.ON_SURFACE_VARIANT,
                                    font_family=FONT_STACK)
        refresh_btn = tonal_btn("刷新", icon=ft.Icons.REFRESH,
                                on_click=lambda e: self._dispatch(self._render_heal_suggestions))
        card = make_card(
            ft.Column([
                ft.Row([
                    _色图标(ft.Icons.AUTO_FIX_HIGH, 'accent-fg', size=18),
                    ft.Text("自愈建议审核 (机器产建议 · 人工拍板)", size=SIZE_SUBTITLE,
                            weight=WEIGHT_TITLE, font_family=FONT_STACK),
                ], spacing=6),
                ft.Row([refresh_btn], spacing=6),
                self._heal_info,
                ft.Container(self._heal_view, height=150),
                # ---- 广告词自学习候选 (C6/P2) ----
                ft.Row([
                    _色图标(ft.Icons.CLEANING_SERVICES_OUTLINED, 'accent-fg', size=14),
                    ft.Text("广告词候选 (高频删除行, 采纳后并入该站广告规则)",
                            size=SIZE_TINY, weight=WEIGHT_SUBTITLE,
                            font_family=FONT_STACK),
                ], spacing=6),
                self._adword_info,
                ft.Container(self._adword_view, height=110),
            ], spacing=8),
            padding=10,
        )
        self._heal_card = card
        self._render_heal_suggestions()
        return card

    def _heal_文件签名(self):
        """(mtime, size) 轻量签名: refresh 每秒调用, 未变则不读文件。

        C6/P2: 两个数据源 (选择器建议 + 广告词候选) 的签名合并 —— 任一变化
        都触发整体重绘 (两个区一起刷新, 逻辑简单优先)。
        """
        签名 = []
        try:
            import 选择器自愈 as _heal
            st = os.stat(_heal._建议文件())
            签名.append(('sel', round(st.st_mtime, 3), st.st_size))
        except OSError:
            签名.append(('sel', None))
        try:
            import 广告词自学习 as _ad
            st = os.stat(_ad._待审文件())
            签名.append(('ad', round(st.st_mtime, 3), st.st_size))
        except OSError:
            签名.append(('ad', None))
        return tuple(签名)

    def _render_heal_suggestions(self):
        """重建建议列表 (签名比对跳过无变化重建; 采纳/忽略后由回调强制刷新)。"""
        if self._heal_view is None:
            return
        sig = self._heal_文件签名()
        # 控件为空必绘 (首绘占位说明); 已绘过且签名未变才跳过 —— refresh 每秒调用
        if sig == self._heal_sig and not self._heal_busy and self._heal_view.controls:
            return
        self._heal_sig = sig
        items = []
        try:
            import 选择器自愈 as _heal
            items = _heal.列出待审()
        except Exception as ex:
            self._heal_info.value = f"读取建议失败: {ex}"
            self._heal_view.controls.clear()
            return
        self._heal_view.controls.clear()
        if not items:
            # 批 4: 手写单行 → 统一空态 (填满=False: _heal_view 高度无界)。
            # 说明保留原文案里的"什么时候会出现", 这是用户最需要的信息。
            self._heal_view.controls.append(states.空态(
                图标=ft.Icons.HEALING_OUTLINED, 标题='暂无待审建议',
                说明='抓取中站点选择器失效时, 会自动发现新容器并在这里列出。',
                填满=False))
            self._render_adword_suggestions()
            return
        for sug in items:
            domain = sug.get('域名', '—')
            busy = domain in self._heal_busy
            # 加密变更线索: 无配置可改, 不给采纳按钮 (处理=改解密链/写适配器, 完事点忽略)
            if sug.get('类型') == '加密变更':
                fns = '、'.join(sug.get('新增加密函数') or [])
                self._heal_view.controls.append(ft.Container(
                    content=ft.Row([
                        # 2026-10-04 修正: Flet 无 ENCRYPTION_OUTLINED, 真名是
                        # ENHANCED_ENCRYPTION_OUTLINED (写错的图标名会静默渲染成空白)
                        _色图标(ft.Icons.ENHANCED_ENCRYPTION_OUTLINED, 'status-warning',
                                size=14),
                        _色文本(domain, 'status-success', size=SIZE_SMALL,
                                weight=WEIGHT_SUBTITLE, font_family=FONT_STACK),
                        _色文本(f"未识别的加密调用: {fns}", 'status-warning',
                                size=SIZE_TINY, font_family=FONT_STACK,
                                expand=True, max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS),
                        ft.IconButton(
                            icon=ft.Icons.CLOSE, icon_size=16,
                            width=32, height=32,
                            tooltip="已处理/忽略该线索 (配置不动)",
                            disabled=busy,
                            on_click=lambda e, dm=domain: self._on_heal_reject(dm),
                            style=ft.ButtonStyle(
                                padding=6, shape=ft.RoundedRectangleBorder(radius=6),
                                bgcolor=ft.Colors.SURFACE_CONTAINER_HIGH,
                                color=ft.Colors.ON_SURFACE)),
                    ], spacing=6),
                    padding=ft.Padding.symmetric(horizontal=6, vertical=3),
                    border_radius=6, bgcolor=ft.Colors.SURFACE_CONTAINER_LOW))
                continue
            adopt_btn = ft.IconButton(
                icon=ft.Icons.CHECK, icon_size=16,
                width=32, height=32,
                tooltip=f"采纳并并入 {domain} 的选择器",
                disabled=busy,
                on_click=lambda e, dm=domain: self._on_heal_adopt(dm),
                style=ft.ButtonStyle(
                    padding=6, shape=ft.RoundedRectangleBorder(radius=6),
                    bgcolor=取色('status-success'), color=ft.Colors.WHITE))
            # Phase 3: 底色是构建期取色, 需登记重刷 (否则切夜间仍是日间绿)
            _登记按钮底(adopt_btn, 'status-success')
            reject_btn = ft.IconButton(
                icon=ft.Icons.CLOSE, icon_size=16,
                width=32, height=32,
                tooltip=f"忽略 {domain} 的建议 (不并入配置)",
                disabled=busy,
                on_click=lambda e, dm=domain: self._on_heal_reject(dm),
                style=ft.ButtonStyle(
                    padding=6, shape=ft.RoundedRectangleBorder(radius=6),
                    bgcolor=ft.Colors.SURFACE_CONTAINER_HIGH,
                    color=ft.Colors.ON_SURFACE))
            conf = float(sug.get('置信度', 0) or 0)
            # Phase 3: 传令牌键而非色值 —— 文本构建时取色并登记重刷
            conf_键 = ('status-success' if conf >= 0.85 else
                       'status-warning' if conf >= 0.7 else 'status-error')
            self._heal_view.controls.append(ft.Container(
                content=ft.Row([
                    _色文本(domain, 'status-success', size=SIZE_SMALL,
                            weight=WEIGHT_SUBTITLE, font_family=FONT_STACK,
                            max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    ft.Text(f"{sug.get('建议选择器', '—')} (中文{sug.get('容器中文数', '?')}"
                            f"/{sug.get('段落数', '?')}段)", size=SIZE_TINY,
                            color=ft.Colors.ON_SURFACE_VARIANT,
                            font_family=FONT_STACK,
                            max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                    _色文本(f"{conf:.2f}", conf_键, size=SIZE_TINY,
                            weight=WEIGHT_BODY, font_family=FONT_STACK),
                    ft.Container(expand=True),
                    adopt_btn, reject_btn,
                ], spacing=6),
                padding=ft.Padding.symmetric(horizontal=6, vertical=3),
                border_radius=6,
                bgcolor=ft.Colors.SURFACE_CONTAINER_LOW,
            ))

        self._render_adword_suggestions()

    def _render_adword_suggestions(self):
        """重建广告词候选列表 (与选择器建议同卡片, 同刷新节奏)。

        数据源: 广告词自学习.待审词条(域) —— 每域一组, 组内每词一行
        (词/次数/类别), 行末 采纳(并入 ad_rules)/忽略(仅移除候选)。
        """
        if self._adword_view is None:
            return
        self._adword_view.controls.clear()
        try:
            import 广告词自学习 as _ad
            全部 = _ad.列出待审广告词() or {}
        except Exception as ex:
            self._adword_info.value = f"读取广告词候选失败: {ex}"
            return
        if not 全部:
            self._adword_info.value = ""
            self._adword_view.controls.append(states.空态(
                图标=ft.Icons.CLEANING_SERVICES_OUTLINED, 标题='暂无广告词候选',
                说明='抓取中同一站点的高频删除行会在这里累计, 人工采纳后并入该站广告规则。',
                填满=False))
            return
        总词数 = 0
        for domain in sorted(全部):
            词条 = _ad.待审词条(domain)
            if not 词条:
                continue
            总词数 += len(词条)
            self._adword_view.controls.append(ft.Container(
                content=ft.Row([
                    _色文本(domain, 'status-success', size=SIZE_TINY,
                            weight=WEIGHT_SUBTITLE, font_family=FONT_STACK),
                    _色文本(f"{len(词条)} 个候选", 'text-tertiary',
                            size=SIZE_TINY, font_family=FONT_STACK),
                ], spacing=6),
                padding=ft.Padding.only(left=6, top=4),
            ))
            for 条 in 词条:
                词 = 条.get('词', '')
                忙 = (domain, 词) in self._adword_busy
                采纳钮 = ft.IconButton(
                    icon=ft.Icons.CHECK, icon_size=16,
                    width=32, height=32,
                    tooltip=f"把 {词!r} 并入 {domain} 的广告规则 (热重载生效)",
                    disabled=忙,
                    on_click=lambda e, dm=domain, w=词: self._on_adword_adopt(dm, w),
                    style=ft.ButtonStyle(
                        padding=6, shape=ft.RoundedRectangleBorder(radius=6),
                        bgcolor=取色('status-success'), color=ft.Colors.WHITE))
                _登记按钮底(采纳钮, 'status-success')
                忽略钮 = ft.IconButton(
                    icon=ft.Icons.CLOSE, icon_size=16,
                    width=32, height=32,
                    tooltip=f"忽略候选 {词!r} (配置不动)",
                    disabled=忙,
                    on_click=lambda e, dm=domain, w=词: self._on_adword_reject(dm, w),
                    style=ft.ButtonStyle(
                        padding=6, shape=ft.RoundedRectangleBorder(radius=6),
                        bgcolor=ft.Colors.SURFACE_CONTAINER_HIGH,
                        color=ft.Colors.ON_SURFACE))
                self._adword_view.controls.append(ft.Container(
                    content=ft.Row([
                        ft.Text(f"「{词}」", size=SIZE_TINY,
                                color=ft.Colors.ON_SURFACE,
                                font_family=FONT_STACK, expand=True,
                                max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                        _色文本(f"×{条.get('次数', 0)}", 'status-warning',
                                size=SIZE_TINY, font_family=FONT_STACK),
                        _色文本(str(条.get('类别', '')), 'text-tertiary',
                                size=SIZE_TINY, font_family=FONT_STACK),
                        采纳钮, 忽略钮,
                    ], spacing=6),
                    padding=ft.Padding.symmetric(horizontal=6, vertical=2),
                    border_radius=6, bgcolor=ft.Colors.SURFACE_CONTAINER_LOW,
                ))
        self._adword_info.value = f"共 {len(全部)} 域 {总词数} 个候选 (采纳后才生效)"

    def _on_adword_adopt(self, domain: str, 词: str):
        """采纳广告词候选: 并入该域 ad_rules.关键词 + 热重载 (核心在 广告词自学习)"""
        键 = (domain, 词)
        if 键 in self._adword_busy:
            return
        self._adword_busy.add(键)

        def _do():
            try:
                import 广告词自学习 as _ad
                ok, msg = _ad.采纳广告词(domain, 词)
            except Exception as ex:
                ok, msg = False, f"采纳异常: {ex}"

            def _done():
                self._adword_busy.discard(键)
                self._heal_sig = None   # 强制重绘 (采纳会改待审文件与配置)
                self._adword_info.value = ("✔ " if ok else "✘ ") + msg
                if ok:
                    # 配置已变: 重读并重建站点表格 (ad_rules 改动立即可见)
                    self.configs = self._load_configs()
                    self._refresh_table()
                self._render_adword_suggestions()
            self._dispatch(_done)
        threading.Thread(target=_do, name=f'adword-adopt-{domain}', daemon=True).start()

    def _on_adword_reject(self, domain: str, 词: str):
        """忽略广告词候选: 仅移除候选条目, 配置零触碰"""
        键 = (domain, 词)
        if 键 in self._adword_busy:
            return
        self._adword_busy.add(键)

        def _do():
            try:
                import 广告词自学习 as _ad
                ok, msg = _ad.拒绝广告词(domain, 词)
            except Exception as ex:
                ok, msg = False, f"忽略异常: {ex}"

            def _done():
                self._adword_busy.discard(键)
                self._heal_sig = None
                self._adword_info.value = ("✔ " if ok else "✘ ") + msg
                self._render_adword_suggestions()
            self._dispatch(_done)
        threading.Thread(target=_do, name=f'adword-reject-{domain}', daemon=True).start()

    def _on_heal_adopt(self, domain: str):
        """采纳建议: 前插进该域 content_selectors 并热重载 (核心逻辑在 选择器自愈.采纳建议)"""
        if domain in self._heal_busy:
            return
        self._heal_busy.add(domain)

        def _do():
            try:
                import 选择器自愈 as _heal
                ok, msg = _heal.采纳建议(domain)
            except Exception as ex:
                ok, msg = False, f"采纳异常: {ex}"

            def _done():
                self._heal_busy.discard(domain)
                self._heal_sig = None   # 强制重绘 (采纳会改建议文件)
                self._heal_info.value = ("✔ " if ok else "✘ ") + msg
                if ok:
                    # 配置已变: 重读并重建站点表格, 用户立即可见新选择器
                    self.configs = self._load_configs()
                    self._refresh_table()
                self._render_heal_suggestions()
            self._dispatch(_done)
        threading.Thread(target=_do, name=f'heal-adopt-{domain}', daemon=True).start()

    def _on_heal_reject(self, domain: str):
        """忽略建议: 仅移除建议条目, 配置零触碰"""
        if domain in self._heal_busy:
            return
        self._heal_busy.add(domain)

        def _do():
            try:
                import 选择器自愈 as _heal
                ok, msg = _heal.拒绝建议(domain)
            except Exception as ex:
                ok, msg = False, f"忽略异常: {ex}"

            def _done():
                self._heal_busy.discard(domain)
                self._heal_sig = None
                self._heal_info.value = ("✔ " if ok else "✘ ") + msg
                self._render_heal_suggestions()
            self._dispatch(_done)
        threading.Thread(target=_do, name=f'heal-reject-{domain}', daemon=True).start()
