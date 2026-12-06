# -*- coding: utf-8 -*-
"""书架清单: 记录已抓取小说 (标题/目录URL/输出文件), 供"一键更新"复用

设计 (对齐 ying-ck record.json / fanqienovel-downloader 一键更新):
  - 每次抓取成功 (run_crawl full/range) 自动登记一本书到 数据/书架.json
  - "一键更新"遍历书架, 对每本以 增量+断点续传 方式重新抓取,
    已抓取且内容未变化的章节自动跳过 (爬取历史模块判定), 减少重复请求
"""
import json
import os
import time
import threading
from pathlib import Path

try:
    from _path_utils import get_state_root
except Exception:
    get_state_root = None

_io_lock = threading.Lock()


def 书架路径() -> str:
    """数据/书架.json (BASE_DIR 下的运行时数据目录)"""
    if get_state_root is not None:
        base = get_state_root()
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = os.path.join(base, "数据", "书架.json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def 加载() -> list:
    """读取书架清单; 损坏/不存在时返回空列表"""
    try:
        with open(书架路径(), 'r', encoding='utf-8') as f:
            items = json.load(f)
        return items if isinstance(items, list) else []
    except Exception:
        return []


def 保存(items) -> bool:
    """整体写回书架清单 (tmp + os.replace 原子替换, 防写一半损坏。

    M1 修复: 旧实现直接 write_text, 崩溃/断电可致 书架.json 损坏 →
    加载() 静默返回空列表, 全部书架记录无痕丢失。对齐 爬取历史/风控事件 模式。"""
    try:
        p = Path(书架路径()).resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + '.tmp')
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2),
                       encoding='utf-8')
        from 文件锁 import 写锁
        with 写锁(str(p)):      # R03: 跨进程串行写
            os.replace(tmp, p)
        return True
    except Exception:
        return False


def 记录(标题: str, 目录URL: str, 输出文件: str = '', 品类: str = '小说',
         品类参数: dict = None) -> None:
    """按 (目录URL, 品类) upsert 一条书架记录 (同一作品不重复, 同 URL 跨品类共存)"""
    if not 目录URL:
        return
    目标品类 = 品类 or '小说'
    with _io_lock:
        items = 加载()
        now = time.strftime('%Y-%m-%d %H:%M:%S')
        for it in items:
            if (it.get('目录URL') == 目录URL
                    and (it.get('品类') or '小说') == 目标品类):
                if 标题:
                    it['标题'] = 标题
                if 输出文件:
                    it['输出文件'] = 输出文件
                it['品类'] = 目标品类
                if isinstance(品类参数, dict) and 品类参数:
                    it['品类参数'] = dict(品类参数)
                it['最后更新'] = now
                break
        else:
            新项 = {'标题': 标题, '目录URL': 目录URL,
                    '输出文件': 输出文件 or '',
                    '品类': 目标品类,
                    '最后更新': now}
            if isinstance(品类参数, dict) and 品类参数:
                新项['品类参数'] = dict(品类参数)
            items.append(新项)
        保存(items)


def 移除(目录URL: str, 品类: str = None) -> bool:
    """从书架移除一条记录 (按目录URL, 可选按品类过滤)。命中并落盘返回 True。

    2026-10-02: 返回值由 None 改为 bool (死书处理需要区分"删掉了"与
    "本来就没有"); 全工程此前无任何调用方, 改返回类型零破坏。
    """
    with _io_lock:
        items = 加载()
        if 品类 is None:
            留 = [it for it in items if it.get('目录URL') != 目录URL]
        else:
            目标品类 = 品类 or '小说'
            留 = [it for it in items
                 if not (it.get('目录URL') == 目录URL
                         and (it.get('品类') or '小说') == 目标品类)]
        if len(留) == len(items):
            return False
        return 保存(留)


def 列出(品类: str = None) -> list:
    """返回书架清单副本 (按最后更新倒序, 可选按品类过滤)"""
    items = 加载()
    if 品类 is not None:
        目标品类 = 品类 or '小说'
        items = [it for it in items if (it.get('品类') or '小说') == 目标品类]
    items.sort(key=lambda it: it.get('最后更新', ''), reverse=True)
    return items
