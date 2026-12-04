# -*- coding: utf-8 -*-
"""批量清洗已有 TXT (2026-11-14)。

**来历**: 实盘审阅一本 107 章的转载书时, 成品里混着 10 个整章重复、45 章
"正文首段又写一遍章名"、40 行盗版水印、12 行无关书名广告、作者附言、引号
方向错与错字。`爬虫.clean_content` 只在**抓取时**生效, 已经落盘的 TXT 没人
管得了 —— 本脚本用同一套规则 (内容清洗 + 目录链接工具) 回洗历史文件。

**与抓取链的区别**:
  · 逐段调用 `内容清洗.清洗`, 不把整章拼成一页再洗 —— 保住原有分段;
  · 章级去重用 `章指纹` (归一化后完全一致) 判, 命中即整章跳过并记报告;
  · 章标题统一走 `清洗章标题` (去平台字段/加更标记/粘连章号);
  · 写盘统一走 `_排版章节文本` (段首两全角空格 + 段间空行)。

用法:
    python 脚本/清洗历史TXT.py <输入.txt> [输出.txt] [--不重编号]

输出:
    · 清洗后的 TXT (默认 "<输入名>-清洗版.txt")
    · 同名 .json 报告 (删了哪些章/哪些行、截断行清单、清洗统计)
"""
import json
import re
import sys
from pathlib import Path

_根 = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_根 / '源码'))

from 内容清洗 import (                                    # noqa: E402
    清洗, 清洗章标题, 去重章名段落, 章指纹, 检测截断行,
)
from 目录链接工具 import _排版章节文本                    # noqa: E402


def 切章(文本: str):
    """按 '## ' 行切章; 没有标题行时整篇当一章。"""
    行 = 文本.splitlines()
    章 = []
    for 行文 in 行:
        if 行文.startswith('## '):
            章.append({'标题': 清洗章标题(行文), '段落': []})
        elif 行文.strip():
            if not 章:
                章.append({'标题': '正文', '段落': []})
            章[-1]['段落'].append(行文.strip().lstrip('\u3000'))
    return 章


def _书名样式(行: str) -> bool:
    """像"无关书名广告"的行 (2026-11-14 实盘: 广告块里夹着 4-6 行书名)。"""
    s = (行 or '').strip()
    if not s or len(s) > 32:
        return False
    if any(c in s for c in '。！？…“”'):
        return False
    return any(c in s for c in '，,！!') or len(s) <= 12


def _标题归一(t: str) -> str:
    """标题/段落比对用归一 (去空白与标点)。"""
    s = re.sub(r'[\s\u3000]+', '', t or '')
    return ''.join(ch for ch in s if ch not in '、，。！？：；“”‘’「」『』()（）【】…—·,.;:!?"\'')


def _作者招揽(行: str) -> bool:
    """作者对读者喊话 ("大家都不想看…吗，我还挺想写的，嘿嘿")。"""
    s = (行 or '').strip()
    if not s or len(s) > 40 or '“' in s or '”' in s:
        return False
    return s.startswith(('大家', '各位', '读者', '书友'))


def _近似重复(甲: list, 乙: list) -> bool:
    """两章清洗后正文的段落集合重合率是否 ≥90% (容忍重复章尾部的广告残留)。"""
    if not 甲 or not 乙:
        return False
    if min(len(甲), len(乙)) < 12:
        return False
    短, 长 = (甲, 乙) if len(甲) <= len(乙) else (乙, 甲)
    重合 = len(set(短) & set(长))
    return 重合 >= 0.9 * len(短)


def 清洗文件(输入路径, 输出路径, 重编号=True):
    """清洗一个 TXT 并写出报告; 返回报告 dict。"""
    原 = Path(输入路径).read_text(encoding='utf-8', errors='replace')
    章 = 切章(原)

    报告 = {'输入': str(输入路径), '输出': str(输出路径), '章节数_原': len(章),
            '章节数_保留': 0, '重复章': [], '清洗统计': {}, '截断行': [],
            '结构异常': []}
    已见 = {}
    已见段 = {}
    块 = []
    序号 = 0
    全部标题归一 = {_标题归一(c['标题']) for c in 章 if c['标题']}

    for 章数据 in 章:
        标题 = 章数据['标题']
        段落 = list(章数据['段落'])

        # 正文首段重复/粘连章名 (必须在逐段清洗前做: 清洗会合并碎片段)
        段落, _ = 去重章名段落(标题, 段落)

        净段 = []
        上段是广告 = False
        for 段 in 段落:
            出, 统计 = 清洗(段)
            for k, v in 统计.items():
                报告['清洗统计'][k] = 报告['清洗统计'].get(k, 0) + v
            行文集 = [x.strip() for x in (出 or '').split('\n') if x.strip()]
            # 章名残片 (非首段): 段落归一后等于**任一**章标题 → 是采集器粘进来的章名
            过滤后 = []
            for 行文 in 行文集:
                if _作者招揽(行文):
                    报告['清洗统计']['作者招揽'] = 报告['清洗统计'].get('作者招揽', 0) + 1
                    continue
                if _标题归一(行文) in 全部标题归一 or (
                        len(_标题归一(行文)) >= 6 and any(
                            _标题归一(行文).startswith(t) or t.startswith(_标题归一(行文))
                            for t in 全部标题归一)):
                    报告['清洗统计']['章名残片'] = 报告['清洗统计'].get('章名残片', 0) + 1
                    continue
                过滤后.append(行文)
            行文集 = 过滤后
            本段是广告 = bool(
                统计.get('广告行') or 统计.get('水印') or 统计.get('附言行')
                or 统计.get('标题残片'))
            # 广告块连带: 紧跟在被删广告行后面的"书名样式"短行一并删
            if 上段是广告 and 行文集 and _书名样式(行文集[0]):
                报告['清洗统计']['广告书名'] = 报告['清洗统计'].get('广告书名', 0) + 1
                行文集 = []
                本段是广告 = True
            上段是广告 = 本段是广告
            for 行文 in 行文集:
                净段.append(行文)

        # 整章重复: 用**清洗后**正文判 (样本里重复章尾部常带广告/附言,
        # 直接对原文取指纹会漏判 —— 实测 41/42 章就因此漏了 1 对);
        # 另外用段落集合重合率兜底 (广告尾巴会让指纹不一致)。
        指纹 = 章指纹('\n'.join(净段))
        重复于 = None
        if 指纹 and 指纹 in 已见:
            重复于 = 已见[指纹]
        else:
            for 旧标题, 旧段 in 已见段.items():
                if _近似重复(净段, 旧段):
                    重复于 = 旧标题
                    break
        if 重复于:
            报告['重复章'].append({'原章': 标题, '重复于': 重复于})
            continue

        # 行级残留: 空章 / 标题残留 / 数字章名残片
        if not 净段:
            报告['结构异常'].append({'章': 标题, '问题': '清洗后为空'})
            continue

        if 指纹:
            已见[指纹] = 标题
        已见段[标题] = 净段

        序号 += 1
        新标题 = f'第{序号}章 {标题}' if 重编号 else 标题
        块.append(_排版章节文本(新标题, '\n'.join(净段), 缩进=True))
        for i, 行文 in enumerate(净段, 1):
            if 检测截断行(行文):
                报告['截断行'].append({'章': 新标题, '段': i, '文': 行文[:60]})

    输出 = Path(输出路径)
    输出.write_text(''.join(块).rstrip() + '\n', encoding='utf-8')
    报告['章节数_保留'] = 序号

    Path(str(输出) + '.json').write_text(
        json.dumps(报告, ensure_ascii=False, indent=1), encoding='utf-8')
    return 报告


def main(argv):
    if len(argv) < 2:
        print('用法: python 脚本/清洗历史TXT.py <输入.txt> [输出.txt] [--不重编号]')
        return 2
    输入 = argv[1]
    重编号 = '--不重编号' not in argv
    输出 = next((a for a in argv[2:] if not a.startswith('--')),
                str(Path(输入).with_name(Path(输入).stem + '-清洗版.txt')))
    报告 = 清洗文件(输入, 输出, 重编号)
    print(f"章节 {报告['章节数_原']} -> {报告['章节数_保留']}"
          f" (重复章 {len(报告['重复章'])}), 输出 {输出}")
    print('清洗统计:', {k: v for k, v in 报告['清洗统计'].items() if v})
    if 报告['截断行']:
        print(f"⚠️ 截断行 {len(报告['截断行'])} 处 (原文缺失, 需人工/换源):")
        for x in 报告['截断行'][:5]:
            print('   ', x['章'], '|', x['文'])
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
