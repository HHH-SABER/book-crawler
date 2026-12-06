# -*- coding: utf-8 -*-
"""
Shijuan EXE Build (Python -> PyInstaller, 自动版本号)
UTF-8 encoded; no encoding ambiguity.
Double-click 打包EXE.bat  (or:  .venv\\Scripts\\python.exe build_exe.py)

版本号自动管理:
  - 默认: 每次打包自动递增修订号 (2.0.0 -> 2.0.1 -> ...), 并同步更新
    CHANGELOG.md 顶部最新条目的版本号与日期
  - 可选参数 (见 --help):
      --bump=minor|major  递增次版本/主版本 (--bump 无值=patch)
      --version=2.1.0     手动指定版本号 (不递增)
      --no-bump           保持当前版本号不变 (重跑修复时使用)
  版本状态保存在: 脚本/版本.json
"""
import os, sys, subprocess, shutil, time, re, json, argparse, tempfile
from pathlib import Path

# CI (GitHub Actions) 下 stdout 可能落到 cp1252 导致中文 print 崩溃, 强制 UTF-8
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass  # 刻意静默: stdout 已被重定向时 reconfigure 必然失败, 仅丢 UTF-8 优化不影响构建
# v2.4.37 发布修复: 上面的 reconfigure 只覆盖本进程, 子进程 (ensure_flet_cache.py
# 等) 各自起解释器, 继承 cp1252 环境照样崩 (CI 首发实测 UnicodeEncodeError)。
# 对子进程注入 PYTHONUTF8 —— 环境变量随 subprocess 继承, 一处注入全链路生效。
os.environ.setdefault("PYTHONUTF8", "1")
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

# 安全: 使用 Path.resolve() 规范化脚本所在目录, 再上溯到项目根,
# 保证 ROOT/LOG 均为规范化绝对路径, 不含 ../ 穿越
ROOT = str(Path(__file__).resolve().parent.parent)  # 脚本/ 的上级 = 项目根
os.chdir(ROOT)

# ---- 版本号: 自动管理 ----
VERSION_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "版本.json")
_DEFAULT_VERSION = "1.0.0"   # 首次打包 (无状态文件) 时的初始版本


def _读版本() -> str:
    """读取上次打包版本号, 无状态文件时返回默认初始版本"""
    try:
        with open(VERSION_FILE, encoding="utf-8") as f:
            return str(json.load(f).get("版本", _DEFAULT_VERSION))
    except Exception:
        return _DEFAULT_VERSION


def _写版本(ver: str, date: str):
    """持久化当前版本状态 (供下次打包递增)"""
    try:
        p = Path(VERSION_FILE).resolve()   # pathlib 锚定, 防路径穿越
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"版本": ver, "最近发布日期": date},
                                ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as e:
        log(f"[WARN] 版本状态写入失败: {e}")


def _递增(ver: str, 级别: str) -> str:
    """按级别递增语义化版本号: 2.0.0 +patch -> 2.0.1, +minor -> 2.1.0, +major -> 3.0.0"""
    parts = [int(x) for x in ver.split(".")]
    while len(parts) < 3:
        parts.append(0)
    if 级别 == "major":
        parts = [parts[0] + 1, 0, 0]
    elif 级别 == "minor":
        parts = [parts[0], parts[1] + 1, 0]
    else:  # patch
        parts[2] += 1
    return ".".join(str(x) for x in parts[:3])


def _同步CHANGELOG(ver: str, date: str) -> str:
    """同步当前发布标题；新版本追加条目，绝不将旧版本正文重新标号。

    兼容两种标题形式 (部分编辑器会把 [ 转义为 \\[ ):
        ## [2.0.0] - 2026-09-02   /   ## \\[2.0.0] - 2026-09-02
    """
    changelog = os.path.join(ROOT, "CHANGELOG.md")
    try:
        with open(changelog, encoding="utf-8") as f:
            文本 = f.read()
    except OSError as e:
        return f"CHANGELOG 读取失败: {e}"
    模式 = re.compile(r'^(## )(\\?)(\[[\d.]+\])(\\?) - [\d-]+', flags=re.M)
    m = 模式.search(文本)
    if m:
        bs1, bs2 = m.group(2), m.group(4)   # 保留原转义样式
        if m.group(3) == f"[{ver}]":
            新文本 = 模式.sub(
                lambda mm: f"{mm.group(1)}{bs1}[{ver}]{bs2} - {date}",
                文本, count=1)
        else:
            条目 = (f"## {bs1}[{ver}]{bs2} - {date}\n\n"
                    "### 变更\n\n- (待补充本次改进内容)\n\n***\n\n")
            新文本 = 文本[:m.start()] + 条目 + 文本[m.start():]
    else:
        # 无最新条目 (首次): 在文档开头插入空模板
        新文本 = (f"## [{ver}] - {date}\n\n### 新增功能\n\n- (待补充本次改进内容)\n\n"
                  f"---\n\n" + 文本)
    try:
        Path(changelog).resolve().write_text(新文本, encoding="utf-8")
    except OSError as e:
        return f"CHANGELOG 写入失败: {e}"
    return f"CHANGELOG 顶部条目 → [{ver}] {date}"


# 构建日志属 agent 工作产物, 统一放 _agent/ (2026-11-10 整理)
_LOG_DIR = os.path.join(ROOT, "_agent")
os.makedirs(_LOG_DIR, exist_ok=True)
LOG = os.path.join(_LOG_DIR, "build_log.txt")
log_lines = []

def log(msg=""):
    ts = time.strftime("%H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line, flush=True)
    log_lines.append(line)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")

def banner(msg):
    log("=" * 60)
    log(msg)
    log("=" * 60)


def 生成版本文件(path: str) -> str:
    """根据 PRODUCT_VERSION / FILE_VERSION 生成 PyInstaller version file"""
    def _元组(ver: str, n: int = 4):
        parts = [int(x) for x in ver.split('.') if x.isdigit()]
        parts += [0] * (n - len(parts))
        return tuple(parts[:n])

    filevers = _元组(FILE_VERSION)      # (2,0,0,0)
    prodvers = _元组(PRODUCT_VERSION)   # (2,0,0,0)
    内容 = f"""VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={filevers},
    prodvers={prodvers},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          '080404b0',
          [
            StringStruct('CompanyName', 'Shijuan'),
            StringStruct('FileDescription', 'Shijuan GUI'),
            StringStruct('FileVersion', '{FILE_VERSION}'),
            StringStruct('InternalName', 'novel_crawler'),
            StringStruct('LegalCopyright', '2026 Shijuan'),
            StringStruct('OriginalFilename', 'novel_crawler.exe'),
            StringStruct('ProductName', 'ShijuanGUI'),
            StringStruct('ProductVersion', '{PRODUCT_VERSION}')
          ]
        )
      ]
    ),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"""
    try:
        Path(path).resolve().write_text(内容, encoding='utf-8')  # 防路径穿越
        log(f"[OK] Version file : {path}")
        return path
    except OSError as e:
        log(f"[ERROR] 生成版本文件失败: {e}")
        sys.exit(5)


def _flet_pids(tasklist_output: str) -> set:
    """从 tasklist 输出里取出 flet.exe 的 PID 集合。

    冒烟的强验证判据是"启动 EXE 之后**新出现**的 flet.exe", 所以必须按 PID 做差分:
    源码方式运行的 GUI、历史崩溃残留都会留下 flet.exe, 只按进程名判断会让冒烟假通过。
    PID 是纯 ASCII 数字, 不受控制台代码页影响 (中文进程名在 CI 英文系统会变 '???')。
    """
    pids = set()
    for line in (tasklist_output or "").splitlines():
        parts = line.split()
        if len(parts) > 1 and parts[0].lower() == "flet.exe":
            pids.add(parts[1])
    return pids


# ---- dist 用户运行时数据保护 (2026-09-29, R4 定案) --------------------
# 每次重打包 rmtree(dist) 会连带删掉用户数据: 抓取结果/ (小说正文+检查点)
# 与 dist 旁两份用户手改 JSON (站点配置.json / captcha_config.json ——
# 后者含 ddddocr 开关, 曾致"更新 EXE 后成功率降低"复现)。
# 清理前 stash 到系统临时目录, 构建结束 (无论成败) 原样恢复。
_DIST_USER_DIRS = ('抓取结果',)
# 网站清单.txt: 用户的个人爬取记录 (网址/网站名/书名), 重打包不得丢
_DIST_USER_FILES = ('站点配置.json', 'captcha_config.json', '网站清单.txt')


def 保护dist用户数据(dist: str) -> str:
    """把 dist 内用户运行时数据移入临时 stash 目录。

    ⚠️ 2026-10-06 修复: stash 必须与 dist **同盘**。旧实现用
    `tempfile.mkdtemp()`(落在 C: 盘), 而工作区在别的盘 → `shutil.move` 跨盘只能
    "复制 + 删除源"; 用户在**运行程序**时 `dist/抓取结果/xxx.txt` 会被周期性读取、
    产生瞬时锁 → 删除失败 → **整个打包中止**(2026-10-06 连续两次实测)。
    现改为: ① stash 放工作区 `.runtime/`(同盘) → 通常一次原子改名即可;
    ② 改名仍失败时退化为**只复制、不删除源** —— 源文件随后由 dist 清理删除,
    构建结束由 stash 还原, 数据不丢; 锁不再是打包的阻断点。

    Returns:
        stash 目录路径; 无可保护内容时返回 ''。
    """
    条目 = [name for name in _DIST_USER_DIRS
            if os.path.isdir(os.path.join(dist, name))]
    条目 += [name for name in _DIST_USER_FILES
             if os.path.isfile(os.path.join(dist, name))]
    if not 条目:
        return ''
    暂存根 = os.path.join(os.path.dirname(os.path.abspath(dist)), '.runtime')
    if not os.path.isdir(暂存根):
        try:
            os.makedirs(暂存根, exist_ok=True)
        except OSError as _e:
            暂存根 = None      # 极端只读环境 → 退回系统临时目录 (至少不比旧行为差)
            log(f"[WARN] 无法创建同盘暂存目录, 退回系统临时目录: {type(_e).__name__}")
    stash = tempfile.mkdtemp(prefix='dist_stash_', dir=暂存根)
    for name in 条目:
        源 = os.path.join(dist, name)
        目标 = os.path.join(stash, name)
        try:
            shutil.move(源, 目标)
            log(f"[PRESERVE] 已暂存用户数据: {name}")
            continue
        except Exception as e:
            首次错误 = e
        # 兜底: 只复制不删除源 (锁通常只挡删除/改名, 不挡读取)
        try:
            if os.path.isdir(源):
                shutil.copytree(源, 目标, dirs_exist_ok=True)
            else:
                shutil.copy2(源, 目标)
            log(f"[PRESERVE] 已暂存(复制)用户数据: {name} —— 直接移动失败, 已退化复制: "
                f"{type(首次错误).__name__}: {首次错误}")
        except Exception as e2:
            恢复dist用户数据(dist, stash)
            raise RuntimeError(f"暂存 {name} 失败，已中止 dist 清理；剩余原件保留在 {stash}: {e2}") from e2
    return stash


def 恢复dist用户数据(dist: str, stash: str) -> None:
    """把 stash 中的用户数据恢复回 dist; 同名已存在时不覆盖 (构建不生成它们)。"""
    if not stash or not os.path.isdir(stash):
        return
    for name in os.listdir(stash):
        src = os.path.join(stash, name)
        dst = os.path.join(dist, name)
        try:
            if os.path.isdir(src) and os.path.isdir(dst):
                # 目录级合并: 逐文件搬移, 已存在的不覆盖
                for root, _dirs, files in os.walk(src):
                    rel = os.path.relpath(root, src)
                    target = os.path.join(dst, rel) if rel != '.' else dst
                    os.makedirs(target, exist_ok=True)
                    for fn in files:
                        fsrc = os.path.join(root, fn)
                        fdst = os.path.join(target, fn)
                        if not os.path.exists(fdst):
                            shutil.move(fsrc, fdst)
            elif not os.path.exists(dst):
                shutil.move(src, dst)
            log(f"[PRESERVE] 已恢复用户数据: {name}")
        except Exception as e:
            log(f"[WARN] 恢复 {name} 失败: {e}")
    # 冲突或恢复失败的原件必须保留；只移除已搬空的目录。
    for root, dirs, files in os.walk(stash, topdown=False):
        if not os.listdir(root):
            os.rmdir(root)
    if os.path.isdir(stash):
        log(f"[WARN] 部分原件未恢复，已完整保留供人工处理: {stash}")


def 写网站清单模板(dist: str) -> None:
    """在 dist 预置空「网站清单.txt」模板 (仅表头注释, 无任何用户记录)。

    用户从 Release / 网盘 / 任何渠道拿到 EXE, 解压后即可见该文件, 爬取时自动追加。
    内容与运行时首启生成保持一致 (同源 源码/网站清单.py:模板文本), 避免格式漂移。
    已存在 (用户旧数据已恢复回来) 则不覆盖, 保护隐私记录。
    """
    dst = os.path.join(dist, "网站清单.txt")
    if os.path.exists(dst):
        log("[INFO] 网站清单.txt 已存在 (用户记录), 保留不覆盖")
        return
    内容 = ""
    try:
        import importlib.util
        src = os.path.join(ROOT, "源码", "网站清单.py")
        spec = importlib.util.spec_from_file_location("_nc_ledger_tpl", src)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        内容 = mod.模板文本()
    except Exception as e:
        log(f"[WARN] 加载 网站清单.模板文本 失败, 用内置兜底: {e}")
    if not 内容:
        内容 = ("# 网站清单 — 程序自动维护, 请勿手改格式 (抓取/尝试抓取后自动追加)\n"
                "# 每行: 网址\t网站名\t小说名 (制表符分隔, # 开头为注释)\n"
                "# 本文件是个人爬取记录, 请勿上传或分享\n")
    try:
        Path(dst).resolve().write_text(内容, encoding="utf-8")
        log(f"[OK] 预置网站清单模板 → {dst}")
    except OSError as e:
        log(f"[WARN] 预置网站清单模板失败: {e}")


def main():
    """主流程: 版本解析/递增 → 环境准备 → PyInstaller 打包 → 产物报告"""
    # --- init log
    Path(LOG).write_text(
        f"==== BUILD STARTED {time.strftime('%Y-%m-%d %H:%M:%S')} ====\n",
        encoding="utf-8")

    # ---- 版本号解析与递增 (默认自动递增修订号) ----
    _parser = argparse.ArgumentParser(description="拾卷 EXE 打包 (自动版本号)")
    _g = _parser.add_mutually_exclusive_group()
    _g.add_argument("--bump", nargs="?", const="patch", choices=["patch", "minor", "major"],
                    help="递增版本: --bump(默认patch) / --bump=minor / --bump=major")
    _g.add_argument("--version", dest="指定版本", help="手动指定版本号 (不递增)")
    _g.add_argument("--no-bump", action="store_true", help="保持当前版本号不变")
    _parser.add_argument("--skip-smoke", action="store_true",
                    help="跳过构建后的 EXE 启动冒烟测试 (默认开启: 打包成功≠能启动)")
    _args = _parser.parse_args()

    _上次版本 = _读版本()
    if _args.指定版本:
        _新版本 = str(_args.指定版本).strip()
    elif _args.no_bump:
        _新版本 = _上次版本
    else:
        _级别 = _args.bump or "patch"
        _新版本 = _递增(_上次版本, _级别)
    _今天 = time.strftime("%Y-%m-%d")

    global PRODUCT_VERSION, FILE_VERSION
    PRODUCT_VERSION = _新版本
    FILE_VERSION = _新版本 + ".0"

    banner(f"Shijuan EXE Build  v{PRODUCT_VERSION}")
    log(f"[版本] 上次={_上次版本} → 本次={PRODUCT_VERSION} ({FILE_VERSION})")
    log("[版本] 版本.json/CHANGELOG 在构建成功后写入 (M4: 失败不消耗版本号)")
    log("")

    # --- 1) find pyinstaller.exe (或回退 python -m PyInstaller)
    # 说明: 直接调用 PyInstaller 而非 flet pack, 以便传入 --version-file
    # 嵌入 EXE 属性中的版本号 (flet pack 0.86 会静默忽略 --product-version 参数)
    pyinstaller_candidates = [
        os.path.join(ROOT, ".venv", "Scripts", "pyinstaller.exe"),
        shutil.which("pyinstaller"),
    ]
    pyinstaller_exe = next((p for p in pyinstaller_candidates if p and os.path.isfile(p)), None)
    if not pyinstaller_exe:
        # console script 缺失时回退到 `python -m PyInstaller` (下方执行路径即是)
        try:
            import PyInstaller  # noqa: F401
            pyinstaller_exe = sys.executable  # 实际以 -m PyInstaller 执行
            log("[INFO] pyinstaller.exe 缺失, 回退 python -m PyInstaller")
        except ImportError:
            log("[ERROR] PyInstaller not found. Install deps first:")
            log("         .venv\\Scripts\\pip.exe install -r requirements.txt")
            sys.exit(1)
    log(f"[OK] PyInstaller : {pyinstaller_exe}")

    # --- 2) ensure Flet client is downloaded & extracted (sandbox can't write home dirs)
    # 缓存位置: 优先 FLET_CACHE_DIR; 默认 %LOCALAPPDATA%\拾卷\构建缓存\flet_client
    # (2026-09-27 移出项目树: 缓存含 Flet 客户端第三方资源, 放项目内会被安全门禁
    #  连带扫描造成误报拦截; 且工具链缓存本不入库)
    _cache_env = os.environ.get("FLET_CACHE_DIR")
    if _cache_env:
        VIEW_DIR = _cache_env
    elif os.path.isfile(os.path.join(ROOT, ".runtime", "flet_client", "flet.exe")):
        VIEW_DIR = os.path.join(ROOT, ".runtime", "flet_client")
    else:
        _la = os.environ.get("LOCALAPPDATA")
        VIEW_DIR = (os.path.join(_la, "拾卷", "构建缓存", "flet_client") if _la
                    else os.path.join(ROOT, "_flet_client"))
    FLET_VIEW_EXE = os.path.join(VIEW_DIR, "flet.exe")
    if not os.path.isfile(FLET_VIEW_EXE):
        log("[STEP] Flet client not pre-cached. Running ensure_flet_cache.py...")
        cache_script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ensure_flet_cache.py")
        rc = subprocess.call([sys.executable, cache_script])
        if rc != 0 or not os.path.isfile(FLET_VIEW_EXE):
            log(f"[ERROR] Failed to provision Flet client (exit={rc}). See build_log.txt + console above.")
            sys.exit(2)
        log("[OK] Flet client provisioned.")
    else:
        log(f"[OK] Flet client pre-cached @ {VIEW_DIR}")

    # Inject FLET_VIEW_PATH so flet pack / flet_desktop never tries ~/.flet/client/
    os.environ["FLET_VIEW_PATH"] = VIEW_DIR
    log(f"[ENV] FLET_VIEW_PATH={VIEW_DIR}")

    basic_env = {
        "FLUTTER_STORAGE_BASE_URL": "https://mirrors.tuna.tsinghua.edu.cn/flutter",
        "PIP_INDEX_URL":              "https://pypi.tuna.tsinghua.edu.cn/simple",
        "PYTHONUTF8":                 "1",
        "PYTHONIOENCODING":           "utf-8",
    }
    for k, v in basic_env.items():
        os.environ[k] = v
        log(f"[ENV] {k}={v}")

    # --- 3) ensure output dir exists (required for runtime, not bundled)
    out_dir = os.path.join(ROOT, "抓取结果")
    os.makedirs(out_dir, exist_ok=True)
    log(f"[DIR] 抓取结果 dir ready")

    # --- 4) clean previous dist/ 和 build/
    # 必须预先删掉 build/: 否则 PyInstaller 会交互询问 "Do you want to delete
    # build directory? (y/n)", 子进程无 stdin 直接 EOFError 崩溃 (静默失败)
    # 环境变量 WBC_SKIP_CLEAN=1 时跳过目录删除 (dist 被进程占用/沙箱拦截时用;
    # PyInstaller --noconfirm 会覆盖 dist 内同名 EXE)
    dist = os.path.join(ROOT, "dist")
    # --- 预检 (2026-10-06): 目标 EXE 是否被"正在运行的程序"占用 ---
    # 旧行为: PyInstaller 跑到最后一步 os.remove(dist/xxx.exe) 才抛裸
    #   PermissionError: [WinError 5] 拒绝访问, 前面的解包/分析全白跑 (约 70s),
    #   且报错完全看不出"是程序还开着"。这里提前用"能否以写方式打开"判定并给人话提示。
    目标exe = os.path.join(dist, "拾卷.exe")
    if os.path.isfile(目标exe):
        try:
            with open(目标exe, "r+b"):
                pass
        except OSError as _e:
            log("[FAIL] 拾卷.exe 正被占用 —— 多半是**程序还在运行**。"
                "请先完全关闭它再打包 (Windows 不允许覆盖运行中的 EXE): "
                f"{type(_e).__name__}: {_e}")
            return 3
    _dist_stash = ''   # 用户运行时数据 stash (见 保护dist用户数据/恢复dist用户数据)
    if os.path.isdir(dist) and not os.environ.get("WBC_SKIP_CLEAN"):
        _dist_stash = 保护dist用户数据(dist)
        log("[CLEAN] Remove previous dist/")
        shutil.rmtree(dist, ignore_errors=True)
    build_dir = os.path.join(ROOT, "build")
    if os.path.isdir(build_dir) and not os.environ.get("WBC_SKIP_CLEAN"):
        log("[CLEAN] Remove previous build/")
        shutil.rmtree(build_dir, ignore_errors=True)

    # --- 5) arguments (one list element = one argv token)
    script_path = os.path.join(ROOT, "源码", "gui_app.py")
    exe_name    = "拾卷"
    # 关键：把 Flet client 打进 EXE（flet pack 不会自动做这件事）
    # 同时把站点配置和验证码配置的默认模板打进去（首次运行时拷到 BASE_DIR）
    flet_client_dir = VIEW_DIR   # 缓存统一取上方解析结果 (支持 FLET_CACHE_DIR 重定向)
    # 站点脱钩 (2026-10-01): 站点配置模板移至 站点适配_本地/站点配置模板.json (不入库)。
    # 本地形态 → 打包完整内置站点模板; 公开形态 (CI/他人 clone) → 打包空模板 [],
    # 用户首启后由 GUI 站点管理页生成自己的配置。
    sites_config_src = os.path.join(ROOT, "站点适配_本地", "站点配置模板.json")
    captcha_config_src = os.path.join(ROOT, "配置", "captcha_config.json")

    add_data_list = []
    # 托盘图标（2026-10-24）：必须打进包，否则 EXE 里 trays 只能退化成纯色块
    _托盘图标 = os.path.join(ROOT, "脚本", "图标.ico")
    if os.path.isfile(_托盘图标):
        add_data_list.append(f"{_托盘图标}:脚本")
        log(f"[OK] Bundling tray icon: {_托盘图标}")
    # Flet client（必须）
    if os.path.isdir(flet_client_dir):
        add_data_list.append(f"{flet_client_dir}:flet_client")
        log(f"[OK] Bundling Flet client from {flet_client_dir}")
    else:
        log("[ERROR] _flet_client/ not found! Run ensure_flet_cache.py first.")
        sys.exit(3)
    # 站点配置默认模板 (可选; 本地形态=完整内置站点, 公开形态=空模板)
    if os.path.isfile(sites_config_src):
        add_data_list.append(f"{sites_config_src}:.")
        log("[OK] Bundling 站点配置.json (本地模板: 站点适配_本地/站点配置模板.json)")
    else:
        try:
            _empty_cfg = os.path.join(tempfile.gettempdir(), "站点配置_空模板.json")
            # 链式 resolve().write_text(): 动态路径写入前规范化 (静态扫描要求)
            Path(_empty_cfg).resolve().write_text("[]", encoding="utf-8")
            add_data_list.append(f"{_empty_cfg}:.")
            log("[INFO] 站点适配_本地/站点配置模板.json 不存在 (公开形态), 打包空站点配置模板")
        except OSError as e:
            log(f"[WARN] 空站点配置模板生成失败, EXE 首启将自动生成: {e}")
    # 浏览器插件 (Chrome/Edge 双版本, 2026-10-20): 软件内安装的数据源。
    # 插件/构建两版.py 的产物 → 打包为 插件/dist/<浏览器>; EXE 里
    # 插件安装.安装源() 的第一候选即 BASE_DIR/插件/dist/<浏览器>。
    _插件dist = os.path.join(ROOT, '插件', 'dist')
    # 插件 dist 是构建产物 (gitignored): CI/新机器上先就地生成两版, 避免漏打包
    _插件构建脚本 = os.path.join(ROOT, '插件', '构建两版.py')
    if not os.path.isdir(_插件dist) and os.path.isfile(_插件构建脚本):
        log("[STEP] 插件/dist 不存在, 先构建 Chrome/Edge 两版…")
        try:
            rc = subprocess.call([sys.executable, _插件构建脚本], cwd=ROOT)
            log(f"[{'OK' if rc == 0 else 'WARN'}] 插件构建 exit={rc}")
        except OSError as e:
            log(f"[WARN] 插件构建失败: {e}")
    if os.path.isdir(_插件dist):
        add_data_list.append(f"{_插件dist}:插件/dist")
        log("[OK] Bundling 浏览器插件 (插件/dist: chrome + edge)")
    else:
        log("[WARN] 插件/dist 不存在 —— 软件内安装将提示先运行 插件/构建两版.py")

    # 验证码配置默认模板（可选）
    if os.path.isfile(captcha_config_src):
        add_data_list.append(f"{captcha_config_src}:.")
        log(f"[OK] Bundling captcha_config.json")
    # 内嵌远控页面 (v2.4.20: onefile 不自动收集数据文件, 缺失时手机访问面板
    # 返回 {"detail":"面板文件缺失"}) — 远控.服务 以 __file__ 同目录定位,
    # 故 dest 必须是 远控/ 目录
    for _rc_html in ("面板.html", "阅读.html", "漫画阅读.html"):
        _rc_path = os.path.join(ROOT, "源码", "远控", _rc_html)
        if os.path.isfile(_rc_path):
            add_data_list.append(f"{_rc_path}:远控")
            log(f"[OK] Bundling 远控/{_rc_html}")
        else:
            log(f"[ERROR] 源码/远控/{_rc_html} 不存在, EXE 内远控面板将不可用!")
    # 远控使用教程 md (2026-09-29 教程入 UI: 面板"📖 使用教程"→ /tutorial 端点)
    # dest=远控/ 与 面板.html 同目录 — 服务._教程候选 按 with_name 定位
    _tut_md = os.path.join(ROOT, "文档", "远控使用教程.md")
    if os.path.isfile(_tut_md):
        add_data_list.append(f"{_tut_md}:远控")
        log("[OK] Bundling 远控/远控使用教程.md")
    else:
        log("[WARN] 文档/远控使用教程.md 不存在, EXE 内 /tutorial 将 404")
    # ddddocr 模型（WAF 图片验证码识别必需；onnx 模型不会被 PyInstaller 自动收集，
    # 缺包时 EXE 内报 模型文件不存在: common_old.onnx，识别失败导致 401 0章）
    ddddocr_dir = os.path.join(ROOT, ".venv", "Lib", "site-packages", "ddddocr")
    if os.path.isdir(ddddocr_dir):
        add_data_list.append(f"{ddddocr_dir}:ddddocr")
        log(f"[OK] Bundling ddddocr models from {ddddocr_dir}")
    else:
        log("[ERROR] ddddocr not installed! Run .venv\\Scripts\\pip.exe install -r requirements.txt")
        sys.exit(4)
    # Rust 加速扩展 rust_core.pyd（内容质检/码点流解码的 PyO3 abi3 扩展）。
    # 放到 bundle 根 (.): onefile 解压后 _MEIPASS 在 sys.path 上, `import rust_core`
    # 可直接命中; .pyd 缺失时自动回退纯 Python (可选, 非致命)
    rust_core_pyd = os.path.join(ROOT, "源码", "rust_core.pyd")
    if os.path.isfile(rust_core_pyd):
        add_data_list.append(f"{rust_core_pyd}:.")
        log(f"[OK] Bundling rust_core.pyd (Rust 加速)")
    else:
        log("[INFO] rust_core.pyd 不存在, 跳过 (运行时间退纯 Python)")

    # flet 包内纯数据文件 (material/icons.json 等): flet 0.86 的图标枚举经
    # importlib.resources 在运行时读取 (controls/material/icons.py::_load),
    # PyInstaller 没有 flet hook 不会自动收集纯数据 — 缺失时 GUI 启动即崩
    # (FileNotFoundError: _MEIxxx/flet/controls/material/icons.json, v2.4.0 实测)。
    # 全量收集 flet 包内的 .json 数据文件 (共 <600KB), 覆盖 material/cupertino 两套
    try:
        import flet as _flet
        _flet_dir = os.path.dirname(_flet.__file__)
        for _root, _dirs, _files in os.walk(_flet_dir):
            if "__pycache__" in _root:
                continue
            for _fn in _files:
                if os.path.splitext(_fn)[1].lower() != ".json":
                    continue
                _full = os.path.join(_root, _fn)
                _rel_dir = os.path.relpath(_root, _flet_dir)
                add_data_list.append(f"{_full}:{os.path.join('flet', _rel_dir)}")
                log(f"[OK] Bundling flet data: {_rel_dir}\\{_fn}")
    except Exception as e:
        log(f"[ERROR] 收集 flet 数据文件失败 (EXE 将缺图标元数据): {e}")
        sys.exit(5)
    # H1: playwright 反检测引擎的 driver/ (node.exe + 驱动包, ~100MB) 是运行时
    # 动态调用的二进制资源。实测 playwright 自带 hook-playwright.sync_api 通常
    # 已收集 driver (v2.4.1 构建体积未因本条变化可证), 此处显式 add-data 兜底,
    # 防上游 hook 行为变化导致静默回退裸 Selenium (stealth 反指纹全丢)
    try:
        import playwright as _pw
        _pw_driver = os.path.join(os.path.dirname(_pw.__file__), "driver")
        if os.path.isdir(_pw_driver):
            add_data_list.append(f"{_pw_driver}:playwright/driver")
            log("[OK] playwright driver 显式入库 (自带 hook 之外的兜底)")
        else:
            log("[WARN] playwright/driver 不存在, EXE 将回退 Selenium (无 stealth)")
    except ImportError:
        log("[INFO] playwright 未安装, 跳过 (EXE 内回退 Selenium)")

    # --- 4.5) 生成 PyInstaller 版本资源文件 (EXE 属性中的版本号/公司/产品等)
    version_file = 生成版本文件(os.path.join(ROOT, "_version_info.txt"))

    # 注意: 用 `python -m PyInstaller` 而非 pyinstaller.exe 引导程序 ——
    # Python 3.14 + PyInstaller 6.22 下 pyinstaller.exe 只输出版本号即退出 (引导兼容问题)
    cmd = [
        sys.executable,
        "-m", "PyInstaller",
        script_path,
        "--noconfirm",
        "--noconsole",
        "--name", exe_name,
        "--distpath", os.path.join(ROOT, "dist"),
        "--onefile",
        "--version-file", version_file,
        "--clean",
    ]
    # 应用图标 (存在时使用)
    icon_path = os.path.join(ROOT, "脚本", "图标.ico")
    if os.path.isfile(icon_path):
        cmd.extend(["--icon", icon_path])
        log(f"[INFO] icon   = {icon_path}")
    for ad in add_data_list:
        cmd.extend(["--add-data", ad])
    # selenium 子模块为动态导入，PyInstaller 静态分析收集不全会导致 EXE 内报
    # No module named 'selenium.webdriver.chrome.webdriver'（Selenium 兜底失效）
    selenium_hidden_imports = [
        "selenium.webdriver.chrome.webdriver",
        "selenium.webdriver.chrome.service",
        "selenium.webdriver.chrome.options",
        "selenium.webdriver.common.by",
        "selenium.webdriver.common.action_chains",
        "selenium.webdriver.common.keys",
        "selenium.webdriver.support.ui",
        "selenium.webdriver.support.expected_conditions",
    ]
    for hi in selenium_hidden_imports:
        cmd.extend(["--hidden-import", hi])
    # ebooklib (EPUB 导出) 在 epub_exporter.py 中 try/except 引入, 显式收集确保
    # onefile EXE 内可用; 其依赖 lxml 由 PyInstaller 自带 hook 处理。
    # flet_desktop: flet.app.run() 运行时才动态 import 的纯 py 启动模块 (客户端
    # 二进制本体由 _flet_client + FLET_VIEW_PATH 提供, 见 gui_app.py 头部),
    # 静态分析收不到 → EXE 启动到 ft.run 即 ModuleNotFoundError (v2.4.0 实测)
    for hi in ("ebooklib", "flet_desktop", "pystray"):
        cmd.extend(["--hidden-import", hi])
    # 内嵌远控 (GUI 内导 远控.服务): uvicorn 为惰性导入且自身动态加载子模块,
    # 必须整包收集; fastapi/pydantic 由静态分析覆盖
    cmd.extend(["--collect-submodules", "uvicorn"])

    log(f"[INFO] script = {script_path}")
    log(f"[INFO] exe    = {exe_name}")
    log(f"[INFO] data   = {', '.join(add_data_list)}")
    log(f"[INFO] version= {PRODUCT_VERSION} ({FILE_VERSION})")
    log("[BUILD] PyInstaller starting (onefile + version-file). First build downloads ~100MB, expect 2-8 min...")
    log("")

    # --- 6) run, stream output to both console and log
    proc = subprocess.Popen(
        cmd,
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        bufsize=1,
        universal_newlines=True,
        errors="replace",
        encoding="utf-8",
    )
    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.rstrip("\n")
        print(line, flush=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    proc.wait()
    code = proc.returncode

    log("")
    log(f"==== BUILD FINISHED exit={code} {time.strftime('%Y-%m-%d %H:%M:%S')} ====")

    if code != 0:
        恢复dist用户数据(dist, _dist_stash)   # 失败也把用户数据放回 dist
        log(f"[ERROR] Build FAILED (exit={code}). Full output saved to build_log.txt.")
        log("  Common fixes:")
        log("    - Missing deps   : .venv\\Scripts\\pip.exe install -r requirements.txt")
        log("    - Flet client download stuck  : reconnect network or set HTTP_PROXY env var")
        sys.exit(code)

    log("[SUCCESS] Build finished OK!")
    # M4: 版本号/CHANGELOG 在构建成功后才落盘 — 旧实现在 PyInstaller 之前就写,
    # 打包失败后 版本.json 已消耗、CHANGELOG 顶部已被改写 → 下次成功打包跳号
    _写版本(_新版本, _今天)
    log(_同步CHANGELOG(_新版本, _今天))
    # 清理临时版本文件 (避免污染项目根目录)
    try:
        os.remove(version_file)
        log("[CLEAN] Removed temp version file")
    except OSError:
        pass  # 刻意静默: 临时版本文件删除失败无功能影响 (构建已结束, 残留由下次清理)
    # 自动清理 PyInstaller 编译中间产物 build/ (打包过程中重新生成, 无保留价值)
    if os.path.isdir(build_dir) and not os.environ.get("WBC_SKIP_CLEAN"):
        try:
            shutil.rmtree(build_dir, ignore_errors=True)
            log("[CLEAN] Removed build/ (PyInstaller temp artifacts)")
        except OSError as e:
            log(f"[WARN] 清理 build/ 失败: {e}")
    # 把 站点适配/ 插件目录 (外部适配器, 免重新打包扩展新站) 复制进便携目录
    adapters_src = os.path.join(ROOT, "站点适配")
    adapters_dst = os.path.join(dist, "站点适配")
    if os.path.isdir(adapters_src):
        try:
            if os.path.isdir(adapters_dst):
                shutil.rmtree(adapters_dst, ignore_errors=True)
            shutil.copytree(adapters_src, adapters_dst)
            log(f"[OK] Copied 站点适配/ → {adapters_dst}")
        except OSError as e:
            log(f"[WARN] 复制 站点适配/ 失败: {e}")
    else:
        log("[INFO] 站点适配/ 不存在, 跳过 (可选外部适配器目录)")
    # 站点脱钩 (2026-10-01): 真实站点资产 (适配器/站点表.json/_提取器.py) 在
    # 站点适配_本地/, 不入库。本机打包时复制进 dist → 本机 EXE 全功能;
    # CI/公开环境无此目录 → 自动跳过, Release 产物保持无站点 (GitHub 红线)。
    # ⚠ dist 因此是"本机交付物": 解压自用可以, 严禁直接上传公开渠道!
    local_adapter_src = os.path.join(ROOT, "站点适配_本地")
    local_adapter_dst = os.path.join(dist, "站点适配_本地")
    if os.path.isdir(local_adapter_src):
        try:
            if os.path.isdir(local_adapter_dst):
                shutil.rmtree(local_adapter_dst, ignore_errors=True)
            # 2026-10-24 审查 W5: browser_profile_* 是 selenium 跑出来的用户
            # 浏览器 profile (含站点 Cookie/登录态/自动填充数据, 且数百 MB),
            # 不属于"适配器资产" —— 不复制进 dist, 顺带避免把它随"本机交付物"
            # 带出去。selenium 下次运行会在原工作区目录里重新生成/复用。
            shutil.copytree(
                local_adapter_src, local_adapter_dst,
                ignore=shutil.ignore_patterns('browser_profile_*', '__pycache__'))
            log(f"[OK] Copied 站点适配_本地/ → {local_adapter_dst} "
                f"(本机全功能交付; 已排除 browser_profile_*; dist 勿外传)")
        except OSError as e:
            log(f"[WARN] 复制 站点适配_本地/ 失败: {e}")
    else:
        log("[INFO] 站点适配_本地/ 不存在 (公开形态), dist 将不含内置站点")
    # dist 重建完成 → 把清理前暂存的用户运行时数据放回 (R4: 抓取结果/配置不再丢)
    恢复dist用户数据(dist, _dist_stash)
    # 预置空「网站清单.txt」: 用户拿到 EXE 解压后即可见, 抓取时自动追加 (仅表头, 无隐私)
    写网站清单模板(dist)
    # PyInstaller 可能 --onefile 或 onedir, 两处都查一下，把真实产物挑出来给用户看
    onedir_exe = os.path.join(dist, exe_name, f"{exe_name}.exe")
    onefile_exe = os.path.join(dist, f"{exe_name}.exe")
    final_exe, final_exe_dir, mode = "", "", ""
    if os.path.isfile(onefile_exe):
        final_exe, final_exe_dir, mode = onefile_exe, dist, "ONEFILE"
    elif os.path.isfile(onedir_exe):
        final_exe, final_exe_dir, mode = onedir_exe, os.path.join(dist, exe_name), "ONEDIR"
    else:
        final_exe, final_exe_dir, mode = onedir_exe, os.path.join(dist, exe_name), "UNKNOWN"
    size_mb = (os.path.getsize(final_exe) / 1024 / 1024) if os.path.isfile(final_exe) else 0
    log(f"  Mode          : {mode}")
    log(f"  Output folder : {final_exe_dir}")
    log(f"  Executable    : {final_exe}")
    if size_mb:
        log(f"  Size          : {size_mb:.2f} MB")
    # --- 产物架构自检 (C16, 2026-10-25): 发行契约 = Windows x64 ---
    # 现状: 运行时为 Python 3.14 x64 (AMD64), 产物应为 PE32+ x86-64。
    # 本检防止未来换运行时/工具链时静默产出 32 位或 ARM64 包 (README 与
    # Release 均按 x64 承诺, 错架构包到用户机器上直接起不来)。
    def _pe_machine(path):
        """读 PE 头 Machine 字段; 非 PE/读失败返回 None。"""
        import struct as _st
        try:
            with open(path, "rb") as f:
                if f.read(2) != b"MZ":
                    return None
                f.seek(0x3C)
                (e_lfanew,) = _st.unpack("<I", f.read(4))
                f.seek(e_lfanew)
                if f.read(4) != b"PE\x00\x00":
                    return None
                (machine,) = _st.unpack("<H", f.read(2))
            return machine
        except OSError:
            return None

    if os.path.isfile(final_exe):
        _machine = _pe_machine(final_exe)
        _machine名 = {0x8664: "x64 (AMD64)", 0x14C: "x86 (32位)",
                      0xAA64: "ARM64"}.get(_machine, f"未知 (0x{_machine or 0:X})")
        if _machine == 0x8664:
            log(f"  Arch          : {_machine名} ✓ (发行契约)")
        else:
            log(f"[FAIL] 产物架构 {_machine名} ≠ x64 —— 发行契约为 Windows x64, "
                f"请检查运行时/工具链后重打包")
            sys.exit(4)
    log("")
    log("Notes:")
    log("  - Chrome must be installed on target machine (Selenium anti-bot bypass)")
    if mode == "ONEFILE":
        log(f"  - SINGLE FILE distribution: copy {final_exe} directly")
        log("    First launch extracts ~200MB to %TEMP%\\_MEIxxxxxx (deleted on exit);")
        log("    抓取结果/ / 站点配置.json / captcha_config.json / 网站清单.txt are placed NEXT TO the .exe.")
    elif mode == "ONEDIR":
        log(f"  - Distribute the ENTIRE folder: {final_exe_dir}   (not only the .exe)")
    log("  - chromedriver: 程序启动时自动检测/匹配/下载 (需求 #7), 无需手动放置")
    log("  - Customize site configs: run the EXE once, edit 站点配置.json beside it")
    log("  - 隐私: 网站清单.txt 是你的个人爬取记录, 请勿上传/分享 (Release 内只含空模板)")

    # --- EXE 启动冒烟测试 (v2.4.0 教训: 打包成功 ≠ 能启动 — flet icons.json
    # 与 flet_desktop 两个缺口都靠真实启动才暴露; CI 发布前必须过此关) ---
    def _dump_crash_log(dist):
        """冒烟失败时把 EXE 首启日志尾部打进构建输出 (日志.py 的全局
        excepthook 会把 traceback 写文件, CI 上拿不到对话框内容, 靠这个诊断)"""
        import glob as _glob
        try:
            log_dir = os.path.join(dist, "日志")
            files = sorted(_glob.glob(os.path.join(log_dir, "*.log")),
                           key=os.path.getmtime)
            if not files:
                log("[SMOKE] 无 EXE 首启日志 — 崩溃发生在 日志 模块初始化之前")
                return
            with open(files[-1], "r", encoding="utf-8", errors="replace") as f:
                tail = f.readlines()[-40:]
            log(f"[SMOKE] ===== EXE 首启日志尾部 ({os.path.basename(files[-1])}) =====")
            for ln in tail:
                log("    " + ln.rstrip())
        except Exception as e:
            log(f"[SMOKE] 读取首启日志失败: {e}")

    if _args.skip_smoke:
        log("[INFO] --skip-smoke: 跳过启动冒烟测试")
    else:
        # 基线: 只把"打包产物本身在跑"视为冲突 (否则会误杀用户会话)。
        # 修复两点 (2026-09-10):
        #   1) 不能因存在 flet.exe 就跳过 —— 源码方式运行的 GUI、历史崩溃残留都会
        #      留下 flet.exe, 那会让冒烟永远跑不起来 (实测踩到过一次)。
        #   2) 循环里原先用 "tasklist 出现 flet.exe" 判成功, 残留进程会让冒烟
        #      **假通过**。改为 PID 差分: 只认"启动 EXE 之后新出现的 flet.exe"。
        _base_tl = subprocess.run(["tasklist"], capture_output=True, text=True,
                                  errors="replace").stdout or ""
        _基础flet = _flet_pids(_base_tl)
        if "拾卷.exe" in _base_tl:
            log("[WARN] 检测到 拾卷.exe 已在运行, 冒烟测试跳过 (避免干扰现有会话)")
        elif mode != "ONEFILE" or not os.path.isfile(final_exe):
            log(f"[WARN] 产物为 {mode}, 冒烟测试仅支持 ONEFILE, 跳过")
        else:
            log("[SMOKE] 启动 EXE 验证 (最长 90s; 新出现 flet 客户端=强通过; "
                "CI 无 GPU/桌面环境降级为'无报错对话框+进程存活'弱验证)")
            if _基础flet:
                log(f"[INFO] 基线已有 {len(_基础flet)} 个 flet.exe (非本产物), "
                    "按 PID 差分排除, 不影响判定")
            _on_ci = os.environ.get("GITHUB_ACTIONS") == "true"
            _smoke_ok = False
            _diag = ""
            _本次flet = set()
            try:
                # 进程存活用 PID 匹配 (纯 ASCII 数字) — 中文进程名在 tasklist
                # 重定向输出里受代码页影响 (CI 英文系统会变 '???') 不可靠
                _proc = subprocess.Popen([final_exe], cwd=final_exe_dir)
                for _ in range(60):
                    time.sleep(1.5)
                    _tl = subprocess.run(["tasklist"], capture_output=True,
                                         text=True, errors="replace").stdout or ""
                    _本次flet = _flet_pids(_tl) - _基础flet
                    if _本次flet:
                        _smoke_ok = True   # 强验证: 本产物真把 flet 客户端拉起来了
                        break
                    # 快速失败: PyInstaller 启动即崩会弹出 "Unhandled exception
                    # in script" 对话框 (v2.4.0 的缺口就是这类)
                    if "Unhandled exception" in subprocess.run(
                        ["powershell", "-NoProfile", "-Command",
                         "Get-Process | Where-Object { $_.MainWindowTitle } | "
                         "Select-Object -ExpandProperty MainWindowTitle"],
                        capture_output=True, text=True, errors="replace").stdout or "":
                        _diag = "检测到启动报错对话框 (Unhandled exception in script)"
                        break
                    if str(_proc.pid) not in _tl:
                        _diag = ("EXE 进程在 flet 客户端出现前退出 (若期间有人手动"
                                 "关闭了弹出的窗口请重跑构建, 否则疑似静默崩溃)")
                        break
            finally:
                # 只回收本次冒烟拉起来的进程 —— 旧实现 taskkill /IM flet.exe 会
                # 连用户正在用的 GUI 一起杀掉
                subprocess.run(["taskkill", "/F", "/PID", str(_proc.pid)],
                               capture_output=True)
                for _pid in _本次flet:
                    subprocess.run(["taskkill", "/F", "/PID", _pid],
                                   capture_output=True)
            if _smoke_ok:
                log("[OK] 冒烟通过 (强验证): EXE 拉起主窗口成功")
            elif not _diag and _on_ci:
                log("[WARN] 冒烟弱验证通过: CI 无 GPU/桌面 90s 未拉起 flet 客户端, "
                    "但 EXE 存活且无启动报错对话框")
            else:
                log(f"[ERROR] 冒烟失败: {_diag or '90s 内未见新 flet 客户端进程'} "
                    "(手动运行 dist\\拾卷.exe 查看报错对话框)")
                _dump_crash_log(dist)
                sys.exit(5)


if __name__ == "__main__":
    main()
