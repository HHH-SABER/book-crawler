# -*- coding: utf-8 -*-
"""长书分段抓取、全本合并、缺口审计与自动补缺 (2026-12-06)。

产品化整合 `.runtime/` 中经实战验证的超长书工作流:
  - 规划分段: 把数千章长书切分为固定大小的章节区间，避免全量单次超时;
  - 段级续跑: 已完整落盘的分段在 resume=True 时直接跳过;
  - 全本合并: 按章节号对齐全部片段，同章保留有效正文最长的一份，原子写盘;
  - 缺口审计与补缺: 识别缺章与空正文章，聚类为紧凑区间窗口原地补抓回填。

硬约束:
  - 不反向依赖 GUI / flet; 状态回传只走 `任务事件.发布` 与日志;
  - 用户可控 URL 先过 `validate_public_url` (SSRF 防护);
  - 状态/正文/报告文件均采用 tmp + `os.replace` 原子写。
"""
from __future__ import annotations

import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Optional

try:
    from 日志 import get as _取日志
    _log = _取日志('分段抓取')
except Exception:
    import logging
    _log = logging.getLogger('分段抓取')

try:
    import 任务事件 as _任务事件
except Exception:
    class _空任务事件:
        @staticmethod
        def 发布(*_a, **_kw):
            return None
    _任务事件 = _空任务事件()

_占位正文 = '（本章正文缺失）'
_分段文件_RE = re.compile(r'^(.+)_第(\d+)-(\d+)章\.txt$', re.IGNORECASE)
_章号正则列表 = (
    re.compile(r'第\s*(\d+)\s*[章话回节卷篇]'),
    re.compile(r'^\s*(\d+)(?:\s*[、.．:：\-\s]|$)'),
)
_中文章号_RE = re.compile(r'第\s*([零〇一二两三四五六七八九十百千万]+)\s*[章话回节卷篇]')
_中文数字值 = {
    '零': 0, '〇': 0, '一': 1, '二': 2, '两': 2, '三': 3, '四': 4,
    '五': 5, '六': 6, '七': 7, '八': 8, '九': 9,
}
_中文单位值 = {'十': 10, '百': 100, '千': 1000, '万': 10000}


def _中文数字转整数(文本: str) -> Optional[int]:
    """把常见中文章节序号转成正整数 (支持到万位)。"""
    if not 文本:
        return None
    总计 = 0
    万段 = 0
    当前 = 0
    for ch in 文本:
        if ch in _中文数字值:
            当前 = _中文数字值[ch]
        elif ch in _中文单位值:
            单位 = _中文单位值[ch]
            if 单位 == 10000:
                万段 = (万段 + 当前) * 10000 if (万段 + 当前) else 10000
                总计 += 万段
                万段 = 0
                当前 = 0
            else:
                if 当前 == 0 and 单位 == 10:
                    当前 = 1
                万段 += 当前 * 单位
                当前 = 0
        else:
            return None
    结果 = 总计 + 万段 + 当前
    return 结果 if 结果 > 0 else None


def 提取章号(标题: str) -> Optional[int]:
    """从章节标题提取 1-based 章号；无法识别时返回 None。"""
    t = str(标题 or '').strip()
    if t.startswith('## '):
        t = t[3:].strip()
    if not t:
        return None
    for pat in _章号正则列表:
        m = pat.search(t)
        if m:
            try:
                val = int(m.group(1))
                if val > 0:
                    return val
            except (TypeError, ValueError):
                pass  # 刻意静默: 数字段无法转 int 时继续尝试后续章号规则
    m_cn = _中文章号_RE.search(t)
    if m_cn:
        return _中文数字转整数(m_cn.group(1))
    return None


def 规划分段(总章数: int, 每段章数: int = 300,
             起始章: int = 1, 结束章: int = None) -> list[tuple[int, int]]:
    """把 [起始章, 结束章] 切分为等步长区间 [(起, 止), ...]。"""
    总 = int(总章数)
    if 总 < 1:
        raise ValueError(f'总章数必须 >= 1, 当前={总章数}')
    步长 = int(每段章数)
    if 步长 < 1:
        raise ValueError(f'每段章数必须 >= 1, 当前={每段章数}')
    起 = max(1, int(起始章 or 1))
    止 = 总 if 结束章 is None else min(总, int(结束章))
    if 止 < 起:
        raise ValueError(f'结束章({止}) 不能小于 起始章({起})')
    段列表 = []
    cur = 起
    while cur <= 止:
        seg_end = min(cur + 步长 - 1, 止)
        段列表.append((cur, seg_end))
        cur = seg_end + 1
    return 段列表


def 解析TXT章节(文本: str) -> list[dict]:
    """按 '## ' 行切分 TXT 正文为结构化章节列表。"""
    if not 文本:
        return []
    结果 = []
    for 块 in re.split(r'(?m)^## ', 文本):
        if not 块.strip():
            continue
        # 跳过合并产物顶部以 "# " 开头的元信息头
        if 块.lstrip().startswith('# ') and not 结果 and '## ' not in 块:
            continue
        首行, _, 正文 = 块.partition('\n')
        标题 = 首行.strip()
        # 第一块可能是文件头 (# 书名...) 而不是章节，确保只收 ## 开头的块
        正文净 = 正文.strip()
        if 正文净 == _占位正文:
            正文净 = ''
        结果.append({
            '序号': len(结果) + 1,
            '章号': 提取章号(标题),
            '标题': 标题,
            '正文': 正文净,
        })
    # 若文本首部存在非 "## " 开头的注释头，split 第一段会不含 "## "
    if not 文本.lstrip().startswith('## ') and 结果:
        首段正文 = 文本.lstrip()
        # re.split(r'(?m)^## ', ...) 在首行非 "## " 时，第 0 块是前导注释/空白
        前导 = re.split(r'(?m)^## ', 文本)[0]
        if 前导.strip() and 结果[0]['标题'] == 前导.strip().splitlines()[0].strip():
            结果.pop(0)
            for idx, item in enumerate(结果, 1):
                item['序号'] = idx
    return 结果


def 聚类缺口窗口(缺口章号列表: list[int], 最大跨度: int = 10,
                 合并间隔: int = 3) -> list[tuple[int, int]]:
    """将零散缺口章号聚类为紧凑抓取区间，减少目录重复枚举次数。"""
    数字 = sorted({int(x) for x in (缺口章号列表 or []) if int(x) >= 1})
    if not 数字:
        return []
    跨度 = max(1, int(最大跨度 or 1))
    间隔 = max(0, int(合并间隔 if 合并间隔 is not None else 0))
    窗口 = []
    左 = 右 = 数字[0]
    for n in 数字[1:]:
        if (n - 右) <= (间隔 + 1) and (n - 左 + 1) <= 跨度:
            右 = n
        else:
            窗口.append((左, 右))
            左 = 右 = n
    窗口.append((左, 右))
    return 窗口


def _原子写文本(目标路径: Path, 内容: str) -> None:
    """tmp + os.replace 原子写文本文件。"""
    目标路径 = Path(目标路径).resolve()
    目标路径.parent.mkdir(parents=True, exist_ok=True)
    tmp = 目标路径.with_name(
        f'{目标路径.name}.tmp.{os.getpid()}.{threading.get_ident()}')
    tmp.write_text(内容, encoding='utf-8')
    os.replace(tmp, 目标路径)


def _安全书名(书名: str, catalog_url: str = '') -> str:
    """复用 爬虫.py 的文件名安全清洗与退化回退口径。"""
    取名 = str(书名 or '').strip()
    try:
        from 爬虫 import _书名已退化, _从URL取书标识
        if _书名已退化(取名):
            标识 = _从URL取书标识(catalog_url)
            if 标识:
                取名 = f'未识别书名_{标识}'
    except Exception as _e:
        _log.debug(f'裸 except 吞异常: {type(_e).__name__}: {_e}')
    安全名 = re.sub(r'[<>:"/\\|?*]', '_', 取名)
    安全名 = re.sub(r'_+', '_', 安全名).strip('_')[:80]
    return 安全名 or '未命名'


def 扫描分段文件(目录: str, 书名: str = None,
                 含隔离区: bool = False) -> list[Path]:
    """扫描目录中匹配 `*_第A-B章.txt` 的分段产物并按起止章号排序。"""
    根 = Path(目录)
    if not 根.is_dir():
        return []
    候选目录 = [根]
    if 含隔离区 and (根 / '_已去重').is_dir():
        候选目录.append(根 / '_已去重')
    安全前缀 = _安全书名(书名) if 书名 else None
    结果 = []
    for d in 候选目录:
        for p in d.iterdir():
            if not p.is_file():
                continue
            if p.name.endswith('.质检报告.txt'):
                continue
            m = _分段文件_RE.match(p.name)
            if not m:
                continue
            if 安全前缀 and m.group(1) != 安全前缀 and m.group(1) != str(书名):
                continue
            结果.append((int(m.group(2)), int(m.group(3)), p.name, p))
    结果.sort(key=lambda it: (it[0], it[1], it[2]))
    return [it[3] for it in 结果]


def _排版一章(标题: str, 正文: str, 缩进: bool) -> str:
    try:
        from 目录链接工具 import _排版章节文本
        return _排版章节文本(标题, 正文, 缩进=缩进)
    except Exception as _e:
        _log.debug(f'裸 except 吞异常: {type(_e).__name__}: {_e}')
        if not 正文:
            return f'## {标题}\n\n'
        段 = [ln.strip().lstrip('\u3000') for ln in 正文.splitlines() if ln.strip()]
        if 缩进:
            段 = ['\u3000\u3000' + x for x in 段]
        return f'## {标题}\n\n' + '\n\n'.join(段) + '\n\n'


def _有效字数(正文: str) -> int:
    if not 正文 or 正文.strip() == _占位正文:
        return 0
    return len(正文.strip())


def 合并分段(分段文件列表, 输出路径: str, *, 书名: str = '',
             期望总章数: int = None, 缩进: bool = None,
             写缺口报告: bool = True) -> dict:
    """合并多个分段/全本 TXT，同章号保留有效正文最长的一份，并输出缺口报告。"""
    if 缩进 is None:
        try:
            from 目录链接工具 import _读txt缩进配置
            缩进 = _读txt缩进配置()
        except Exception:
            缩进 = True
    文件们 = [Path(p) for p in (分段文件列表 or []) if Path(p).is_file()]
    章表: dict[int, tuple[str, str]] = {}
    无号章: dict[str, str] = {}
    最大段止 = 0

    for p in 文件们:
        文本 = p.read_text(encoding='utf-8-sig', errors='replace')
        章节们 = 解析TXT章节(文本)
        m = _分段文件_RE.match(p.name)
        段起 = int(m.group(2)) if m else None
        段止 = int(m.group(3)) if m else None
        if 段止:
            最大段止 = max(最大段止, 段止)
        偏移对齐 = (
            段起 is not None and 段止 is not None
            and len(章节们) == (段止 - 段起 + 1)
        )
        for idx, ch in enumerate(章节们):
            号 = ch['章号']
            if 号 is None and 偏移对齐:
                号 = 段起 + idx
            题 = ch['标题']
            文 = ch['正文']
            if 号 is not None:
                旧 = 章表.get(号)
                if 旧 is None or _有效字数(文) > _有效字数(旧[1]):
                    章表[号] = (题, 文)
            else:
                旧文 = 无号章.get(题)
                if 旧文 is None or _有效字数(文) > _有效字数(旧文):
                    无号章[题] = 文

    目标总数 = int(期望总章数) if 期望总章数 else max(max(章表.keys(), default=0), 最大段止)
    缺章 = [n for n in range(1, 目标总数 + 1) if n not in 章表] if 目标总数 else []
    空章 = [n for n in sorted(章表) if _有效字数(章表[n][1]) == 0]

    输出块 = []
    for n in sorted(章表):
        题, 文 = 章表[n]
        输出块.append(_排版一章(题, 文 if _有效字数(文) > 0 else '', bool(缩进)))
    for 题, 文 in 无号章.items():
        输出块.append(_排版一章(题, 文 if _有效字数(文) > 0 else '', bool(缩进)))

    目标 = Path(输出路径)
    _原子写文本(目标, ''.join(输出块))

    总字数 = sum(_有效字数(v[1]) for v in 章表.values()) + sum(
        _有效字数(v) for v in 无号章.values())
    有正文 = (len(章表) - len(空章)) + sum(1 for v in 无号章.values() if _有效字数(v) > 0)

    报告路径_str = ''
    if 写缺口报告:
        报告路径 = 目标.with_name(目标.stem + '_缺口报告.txt')
        大小mb = 目标.stat().st_size / 1024 / 1024 if 目标.is_file() else 0.0
        行 = [
            f'# 缺口审计报告 — {书名 or 目标.stem}',
            '',
            f'- 扫描文件: {len(文件们)}',
            f'- 收录章节: {len(章表) + len(无号章)}' + (f' / {目标总数}' if 目标总数 else ''),
            f'- 有正文章: {有正文}',
            f'- 缺章数: {len(缺章)}',
            f'- 空正文章: {len(空章)}',
            f'- 正文总字数: {总字数:,}',
            f'- 输出大小: {大小mb:.2f} MB',
            '',
        ]
        if 缺章:
            行 += ['## 缺章', '', '、'.join(f'第{n}章' for n in 缺章), '']
        if 空章:
            行 += ['## 空正文章', '', '、'.join(f'第{n}章' for n in 空章), '']
        _原子写文本(报告路径, '\n'.join(行))
        报告路径_str = str(报告路径)

    return {
        '输出文件': str(目标),
        '缺口报告': 报告路径_str,
        '扫描文件数': len(文件们),
        '期望总章数': 目标总数,
        '收录章数': len(章表) + len(无号章),
        '有正文': 有正文,
        '缺章': 缺章,
        '空章': 空章,
        '总字数': 总字数,
    }


def 审计缺口(文件路径: str, 期望总章数: int = None) -> dict:
    """审计单个 TXT 的缺章、空章及建议补缺窗口。"""
    p = Path(文件路径)
    if not p.is_file():
        raise FileNotFoundError(f'文件不存在: {文件路径}')
    文本 = p.read_text(encoding='utf-8-sig', errors='replace')
    章节们 = 解析TXT章节(文本)
    号表: dict[int, str] = {}
    for ch in 章节们:
        号 = ch['章号']
        if 号 is not None:
            if 号 not in 号表 or _有效字数(ch['正文']) > _有效字数(号表[号]):
                号表[号] = ch['正文']
    目标总数 = int(期望总章数) if 期望总章数 else max(号表.keys(), default=len(章节们))
    缺章 = [n for n in range(1, 目标总数 + 1) if n not in 号表] if 目标总数 else []
    空章 = [n for n in sorted(号表) if _有效字数(号表[n]) == 0]
    待补 = sorted(set(缺章) | set(空章))
    总字数 = sum(_有效字数(ch['正文']) for ch in 章节们)
    有正文 = sum(1 for ch in 章节们 if _有效字数(ch['正文']) > 0)
    return {
        '文件路径': str(p),
        '期望总章数': 目标总数,
        '收录章数': len(章节们),
        '有正文': 有正文,
        '缺章': 缺章,
        '空章': 空章,
        '缺口合并': 聚类缺口窗口(待补),
        '总字数': 总字数,
    }


def _分片等待(秒: float, stop_event=None) -> bool:
    """可被 stop_event 立即打断的等待；被打断返回 True。"""
    if 秒 <= 0:
        return bool(stop_event is not None and stop_event.is_set())
    if stop_event is not None:
        return bool(stop_event.wait(秒))
    time.sleep(秒)
    return False


def _解析输出根(输出目录: Optional[str]) -> Path:
    from _path_utils import get_default_output_dir, resolve_output_dir
    if 输出目录:
        根 = Path(resolve_output_dir(输出目录))
    else:
        根 = Path(get_default_output_dir())
    根.mkdir(parents=True, exist_ok=True)
    return 根


def 运行分段抓取(catalog_url: str, *, 每段: int = 300, 段间等待: float = 10.0,
                 输出目录: str = None, 总章数: int = None,
                 起始章: int = 1, 结束章: int = None,
                 自动合并: bool = True, 自动补缺: bool = True,
                 补缺轮次: int = 1, 补缺窗口最大跨度: int = 10,
                 threads: int = None, delay: float = None,
                 stop_event=None, export_epub: bool = False,
                 txt_indent=None, resume: bool = True) -> dict:
    """分段抓取长书：目录探测 → 按段续跑 → 自动合并 → 缺口自动补抓 → 登记书架/清单。"""
    from sites_config import validate_public_url
    validate_public_url(catalog_url)

    import 爬虫 as _爬虫
    catalog_url = _爬虫._规范化目录URL(catalog_url)
    输出根 = _解析输出根(输出目录)

    # 先探测目录与书名 (只请求一次目录)
    探测蛛 = _爬虫.NovelSpider(_爬虫.get_base_url(catalog_url))
    try:
        novel_title = 探测蛛.get_novel_title(catalog_url)
        chapters = 探测蛛.get_chapter_list(catalog_url, True)
        if not chapters and not 总章数:
            try:
                from 死书处理 import 判定死书, 死书错误
                dead = 判定死书(
                    页面为空=getattr(探测蛛, '_目录页为空', False),
                    书名=novel_title, 章节数=0,
                    网络异常文本=getattr(探测蛛, 'last_request_error', ''),
                    状态码=getattr(探测蛛, 'last_status_code', 0),
                    已抓章节=0,
                )
                raise 死书错误(dead['类型'], dead['原因'], catalog_url,
                                 dead.get('网站失效', False),
                                 dead.get('状态码', 0),
                                 dead.get('已抓章节', 0),
                                 dead.get('页面为空', False))
            except ImportError:
                raise RuntimeError('未提取到任何章节，无法开始分段抓取')
        探测总数 = len(chapters)
    finally:
        探测蛛.close()

    目标总数 = int(总章数) if 总章数 else 探测总数
    if 目标总数 < 1:
        raise RuntimeError('目标总章数 < 1，无法分段抓取')

    安全名 = _安全书名(novel_title, catalog_url)
    _任务事件.发布('标题', 标题=novel_title)

    实际起 = max(1, int(起始章 or 1))
    实际止 = 目标总数 if 结束章 is None else min(目标总数, int(结束章))
    段们 = 规划分段(目标总数, 每段章数=每段, 起始章=实际起, 结束章=实际止)
    分段目录 = 输出根 / f'_分段_{安全名}'
    分段目录.mkdir(parents=True, exist_ok=True)

    _log.info(f'[分段] 开始《{novel_title}》: 第 {实际起}-{实际止} 章 (共 {目标总数} 章), '
              f'切为 {len(段们)} 段 (每段 {每段} 章) → {分段目录}')

    完成章累计 = 0
    范围总数 = 实际止 - 实际起 + 1
    已停止 = False
    成功段 = 0

    for idx, (seg_a, seg_b) in enumerate(段们, 1):
        if stop_event is not None and stop_event.is_set():
            已停止 = True
            break
        段期待 = seg_b - seg_a + 1
        段文件 = 分段目录 / f'{安全名}_第{seg_a}-{seg_b}章.txt'
        检查点 = Path(str(段文件) + '.checkpoint.json')
        if resume and 段文件.is_file() and not 检查点.exists():
            已有 = 解析TXT章节(段文件.read_text(encoding='utf-8-sig', errors='replace'))
            有效 = sum(1 for c in 已有 if _有效字数(c['正文']) > 0)
            if len(已有) >= 段期待 and 有效 > 0:
                成功段 += 1
                完成章累计 += 段期待
                _log.info(f'[分段] [{idx}/{len(段们)}] 第{seg_a}-{seg_b}章 已完整落盘，跳过')
                _任务事件.发布('进度', 当前=min(完成章累计, 范围总数), 总数=范围总数)
                continue

        _log.info(f'[分段] [{idx}/{len(段们)}] 正在抓取第 {seg_a}-{seg_b} 章...')
        段蛛 = _爬虫.NovelSpider(_爬虫.get_base_url(catalog_url))
        try:
            段蛛.run(
                catalog_url,
                sort_chapters=True,
                output_dir=str(分段目录),
                resume=resume,
                show_progress=False,
                chapter_range=(seg_a, seg_b),
                threads=threads,
                delay=delay,
                stop_event=stop_event,
                unique_title=False,
                novel_title=novel_title,
                export_epub=False,
                txt_indent=txt_indent,
                dedupe=False,
            )
            if getattr(段蛛, 'last_aborted', False) or (
                    stop_event is not None and stop_event.is_set()):
                已停止 = True
                break
            成功段 += 1
        finally:
            段蛛.close()

        完成章累计 += 段期待
        _任务事件.发布('进度', 当前=min(完成章累计, 范围总数), 总数=范围总数)
        if idx < len(段们) and _分片等待(段间等待, stop_event):
            已停止 = True
            break

    合并结果 = None
    补缺窗口数 = 0
    全区间 = (实际起 == 1 and 实际止 == 目标总数)
    目标全本名 = f'{安全名}.txt' if 全区间 else f'{安全名}_第{实际起}-{实际止}章.txt'
    全本路径 = 输出根 / 目标全本名

    if not 已停止 and 自动合并:
        分段列表 = 扫描分段文件(str(分段目录), 书名=安全名, 含隔离区=True)
        合并结果 = 合并分段(
            分段列表, str(全本路径), 书名=novel_title,
            期望总章数=(目标总数 if 全区间 else None),
            缩进=txt_indent, 写缺口报告=True,
        )
        _log.info(f'[分段] 合并完成: 有正文 {合并结果["有正文"]}, '
                  f'缺章 {len(合并结果["缺章"])}, 空章 {len(合并结果["空章"])}')

        if 自动补缺 and 补缺轮次 > 0:
            for 轮 in range(1, int(补缺轮次) + 1):
                if stop_event is not None and stop_event.is_set():
                    已停止 = True
                    break
                待补 = sorted(set(合并结果['缺章']) | set(合并结果['空章']))
                if not 待补:
                    break
                窗口们 = 聚类缺口窗口(待补, 最大跨度=补缺窗口最大跨度)
                _log.info(f'[分段-补缺] 第 {轮} 轮: {len(待补)} 章缺口 → {len(窗口们)} 个窗口 {窗口们}')
                for w_a, w_b in 窗口们:
                    if stop_event is not None and stop_event.is_set():
                        已停止 = True
                        break
                    补蛛 = _爬虫.NovelSpider(_爬虫.get_base_url(catalog_url))
                    try:
                        补蛛.run(
                            catalog_url,
                            sort_chapters=True,
                            output_dir=str(分段目录),
                            resume=False,
                            show_progress=False,
                            chapter_range=(w_a, w_b),
                            threads=threads,
                            delay=delay,
                            stop_event=stop_event,
                            unique_title=False,
                            novel_title=novel_title,
                            export_epub=False,
                            txt_indent=txt_indent,
                            dedupe=False,
                        )
                    finally:
                        补蛛.close()
                    补缺窗口数 += 1
                    if stop_event is not None and stop_event.is_set():
                        已停止 = True
                        break
                分段列表 = 扫描分段文件(str(分段目录), 书名=安全名, 含隔离区=True)
                合并结果 = 合并分段(
                    分段列表, str(全本路径), 书名=novel_title,
                    期望总章数=(目标总数 if 全区间 else None),
                    缩进=txt_indent, 写缺口报告=True,
                )

    if not 已停止 and 合并结果 is not None:
        if 全区间:
            try:
                from 书架 import 记录 as _书架记录
                _书架记录(novel_title, catalog_url, str(全本路径))
            except Exception as _e:
                _log.debug(f'裸 except 吞异常: {type(_e).__name__}: {_e}')
        try:
            from 网站清单 import 记录 as _清单记录, 域名网站名
            _清单记录(catalog_url, 域名网站名(catalog_url), novel_title)
        except Exception as _e:
            _log.debug(f'裸 except 吞异常: {type(_e).__name__}: {_e}')
        if export_epub and 全本路径.is_file() and 合并结果.get('有正文', 0) > 0:
            try:
                from epub_exporter import txt_to_epub
                txt_to_epub(str(全本路径), title=novel_title, source_url=catalog_url)
            except Exception as _e:
                _log.info(f'[epub] 分段全本导出异常(不影响文本产物): {_e}')
        _任务事件.发布('输出文件', 路径=str(全本路径))
        _任务事件.发布('完成', 章节数=合并结果.get('有正文', 0))

    return {
        '书名': novel_title,
        '总段数': len(段们),
        '成功段数': 成功段,
        '已停止': 已停止,
        '补缺窗口数': 补缺窗口数,
        '分段目录': str(分段目录),
        '输出文件': str(全本路径) if (合并结果 and 全本路径.is_file()) else '',
        '合并': 合并结果,
    }


def 补缺全本(全本路径: str, catalog_url: str, *, 期望总章数: int = None,
             最大跨度: int = 10, 间隔秒: float = 5.0,
             threads: int = None, delay: float = None,
             stop_event=None, txt_indent=None) -> dict:
    """对已有全本 TXT 审计缺章/空章并原地补抓回填。"""
    from sites_config import validate_public_url
    validate_public_url(catalog_url)
    目标 = Path(全本路径).resolve()
    if not 目标.is_file():
        raise FileNotFoundError(f'全本文件不存在: {全本路径}')

    import 爬虫 as _爬虫
    catalog_url = _爬虫._规范化目录URL(catalog_url)

    审计 = 审计缺口(str(目标), 期望总章数=期望总章数)
    窗口们 = 聚类缺口窗口(sorted(set(审计['缺章']) | set(审计['空章'])), 最大跨度=最大跨度)
    if not 窗口们:
        _log.info(f'[补缺] {目标.name} 无缺章或空章，无需补抓')
        return {'输出文件': str(目标), '补抓窗口数': 0, '审计前': 审计, '合并': None}

    临时目录 = 目标.parent / f'_补缺_{目标.stem}_{os.getpid()}'
    临时目录.mkdir(parents=True, exist_ok=True)
    已补 = 0
    _log.info(f'[补缺] {目标.name} 检测到缺口窗口 {len(窗口们)} 个: {窗口们}')
    try:
        for idx, (w_a, w_b) in enumerate(窗口们, 1):
            if stop_event is not None and stop_event.is_set():
                break
            蛛 = _爬虫.NovelSpider(_爬虫.get_base_url(catalog_url))
            try:
                蛛.run(
                    catalog_url,
                    sort_chapters=True,
                    output_dir=str(临时目录),
                    resume=False,
                    show_progress=False,
                    chapter_range=(w_a, w_b),
                    threads=threads,
                    delay=delay,
                    stop_event=stop_event,
                    unique_title=False,
                    novel_title=目标.stem,
                    export_epub=False,
                    txt_indent=txt_indent,
                    dedupe=False,
                )
            finally:
                蛛.close()
            已补 += 1
            if idx < len(窗口们) and _分片等待(间隔秒, stop_event):
                break

        补抓文件 = 扫描分段文件(str(临时目录))
        合并结果 = 合并分段(
            [目标] + 补抓文件, str(目标), 书名=目标.stem,
            期望总章数=审计['期望总章数'], 缩进=txt_indent, 写缺口报告=True,
        )
    finally:
        shutil.rmtree(临时目录, ignore_errors=True)

    return {'输出文件': str(目标), '补抓窗口数': 已补, '审计前': 审计, '合并': 合并结果}
