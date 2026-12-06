# -*- coding: utf-8 -*-
"""漫画抓取 (2026-11-09, P8 §H 横向 H1/H2 的第一个落地品类)。

与网文主链路**完全独立**: 独立模块、独立命令行、独立输出目录
（`抓取结果/漫画/<书名>/`），出问题可整体弃用，不影响小说抓取。

站点适配现状（2026-11-09 实测画质/完整性）:
  · manwang  漫网  47 章(全) / 22 页 / 900×1279 / 免登录 —— **首选**
    图列表由 `pic-v2.js` 客户端生成 ⇒ 每章需渲染取 `img[data-src]`
  · tuku     图库  63 章(含分段) / 19 页 / 640×910 / 免登录 —— 备选
    直连 HTTP，图片 URL 带签名参数(cid/key)，从章节 HTML 正则可取
  · 其余站(neosek/manhuatuan/hanabimanga) 见 文档/实施计划.md §H 评估结论

合规: 仅供个人阅读备份，限速 0.35s/张、串行、不重试轰炸；不二次分发。
"""
import json
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import urljoin

import requests

from _调试 import _dbg

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')
图后缀 = re.compile(r'\.(?:jpg|jpeg|png|webp)(?:$|\?)', re.I)


# ------------------------------------------------------------------ 数据结构
@dataclass
class 章节:
    序号: int
    标题: str
    url: str


@dataclass
class 站点:
    名: str
    详情正则: str            # 从详情页 HTML 抓章节链接
    图片正则: str            # 从章节 HTML 抓图片 URL（渲染站用选择器，可为空）
    需渲染: bool = False
    图选择器: str = 'img[data-src]'   # 渲染站的取图选择器
    referer: str = ''


# 站点表由 站点适配_本地/漫画站点.json 提供（不入库: 含真实域名与站点正则）。
# 公开模块只保留通用框架 —— 与网文适配器"站点信息只进私有目录"的规矩一致。
_站点表: dict = {}


def 站点配置路径() -> Path:
    """私有漫画站点表位置。

    2026-11-10: 原实现用 Path(__file__).parent.parent —— 打包成 EXE 后
    __file__ 指向 sys._MEIPASS 临时解包目录, 永远读不到用户放在 EXE 旁的
    配置。改为走统一路径契约: BASE_DIR 优先, 内置资源兜底, 都没有则返回
    BASE_DIR 路径（让加载时给出明确提示）。
    """
    from _path_utils import get_app_base_dir, get_resource_dir
    基 = Path(get_app_base_dir()) / '站点适配_本地' / '漫画站点.json'
    if 基.is_file():
        return 基
    资源 = Path(get_resource_dir()) / '站点适配_本地' / '漫画站点.json'
    return 资源 if 资源.is_file() else 基


def 加载站点表() -> dict:
    """读私有站点配置（首次调用缓存）。缺配置返回空表，调用方给明确提示。"""
    global _站点表
    if _站点表:
        return _站点表
    路径 = 站点配置路径()
    if not 路径.is_file():
        return {}
    try:
        原始 = json.loads(路径.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}    # 刻意静默: 配置坏了等同于未配置, 由调用方报"未识别站点"
    for 名, 项 in 原始.items():
        if not isinstance(项, dict):
            continue
        _站点表[名] = 站点(
            名=名,
            详情正则=str(项.get('详情正则') or ''),
            图片正则=str(项.get('图片正则') or ''),
            需渲染=bool(项.get('需渲染')),
            图选择器=str(项.get('图选择器') or 'img[data-src]'),
            referer=str(项.get('域名') or ''),
        )
    return _站点表


def 识别站点(url: str) -> Optional[str]:
    for 名, 站 in 加载站点表().items():
        if 站.referer and 站.referer in url:
            return 名
    return None


# ------------------------------------------------------------------ 章节列表
def 解析章节列表(html: str, 详情url: str, 站名: str) -> List[章节]:
    """从详情页 HTML 提取章节（按出现顺序，按 URL 去重）。"""
    站 = 加载站点表()[站名]
    结果, 已见 = [], set()
    for m in re.finditer(r'href="([^"]+)"[^>]*>(.*?)</a>', html, re.S | re.I):
        href, 文本 = m.group(1), re.sub(r'<[^>]+>', '', m.group(2)).strip()
        if not re.search(站.详情正则, href):
            continue
        完整 = urljoin(详情url, href)
        if 完整 in 已见:
            continue
        已见.add(完整)
        序号 = len(结果) + 1
        # 详情页的"开始阅读/继续阅读"是导航词, 不是章名 → 回落为 第N话
        if not 文本 or re.search(r'^(开始阅读|继续阅读|从头看|立即阅读|点击阅读)$', 文本):
            文本 = f'第{序号}话'
        结果.append(章节(序号, 文本[:40], 完整))
    return 结果


def 解析图片列表(html: str, 章url: str, 站名: str) -> List[str]:
    """从章节 HTML 提取图片 URL（纯 HTTP 站用；渲染站见 渲染取图）。"""
    站 = 加载站点表()[站名]
    if not 站.图片正则:
        return []
    urls = []
    for m in re.finditer(站.图片正则, html, re.I):
        候选 = urljoin(章url, m.group(1))
        if re.search(r'(logo|icon|avatar|banner|placeholder|loading|qrcode)', 候选, re.I):
            continue
        if 候选 not in urls:
            urls.append(候选)
    return urls


# ------------------------------------------------------------------ 渲染取图
def 渲染取图(章url: str, 站名: str, 驱动=None) -> Tuple[List[str], object]:
    """用浏览器渲染取图（懒加载站）。返回 (图片URL列表, 驱动对象)。

    驱动由调用方传入以复用（47 章只启一次浏览器）；为 None 时自建并返回。
    """
    自建 = 驱动 is None
    if 自建:
        from browser_driver import PlaywrightDriver
        驱动 = PlaywrightDriver(visible=False, timeout=45000)
    站 = 加载站点表()[站名]
    驱动.get(章url)
    _pg = 驱动._page
    _pg.wait_for_timeout(1800)
    for _ in range(4):                       # 触发懒加载
        _pg.evaluate('window.scrollTo(0, document.body.scrollHeight)')
        _pg.wait_for_timeout(700)
    urls = _pg.evaluate(
        """(sel) => [...document.querySelectorAll(sel)]
              .map(e => e.getAttribute('data-src') || e.getAttribute('data-original')
                        || e.currentSrc || e.src)
              .filter(u => u && /^https?:/.test(u))""", 站.图选择器)
    去重 = [u for i, u in enumerate(urls) if u not in urls[:i]]
    return 去重, 驱动


# ------------------------------------------------------------------ 下载
def 图片文件名(序号: int, url: str, 总页: int = 0) -> str:
    """`001.jpg` 形态的补零文件名（保持页序）。"""
    宽 = max(3, len(str(总页 or 序号)))
    后缀 = '.jpg'
    m = re.search(r'\.(jpg|jpeg|png|webp)', url, re.I)
    if m:
        后缀 = '.' + ('jpg' if m.group(1).lower() in ('jpg', 'jpeg') else m.group(1).lower())
    return f'{序号:0{宽}d}{后缀}'


def 下载章节图片(urls: List[str], 目标目录: Path, 会话: requests.Session,
                 章url: str, 间隔: float = 0.35, 日志=None,
                 停止事件=None) -> Tuple[int, int]:
    """下载一章的图片。断点续传: 已存在且非空的跳过。返回 (成功数, 跳过数)。"""
    目标目录.mkdir(parents=True, exist_ok=True)
    成功 = 跳过 = 0
    for i, u in enumerate(urls, 1):
        if 停止事件 is not None and 停止事件.is_set():
            break    # 用户停止: 保留已下载页, 不再发新请求
        目标 = 目标目录 / 图片文件名(i, u, len(urls))
        if 目标.is_file() and 目标.stat().st_size > 1024:
            跳过 += 1
            continue
        try:
            r = 会话.get(u, headers={'User-Agent': UA, 'Referer': 章url},
                        timeout=30)
            if r.status_code != 200 or len(r.content) < 1024:
                if 日志:
                    日志(f'  ! 第{i}页异常 HTTP {r.status_code} / {len(r.content)}B')
                continue
            目标.write_bytes(r.content)
            成功 += 1
        except (requests.RequestException, OSError) as e:
            if 日志:
                日志(f'  ! 第{i}页失败 {type(e).__name__}: {str(e)[:60]}')
        time.sleep(间隔)
    return 成功, 跳过


def _状态文件路径(输出目录: Path) -> Path:
    """漫画书目目录下的增量状态文件（与输出目录同驻，原子更新）。"""
    return Path(输出目录) / '.manga_state.json'


def 加载状态(输出目录: Path) -> dict:
    """加载 `<书目录>/.manga_state.json`；缺失或损坏时降级为空状态。"""
    p = _状态文件路径(输出目录)
    if not p.is_file():
        return {'章节': {}}
    try:
        data = json.loads(p.read_text(encoding='utf-8'))
        if isinstance(data, dict) and isinstance(data.get('章节'), dict):
            return data
    except (OSError, ValueError) as _e:
        _dbg('漫画抓取', f'状态文件损坏或不可读，按空状态处理: {type(_e).__name__}: {_e}')
    return {'章节': {}}


def 保存状态(输出目录: Path, 状态: dict, 日志=None) -> None:
    """原子写入漫画增量状态文件（tmp + os.replace）。"""
    p = _状态文件路径(输出目录).resolve()
    tmp = None
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f'{p.name}.tmp.{os.getpid()}.{threading.get_ident()}')
        tmp.write_text(json.dumps(状态, ensure_ascii=False, indent=2),
                       encoding='utf-8')
        os.replace(tmp, p)
    except OSError as _e:
        if 日志:
            日志(f'[状态] 增量状态保存失败（不影响已下载图片）: {type(_e).__name__}: {_e}')
        _dbg('漫画抓取', f'状态保存失败: {type(_e).__name__}: {_e}')
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass  # 刻意静默: 临时文件清理由操作系统兜底


def _统计有效图片(话目录: Path) -> int:
    """统计单话目录内的有效图片数（后缀匹配且 >1KB）。"""
    if not 话目录.is_dir():
        return 0
    return sum(
        1 for p in 话目录.iterdir()
        if p.is_file() and 图后缀.search(p.name) and p.stat().st_size > 1024
    )


def 话已完整(输出目录: Path, 章: 章节, 状态: dict) -> Tuple[bool, int]:
    """判定该话在本地是否已完整存在，返回 (是否完整, 有效页数)。"""
    输出目录 = Path(输出目录)
    章节记录表 = 状态.get('章节') if isinstance(状态, dict) else None
    记录 = 章节记录表.get(章.url) if isinstance(章节记录表, dict) else None
    if isinstance(记录, dict):
        if not 记录.get('已完成'):
            return False, 0
        目录名 = str(记录.get('目录名') or f'{章.序号:03d}_{章.标题[:20]}')
        已有页 = _统计有效图片(输出目录 / 目录名)
        预期页 = max(1, int(记录.get('页数') or 1))
        return (True, 已有页) if 已有页 >= 预期页 else (False, 已有页)
    # 仅当状态文件无记录时，兼容历史无状态目录：含有效图片即视为已完成
    兼容目录 = 输出目录 / f'{章.序号:03d}_{章.标题[:20]}'
    已有页 = _统计有效图片(兼容目录)
    if 已有页 >= 1:
        return True, 已有页
    return False, 0


def _记爬取历史(url: str, 状态码: int, 耗时秒: float,
                content: bytes = b'', 错误原因: str = '') -> None:
    """容错记账到全局 爬取历史（单话维度，不阻塞抓取）。"""
    try:
        from 爬取历史 import 取爬取历史
        取爬取历史().记录请求(url, 状态码, 耗时秒, content=content,
                              错误原因=错误原因)
    except Exception as _e:
        _dbg('漫画抓取', f'爬取历史记录失败(忽略): {type(_e).__name__}: {_e}')


def _刷爬取历史() -> None:
    """尝试强制刷新爬取历史到磁盘。"""
    try:
        from 爬取历史 import 取爬取历史
        取爬取历史().flush(force=True)
    except Exception as _e:
        _dbg('漫画抓取', f'爬取历史刷盘失败(忽略): {type(_e).__name__}: {_e}')


# ------------------------------------------------------------------ 整本
def 抓整本(详情url: str, 输出根: Path, 章范围: Optional[Tuple[int, int]] = None,
          间隔: float = 0.35, 日志=print, 停止事件=None, 标题回调=None,
          增量: bool = False, 记历史: bool = True) -> dict:
    """抓整本漫画。返回统计 dict（含 已停止 / 跳过话数 / 新增话数 标志）。

    2026-11-10 任务化: 停止事件 每话/每页检查一次; 标题回调 在解析出书名后
    立即调用（任务表可提前显示标题, 不必等整本跑完）。两者都是可选参数,
    CLI 与既有单元测试不受影响。
    """
    站名 = 识别站点(详情url)
    if not 站名:
         raise ValueError(
             f'未识别的站点: {详情url}\n'
             f'请在 {站点配置路径()} 里补该站配置（域名/详情正则/图片正则/需渲染）。')
    站 = 加载站点表()[站名]
    会话 = requests.Session()
    会话.headers.update({'User-Agent': UA})
    日志(f'[站点] {站名}；详情页 {详情url}')

    详情HTML = 会话.get(详情url, timeout=30).text
    章节s = 解析章节列表(详情HTML, 详情url, 站名)
    if not 章节s:
        raise RuntimeError('未解析到任何章节链接（站点结构可能变了）')
    日志(f'[章节] 共 {len(章节s)} 话')

    if 章范围:
        起, 止 = 章范围
        章节s = [c for c in 章节s if 起 <= c.序号 <= 止]
        日志(f'[范围] 只抓第 {起}-{止} 话 → {len(章节s)} 话')

    # 书名取自 <title> 首段
    m = re.search(r'<title[^>]*>(.*?)</title>', 详情HTML, re.S)
    书名 = re.split(r'[_\-—|]', (m.group(1) if m else '漫画').strip())[0].strip() or '漫画'
    书名 = re.sub(r'[\\/:*?"<>|]', '_', 书名)
    输出目录 = 输出根 / 书名
    输出目录.mkdir(parents=True, exist_ok=True)
    日志(f'[书名] {书名}')
    if 标题回调:
        标题回调(书名)

    状态 = 加载状态(输出目录)
    驱动 = None
    已停止 = False
    总成功 = 总跳过 = 总页 = 0
    跳过话数 = 新增话数 = 0
    已渲染章数 = 0      # 浏览器每跑 N 章就重建一次 (见下)
    try:
        for 章 in 章节s:
            if 停止事件 is not None and 停止事件.is_set():
                已停止 = True
                日志('[停止] 收到停止请求, 保留已下载内容')
                break
            if 增量:
                完整, 已有页 = 话已完整(输出目录, 章, 状态)
                if 完整:
                    跳过话数 += 1
                    总跳过 += 已有页
                    总页 += 已有页
                    日志(f'[第{章.序号}/{len(章节s)}话] 增量跳过 (已有 {已有页} 页)')
                    continue
            章开始 = time.monotonic()
            if 站.需渲染:
                # 长任务稳定性 (2026-11-10 实测): 同一浏览器连续渲染约 30 章后
                # 会退化 —— 之后每章都取不到图, 而重开浏览器立刻恢复。故每 15
                # 章主动重建一次, 把退化窗口掐在发生之前。
                if 驱动 is not None and 已渲染章数 >= 15:
                    日志('[维护] 重建浏览器 (已连续渲染 %d 章)' % 已渲染章数)
                    try:
                        驱动.quit()
                    except Exception:
                        pass    # 刻意静默: 旧驱动收尾失败不影响重建
                    驱动 = None
                    已渲染章数 = 0
                urls, 驱动 = 渲染取图(章.url, 站名, 驱动)
                已渲染章数 += 1
                if not urls:
                    # 兜底: 仍在退化窗口内 → 重建后重试一次
                    日志(f'[重试] 第{章.序号}话取图为空, 重建浏览器重试…')
                    try:
                        驱动.quit()
                    except Exception:
                        pass    # 刻意静默: 同上
                    驱动 = None
                    已渲染章数 = 0
                    urls, 驱动 = 渲染取图(章.url, 站名, 驱动)
                    已渲染章数 += 1
            else:
                html = 会话.get(章.url, timeout=30).text
                urls = 解析图片列表(html, 章.url, 站名)
            if not urls:
                日志(f'[警告] 第{章.序号}话未取到图片: {章.url}')
                if 记历史:
                    _记爬取历史(章.url, 0, time.monotonic() - 章开始,
                                b'', '未取到图片')
                continue
            目录 = 输出目录 / f'{章.序号:03d}_{章.标题[:20]}'
            成功, 跳过 = 下载章节图片(urls, 目录, 会话, 章.url, 间隔, 日志,
                                    停止事件=停止事件)
            总成功 += 成功
            总跳过 += 跳过
            总页 += len(urls)
            日志(f'[第{章.序号}/{len(章节s)}话] {len(urls)} 页 → 新下 {成功}, 跳过 {跳过}')
            if 停止事件 is not None and 停止事件.is_set():
                已停止 = True
                日志('[停止] 收到停止请求, 保留已下载内容')
                break
            if 成功 + 跳过 >= len(urls):
                状态.setdefault('章节', {})[章.url] = {
                    '序号': 章.序号,
                    '标题': 章.标题,
                    '目录名': 目录.name,
                    '页数': len(urls),
                    '已完成': True,
                    '更新时间': time.strftime('%Y-%m-%d %H:%M:%S'),
                }
                保存状态(输出目录, 状态, 日志=日志)
                if 成功 > 0:
                    新增话数 += 1
                if 记历史:
                    _记爬取历史(
                        章.url, 200, time.monotonic() - 章开始,
                        f'{书名}:{章.序号}:{len(urls)}'.encode('utf-8'))
            elif 记历史:
                _记爬取历史(
                    章.url, 0, time.monotonic() - 章开始,
                    b'', f'仅下载 {成功 + 跳过}/{len(urls)} 页')
    finally:
        if 驱动 is not None:
            try:
                驱动.quit()
            except Exception:
                pass    # 刻意静默: 浏览器收尾失败不影响已下载结果
        if 记历史:
            _刷爬取历史()

    return {'书名': 书名, '目录': str(输出目录), '章节数': len(章节s),
            '总页数': 总页, '新下载': 总成功, '跳过': 总跳过,
            '跳过话数': 跳过话数, '新增话数': 新增话数,
            '已停止': 已停止}


def 导出CBZ(输出目录: Path) -> List[Path]:
    """每章打成 .cbz（图片原样），委托统一导出层（`漫画导出`）。

    2026-11-10: 原实现自带一套 ZIP_STORED 打包逻辑, 与 漫画卷册 的
    ZIP_DEFLATED 版本并存 —— 换入口得到不同压缩/命名的产物。现统一委托,
    本函数只保留旧签名; 内部结构仍是扁平（一话一册, 不套目录）。
    """
    import 漫画导出
    try:
        return 漫画导出.导出(输出目录, 输出目录, 格式='cbz', 单位='话',
                            写索引=False)['册s']
    except (ValueError, FileNotFoundError):
        return []    # 没有任何含图话目录: 与旧实现一致, 返回空列表而非抛错


if __name__ == '__main__':
    import argparse

    ap = argparse.ArgumentParser(description='漫画抓取（个人阅读备份，限速串行）')
    ap.add_argument('详情页', nargs='?', help='漫画详情页 URL（配合 --update 时可省略）')
    ap.add_argument('--out', default=None, help='输出根目录（默认 抓取结果/漫画）')
    ap.add_argument('--章范围', default='', help='如 1-47；留空=全部')
    ap.add_argument('--间隔', type=float, default=0.35, help='每张图间隔秒（默认 0.35）')
    ap.add_argument('--格式', default='', choices=['', 'pages', 'cbz', 'pdf'],
                    help='导出格式: 留空/pages=只留逐页图(默认); cbz/pdf=抓完即导出')
    ap.add_argument('--卷界', default='',
                    help='按卷导出, 如 8,16,24,32,40,47（配合 --格式; 留空则按话）')
    ap.add_argument('--cbz', action='store_true',
                    help='[兼容] 等同 --格式 cbz（按话打包）')
    ap.add_argument('--incremental', action='store_true',
                    help='增量模式: 跳过本地已完整话，仅补抓新话或残话')
    ap.add_argument('--update', action='store_true',
                    help='一键更新书架中已登记的漫画（增量追更）')
    a = ap.parse_args()

    from _path_utils import get_default_output_dir
    根 = Path(a.out) if a.out else (Path(get_default_output_dir()) / '漫画')

    def _按参数导出(源目录: Path, 格式名: str, 卷界文本: str = '') -> None:
        if not 格式名 or 格式名 == 'pages':
            return
        import 漫画导出
        if 卷界文本:
            话数 = len(漫画导出.找话目录(源目录))
            结果 = 漫画导出.导出(源目录, 格式=格式名, 单位='卷',
                                卷界=漫画导出.解析卷界(卷界文本, 话数))
        else:
            结果 = 漫画导出.导出(源目录, 源目录, 格式=格式名, 单位='话', 写索引=False)
        print(f"{结果['格式'].upper()}: {len(结果['册s'])} 个 → {结果['输出目录']}")
        for _p in 结果['册s']:
            print(f"  {_p.name}  {_p.stat().st_size / 1048576:.1f} MB")

    if a.update:
        import 书架
        comics = 书架.列出(品类='漫画')
        if not comics:
            print('[书架] 暂无已登记漫画')
            raise SystemExit(0)
        print(f'[书架] 一键更新 {len(comics)} 部漫画 (增量追更)')
        for it in comics:
            _url = it.get('目录URL', '')
            if not _url:
                continue
            _cfg = it.get('品类参数') or {}
            _fmt = a.格式 or ('cbz' if a.cbz else '') or str(_cfg.get('导出格式') or '')
            _vj = a.卷界 or str(_cfg.get('卷界') or '')
            print(f"\n===== 追更: {it.get('标题') or _url} =====")
            统计 = 抓整本(_url, 根, 间隔=a.间隔, 增量=True,
                         日志=lambda m: print(m, flush=True))
            print('完成:', 统计)
            if not 统计.get('已停止'):
                _按参数导出(Path(统计['目录']), _fmt, _vj)
                书架.记录(统计['书名'], _url, 统计['目录'], 品类='漫画',
                         品类参数={'导出格式': _fmt or 'pages', '卷界': _vj.strip()})
        raise SystemExit(0)

    if not a.详情页:
        ap.error('需要提供 详情页 URL（或使用 --update）')

    范围 = None
    if a.章范围:
        起, 止 = a.章范围.split('-')
        范围 = (int(起), int(止))
    统计 = 抓整本(a.详情页, 根, 章范围=范围, 间隔=a.间隔, 增量=a.incremental,
                 日志=lambda m: print(m, flush=True))
    print('\n完成:', 统计)

    # 导出: 与 漫画卷册 共用同一实现（漫画导出），避免两套规格
    格式 = a.格式 or ('cbz' if a.cbz else '')
    _按参数导出(Path(统计['目录']), 格式, a.卷界)
    if not 统计.get('已停止'):
        try:
            import 书架
            书架.记录(统计['书名'], a.详情页, 统计['目录'], 品类='漫画',
                     品类参数={'导出格式': 格式 or 'pages', '卷界': a.卷界.strip()})
        except Exception as _e_shelf:
            print(f'[书架] 漫画登记失败（不影响已下载内容）: {type(_e_shelf).__name__}: {_e_shelf}')
