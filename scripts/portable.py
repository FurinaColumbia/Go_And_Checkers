"""Build and verify a Windows ZIP from one committed tree, without a checkout."""
import argparse
from hashlib import sha256
from pathlib import Path, PurePosixPath
import subprocess
import tempfile
import time
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "吃棋/"
PROGRAM = PREFIX + "程序文件/"
LAUNCHER = r"""@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0程序文件" || exit /b 1
if not exist "scripts\m6-install.cmd" exit /b 1
if not exist "ai\m6\console.py" exit /b 1
set "M6_ACTION=console"
scripts\m6-install.cmd %*
""".replace("\n", "\r\n").encode("utf-8")


def guide(commit):
    return f"""# 吃棋

**请先将整个压缩包解压到可写目录。** 请保留「程序文件」及其内部目录结构。

## 直接玩

- **本地双人**　双击 [吃棋.html](吃棋.html)，无需安装依赖。
- **人机对战、观战与训练**　双击 [启动吃棋.cmd](启动吃棋.cmd)，按菜单选择。对局时请保留命令窗口。
- **首次安装**　准备 Node.js LTS 和 64 位 Python 3.13，双击 [程序文件里的安装人机环境.cmd](程序文件/安装人机环境.cmd)。没有 NVIDIA 显卡时可选 CPU。

## 棋谱和进度

从 [示例棋谱](程序文件/示例棋谱/) 选择 JSON 文件，在棋谱栏导入。换浏览器或开始新局前请先导出要保留的对局。

训练时在控制台点击「请求暂停」，等显示「已暂停」或「已完成」后再关机。升级前请保留整个「程序文件/training-runs」目录，建议将新版本解压到另一目录。

详细规则和开发说明见 [项目说明](程序文件/README.md)。此包来自 Git 提交 {commit}。
""".encode("utf-8")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def tree(commit):
    files = {}
    for line in git("ls-tree", "-rz", commit).split(b"\0"):
        if not line:
            continue
        fields, name = line.split(b"\t", 1)
        mode, kind, oid = fields.split()
        path = name.decode("utf-8")
        if (kind != b"blob" or mode not in (b"100644", b"100755") or "\\" in path or ":" in path
                or PurePosixPath(path).is_absolute() or ".." in PurePosixPath(path).parts):
            raise ValueError(f"无法安全打包此路径 {path}")
        files[path] = (oid, int(mode, 8))
    required = {"吃棋.html", "安装人机环境.cmd", "scripts/m6-install.cmd",
                "scripts/m6-install.py", "ai/m6/console.py", "ai/m6/console.html"}
    if not required.issubset(files):
        raise ValueError("该提交缺少启动文件 " + "、".join(sorted(required-files.keys())))
    return files


def build(output, revision="HEAD"):
    output = Path(output).absolute()
    if output.suffix.lower() != ".zip" or output.exists():
        raise ValueError("请指定尚不存在的 .zip 输出文件")
    commit = git("rev-parse", "--verify", "--end-of-options", revision+"^{commit}").decode().strip()
    files = tree(commit)
    stamp = time.gmtime(max(315532800, int(git("show", "-s", "--format=%ct", commit))))[:6]
    output.parent.mkdir(parents=True, exist_ok=True)
    expected = {}
    with tempfile.TemporaryDirectory(prefix=".chiqi-", dir=output.parent) as temp:
        archive = Path(temp)/"game.zip"
        with ZipFile(archive, "x") as z:
            def add(name, data, mode=0o100644):
                entry = ZipInfo(name, stamp)
                entry.create_system = 3
                entry.external_attr = mode << 16
                z.writestr(entry, data, compress_type=ZIP_DEFLATED, compresslevel=3)
                expected[name] = sha256(data).digest()

            add(PREFIX+"启动吃棋.cmd", LAUNCHER)
            add(PREFIX+"先读我.md", guide(commit))
            # Read exact Git blobs. No ignored files, checkout filters, uncommitted
            # work, local environments or training databases enter the archive.
            with subprocess.Popen(["git", "cat-file", "--batch"], cwd=ROOT,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
                for path, (oid, mode) in files.items():
                    proc.stdin.write(oid+b"\n")
                    proc.stdin.flush()
                    actual, kind, size = proc.stdout.readline().split()
                    if actual != oid or kind != b"blob":
                        raise ValueError(f"无法读取 Git 文件 {path}")
                    data = proc.stdout.read(int(size))
                    if len(data) != int(size) or proc.stdout.read(1) != b"\n":
                        raise ValueError(f"Git 文件内容不完整 {path}")
                    add(PROGRAM+path, data, mode)
                    if path == "吃棋.html":
                        add(PREFIX+path, data)
                proc.stdin.close()
                if proc.wait():
                    raise RuntimeError("Git 读取失败")
        with ZipFile(archive) as z:
            names = z.namelist()
            roots = {name.removeprefix(PREFIX).split("/")[0] for name in names}
            if (names != list(expected) or len(names) != len(files)+3 or
                    roots != {"吃棋.html", "启动吃棋.cmd", "先读我.md", "程序文件"}):
                raise ValueError("压缩包目录核验失败")
            for name in names:
                if sha256(z.read(name)).digest() != expected[name]:
                    raise ValueError(f"压缩包内容不符 {name}")
        archive.rename(output)
    print(f"已校验提交 {commit} 的 {len(files)} 个跟踪文件及 3 个快捷入口")
    print(f"{output}  {output.stat().st_size / 2**20:.1f} MiB")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="从指定 Git 提交制作并校验吃棋 Windows 压缩包。")
    parser.add_argument("output", type=Path, help="输出 .zip 路径")
    parser.add_argument("revision", nargs="?", help="Git 提交，默认 HEAD")
    parser.add_argument("--commit", help="指定 Git 提交，也可使用第二个位置参数")
    args = parser.parse_args()
    if args.revision and args.commit:
        parser.error("请只指定一次 Git 提交")
    try:
        build(args.output, args.commit or args.revision or "HEAD")
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        parser.exit(1, str(exc)+"\n")
