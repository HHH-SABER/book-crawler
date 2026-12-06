# -*- coding: utf-8 -*-
"""站点管理页公用辅助工具、令牌着色封装、JSON 清洗与适配器模板。"""
import flet as ft

from ..ui_tokens import 取色, 登记重刷
from _调试 import _dbg

try:
    import 日志 as app_log
except Exception:
    app_log = None


def _log(source: str, message: str):
    if app_log is not None:
        try:
            app_log.info(source, message)
        except Exception:
            pass  # 刻意静默: try 块本身在写日志, 再加日志会递归 (日志链路兜底)


# ------------------------------------------------- Phase 3: 令牌取色小工具
# 取色() 只在**构建期**求值, 所以每个用了令牌色的控件都必须 登记重刷,
# 否则切主题时属性不会重算 —— 等于没迁移 (见 迁移规范 第二节)。
def _色文本(文案: str, 令牌键, **kw) -> ft.Text:
    """令牌取色文本 (令牌键 None = 不指定颜色), 并登记主题重刷。"""
    控件 = ft.Text(文案, color=取色(令牌键) if 令牌键 else None, **kw)
    if 令牌键:
        登记重刷(控件, lambda c: setattr(c, 'color', 取色(令牌键)))
    return 控件


def _色图标(图标, 令牌键: str, **kw) -> ft.Icon:
    """令牌取色图标, 并登记主题重刷。"""
    控件 = ft.Icon(图标, color=取色(令牌键), **kw)
    return 登记重刷(控件, lambda c: setattr(c, 'color', 取色(令牌键)))


def _登记色(控件, 令牌键: str, 属性: str = 'color'):
    """给已构建的控件登记某个颜色属性的重刷 (回调只改属性, 不调 update)。"""
    return 登记重刷(控件, lambda c: setattr(c, 属性, 取色(令牌键)))


def _登记按钮底(按钮, 令牌键: str):
    """登记 ButtonStyle.bgcolor 的重刷 (按钮底色不是 color 属性, 需整体换样式)。"""
    def _换(控件):
        旧样式 = 控件.style
        控件.style = ft.ButtonStyle(padding=旧样式.padding,
                                    shape=旧样式.shape,
                                    bgcolor=取色(令牌键),
                                    color=旧样式.color)
    return 登记重刷(按钮, _换)


def _is_jsonable(v) -> bool:
    """判断值能否被 json.dumps 序列化 (函数/类型/自定义对象 → False)"""
    if isinstance(v, (str, int, float, bool)) or v is None:
        return True
    if isinstance(v, dict):
        return all(_is_jsonable(k) and _is_jsonable(x) for k, x in v.items())
    if isinstance(v, (list, tuple)):
        return all(_is_jsonable(x) for x in v)
    return False


def _json_clean(obj):
    """递归过滤不可 JSON 序列化的字段 (如内置 SITE_PATTERNS 的自定义分页函数)

    - dict: 保留可序列化字段, 丢弃含函数/对象等的字段
    - list: 逐项清理, 清理后为空的 dict 整体丢弃, 避免条目因个别函数字段被误删
    """
    if isinstance(obj, dict):
        return {k: _json_clean(v) for k, v in obj.items() if _is_jsonable(v)}
    if isinstance(obj, (list, tuple)):
        out = []
        for v in obj:
            cleaned = _json_clean(v)
            if isinstance(cleaned, dict) and not cleaned:
                continue  # 清理后空 dict → 丢弃
            if cleaned is not None:
                out.append(cleaned)
        return out
    return obj


def _fmt_num(v):
    """站点级延时/线程回填编辑框: 数字转字符串, 空/非法返回空串"""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return ''
    return str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)


def _parse_speed_fields(delay_str, threads_str):
    """解析编辑卡的延时/线程输入, 返回 (delay, threads, err)

    - 留空 → None (表示未设置, 回退速度自适应)
    - 非法输入 → 返回非空 err
    - delay: 非负数字 (可为小数); threads: ≥1 整数
    """
    delay, err = None, ''
    s = (delay_str or '').strip()
    if s:
        try:
            d = float(s)
            if d < 0 or d != d:  # 负数 / NaN
                raise ValueError
            delay = d
        except Exception:
            return None, None, "延时需为非负数字"
    threads, err = None, ''
    s = (threads_str or '').strip()
    if s:
        try:
            t = float(s)
            if t < 1 or t != int(t):
                raise ValueError
            threads = int(t)
        except Exception:
            return None, None, "线程需为 ≥1 的整数"
    return delay, threads, ''


# 站点适配器模板 (新建适配器时生成)
_ADAPTER_TEMPLATE = '''# -*- coding: utf-8 -*-
"""{domain} 站点适配器 —— 外部插件模板

把本文件放进程序目录下的 `站点适配/` 文件夹即自动生效，无需重新打包。
按需实现下面的函数；返回 None 表示走程序内置/通用流程。
"""

try:
    import 日志 as _app_log
    _log = _app_log.get('adapter.{logname}')
except Exception:
    import logging
    _log = logging.getLogger('adapter.{logname}')

SITE = {{
    "domain": "{domain}",
    "pattern": "html_selector",
    "chapter_url_regex": "",
    "content_pagination": {{"suffix": "_{{N}}.html", "start": 1, "max_pages": 30}},
    "content_selectors": ["#content"],
    "anti_spider": {{"type": "auto"}},
}}


def parse_catalog(soup, catalog_url, base_url, **kw):
    """目录解析: 返回 [{{'title':..., 'url':...}}] 或 None (走通用/内置)"""
    return None


def extract_content(soup, page_url, base_url, **kw):
    """正文提取: 返回正文字符串 或 None (走通用/内置)"""
    return None


def paginate(current_url, page_index, **kw):
    """分页: 返回下一页 URL 或 None (停止分页)"""
    return None
'''
