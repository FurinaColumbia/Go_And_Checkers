"""Windows launcher and opt-in environment setup. Keep startup stdlib-only."""
import argparse
from importlib.util import find_spec
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".venv-m6"
PY = LOCAL / "Scripts" / "python.exe"
MARKER = LOCAL / ".chiqi-play"
INDEX = "https://download.pytorch.org/whl/"
NODE_URL = "https://nodejs.org/zh-cn/download"
GUIDE = """吃棋 · 人机运行环境

  1. 安装 Node.js LTS 和 64 位 Python，推荐 Python 3.13 x64。
     {node}
     https://www.python.org/downloads/windows/
  2. 完整解压项目，保留内置模型和目录结构。
  3. 双击“安装人机环境.cmd”，按提示选择 CPU 或 NVIDIA CUDA。
  4. 双击“吃棋人机.cmd”开始。如需试玩最新候选，双击“试玩四档候选.cmd”。
     版本固定在服务启动时。请保留窗口，按 Ctrl+C 关闭服务。

选择安装后才会联网下载 NumPy、PyTorch 及其依赖。
依赖只安装到项目的 .venv-m6，已有的 .venv-m3 可以继续使用。
无需 npm install，也不需要单独的 AI 服务或密钥。
只玩双人版直接打开“吃棋.html”。""".format(node=NODE_URL)


def node_check():
    exe = shutil.which("node")
    if not exe:
        print(f"未找到 Node.js。请从 {NODE_URL} 安装 LTS 版，之后重新打开本窗口。")
        return False
    # Probe the actual rule modules, including ESM support, instead of guessing
    # compatibility from the major version of node on PATH.
    js = """import {createGame} from './engine/index.js'
import {encode} from './ai/environment.js'
if(encode(createGame()).legal.length!==122)process.exit(1)
console.log(process.version)"""
    try:
        proc = subprocess.run([exe, "--input-type=module", "-e", js], cwd=ROOT,
                              capture_output=True, timeout=12, check=True)
    except (OSError, subprocess.SubprocessError):
        print("Node.js 无法载入规则引擎。请检查是否完整解压，并安装 Node.js LTS。")
        return False
    print("Node.js", proc.stdout.decode().strip(), "可用，空棋盘规则检查通过。")
    return True


def check_packages():
    print(f"检查 Python {sys.version.split()[0]}　{sys.executable}")
    os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")
    try:
        missing = [name for module, name in (("numpy", "NumPy"), ("torch", "PyTorch"))
                   if find_spec(module) is None]
        if missing:
            print("当前 Python 环境缺少 " + "、".join(missing) + "。")
            return False
        import numpy as np
        import torch
        if not hasattr(torch, "inference_mode") or int(torch.__version__.split(".")[0]) < 2:
            raise ImportError("需要 PyTorch 2 系列")
        torch.from_numpy(np.zeros(1, np.float32)).numpy()
        print(f"NumPy {np.__version__}　PyTorch {torch.__version__}　"
              f"CUDA {'可用' if torch.cuda.is_available() else '不可用，可使用 CPU'}")
        if not hasattr(getattr(torch, "amp", None), "GradScaler"):
            print("此环境缺少训练所需的 torch.amp.GradScaler。对战可继续，训练请使用项目推荐的 PyTorch 版本。")
        return True
    except (ImportError, OSError, RuntimeError, ValueError, AttributeError) as err:
        print(f"NumPy 或 PyTorch 尚未就绪。{err}")
        return False


def check_assets(kind):
    if not (ROOT/"吃棋.html").is_file():
        print("缺少吃棋.html，请完整解压后再启动。")
        return False
    try:
        from ai.m6.registry import ACTIVE, load_roster
        roster = load_roster(ACTIVE,kind=kind)
        print(f"模型文件校验通过　{ACTIVE}　{kind}　" + " · ".join(roster))
        return True
    except (ImportError, OSError, KeyError, TypeError, ValueError, RuntimeError) as err:
        print("找不到完整的模型包。请检查运行环境说明和项目目录。", err)
        return False


def install(mode, wheelhouse=None):
    """Only create an isolated, project-owned environment after explicit consent."""
    if mode not in ("cpu", "cuda"):
        raise ValueError("请先选择 CPU 或 CUDA 版本。")
    if wheelhouse is not None:
        wheelhouse = Path(wheelhouse).resolve()
        if not wheelhouse.is_dir():
            raise ValueError("指定的离线依赖目录不存在。")
    if (os.name != "nt" or not (3, 10) <= sys.version_info[:2] <= (3, 14)
            or sys.implementation.name != "cpython" or sys.maxsize < 2**32):
        print("此安装器面向 Windows x64 和 CPython 3.10 到 3.14。建议安装 Python 3.13 x64。")
        return 2
    if LOCAL.exists():
        if LOCAL.resolve() != LOCAL or not MARKER.is_file():
            print(".venv-m6 已存在且不属于本安装器。请保留原目录，在新的项目副本中安装。")
            return 2
    else:
        LOCAL.mkdir()
        MARKER.write_text("chiqi/venv/1\n", encoding="ascii")
    if not PY.exists():
        print("正在项目目录创建独立的 Python 环境…")
        subprocess.run([sys.executable, "-I", "-B", "-m", "venv", str(LOCAL)], check=True)
    if PY.resolve().parent != LOCAL/"Scripts":
        raise ValueError("独立环境解释器路径异常")
    python = [str(PY), "-I", "-B", "-X", "utf8"]
    # Refuse even if the entry point unexpectedly resolves to a global interpreter.
    probe = ("import sys,pathlib; p=pathlib.Path(sys.prefix).resolve(); "
             "assert sys.prefix != sys.base_prefix and p == pathlib.Path(sys.argv[1]); "
             "print(sys.version_info.minor)")
    minor = int(subprocess.check_output([*python, "-c", probe, str(LOCAL)], text=True))
    if not (LOCAL/"Lib"/"site-packages"/"pip"/"__main__.py").is_file():
        # In case the previous run was interrupted while venv was bootstrapping pip.
        subprocess.run([*python, "-m", "ensurepip"], check=True)
    numpy = "numpy==2.5.4" if minor >= 12 else "numpy==2.2.6"
    pip = [*python, "-m", "pip", "--isolated", "--require-virtualenv", "--disable-pip-version-check"]
    env = dict(os.environ, PIP_CONFIG_FILE=os.devnull)
    torch_index = INDEX + ("cu128" if mode == "cuda" else "cpu")
    base = [*pip, "install", "--only-binary=:all:", "--no-cache-dir"]
    if wheelhouse is not None:
        tag = "cu128" if mode == "cuda" else "cpu"
        print("使用指定的离线依赖目录", wheelhouse)
        subprocess.run([*base, "--no-index", "--find-links", str(wheelhouse),
                        numpy, "torch==2.11.0+" + tag], env=env, check=True)
    else:
        for package, url in ((numpy, "https://pypi.org/simple"), ("torch==2.11.0", torch_index)):
            print("正在安装", package, "　", url)
            subprocess.run([*base, "--index-url", url, package], env=env, check=True)
    subprocess.run([*pip, "check"], env=env, check=True)
    return subprocess.call([*python, "-u", str(Path(__file__).resolve()), "setup", "--check"])


def setup(args, kind="champions"):
    parser = argparse.ArgumentParser(prog="安装人机环境.cmd", description="配置项目独立的人机运行环境")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="只检查，不安装")
    mode.add_argument("--guide", action="store_true", help="显示安装指引")
    mode.add_argument("--cpu", action="store_true", help="明确选择下载并安装 CPU 版")
    mode.add_argument("--cuda", action="store_true", help="明确选择下载并安装 CUDA 12.8 版")
    parser.add_argument("--wheelhouse", type=Path, help="指定本地可信的 .whl 目录，须同时指定 --cpu 或 --cuda")
    opt = parser.parse_args(args)
    if opt.wheelhouse and not (opt.cpu or opt.cuda):
        parser.error("--wheelhouse 必须搭配 --cpu 或 --cuda")
    if opt.guide:
        print(GUIDE)
        return 0
    node_ok = node_check()
    assets_ok = check_assets(kind)
    packages_ok = check_packages()
    project_env = Path(sys.prefix).resolve() in (LOCAL, ROOT/".venv-m3")
    if opt.check or (packages_ok and project_env):
        if node_ok and packages_ok and assets_ok:
            if kind == "initial":
                print(r"环境检查通过。请在 PowerShell 运行 .\吃棋人机.cmd --kind initial 试玩初始版本。")
            else:
                launcher = "试玩四档候选.cmd" if kind == "candidates" else "吃棋人机.cmd"
                print(f"环境检查通过。双击“{launcher}”开始。")
            if not opt.check:
                print("已复用可用的项目环境，无需下载或重建。")
            return 0
        print("检查未通过。请解决上方问题，并重新打开“安装人机环境.cmd”。")
        return 1
    if not node_ok or not assets_ok:
        print("请先解决上方问题，当前未执行安装。")
        return 1
    selected = "cpu" if opt.cpu else "cuda" if opt.cuda else None
    if not selected:
        if packages_ok:
            print("现有 Python 环境已可运行。可直接回车退出，再双击“吃棋人机.cmd”离线对战。")
        print("\n安装到项目内的 .venv-m6。选择 1 或 2 将联网下载 NumPy、PyTorch 和依赖。")
        print("1　CPU 版，通用且下载量较小\n2　NVIDIA CUDA 12.8 版，下载量较大"
              "\n3　只看安装指引\n0　退出")
        choice = input("请选择，按回车退出　").strip()
        if choice == "3":
            print(GUIDE)
            return 0
        selected = {"1":"cpu", "2":"cuda"}.get(choice)
    if not selected:
        print("未安装。")
        return 0
    return install(selected, opt.wheelhouse) if opt.wheelhouse else install(selected)


def main():
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    if sys.argv[1:2] == ["console"]:
        if "--help" not in sys.argv[2:]:
            if not node_check():
                print("请先安装 Node.js，离线双人请直接双击吃棋.html。")
                return 1
            if not check_packages():
                if sys.argv[2:] or not sys.stdin.isatty():
                    print("请运行“安装人机环境.cmd”配置控制台环境。")
                    return 1
                print("首次运行需准备训练环境，安装前请选择 CPU 或 CUDA 版。")
                code=setup([])
                if code or not (LOCAL/"Scripts"/"python.exe").is_file():
                    return code
                return subprocess.call([str(LOCAL/"Scripts"/"python.exe"),"-B","-I","-u","-X","utf8",
                                        str(Path(__file__).resolve()),"console","--installed"])
        if "--installed" in sys.argv:
            sys.argv.remove("--installed")
        del sys.argv[1]
        from ai.m6.console import main as console
        return console()
    if sys.argv[1:2] in (["train"], ["league"]):
        import runpy
        module = "ai.m6.cli" if sys.argv[1] == "train" else "ai.m6.league"
        del sys.argv[1]
        try:
            runpy.run_module(module, run_name="__main__", alter_sys=True)
        except (ImportError, FileNotFoundError) as err:
            print(f"无法运行。{err}\n请检查任务名、项目文件和运行环境。缺少依赖时请先运行“安装人机环境.cmd”。")
            return 1
        return 0
    if sys.argv[1:2] == ["play"]:
        if "--check" in sys.argv[2:]:
            parser = argparse.ArgumentParser()
            parser.add_argument("--check", action="store_true")
            parser.add_argument("--kind", choices=("champions","candidates","initial"), default="champions")
            return setup(["--check"], parser.parse_args(sys.argv[2:]).kind)
        if not node_check() or not check_packages():
            print("请先运行“安装人机环境.cmd”。仅玩双人版可直接打开“吃棋.html”。")
            return 1
        from ai.m6.server import main as serve
        return serve(sys.argv[2:])
    return setup(sys.argv[2:] if sys.argv[1:2] == ["setup"] else sys.argv[1:])


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        print("已取消。")
        sys.exit(1)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        print(f"环境准备失败。{exc}\n请检查网络、Python 版本和可用空间后，重新打开安装器。")
        sys.exit(1)
