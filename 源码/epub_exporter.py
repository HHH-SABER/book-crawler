# -*- coding: utf-8 -*-
"""EPUB 导出器: 把爬虫生成的 txt (## 章节标题 + 正文) 转为 EPUB (ebooklib)

章节格式与爬虫输出一致: 每章以 "## " 开头, 其后为正文 (每行一段)。
转换失败返回 None 并打印原因, 绝不抛出影响主流程。

用法:
    from epub_exporter import txt_to_epub
    epub_path = txt_to_epub('小说.txt', title='小说名', author='')
"""
import html
import io
import os
import re
import time
import uuid

try:
    from ebooklib import epub
    _ebooklib_ok = True
except Exception:
    epub = None
    _ebooklib_ok = False

try:
    import 日志 as _app_log
    _log = _app_log.get('epub')
except Exception:
    import logging
    _log = logging.getLogger('epub')

_卷标独立_RE = re.compile(
    r'^(?:第[0-9一二三四五六七八九十百千万两]+卷|卷[0-9一二三四五六七八九十百千万两]+'
    r'|番外(?:篇|卷)?|外传|序卷|终卷)(?:[\s:：·\-—].*)?$'
)
_卷前缀_RE = re.compile(
    r'^((?:第[0-9一二三四五六七八九十百千万两]+卷|卷[0-9一二三四五六七八九十百千万两]+)'
    r'(?:\s+[^\s第]{1,16})?)\s*[:：\-—·\s]+'
    r'(第[0-9一二三四五六七八九十百千万两]+[章回节].*)$'
)
_封面图片后缀 = {'.jpg', '.jpeg', '.png', '.webp'}


def is_available() -> bool:
    """ebooklib 是否可用 (未安装时跳过导出)"""
    return _ebooklib_ok


def parse_txt_chapters(txt_path: str, encoding: str = 'utf-8'):
    """把 txt 解析为 [(章节标题, 正文), ...]; 解析失败返回空列表"""
    chapters = []
    cur_title, cur_lines = None, []
    try:
        with open(txt_path, 'r', encoding=encoding, errors='replace') as f:
            for ln in f:
                ln = ln.rstrip('\r\n')
                if ln.startswith('## '):
                    if cur_title is not None:
                        chapters.append((cur_title, '\n'.join(cur_lines)))
                    cur_title, cur_lines = ln[3:].strip(), []
                elif cur_title is not None:
                    cur_lines.append(ln)
    except OSError as e:
        _log.info(f"[epub] 读取失败: {e}")
        return []
    if cur_title is not None:
        chapters.append((cur_title, '\n'.join(cur_lines)))
    return chapters


def _paragraphs(content: str):
    """正文 -> 段落列表 (每非空行一段, 与爬虫 txt 输出一致)"""
    return [ln.strip() for ln in content.splitlines() if ln.strip()]


def 检测分卷(chapters):
    """识别分卷结构，返回 [(卷标题或None, [(章标题, 正文), ...]), ...]。

    规则 A: 独立卷标章（正文去空白长度 < 20）作为分卷分隔，空卷自动跳过；
    规则 B: 章标题含「第X卷 ... 第Y章 ...」前缀且覆盖有效（>=2 个卷或多数含 >=2 章组），按连续相同卷归组；
    其余返回 [(None, list(chapters))]，保持扁平目录兼容性。
    """
    if not chapters:
        return []

    # 规则 A：独立卷标分隔章节
    groups_a = []
    cur_vol = None
    cur_buf = []
    has_vol_marker = False
    for title, content in chapters:
        body_len = len(''.join(content.split()))
        if _卷标独立_RE.match(title.strip()) and body_len < 20:
            if cur_buf:
                groups_a.append((cur_vol, cur_buf))
                cur_buf = []
            cur_vol = title.strip()
            has_vol_marker = True
        else:
            cur_buf.append((title, content))
    if cur_buf:
        groups_a.append((cur_vol, cur_buf))
    if has_vol_marker and any(v is not None for v, _ in groups_a):
        return groups_a

    # 规则 B：章标题内嵌卷前缀
    tagged = []
    distinct_vols = set()
    prefixed_count = 0
    for title, content in chapters:
        m = _卷前缀_RE.match(title.strip())
        if m:
            vol = re.sub(r'\s+', ' ', m.group(1).strip())
            distinct_vols.add(vol)
            prefixed_count += 1
            tagged.append((vol, (title, content)))
        else:
            tagged.append((None, (title, content)))
    if distinct_vols and (len(distinct_vols) >= 2
                          or (prefixed_count * 2 >= len(chapters) and len(chapters) >= 2)):
        groups_b = []
        for vol, item in tagged:
            if groups_b and groups_b[-1][0] == vol:
                groups_b[-1][1].append(item)
            else:
                groups_b.append((vol, [item]))
        return groups_b

    return [(None, list(chapters))]


def _按显式分卷分组(chapters, volumes):
    """按 [(卷名, 起1基, 止1基), ...] 手动切分章节，未覆盖区间保留为顶层章。"""
    total = len(chapters)
    sec_ranges = []
    used_indices = set()
    for entry in volumes or ():
        if not isinstance(entry, (list, tuple)) or len(entry) < 3:
            continue
        vol_name, start_1, end_1 = str(entry[0]).strip(), int(entry[1]), int(entry[2])
        s0 = max(0, start_1 - 1)
        e0 = min(total, end_1)
        if not vol_name or s0 >= e0:
            continue
        idxs = [i for i in range(s0, e0) if i not in used_indices]
        if idxs:
            used_indices.update(idxs)
            sec_ranges.append((idxs[0], idxs[-1], vol_name, [chapters[i] for i in idxs]))
    if not sec_ranges:
        return [(None, list(chapters))]
    sec_ranges.sort(key=lambda x: x[0])

    out = []
    unassigned_buf = []
    i = 0
    for s0, e0, vname, vitems in sec_ranges:
        while i < s0:
            if i not in used_indices:
                unassigned_buf.append(chapters[i])
            i += 1
        if unassigned_buf:
            out.append((None, unassigned_buf))
            unassigned_buf = []
        out.append((vname, vitems))
        i = max(i, e0 + 1)
    while i < total:
        if i not in used_indices:
            unassigned_buf.append(chapters[i])
        i += 1
    if unassigned_buf:
        out.append((None, unassigned_buf))
    return out or [(None, list(chapters))]


def _加载封面字体(size: int):
    """按平台尝试加载常用中文字体，缺失时回落 PIL 默认字体。"""
    from PIL import ImageFont
    候选 = (
        r'C:\Windows\Fonts\msyh.ttc',
        r'C:\Windows\Fonts\msyhbd.ttc',
        r'C:\Windows\Fonts\simsun.ttc',
        r'C:\Windows\Fonts\simhei.ttf',
        '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
        '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc',
        '/System/Library/Fonts/PingFang.ttc',
    )
    for fp in 候选:
        if os.path.isfile(fp):
            try:
                return ImageFont.truetype(fp, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def 生成默认封面(title: str, author: str = '', width: int = 600,
             height: int = 860):
    """用 Pillow 绘制简洁中文排版封面并返回 PNG 字节；PIL 不可用返回 None。"""
    try:
        from PIL import Image, ImageDraw
    except Exception:
        return None
    img = Image.new('RGB', (width, height), (246, 241, 231))
    draw = ImageDraw.Draw(img)
    # 顶部深墨青饰条与双细线外框
    accent = (30, 58, 95)
    gold = (168, 134, 82)
    draw.rectangle((0, 0, width, 110), fill=accent)
    draw.rectangle((24, 24, width - 24, height - 24), outline=gold, width=2)
    draw.rectangle((32, 32, width - 32, height - 32), outline=accent, width=1)

    title_font = _加载封面字体(44)
    sub_font = _加载封面字体(24)
    foot_font = _加载封面字体(18)

    display_title = (title or '未命名作品').strip()
    lines = []
    cur = ''
    for ch in display_title:
        cur += ch
        if len(cur) >= 9:
            lines.append(cur)
            cur = ''
            if len(lines) >= 4:
                break
    if cur and len(lines) < 4:
        lines.append(cur)

    y = 260
    for ln in lines:
        try:
            bbox = draw.textbbox((0, 0), ln, font=title_font)
            tw = bbox[2] - bbox[0]
            th = bbox[3] - bbox[1]
        except Exception:
            tw, th = len(ln) * 32, 44
        x = max(48, (width - tw) // 2)
        draw.text((x, y), ln, fill=(32, 36, 42), font=title_font)
        y += max(54, th + 18)

    if author:
        auth_txt = f'著：{author.strip()}'
        try:
            bbox = draw.textbbox((0, 0), auth_txt, font=sub_font)
            aw = bbox[2] - bbox[0]
        except Exception:
            aw = len(auth_txt) * 18
        draw.text((max(48, (width - aw) // 2), y + 24), auth_txt,
                  fill=(90, 96, 108), font=sub_font)

    footer = '拾卷 · 离线典藏'
    try:
        bbox = draw.textbbox((0, 0), footer, font=foot_font)
        fw = bbox[2] - bbox[0]
    except Exception:
        fw = len(footer) * 14
    draw.text(((width - fw) // 2, height - 86), footer,
              fill=(120, 112, 100), font=foot_font)

    buf = io.BytesIO()
    img.save(buf, format='PNG')
    return buf.getvalue()


def _构建扉页html(title: str, author: str, chapter_count: int,
               char_count: int, source_url: str = '') -> str:
    """生成可选扉页/来源声明 XHTML（jacket.xhtml）。"""
    ts = time.strftime('%Y-%m-%d %H:%M')
    rows = [
        f'<div class="jacket">',
        f'<h1>{html.escape(title)}</h1>',
    ]
    if author:
        rows.append(f'<p class="meta">作者：{html.escape(author)}</p>')
    rows.append(f'<p class="meta">章节：{chapter_count} 章　｜　正文约 {char_count:,} 字</p>')
    rows.append(f'<p class="meta">导出时间：{html.escape(ts)}</p>')
    if source_url:
        rows.append(f'<p class="meta">来源声明：{html.escape(source_url)}</p>')
    rows.append('<p class="notice">仅供个人离线阅读备份，请支持正版阅读。</p>')
    rows.append('</div>')
    return '\n'.join(rows)


def txt_to_epub(txt_path: str, epub_path: str = None, title: str = '',
                author: str = '', encoding: str = 'utf-8',
                cover_path: str = None, auto_cover: bool = True,
                source_url: str = '', include_jacket: bool = False,
                volumes=None):
    """把 txt 转成 EPUB, 返回生成的 .epub 路径; 失败返回 None

    Args:
        txt_path: 源 txt (爬虫抓取结果)
        epub_path: 输出 epub 路径 (None = 与 txt 同目录同名)
        title: 书名 (None/空 = 取文件名)
        author: 作者 (可选)
        cover_path: 自定义封面图片路径 (.jpg/.jpeg/.png/.webp, 可选)
        auto_cover: 无 cover_path 时自动生成中文排版封面 (create_page=False)
        source_url: 原始目录 URL (写入 <dc:source> 元数据及可选扉页)
        include_jacket: 是否生成独立扉页 jacket.xhtml
        volumes: 可选显式分卷 [(卷名, 起1基, 止1基), ...]；为空则自动检测
    """
    if not _ebooklib_ok:
        _log.info("[epub] ebooklib 未安装, 跳过 EPUB 导出")
        return None
    if not os.path.isfile(txt_path):
        _log.info(f"[epub] 源文件不存在: {txt_path}")
        return None
    chapters = parse_txt_chapters(txt_path, encoding=encoding)
    if not chapters:
        _log.info(f"[epub] 未解析到章节, 跳过: {txt_path}")
        return None
    if epub_path is None:
        epub_path = os.path.splitext(txt_path)[0] + '.epub'
    if not title:
        title = os.path.splitext(os.path.basename(txt_path))[0]
    tmp_path = str(epub_path) + ".tmp." + uuid.uuid4().hex
    try:
        book = epub.EpubBook()
        book.set_identifier(str(uuid.uuid4()))
        book.set_title(title)
        book.set_language('zh-CN')
        if author:
            book.add_author(author)
        if source_url:
            book.add_metadata('DC', 'source', source_url)
        book.add_metadata('DC', 'description', f'{title} — 由拾卷导出')

        # 封面：自定义封面优先，其次自动生成封面（均 create_page=False 保持文档项数稳定）
        cover_embedded = False
        if cover_path and os.path.isfile(cover_path):
            ext = os.path.splitext(cover_path)[1].lower()
            if ext in _封面图片后缀:
                try:
                    with open(cover_path, 'rb') as cf:
                        book.set_cover(f'cover{ext}', cf.read(), create_page=False)
                    cover_embedded = True
                except OSError as ce:
                    _log.debug(f"[epub] 读取自定义封面失败，将回退自动封面: {ce}")
        if not cover_embedded and auto_cover:
            png_bytes = 生成默认封面(title, author=author)
            if png_bytes:
                book.set_cover('cover.png', png_bytes, create_page=False)

        # 样式: 中文阅读排版 (段落缩进 / 行距 / 衬线字体 / 扉页样式)
        css = ('@page { margin: 1.2em; }\n'
               'body { font-family: serif, "Songti SC", "SimSun"; line-height: 1.75; }\n'
               'h1 { font-size: 1.35em; text-align: center; margin: 1em 0 1.2em; '
               'padding-bottom: 0.4em; border-bottom: 1px solid #d8d2c5; }\n'
               'p { text-indent: 2em; margin: 0.4em 0; text-align: justify; }\n'
               '.jacket { margin: 2em 1em; padding: 1.2em; border: 1px solid #d8d2c5; }\n'
               '.jacket .meta { text-indent: 0; color: #555; margin: 0.5em 0; }\n'
               '.jacket .notice { text-indent: 0; color: #777; font-size: 0.9em; '
               'margin-top: 1.5em; }\n')
        style = epub.EpubItem(uid='style', file_name='style/style.css',
                              media_type='text/css', content=css.encode('utf-8'))
        book.add_item(style)

        groups = (_按显式分卷分组(chapters, volumes) if volumes
                  else 检测分卷(chapters))
        has_volumes = any(v is not None for v, _ in groups)

        all_items = []
        toc = []
        chap_idx = 0
        total_chars = 0
        for vol_title, g_chapters in groups:
            g_items = []
            for ctitle, ccontent in g_chapters:
                chap_idx += 1
                total_chars += len(''.join(ccontent.split()))
                item = epub.EpubHtml(
                    title=ctitle, file_name=f'chap_{chap_idx}.xhtml', lang='zh-CN')
                paras = ''.join(f'<p>{html.escape(p)}</p>' for p in _paragraphs(ccontent))
                item.content = f'<h1>{html.escape(ctitle)}</h1>\n' + paras
                item.add_item(style)
                book.add_item(item)
                all_items.append(item)
                g_items.append(item)
            if has_volumes and vol_title is not None:
                toc.append((epub.Section(vol_title), g_items))
            else:
                toc.extend(g_items)

        jacket_item = None
        if include_jacket:
            jacket_item = epub.EpubHtml(
                title='书籍信息', file_name='jacket.xhtml', lang='zh-CN')
            jacket_item.content = _构建扉页html(
                title, author, len(all_items), total_chars, source_url=source_url)
            jacket_item.add_item(style)
            book.add_item(jacket_item)
            toc = [jacket_item] + toc

        book.toc = toc
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())
        book.spine = ['nav'] + ([jacket_item] if jacket_item is not None else []) + all_items
        epub.write_epub(tmp_path, book)
        os.replace(tmp_path, epub_path)
        size_kb = os.path.getsize(epub_path) / 1024
        _log.info(f"[epub] ✅ 已导出: {epub_path} "
                  f"({len(chapters)} 章, {size_kb:.1f} KB, 书名={title})")
        return epub_path
    except Exception as e:
        _log.info(f"[epub] 导出失败: {e}")
        return None
    finally:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError as e:
            _log.debug(f"[epub] 临时文件清理失败: {e}")


def 导出单篇(txt_path: str, title: str = '', author: str = '',
         cover_path: str = None, source_url: str = '',
         include_jacket: bool = False) -> str:
    """单篇/单本 EPUB 手动导出入口 (2026-09-29, GUI 任务详情"导出 EPUB"按钮)。

    与全局 export_epub 开关 (抓完自动导) 互补: 允许对已完成书籍独立触发,
    格式/样式/内容与全局导出完全一致 (同走 txt_to_epub 同一条转换链)。

    成功返回 .epub 路径; 失败抛 RuntimeError/ValueError/FileNotFoundError
    (调用方捕获后提示用户 —— 与 txt_to_epub 的"静默返回 None"不同,
    手动触发必须给用户明确失败原因)。
    """
    if not txt_path:
        raise ValueError('未提供 TXT 路径')
    if not os.path.isfile(txt_path):
        raise FileNotFoundError(f'TXT 文件不存在: {txt_path}')
    if not _ebooklib_ok:
        raise RuntimeError('ebooklib 未安装, 无法导出 EPUB')
    epub_path = txt_to_epub(
        txt_path, title=title, author=author, cover_path=cover_path,
        source_url=source_url, include_jacket=include_jacket)
    if not epub_path:
        raise RuntimeError('EPUB 生成失败 (未解析到章节或写入失败, 详见日志)')
    return epub_path
