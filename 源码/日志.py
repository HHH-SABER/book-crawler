# -*- coding: utf-8 -*-
"""统一日志模块: 所有运行日志落盘到 BASE_DIR/日志/, 便于事后排查问题

设计要点:
- 单例 AppLogger, 线程安全 (锁保护写入)
- 按天轮转: 日志/YYYY-MM-DD.log, 单文件超过 5MB 加序号 (如 2026-08-11_2.log)
- 保留最近 30 天日志, 启动时自动清理过期文件
- 级别: DEBUG / INFO / WARN / ERROR
- 格式: [HH:MM:SS.mmm] [级别] [来源] 消息
- 定位路径复用 _path_utils.get_state_root() (EXE 旁或项目根)
"""
import os
import sys
import time
import traceback
import threading

# 日志级别
DEBUG, INFO, WARN, ERROR = "DEBUG", "INFO", "WARN", "ERROR"
_LEVEL_ORDER = {DEBUG: 10, INFO: 20, WARN: 30, ERROR: 40}

_MAX_FILE_SIZE = 5 * 1024 * 1024   # 单文件 5MB 轮转
_RETENTION_DAYS = 30               # 日志保留天数
_DEFAULT_LEVEL = DEBUG             # 默认记录全部级别 (含调试详情)
_STACK_SUPPRESS_WINDOW = 300.0     # 同站点/同源同类异常栈抑制窗口(秒)
_STACK_CACHE_MAX = 256             # 抑制表上限(防无界增长)


def 提取日志键(url_or_key: str) -> str:
    """从 URL 或标识提取规范抑制键（URL 提取去 www. 的小写域名）。"""
    raw = str(url_or_key or '').strip()
    if not raw:
        return ''
    if raw.lower().startswith(('http://', 'https://')):
        try:
            from urllib.parse import urlparse
            host = (urlparse(raw).hostname or '').lower()
            if host.startswith('www.'):
                host = host[4:]
            if host:
                return host
        except Exception:
            pass  # 刻意静默: 畸形 URL 回退原字符串，日志辅助不得抛异常
    return raw

# console 镜像: 开启后每条日志同时原样打到 stdout (不加级别/来源前缀,
# 兼容 GUI TaskLogRedirector 对原始消息行的捕获与指标解析); 默认仅 INFO+,
# DEBUG 只落盘不镜像, 避免调试噪音刷屏。
_console_enabled = False
_console_min_level = INFO


def get_log_dir() -> str:
    """日志目录: BASE_DIR/日志 (自动创建)"""
    try:
        import _path_utils
        base = _path_utils.get_state_root()
    except Exception:
        base = os.path.dirname(os.path.abspath(__file__))
    log_dir = os.path.join(base, "日志")
    try:
        os.makedirs(log_dir, exist_ok=True)
    except OSError:
        pass  # 刻意静默: 日志目录创建失败时回退使用, 真正写入时才暴露; 本模块即日志设施, 不能再调自身
    return log_dir


class AppLogger:
    """线程安全的文件日志器 (单例)"""

    _instance = None
    _init_lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._init_lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if getattr(self, "_ready", False):
            return
        # 修复(U10): 先建锁、再置 _ready。旧实现 `_ready = True` 写在
        # `self._lock = threading.Lock()` 之前 —— 极窄窗口内另一线程的 __init__
        # 会看到 _ready=True 直接返回, 随后写入路径访问 self._lock → AttributeError。
        self._lock = threading.Lock()
        self._mirror_local = threading.local()  # console 镜像防递归标志 (线程本地)
        self._file = None
        self._file_path = None
        self._cur_date = None
        self._level = _DEFAULT_LEVEL
        self._stack_seen = {}
        self._ready = True
        self._cleanup_old_logs()

    # ---------------------------------------------------------------- 路径
    def _daily_path(self, date_str: str, seq: int = 0) -> str:
        name = f"{date_str}.log" if seq == 0 else f"{date_str}_{seq}.log"
        return os.path.join(get_log_dir(), name)

    def _switch_file_if_needed(self):
        """按天/按大小轮转日志文件。

        性能优化: 旧实现每次写入都 exists+getsize (高频 DEBUG 下 I/O 放大) —
        现以内存累计字节数 _cur_size 为准, 仅在"跨天/累计超阈值"时才触达
        文件系统; 打开/切换文件时只 stat 一次。"""
        today = time.strftime('%Y-%m-%d')
        if (self._file is not None and self._cur_date == today
                and getattr(self, '_cur_size', 0) < _MAX_FILE_SIZE):
            return
        seq = 0
        path = self._daily_path(today)
        while seq < 100:
            if not os.path.exists(path):
                break
            if os.path.getsize(path) < _MAX_FILE_SIZE:
                break
            seq += 1
            path = self._daily_path(today, seq)
        if self._file is None or path != self._file_path:
            if self._file is not None:
                try:
                    self._file.close()
                except Exception:
                    pass  # 刻意静默: 关闭旧日志文件句柄失败无资源可回收 (进程内仅一份), 换文件继续
            self._file_path = path
            # newline='\n': Windows 文本模式会把 \n 译成 \r\n, 磁盘字节比
            # _cur_size 逐行多计 1 字节, 轮转点漂移 (实测 5MB 目标 overshoot 66KB)
            self._file = open(path, 'a', encoding='utf-8', buffering=1,
                              newline='\n')
            self._cur_date = today
        try:
            self._cur_size = os.path.getsize(path)
        except OSError:
            self._cur_size = 0

    # ---------------------------------------------------------------- 写日志
    @staticmethod
    def _格式化行(level: str, source: str, message: str) -> str:
        """[HH:MM:SS.mmm] [级别] [来源] 消息 (P9: 格式化与输出目标分离)"""
        ts = time.strftime('%H:%M:%S') + f".{int(time.time() * 1000) % 1000:03d}"
        return f"[{ts}] [{level}] [{source}] {message}"

    def _落盘(self, line: str):
        """输出目标① 文件: 锁内轮转 + 写入 (失败绝不影响主流程)"""
        with self._lock:
            try:
                self._switch_file_if_needed()
                self._file.write(line + '\n')
                self._cur_size = (getattr(self, '_cur_size', 0)
                                  + len(line.encode('utf-8')) + 1)
            except Exception:
                pass  # 刻意静默: 日志失败绝不影响主流程

    def _分发镜像(self, level: str, source: str, message: str):
        """输出目标② GUI 任务日志 (线程本地回调) / ③ console 镜像。

        回调优先: 注册后不再写 stdout —— GUI 任务线程的 sys.stdout 是
        TaskLogRedirector, 它会把手里的行再落盘一次 (日志文件每条两遍),
        回调直连消费者即可根治 (2026-10-06 批 3 第 1 项)。
        console 路径带防递归护栏: GUI 任务线程的 print 会再次进入 _write
        造成互递归 (1 条放大数百次), 用线程本地标志识别重入并丢弃。
        """
        回调 = getattr(_镜像回调, '回调', None)
        if 回调 is not None:
            try:
                回调(level, source, message)
            except Exception:
                pass  # 刻意静默: 镜像回调失败仅丢任务日志, 落盘不受影响
            return
        if _console_enabled and _LEVEL_ORDER.get(level, 20) >= _LEVEL_ORDER.get(_console_min_level, INFO):
            if getattr(self._mirror_local, 'in_mirror', False):
                return
            self._mirror_local.in_mirror = True
            try:
                print(message, flush=True)
            except Exception:
                pass  # 刻意静默: console 镜像写失败仅丢回显; 此处若再打日志会在 _write 内递归
            finally:
                self._mirror_local.in_mirror = False

    def _write(self, level: str, source: str, message: str):
        if _LEVEL_ORDER.get(level, 20) < _LEVEL_ORDER.get(self._level, 20):
            return
        line = self._格式化行(level, source, message)
        self._落盘(line)
        self._分发镜像(level, source, message)

    def debug(self, source: str, message: str):
        self._write(DEBUG, source, message)

    def info(self, source: str, message: str):
        self._write(INFO, source, message)

    def warn(self, source: str, message: str):
        self._write(WARN, source, message)

    def error(self, source: str, message: str):
        self._write(ERROR, source, message)

    @staticmethod
    def _格式化异常栈(exc: Exception = None):
        """提取 (异常类名, 末帧签名, 完整堆栈文本)。"""
        if exc is not None:
            exc_type = type(exc).__name__
            stack_text = ''.join(traceback.format_exception(
                type(exc), exc, exc.__traceback__))
        else:
            exc_info = sys.exc_info()
            exc_type = exc_info[0].__name__ if exc_info[0] is not None else 'Exception'
            stack_text = traceback.format_exc()
        lines = [ln for ln in stack_text.rstrip().splitlines() if ln.strip()]
        frame_sig = ''
        for ln in reversed(lines):
            if ln.lstrip().startswith('File "'):
                frame_sig = ln.strip()
                break
        if not frame_sig and lines:
            frame_sig = lines[-1].strip()
        return exc_type, frame_sig, stack_text

    def _写降噪异常栈(self, source: str, exc: Exception = None, key: str = '',
                    stack_level: str = DEBUG, window: float = None) -> bool:
        """异常栈按 (source, 站点键, 异常类, 栈帧) 在窗口内降噪抑制（在锁外写日志）。"""
        exc_type, frame_sig, stack_text = self._格式化异常栈(exc)
        stripped = stack_text.strip()
        if not stripped or stripped == 'NoneType: None':
            return False
        norm_key = 提取日志键(key) or source
        sig = (source, norm_key, exc_type, frame_sig)
        win = (_STACK_SUPPRESS_WINDOW if window is None
               else max(0.0, float(window)))
        now = time.monotonic()

        emit_notice = False
        emit_stack = False
        prev_suppressed = 0
        with self._lock:
            seen = getattr(self, '_stack_seen', None)
            if seen is None:
                seen = {}
                self._stack_seen = seen
            rec = seen.get(sig)
            if rec is not None and win > 0 and (now - rec['ts']) < win:
                rec['suppressed'] += 1
                if not rec['notified']:
                    rec['notified'] = True
                    emit_notice = True
            else:
                prev_suppressed = rec['suppressed'] if rec else 0
                seen[sig] = {'ts': now, 'suppressed': 0, 'notified': False}
                if len(seen) > _STACK_CACHE_MAX:
                    oldest_sig = min(seen.items(), key=lambda kv: kv[1]['ts'])[0]
                    seen.pop(oldest_sig, None)
                emit_stack = True

        if emit_notice:
            self._write(
                DEBUG, source,
                f"[日志降噪] 重复异常栈已抑制 ({exc_type}, key={norm_key}, "
                f"{int(win)}s 内不再重复展开)")
            return False
        if emit_stack:
            if prev_suppressed > 0:
                self._write(
                    DEBUG, source,
                    f"[日志降噪] 同类异常栈此前已抑制 {prev_suppressed} 次 "
                    f"({exc_type}, key={norm_key})")
            for line in stack_text.rstrip().split('\n'):
                self._write(stack_level, source, line)
            return True
        return False

    def exc_debug(self, source: str, message: str, exc: Exception = None,
                  key: str = '', summary_level: str = WARN,
                  window: float = None) -> bool:
        """单行摘要按指定级别输出，异常堆栈降为 DEBUG 并同键窗口抑制。"""
        self._write(summary_level, source, message)
        return self._写降噪异常栈(source, exc=exc, key=key,
                                  stack_level=DEBUG, window=window)

    def error_exc(self, source: str, message: str, exc: Exception = None,
                  key: str = '', window: float = None) -> bool:
        """错误摘要(ERROR) + 降噪异常栈(DEBUG + 同键窗口抑制)"""
        self._write(ERROR, source, message)
        return self._写降噪异常栈(source, exc=exc, key=key,
                                  stack_level=DEBUG, window=window)

    def reset_stack_suppressor(self) -> None:
        """清空异常栈抑制记录（供测试或长会话重置）"""
        with self._lock:
            if hasattr(self, '_stack_seen'):
                self._stack_seen.clear()

    def set_level(self, level: str):
        """运行时调整日志级别 (如切换为 ERROR 仅记录错误)"""
        self._level = level

    # ---------------------------------------------------------------- 维护
    def _cleanup_old_logs(self):
        """删除超过保留天数的旧日志文件"""
        try:
            log_dir = get_log_dir()
            cutoff = time.time() - _RETENTION_DAYS * 86400
            for name in os.listdir(log_dir):
                if not name.endswith('.log'):
                    continue
                fp = os.path.join(log_dir, name)
                try:
                    if os.path.getmtime(fp) < cutoff:
                        os.remove(fp)
                except OSError:
                    pass  # 刻意静默: 旧日志清理是尽力而为, 单文件删除失败下轮清理再试
        except Exception:
            pass  # 刻意静默: 同上, 清理循环整体不容错会中断日志轮转

    def close(self):
        with self._lock:
            if self._file is not None:
                try:
                    self._file.close()
                except Exception:
                    pass  # 刻意静默: 退出时关句柄失败无功能影响 (进程即将结束)
                self._file = None


# 模块级便捷函数 (与 logging 模块风格一致)
def debug(source: str, message: str): AppLogger().debug(source, message)
def info(source: str, message: str): AppLogger().info(source, message)
def warn(source: str, message: str): AppLogger().warn(source, message)
def error(source: str, message: str): AppLogger().error(source, message)
def error_exc(source: str, message: str, exc: Exception = None,
              key: str = '', window: float = None) -> bool:
    return AppLogger().error_exc(source, message, exc, key=key, window=window)
def exc_debug(source: str, message: str, exc: Exception = None,
              key: str = '', summary_level: str = WARN,
              window: float = None) -> bool:
    return AppLogger().exc_debug(source, message, exc, key=key,
                                 summary_level=summary_level, window=window)
def reset_stack_suppressor() -> None:
    AppLogger().reset_stack_suppressor()
# 标准 logging 风格的别名 (2026-10-12 补, 见 BoundLogger 里的说明)
def warning(source: str, message: str): AppLogger().warn(source, message)
def critical(source: str, message: str): AppLogger().error(source, message)


# ---------------------------------------------------------------- 镜像回调
# 线程本地: 每个任务线程注册自己的消费者 (TaskLogRedirector), 注册后该线程的
# 日志记录直接交给它, 不再经 stdout 镜像 —— 由此消除"镜像 → 重定向器 → 二次落盘"。
_镜像回调 = threading.local()


def 注册镜像回调(回调):
    """在当前线程注册/注销日志镜像回调 (传 None 注销)。

    ⚠️ 线程结束时**必须**注销: 线程池复用同一线程时, 悬空回调会把日志交给
    已结束任务的消费者 (与 `_THREAD_STDOUT.unregister()` 同一纪律)。
    """
    _镜像回调.回调 = 回调


def 取镜像回调():
    """当前线程的镜像回调 (无则 None) —— 供测试与诊断。"""
    return getattr(_镜像回调, '回调', None)


# ---------------------------------------------------------------- 控制台镜像
def enable_console(min_level: str = INFO):
    """开启 stdout 镜像: 日志(>=min_level)原样打到控制台 (B1)。

    CLI 入口在 argparse 后调用; GUI 运行时的 stdout 由任务日志重定向器
    (gui_components/task_manager.py::TaskLogRedirector) 按线程分流,
    镜像消息会被一并捕获, 因此 print -> 日志 后 GUI 进度显示不受影响。
    """
    global _console_enabled, _console_min_level
    _console_enabled = True
    _console_min_level = min_level


def is_console_enabled() -> bool:
    return _console_enabled


# ---------------------------------------------------------------- 绑定 logger
class BoundLogger:
    """绑定 source 的便捷 logger: 模块顶部 `_log = 日志.get('模块名')` 后,
    用 `_log.info('...')` 替代 print, 同时落盘 + (可选)镜像控制台。"""

    def __init__(self, source: str):
        self._source = source

    def debug(self, message: str):  AppLogger().debug(self._source, message)
    def info(self, message: str):   AppLogger().info(self._source, message)
    def warn(self, message: str):   AppLogger().warn(self._source, message)
    def error(self, message: str):  AppLogger().error(self._source, message)
    def error_exc(self, message: str, exc: Exception = None,
                  key: str = '', window: float = None) -> bool:
        return AppLogger().error_exc(self._source, message, exc,
                                     key=key, window=window)
    def exc_debug(self, message: str, exc: Exception = None,
                  key: str = '', summary_level: str = WARN,
                  window: float = None) -> bool:
        return AppLogger().exc_debug(self._source, message, exc, key=key,
                                     summary_level=summary_level, window=window)

    # `warning`/`critical` 是标准 logging 的方法名 (2026-10-12 补):
    # 本项目自己的名字是 `warn`, 但写 `_log.warning(...)` 是绝大多数人的肌肉记忆 ——
    # 而 BoundLogger 没有 __getattr__ 兜底, 于是那种写法**直接 AttributeError**。
    # 实测事故: 爬虫.py 两处 `_log.warning(_折叠)` 让整个抓取任务以
    # "任务异常: 'BoundLogger' object has no attribute 'warning'" 崩掉
    # (在"目录解析折叠站"这条分支上, 真机抓到)。故补别名, 两种写法都能用。
    def warning(self, message: str):  self.warn(message)
    def critical(self, message: str): self.error(message)


_BOUND_CACHE = {}
_get_lock = threading.Lock()


def get(source: str) -> BoundLogger:
    """获取绑定 source 的日志器 (缓存复用, 线程安全)。"""
    with _get_lock:
        lg = _BOUND_CACHE.get(source)
        if lg is None:
            lg = BoundLogger(source)
            _BOUND_CACHE[source] = lg
        return lg


def install_global_excepthook():
    """安装全局异常钩子: 未捕获异常写入日志 (GUI 崩溃也留痕)"""
    def _hook(exc_type, exc_value, exc_tb):
        try:
            stack = ''.join(traceback.format_exception(exc_type, exc_value, exc_tb))
            with _excepthook_lock:
                AppLogger().error("系统", f"未捕获异常: {exc_value}")
                for line in stack.rstrip().split('\n'):
                    AppLogger().error("系统", line)
        except Exception:
            pass  # 刻意静默: 全局异常钩子里再写日志若失败必须静默, 否则钩子自死循环
        # 保留原始行为
        sys.__excepthook__(exc_type, exc_value, exc_tb)

    if not getattr(sys.excepthook, "_app_log_installed", False):
        _excepthook_lock = threading.Lock()
        _hook._app_log_installed = True
        sys.excepthook = _hook
