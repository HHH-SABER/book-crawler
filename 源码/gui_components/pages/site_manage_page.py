# -*- coding: utf-8 -*-
"""站点管理页：站点表格 (域名/模式/状态/启用) + 工具栏 + 底部编辑卡

- 状态列 = 健康度(爬取历史成功率) · 最近命中反爬 · 探测结果
- 启用开关写入 站点配置.json 的 enabled 字段 (sites_config 运行时加载过滤)
- 测试连接放后台线程 (site_probe), 结果回填表格
- 编辑卡在底部 (表格为主角, 编辑是次级动作)
"""
import flet as ft
import json
import os
import sys
import threading
import time

_HERE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from ..ui_theme import make_card, filled_btn, tonal_btn, text_btn, page_header
from ..ui_fluent import (open_dialog, close_dialog,
                          FONT_STACK, SIZE_SMALL, SIZE_TINY, SIZE_BODY,
                          WEIGHT_SUBTITLE, WEIGHT_BODY)
# Phase 3 (2026-10-04) 页面令牌化: 颜色一律走 取色(令牌键) **并登记重刷**。
from ..ui_tokens import 取色, 登记重刷
from . import history_data
from .. import states
from .site_manage_helpers import (  # noqa: F401  向后兼容导出
    _log, _dbg, _色文本, _色图标, _登记色, _登记按钮底,
    _is_jsonable, _json_clean, _fmt_num, _parse_speed_fields, _ADAPTER_TEMPLATE,
)
from .site_manage_adapters import _AdapterSectionMixin
from .site_manage_heal import _HealAndAdwordMixin
from .site_manage_io import _SiteImportExportMixin

try:
    from _path_utils import resolve_data_file, get_app_base_dir
except Exception:
    def resolve_data_file(filename, **kw):
        return os.path.join(_HERE, filename)

    def get_app_base_dir():
        return _HERE


class SiteManagePage(_AdapterSectionMixin, _HealAndAdwordMixin, _SiteImportExportMixin):
    """站点管理独立页"""

    def _取基目录(self):
        return get_app_base_dir()

    def __init__(self):
        self.page = None
        self.config_file = resolve_data_file("站点配置.json",
                                             copy_default_from_resource_if_missing=True)
        self.configs = []
        self.selected_index = -1
        # 探测结果缓存 {域名: probe dict}
        self._probe_results = {}
        self._probing = set()
        # Phase 3 UX 改进: 「全部测试」批量进度 (仅 UI 反馈, 不改探测逻辑)
        #   _probe_batch = {'total','done','ok','fail'} 运行中; 结束置 None
        self._probe_batch = None
        self._probe_all_btn = None
        # P2-4: 近24h 风控事件聚合缓存 (懒加载, _refresh 时失效)
        self._risk_summary_cache = None
        # UI 引用
        self._table_view = None
        self._edit_card = None
        self._info_text = None
        # 适配器插件区 UI
        self._adapter_view = None
        self._adapter_info = None
        self._adapter_card = None
        self._adapter_sig = None
        # 自愈建议审核区 UI (批3 PoC-C)
        self._heal_view = None
        self._heal_info = None
        self._heal_card = None
        self._heal_sig = None
        self._heal_busy = set()   # 采纳/处理中的域名 (防双击重复并入)
        # 广告词自学习候选区 UI (C6/P2)
        self._adword_view = None
        self._adword_info = None
        self._adword_busy = set()   # 处理中的 (域名, 词) (防双击)
        # 编辑表单字段
        self._domain_field = None
        self._pattern_field = None
        self._chapter_regex_field = None
        self._selectors_field = None
        self._anti_field = None
        self._delay_field = None     # 站点级抓取延时(秒), 空=速度自适应
        self._threads_field = None   # 站点级并发线程数, 空=速度自适应
        self._save_btn = None
        self.file_picker = None  # Flet 0.86 FilePicker 是 Service, 页面构建时实例化

    # ------------------------------------------------------------- 配置读写
    def _重试读取配置(self, e=None):
        """错误态「重试」: 重新读站点配置并重绘表格 (批 4)"""
        try:
            self.configs = self._load_configs()
            self._refresh_table()
            if self.page is not None and self._table_view is not None:
                self._table_view.update()
        except Exception as _e:
            _dbg("站点管理", f'重试读取配置失败: {type(_e).__name__}: {_e}')

    def _load_configs(self) -> list:
        """加载配置: JSON 优先, 回退内置 SITE_PATTERNS"""
        self._配置读取失败 = ''
        if os.path.exists(self.config_file):
            try:
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception as _e:
                # 批 4: 解析失败不能只留痕就静默回落到内置表 —— 用户的站点配置坏了,
                # 界面却若无其事地显示内置表, 用户会以为自己的配置被程序清掉了。
                _dbg("站点管理", f'站点配置解析失败: {type(_e).__name__}: {_e}')
                self._配置读取失败 = f'站点配置.json 解析失败: {type(_e).__name__}: {_e}'
        try:
            sys.path.insert(0, _HERE)
            from sites_config import SITE_PATTERNS
            return [dict(p) for p in SITE_PATTERNS]
        except Exception as _e:
            # 批 4 (2026-10-07): 旧实现 `except Exception: return []` **连留痕都没有**
            # (测试/test_no_silent_except.py 只抓 body 纯 pass 的, 故长期漏网)
            # → 表格显示"暂无站点配置", 与"用户真的没配过"完全不可区分。
            _dbg("站点管理", f'内置站点表也不可用: {type(_e).__name__}: {_e}')
            self._配置读取失败 = f'内置站点表不可用: {type(_e).__name__}: {_e}'
            return []

    def _save_configs(self) -> bool:
        """保存配置到 JSON (先过滤不可序列化的内置函数字段)。

        G-M4 (GUI 专项审查): tmp + os.replace 原子写 —— 旧实现 write_text 直写,
        写盘中断会留下残缺 JSON, 下次启动解析失败静默回退内置配置,
        用户全部自定义站点丢失且无提示。"""
        try:
            from pathlib import Path
            cleaned = _json_clean(self.configs)
            p = Path(self.config_file)
            tmp = p.with_name(p.name + f'.tmp.{os.getpid()}')
            tmp.write_text(
                json.dumps(cleaned, ensure_ascii=False, indent=2),
                encoding='utf-8')
            os.replace(tmp, p)
            # H7: 强制重放运行时合并, 使启用/禁用与新增立即在当前进程生效
            # (旧实现 _RUNTIME_APPLIED 一次性置位, 改动须重启程序才生效)
            from sites_config import reload_runtime_config
            reload_runtime_config()
            return True
        except Exception as e:
            _log("站点管理", f"保存配置失败: {e}")
            return False

    # ------------------------------------------------------------------ UI
    def build(self) -> ft.Control:
        """构建站点管理页"""
        self.configs = self._load_configs()
        # Flet 0.86: FilePicker 是 Service (非 Control), 页面上下文中实例化即可,
        # 不能 overlay.append (会报 "Unknown control: FilePicker"), 通过 await pick_files 调用
        self.file_picker = ft.FilePicker()

        # 工具栏
        add_btn = filled_btn("新增站点", icon=ft.Icons.ADD,
                             on_click=self._on_add_click)
        probe_all_btn = tonal_btn("全部测试", icon=ft.Icons.NETWORK_CHECK,
                                  on_click=self._on_probe_all_click,
                                  tooltip="探测全部站点连接状态")
        self._probe_all_btn = probe_all_btn   # Phase 3 UX: 批量进度改它的文案/禁用态
        import_btn = tonal_btn("导入", icon=ft.Icons.UPLOAD_FILE,
                               on_click=self._on_import_click,
                               tooltip="从 JSON 文件导入站点配置")
        export_btn = tonal_btn("导出", icon=ft.Icons.DOWNLOAD,
                               on_click=self._on_export_click,
                               tooltip="导出全部站点配置为 JSON")
        self._info_text = ft.Text("", size=SIZE_SMALL, weight=WEIGHT_BODY,
                                  color=ft.Colors.ON_SURFACE_VARIANT,
                                  font_family=FONT_STACK)

        # Fluent 页面大标题 (设计稿: 标题+副标题在页头)
        header = page_header("站点管理", "管理小说站点配置、健康度监控与适配器扩展")

        # 批 3(4): 统计文案右置同一行 (设计稿: 按钮居左 · "共 N 个站点 · M 个启用"居右)
        toolbar = make_card(
            ft.Row([
                ft.Row([add_btn, probe_all_btn, import_btn, export_btn],
                       spacing=6, wrap=True),
                ft.Container(expand=True),
                self._info_text,
            ], spacing=6),
            padding=10,
        )

        # 站点适配插件卡 (免重新打包扩展新站)
        adapter_card = self._build_adapter_card()

        # 自愈建议审核卡 (批3 PoC-C: 选择器失效时自动产出的建议, 一键采纳/忽略)
        heal_card = self._build_heal_card()

        # 站点表格 (4 主列 + 操作列) — 整页可滚后表格用有界高度:
        # scroll 的 Column 不能有 expand 子级 (Flutter 纵向无界高度会报 unbounded)
        self._table_view = ft.ListView(spacing=3, auto_scroll=True,
                                       scroll=ft.ScrollMode.ALWAYS)
        table_card = make_card(
            ft.Container(content=self._table_view, height=420),
            padding=6,
        )

        # 底部编辑卡 (默认隐藏, 点编辑图标展开)
        self._build_edit_card()

        self._refresh_table()
        banner = self._build_alarm_banner()
        # 页面级滚动 (2026-09-29): 各卡片固有高度总和超过窗口高度时,
        # 之前无滚动出口 → 表格被挤扁、自愈卡被裁底; 2026-10-03 改 ALWAYS 常显滚动条
        return ft.Column([header, banner, toolbar, adapter_card, table_card,
                          heal_card, self._edit_card],
                         expand=True, spacing=10,
                         scroll=ft.ScrollMode.ALWAYS,
                         horizontal_alignment=ft.CrossAxisAlignment.STRETCH)

    def _build_alarm_banner(self):
        """P1-3: 顶部风控告警横幅 (24h 高反爬命中 + 改版漂移告警), 无告警时空。

        数据源: 风控事件 JSONL (content_issue=漂移检测告警; anti 聚合=高命中域)。
        """
        lines = []
        try:
            import 风控事件 as _ev
            # 1) 漂移/改版告警 (content_issue 事件最近 3 条)
            import os, json, time as _t
            try:
                from _path_utils import get_state_root as _状态根
            except Exception:
                _状态根 = get_app_base_dir
            d = os.path.join(_状态根(), "数据")
            files = sorted([os.path.join(d, f) for f in os.listdir(d)
                            if f.startswith("风控事件-")]) if os.path.isdir(d) else []
            cutoff = _t.time() - 24 * 3600
            hits = []
            for fp in files[-2:]:
                try:
                    with open(fp, encoding="utf-8") as fh:
                        for ln in fh:
                            ln = ln.strip()
                            if 'content_issue' not in ln:
                                continue
                            rec = json.loads(ln)
                            try:
                                ts = _t.mktime(_t.strptime(rec.get("t", ""), "%Y-%m-%d %H:%M:%S"))
                            except Exception:
                                continue
                            if ts >= cutoff:
                                hits.append(rec.get("告警") or rec.get("域名", ""))
                except Exception:
                    continue
            for h in hits[-3:]:
                if h and h not in lines:
                    lines.append(h[:90])
            # 2) 24h 高反爬命中域 (rate_limit/blocked 或 >=3 次)
            agg = _ev.summary_by_domain(24)
            for dom, s in sorted(agg.items()):
                anti = s.get("anti", {})
                if anti.get("blocked", 0) or anti.get("rate_limit", 0) or sum(anti.values()) >= 3:
                    top = max(anti, key=anti.get)
                    lines.append(f"风控 {dom}: {top}×{anti[top]}")
        except Exception:
            return ft.Container()
        if not lines:
            return ft.Container()
        return ft.Container(
            content=ft.Column([_色文本("⚠ " + ln, 'status-error', size=SIZE_TINY,
                                       font_family=FONT_STACK)
                               for ln in lines[:5]],
                              spacing=3),
            bgcolor=ft.Colors.ERROR_CONTAINER, border_radius=8, padding=8, margin=0,
        )

    def _build_edit_card(self):
        """底部编辑卡 (新增/编辑共用)"""
        self._domain_field = ft.TextField(
            label="域名", width=240, dense=True,
            text_style=ft.TextStyle(size=SIZE_BODY, font_family=FONT_STACK))
        self._pattern_field = ft.Dropdown(
            label="解析模式", width=240, dense=True,
            text_style=ft.TextStyle(size=SIZE_BODY, font_family=FONT_STACK),
            options=[
                ft.dropdown.Option("qsbs_bb", "qsbs_bb (Base64加密)"),
                ft.dropdown.Option("ajax_two_step", "ajax_two_step (动态加载)"),
                ft.dropdown.Option("html_selector", "html_selector (选择器)"),
                ft.dropdown.Option("selenium", "selenium (浏览器渲染)"),
                ft.dropdown.Option("str_decode_bb", "str_decode_bb (Base64解码)"),
            ])
        self._chapter_regex_field = ft.TextField(
            label="章节URL正则", width=340, dense=True,
            text_style=ft.TextStyle(size=SIZE_BODY, font_family=FONT_STACK))
        self._selectors_field = ft.TextField(
            label="正文选择器 (逗号分隔)", width=340, dense=True,
            text_style=ft.TextStyle(size=SIZE_BODY, font_family=FONT_STACK))
        self._anti_field = ft.TextField(
            label="反爬类型 (auto=自动识别)", width=200, dense=True,
            text_style=ft.TextStyle(size=SIZE_BODY, font_family=FONT_STACK))
        # P2: 站点级速度配置 (空=由速度自适应自动选档)
        self._delay_field = ft.TextField(
            label="抓取延时(秒)", width=120, dense=True,
            tooltip="章节间固定间隔秒数; 留空 = 速度自适应自动调节",
            text_style=ft.TextStyle(size=SIZE_BODY, font_family=FONT_STACK))
        self._threads_field = ft.TextField(
            label="并发线程", width=110, dense=True,
            tooltip="并发抓取线程数(1=串行); 留空 = 速度自适应自动选档",
            text_style=ft.TextStyle(size=SIZE_BODY, font_family=FONT_STACK))

        self._save_btn = filled_btn("保存", icon=ft.Icons.SAVE,
                                    on_click=self._on_save_edit)
        cancel_btn = text_btn("取消", on_click=lambda e: self._hide_edit())

        self._edit_card = make_card(
            ft.Column([
                ft.Row([
                    _色图标(ft.Icons.EDIT_OUTLINED, 'accent-fg', size=16),
                    ft.Text("站点编辑", size=SIZE_BODY, weight=WEIGHT_SUBTITLE,
                            font_family=FONT_STACK),
                ], spacing=6),
                ft.Row([self._domain_field, self._pattern_field,
                        self._anti_field], wrap=True, spacing=6),
                ft.Row([self._chapter_regex_field, self._selectors_field],
                       wrap=True, spacing=6),
                ft.Row([self._delay_field, self._threads_field,
                        ft.Text("留空 = 速度自适应自动调节", size=SIZE_TINY,
                                color=ft.Colors.ON_SURFACE_VARIANT,
                                font_family=FONT_STACK)], wrap=True, spacing=6),
                ft.Row([self._save_btn, cancel_btn], spacing=6),
            ], spacing=8),
            padding=10, visible=False,
        )

    def _page_update(self):
        if self.page is not None:
            try:
                self.page.update()
            except Exception as _e:
                _dbg("站点管理", f'裸 except 吞异常: {type(_e).__name__}: {_e}')

    # ------------------------------------------------------------ 表格渲染
    def _health_of(self, cfg: dict) -> str:
        """站点健康度: 爬取历史成功率 (无记录返回空)"""
        domain = cfg.get('domain', '')
        stats = self._site_stats.get(domain)
        if not stats:
            return ""
        total = sum(v for k, v in stats.items() if k != '总请求数')
        fail = stats.get('失败', 0)
        if total <= 0:
            return ""
        return f"{(total - fail) * 100 // total}%"

    def _domain_risk(self, domain: str) -> dict:
        """P2-4: 近 24h 该域风控事件 {total, types:{type:n}} (读 风控事件 JSONL, 懒缓存)。"""
        if self._risk_summary_cache is None:
            try:
                import 风控事件 as _risk_ev
                self._risk_summary_cache = _risk_ev.summary_by_domain(24)
            except Exception:
                self._risk_summary_cache = {}
        agg = (self._risk_summary_cache or {}).get(domain)
        if not agg or not agg.get("anti"):
            return {"total": 0, "types": {}}
        return {"total": sum(agg["anti"].values()), "types": agg["anti"]}

    @property
    def _site_stats(self) -> dict:
        """{域名: 统计dict} (爬取历史)"""
        cached = getattr(self, '_site_stats_cache', None)
        if cached is not None:
            return cached
        result = {}
        for s in history_data.list_sites_summary():
            if s.get('域名'):
                result[s['域名']] = s.get('统计', {})
        self._site_stats_cache = result
        return result

    def _refresh_table(self):
        """重建站点表格 (主线程)"""
        self._site_stats_cache = None  # 清缓存
        self._risk_summary_cache = None  # P2-4: 风控聚合缓存失效 (刷新即重读)
        if self._table_view is None:
            return
        self._table_view.controls.clear()

        if not self.configs:
            # 批 4: "读失败"与"真没配置"必须分开 —— 旧实现两者同形,
            # 用户会以为自己的站点配置被清空了 (填满=False 见 ListView 说明)。
            _错 = getattr(self, '_配置读取失败', '')
            if _错:
                self._table_view.controls.append(states.错误态(
                    '站点配置读取失败', _错, 重试回调=self._重试读取配置,
                    填满=False))
            else:
                self._table_view.controls.append(states.首次为空(
                    图标=ft.Icons.DNS_OUTLINED, 标题='暂无站点配置',
                    说明='点右上「刷新」重新读取, 或用「新建适配器」添加站点。',
                    填满=False))
            return

        # 表头
        def _h(t, flex, center=False):
            return ft.Container(
                content=ft.Text(t, size=SIZE_TINY, weight=WEIGHT_SUBTITLE,
                                color=ft.Colors.ON_SURFACE_VARIANT,
                                font_family=FONT_STACK),
                expand=flex, alignment=ft.Alignment(-1, 0))
        self._table_view.controls.append(ft.Row([
            _h("域名", 26), _h("模式", 14), _h("状态", 30),
            _h("启用", 10), _h("", 20),
        ], spacing=6))

        for i, cfg in enumerate(self.configs):
            self._table_view.controls.append(self._build_site_row(i, cfg))

    @staticmethod
    def _站点单元格(content, flex) -> ft.Container:
        """行内单元格（按 flex 分配宽度，左对齐）"""
        return ft.Container(content=content, expand=flex,
                            alignment=ft.Alignment(-1, 0))

    def _状态标签行(self, cfg: dict, domain: str) -> ft.Row:
        """状态列: 健康度 · 风控/反爬 · 探测结果 (最多显示前 2 个)"""
        # Phase 3: parts 第二项改为**令牌键** (旧写法存 MORANDI_* 色值字符串,
        # 构建期绑死 → 切主题不掉色), 颜色在建 Text 时取并登记重刷
        parts = []
        # 站点级速度配置标记 (P2): 仅设置了延时/线程时显示
        _speed_tags = []
        if cfg.get('delay') is not None:
            _speed_tags.append(f"延时{cfg.get('delay')}s")
        if cfg.get('threads') is not None:
            _speed_tags.append(f"{cfg.get('threads')}线程")
        if _speed_tags:
            parts.append(("/".join(_speed_tags), 'status-success'))
        health = self._health_of(cfg)
        if health:
            # 健康度为 "NN%" 字符串, 需转数值比较 (字符串比较会使 100% < 80%)
            hval = int(health.rstrip('%')) if health.rstrip('%').isdigit() else 0
            h_key = ('status-success' if hval >= 80
                     else 'status-warning' if hval >= 50
                     else 'status-error')
            parts.append((health, h_key))
        prior = history_data.site_prior(domain)
        anti_seen = prior.get('反爬统计', {}) if isinstance(prior, dict) else {}
        # P2-4: 近 24h 风控事件优先展示 (rate_limit/blocked 用错误色)
        risk = self._domain_risk(domain)
        if risk["total"]:
            top = max(risk["types"], key=risk["types"].get)
            rcolor = ('status-error' if top in ("rate_limit", "blocked")
                      else 'status-warning')
            parts.append((f"风控24h:{top}×{risk['types'][top]}", rcolor))
        elif anti_seen:
            top_anti = max(anti_seen, key=anti_seen.get)
            parts.append((f"反爬:{top_anti}", 'status-warning'))
        probe = self._probe_results.get(domain)
        if probe:
            if probe.get('ok'):
                parts.append((f"探测 {probe['status_code']}/{probe['elapsed']}s",
                              'status-success'))
            else:
                parts.append((f"探测失败 {probe.get('status_code') or 'X'}",
                              'status-error'))
        if not parts:
            parts.append(("无记录", None))
        return ft.Row([
            _色文本(t, c, size=SIZE_TINY, weight=WEIGHT_BODY,
                    font_family=FONT_STACK)
            for t, c in parts[:2]
        ], spacing=6)

    def _启用开关(self, idx: int, enabled: bool) -> ft.Switch:
        """启用开关 (批 3(4) 对齐设计稿: Windows 11 蓝色轨道, 非 iOS 绿)"""
        switch = ft.Switch(
            value=enabled,
            active_track_color=取色('btn-primary-bg'),
            active_color=ft.Colors.WHITE,
            on_change=lambda e, i=idx: self._on_toggle_enabled(i, e),
        )
        登记重刷(switch, lambda c: setattr(
            c, 'active_track_color', 取色('btn-primary-bg')))
        return switch

    def _站点操作组(self, idx: int, domain: str = '') -> ft.Row:
        """操作列: 测试 / 编辑 / 删除"""
        probe_btn = ft.IconButton(
            icon=ft.Icons.WIFI_TETHERING, icon_size=16,
            width=32, height=32,
            tooltip="测试连接 (探测站点状态)",
            on_click=lambda e, i=idx: self._on_probe_site(i),
            style=ft.ButtonStyle(
                padding=6, shape=ft.RoundedRectangleBorder(radius=6),
                bgcolor=ft.Colors.SURFACE_CONTAINER_HIGH))
        edit_btn = ft.IconButton(
            icon=ft.Icons.EDIT_OUTLINED, icon_size=16,
            width=32, height=32,
            tooltip="编辑站点配置",
            on_click=lambda e, i=idx: self._on_edit_site(i),
            style=ft.ButtonStyle(
                padding=6, shape=ft.RoundedRectangleBorder(radius=6),
                bgcolor=ft.Colors.SURFACE_CONTAINER_HIGH))
        del_btn = ft.IconButton(
            icon=ft.Icons.DELETE_OUTLINE, icon_size=16,
            width=32, height=32,
            tooltip="删除站点",
            on_click=lambda e, d=domain, i=idx: (
                self._on_delete_site_by_domain(d) if d
                else self._on_delete_site(i)),
            style=ft.ButtonStyle(
                padding=6, shape=ft.RoundedRectangleBorder(radius=6),
                bgcolor=ft.Colors.ERROR_CONTAINER,
                color=ft.Colors.ON_ERROR_CONTAINER))
        return ft.Row([probe_btn, edit_btn, del_btn], spacing=4,
                      alignment=ft.MainAxisAlignment.CENTER)

    def _build_site_row(self, idx: int, cfg: dict) -> ft.Control:
        """单行站点: 域名 | 模式 | 状态 | 启用 | 操作（各列见 _* 构建器）"""
        domain = cfg.get('domain', '未知')
        enabled = cfg.get('enabled', True)
        pattern = cfg.get('pattern', '—')

        status_row = self._状态标签行(cfg, domain)
        switch = self._启用开关(idx, enabled)
        操作组 = self._站点操作组(idx, cfg.get('domain', ''))

        # 域名文字: 未启用走 ft.Colors 别名 (自动适配, 无需重刷);
        # 启用态是令牌色 → 必须登记重刷, 否则切夜间不掉色
        域名文本 = ft.Text(domain, size=SIZE_SMALL, weight=WEIGHT_SUBTITLE,
                          color=(ft.Colors.ON_SURFACE_VARIANT if not enabled
                                 else 取色('status-success')),
                          font_family=FONT_STACK, max_lines=1,
                          overflow=ft.TextOverflow.ELLIPSIS)
        if enabled:
            _登记色(域名文本, 'status-success')

        return ft.Container(
            content=ft.Row([
                self._站点单元格(域名文本, 26),
                self._站点单元格(
                    ft.Text(pattern, size=SIZE_TINY, font_family=FONT_STACK,
                            color=ft.Colors.ON_SURFACE_VARIANT,
                            max_lines=1), 14),
                self._站点单元格(status_row, 30),
                self._站点单元格(
                    ft.Row([switch], alignment=ft.MainAxisAlignment.CENTER), 10),
                self._站点单元格(操作组, 20),
            ], spacing=6),
            padding=ft.Padding.symmetric(horizontal=8, vertical=4),
            # 批 3(4) 对齐设计稿: 行白底 + 底部分隔线 (原灰底胶囊条)
            bgcolor=ft.Colors.SURFACE,
            border=ft.Border(bottom=ft.BorderSide(1, ft.Colors.OUTLINE_VARIANT)),
            opacity=0.6 if not enabled else 1.0,
        )

    # ------------------------------------------------------------- 交互回调
    def _dispatch(self, fn):
        """提交 UI 更新到主线程"""
        if self.page is None:
            return
        try:
            async def _runner():
                fn()
                try:
                    self.page.update()
                except Exception as _e:
                    _dbg("站点管理", f'裸 except 吞异常: {type(_e).__name__}: {_e}')
            self.page.run_task(_runner)
        except Exception as _e:
            _dbg("站点管理", f'裸 except 吞异常: {type(_e).__name__}: {_e}')

    def _on_toggle_enabled(self, idx: int, e):
        """启用/禁用站点 (写入 enabled 字段)"""
        if not (0 <= idx < len(self.configs)):
            return
        cfg = self.configs[idx]
        cfg['enabled'] = not cfg.get('enabled', True)
        ok = self._save_configs()
        state = "启用" if cfg['enabled'] else "禁用"
        self._info_text.value = (f"{cfg.get('domain')}: 已{state}并保存"
                                  if ok else f"保存失败: {cfg.get('domain')}")
        _log("站点管理", f"{cfg.get('domain')} → {state}")
        self._refresh_table()
        try:
            e.page.update()
        except Exception as _e:
            _dbg("站点管理", f'裸 except 吞异常: {type(_e).__name__}: {_e}')

    def _on_probe_site(self, idx: int, 批次: dict = None):
        """测试连接 (后台线程探测)

        批次 非 None 时该站点计入「全部测试」进度 (Phase 3 UX 改进:
        只增加进度反馈, 探测逻辑与单站点行为完全不变)。传批次字典而非
        布尔, 是为了用对象身份确认"这一枪属于当前这一批", 防止跨批串号。
        """
        if not (0 <= idx < len(self.configs)):
            return
        domain = self.configs[idx].get('domain', '')
        if not domain or domain in self._probing:
            return
        self._probing.add(domain)
        self._info_text.value = f"正在探测 {domain} ..."
        try:
            self.page.update()
        except Exception as _e:
            _dbg("站点管理", f'裸 except 吞异常: {type(_e).__name__}: {_e}')

        def _worker():
            try:
                from site_probe import probe_site, normalize_site_url
                result = probe_site(normalize_site_url(domain))
            except Exception as ex:
                result = {'ok': False, 'status_code': 0, 'elapsed': 0,
                          'error': str(ex)[:120], 'engine': '', 'engine_chain': [],
                          'anti_spider': 'none', 'anti_evidence': ''}
            self._probing.discard(domain)
            self._probe_results[domain] = result
            anti = result.get('anti_spider', 'none')
            anti_tip = f", 反爬:{anti}" if anti != 'none' else ""
            if result['ok']:
                msg = (f"{domain}: 连接正常 HTTP {result['status_code']} "
                       f"({result['elapsed']}s, {result['engine'] or 'requests'}){anti_tip}")
            else:
                msg = (f"{domain}: 探测失败 "
                       f"({result.get('error') or '无响应'}){anti_tip}")
            _log("站点探测", msg)

            def _ui():
                self._info_text.value = msg
                self._refresh_table()
                if 批次 is not None:
                    # 进度累加 (在主线程跑: _dispatch → page.run_task)
                    self._批量一步(批次, bool(result.get('ok')))
            self._dispatch(_ui)

        threading.Thread(target=_worker, daemon=True,
                          name=f"probe-{domain}").start()

    def _批量进度刷新(self, 结束: bool = False):
        """「全部测试」进度反馈: 运行中改按钮文案 + 禁用, 结束后还原。

        Phase 3 UX 改进 (2026-10-04): 批量探测此前点完毫无动静, 用户
        无法判断是在跑还是卡死 —— 现在运行中按钮显示「已测 x/y」,
        结束由 _批量一步 给出一次性成功/失败汇总。
        """
        批 = self._probe_batch
        按钮 = self._probe_all_btn
        if 按钮 is None:
            return
        if 批 is None or 结束:
            按钮.text = "全部测试"
            按钮.disabled = False
        else:
            按钮.text = f"已测 {批['done']}/{批['total']}"
            按钮.disabled = True

    def _批量一步(self, 批: dict, ok: bool):
        """某个站点探测结束 → 累加进度; 全部结束一次性汇总 (成功/失败)。

        批 必须是**当前在跑的那一批** (对象身份比对): 批次被取代后
        迟到的回调不再计数, 否则汇总会提前触发 / 数字串批。
        """
        if self._probe_batch is not 批:
            return
        批['done'] += 1
        批['ok' if ok else 'fail'] += 1
        if 批['done'] >= 批['total']:
            self._probe_batch = None
            self._批量进度刷新(结束=True)
            self._info_text.value = (f"全部测试完成: {批['total']} 个站点, "
                                     f"成功 {批['ok']} 个, 失败 {批['fail']} 个")
        else:
            self._批量进度刷新()

    def _on_probe_all_click(self, e):
        """全部测试 (逐站点后台探测) —— 带进度汇总 (Phase 3 UX 改进)

        只增加反馈与状态: 探测入口仍是 _on_probe_site, 测试逻辑零改动。
        """
        if self._probe_batch is not None:
            return   # 已有一批在跑 (按钮已禁用, 这里是二次保险)
        目标 = [i for i, c in enumerate(self.configs)
                if (c.get('domain') or '')
                and c.get('domain') not in self._probing]
        if not 目标:
            self._info_text.value = ("已有探测进行中" if self._probing
                                     else "没有可测试的站点")
            self._page_update()
            return
        # 进度状态仅用于 UI 反馈 (在完成回调里累加, 不做任何探测决策)
        批 = {'total': len(目标), 'done': 0, 'ok': 0, 'fail': 0}
        self._probe_batch = 批
        self._批量进度刷新()
        for i in 目标:
            self._on_probe_site(i, 批次=批)
        self._page_update()

    def _on_edit_site(self, idx: int):
        """编辑站点: 填充底部编辑卡并展开"""
        if not (0 <= idx < len(self.configs)):
            return
        self.selected_index = idx
        cfg = self.configs[idx]
        self._domain_field.value = cfg.get('domain', '')
        self._pattern_field.value = cfg.get('pattern', '')
        self._chapter_regex_field.value = cfg.get('chapter_url_regex', '')
        selectors = cfg.get('content_selectors', [])
        self._selectors_field.value = (', '.join(selectors)
                                      if isinstance(selectors, list) else str(selectors))
        anti = cfg.get('anti_spider', {})
        self._anti_field.value = (anti.get('type', '') if isinstance(anti, dict)
                                  else str(anti))
        self._delay_field.value = _fmt_num(cfg.get('delay'))
        self._threads_field.value = _fmt_num(cfg.get('threads'))
        self._edit_card.visible = True
        try:
            self.page.update()
        except Exception as _e:
            _dbg("站点管理", f'裸 except 吞异常: {type(_e).__name__}: {_e}')

    def _on_add_click(self, e):
        """新增站点: 展开空白编辑卡"""
        self.selected_index = -1
        self._domain_field.value = "new-site.com"
        self._pattern_field.value = "html_selector"
        self._chapter_regex_field.value = ""
        self._selectors_field.value = "#content"
        self._anti_field.value = "auto"
        self._delay_field.value = ""
        self._threads_field.value = ""
        self._edit_card.visible = True
        self._info_text.value = "新增站点: 填写后点击保存"
        try:
            e.page.update()
        except Exception as _e:
            _dbg("站点管理", f'裸 except 吞异常: {type(_e).__name__}: {_e}')

    def _hide_edit(self):
        self._edit_card.visible = False
        try:
            self.page.update()
        except Exception as _e:
            _dbg("站点管理", f'裸 except 吞异常: {type(_e).__name__}: {_e}')

    def _on_save_edit(self, e):
        """保存编辑卡内容 (新增或更新)"""
        domain = (self._domain_field.value or '').strip()
        if not domain:
            self._info_text.value = "域名不能为空"
            try:
                self.page.update()
            except Exception as _e:
                _dbg("站点管理", f'裸 except 吞异常: {type(_e).__name__}: {_e}')
            return
        entry = {
            'domain': domain,
            'pattern': self._pattern_field.value or 'html_selector',
            'content_selectors': [s.strip() for s in
                                  (self._selectors_field.value or '').split(',')
                                  if s.strip()],
        }
        if self._chapter_regex_field.value:
            entry['chapter_url_regex'] = self._chapter_regex_field.value.strip()
        anti = (self._anti_field.value or '').strip()
        if anti:
            entry['anti_spider'] = {'type': anti}
        # 站点级延时/线程: 非法输入拒绝保存; 留空 = 移除字段回退速度自适应
        delay, threads, speed_err = _parse_speed_fields(self._delay_field.value,
                                                        self._threads_field.value)
        if speed_err:
            self._info_text.value = speed_err + " (留空 = 自适应)"
            try:
                self.page.update()
            except Exception as _e:
                _dbg("站点管理", f'裸 except 吞异常: {type(_e).__name__}: {_e}')
            return
        if delay is not None:
            entry['delay'] = delay
        if threads is not None:
            entry['threads'] = threads

        if 0 <= self.selected_index < len(self.configs):
            # 更新: 保留原有其他字段 (分页/enabled 等)
            old = self.configs[self.selected_index]
            old.update(entry)
            # 延时/线程留空时显式移除旧字段 (避免残留旧站点级限速)
            if delay is None:
                old.pop('delay', None)
            if threads is None:
                old.pop('threads', None)
            self._info_text.value = f"已更新: {domain}"
        else:
            self.configs.append(entry)
            self._info_text.value = f"已新增: {domain} (保存后生效)"

        if self._save_configs():
            self._info_text.value += " 并写入 站点配置.json"
            _log("站点管理", self._info_text.value)
        self._hide_edit()
        self._refresh_table()
        try:
            self.page.update()
        except Exception as _e:
            _dbg("站点管理", f'裸 except 吞异常: {type(_e).__name__}: {_e}')

    def _on_delete_site(self, idx: int):
        """按序号删除站点 (兼容旧入口, 内部转为按域名安全删除)"""
        if not (0 <= idx < len(self.configs)):
            return
        domain = self.configs[idx].get('domain', '')
        self._on_delete_site_by_domain(domain)

    def _on_delete_site_by_domain(self, domain: str):
        """按域名删除站点 (弹确认框; 无页面上下文时直接执行)"""
        if not any(c.get('domain', '') == domain for c in self.configs):
            self._info_text.value = f"站点已不存在: {domain}"
            self._refresh_table()
            self._page_update()
            return
        if self.page is None:
            self._do_delete_site_by_domain(domain)
            return
        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("删除站点", color=ft.Colors.ON_SURFACE,
                          font_family=FONT_STACK),
            content=ft.Text(
                f"确定删除站点 {domain} 吗？\n\n"
                "将从 站点配置.json 移除该配置（内置站点下次仍会回退默认配置）。",
                size=SIZE_SMALL, font_family=FONT_STACK,
                color=ft.Colors.ON_SURFACE),
            actions=[
                ft.TextButton("取消",
                              on_click=lambda _: close_dialog(self.page, dialog)),
                ft.TextButton("删除",
                              on_click=lambda _: self._confirm_delete_site(dialog, domain)),
            ],
        )
        open_dialog(self.page, dialog)

    def _confirm_delete_site(self, dialog, domain: str):
        try:
            close_dialog(self.page, dialog)
        except Exception as _e:
            _dbg("站点管理", f'关闭站点删除弹窗失败: {type(_e).__name__}: {_e}')
        self._do_delete_site_by_domain(domain)

    def _do_delete_site_by_domain(self, domain: str):
        """按域名执行站点删除"""
        idx = next((i for i, c in enumerate(self.configs)
                    if c.get('domain', '') == domain), None)
        if idx is None:
            self._info_text.value = f"站点已不存在: {domain}"
            self._refresh_table()
            self._page_update()
            return
        self.configs.pop(idx)
        if self._save_configs():
            self._info_text.value = f"已删除: {domain} (内置站点将回退默认配置)"
            _log("站点管理", self._info_text.value)
        self._refresh_table()
        self._page_update()

    # 对外刷新入口
    def refresh(self):
        self._refresh_table()
        self._render_adapters()  # 签名比对, 有变化才重建
        self._render_heal_suggestions()  # 同样签名比对 (建议文件低频变化)
        if self.page is not None:
            try:
                self.page.update()
            except Exception:
                pass  # 刻意静默: 高频路径(refresh(), 逐行/每秒级), 补日志会刷屏
