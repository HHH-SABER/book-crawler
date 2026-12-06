# -*- coding: utf-8 -*-
"""站点管理页 · 配置导入导出 (_SiteImportExportMixin)。"""
import json
import os
import time
from pathlib import Path

from .site_manage_helpers import _log, _dbg, _is_jsonable, _json_clean


class _SiteImportExportMixin:
    """站点配置 JSON / txt 网址清单导入导出逻辑。"""

    async def _on_import_click(self, e):
        """导入站点配置: 支持 JSON 配置文件 或 txt 网址清单 (每行一个URL)"""
        if self.page is None or self.file_picker is None:
            self._info_text.value = "文件选择器未就绪"
            return
        try:
            files = await self.file_picker.pick_files(
                allow_multiple=False,
                allowed_extensions=["json", "txt"],
                dialog_title="选择站点配置 JSON 或网址清单 txt (每行一个URL)",
            )
        except Exception as ex:
            self._info_text.value = f"打开文件选择器失败: {ex}"
            try:
                self.page.update()
            except Exception as _e:
                _dbg("站点管理", f'裸 except 吞异常: {type(_e).__name__}: {_e}')
            return
        if not files:
            return  # 用户取消
        path = files[0].path
        try:
            ext = os.path.splitext(path)[1].lower()
            if ext == '.json':
                with open(path, 'r', encoding='utf-8') as f:
                    items = json.load(f)
                if not isinstance(items, list):
                    raise ValueError("格式错误: 期望 JSON 数组")
                added = self._merge_configs(items)
            else:
                added = self._import_from_urls_file(path)
            if self._save_configs():
                self._info_text.value = f"导入完成: 新增 {added} 条, 跳过已存在"
                self._refresh_table()
            else:
                self._info_text.value = "保存失败, 请检查权限"
        except Exception as ex:
            self._info_text.value = f"导入失败: {ex}"
        try:
            self.page.update()
        except Exception as _e:
            _dbg("站点管理", f'裸 except 吞异常: {type(_e).__name__}: {_e}')

    def _merge_configs(self, items: list) -> int:
        """按域名合并导入配置条目, 返回新增数"""
        existing = {c.get('domain') for c in self.configs}
        added = 0
        for item in items:
            if isinstance(item, dict) and item.get('domain') \
                    and item['domain'] not in existing:
                self.configs.append(item)
                existing.add(item['domain'])
                added += 1
        return added

    def _import_from_urls_file(self, path: str) -> int:
        """从 txt 网址清单导入: 每行一个 URL, 提取域名生成站点配置

        去重/物化规则:
        - 已被当前配置覆盖 (自身或子域, 如 m.example.com 命中 example.com) → 跳过
        - 命中内置 SITE_PATTERNS 但配置里还没有 → 复制内置可序列化字段进配置
          (使该站点在站点管理页可见; 函数型字段如自定义分页由运行时合并保留)
        - 全新域名 → 生成默认 html_selector 配置
        """
        from urllib.parse import urlparse
        raw = None
        for enc in ('utf-8', 'gbk'):
            try:
                with open(path, encoding=enc) as f:
                    raw = f.read()
                break
            except UnicodeDecodeError:
                continue
        if raw is None:
            return 0

        # 当前配置已有域名 (自身/子域覆盖判断)
        existing = {c.get('domain') for c in self.configs if c.get('domain')}
        # 内置 SITE_PATTERNS 按域名索引 (用于把内置站点物化进配置)
        builtin_by_domain = {}
        try:
            from sites_config import SITE_PATTERNS
            builtin_by_domain = {p.get('domain'): p for p in SITE_PATTERNS
                                 if p.get('domain')}
        except Exception as _e:
            _dbg("站点管理", f'裸 except 吞异常: {type(_e).__name__}: {_e}')

        def _covered_by(host: str, domains) -> bool:
            """host 是否已被某域名覆盖 (自身或主域子域)"""
            for d in domains:
                if not d:
                    continue
                if host == d or host.endswith('.' + d):
                    return True
            return False

        def _serializable(pattern: dict) -> dict:
            """从内置模式提取可 JSON 序列化字段 (丢弃函数型字段如自定义分页)"""
            return {k: v for k, v in pattern.items() if _is_jsonable(v)}

        added = 0
        for line in (raw or '').splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            url = line if '://' in line else 'https://' + line
            try:
                host = (urlparse(url).hostname or '').lower()
            except Exception:
                host = ''
            # 去掉 www. 前缀 (与内置站点 domain 规范一致)
            if host.startswith('www.'):
                host = host[4:]
            if not host:
                continue
            # 已被当前配置覆盖 (自身或子域) → 跳过
            if _covered_by(host, existing):
                continue
            # 内置站点子域 (如 m.xx.com 命中内置 xx.com) 且配置未收录 → 跳过
            if host not in builtin_by_domain and _covered_by(host, builtin_by_domain):
                continue
            # 命中内置站点 (精确) 但配置里还没有 → 物化内置可序列化字段
            if host in builtin_by_domain:
                entry = _serializable(builtin_by_domain[host])
                entry['domain'] = host
                entry.setdefault('enabled', True)
                self.configs.append(entry)
                existing.add(host)
                added += 1
                continue
            # 全新域名 → 生成默认配置
            existing.add(host)
            self.configs.append({
                'domain': host,
                'pattern': 'html_selector',
                'content_selectors': ['#content'],
                'anti_spider': {'type': 'auto'},
                'enabled': True,
            })
            added += 1
        return added

    def _on_export_click(self, e):
        """导出全部配置为 JSON"""
        if self.page is None:
            return
        default_name = f"站点配置备份_{time.strftime('%Y%m%d_%H%M%S')}.json"
        try:
            export_path = os.path.join(
                os.path.dirname(self.config_file), default_name)
            # G-M4: 原子写 + _json_clean (含函数字段时旧实现 dumps 直接抛错)
            p = Path(export_path)
            tmp = p.with_name(p.name + f'.tmp.{os.getpid()}')
            tmp.write_text(
                json.dumps(_json_clean(self.configs), ensure_ascii=False, indent=2),
                encoding='utf-8')
            os.replace(tmp, p)
            self._info_text.value = f"已导出: {export_path}"
            _log("站点管理", f"导出配置 → {export_path}")
        except Exception as ex:
            self._info_text.value = f"导出失败: {ex}"
        try:
            self.page.update()
        except Exception as _e:
            _dbg("站点管理", f'裸 except 吞异常: {type(_e).__name__}: {_e}')
