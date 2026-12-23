"""Runtime, dependency and CJK font checks for the v5 reproduction."""

import importlib.metadata as packages
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def find_git():
    path = os.environ.get("REPRO_GIT") or shutil.which("git")
    if not path:
        raise RuntimeError("没有 Git，请安装或配置 REPRO_GIT。")
    return path


def inspect():
    if sys.version_info < (3, 11):
        raise RuntimeError("需要 Python 3.11 或更高版本。")
    versions, differences = {}, {}
    for line in (HERE / "requirements-lock.txt").read_text().splitlines():
        name, expected = line.split("==")
        actual = packages.version(name)
        versions[name] = actual
        if actual != expected:
            differences[name] = {"expected": expected, "actual": actual}
    return dict(
        python=platform.python_version(),
        os=platform.system(),
        machine=platform.machine(),
        packages=versions,
        other_versions=differences,
    )


def configure_fonts():
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import font_manager, ft2font

    candidates = [
        os.getenv("REPRO_FONT"),
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
    ]
    candidates.extend(
        f.fname
        for f in font_manager.fontManager.ttflist
        if any(
            x in f.name
            for x in (
                "Noto Sans CJK",
                "Source Han Sans",
                "WenQuanYi",
                "Microsoft YaHei",
                "PingFang",
            )
        )
    )
    for path in candidates:
        if path and Path(path).is_file():
            face = ft2font.FT2Font(path)
            if not all(face.get_char_index(ord(c)) for c in "数据预测误差"):
                continue
            font_manager.fontManager.addfont(path)
            name = font_manager.FontProperties(fname=path).get_name()
            matplotlib.rcParams.update(
                {
                    "font.family": [name, "DejaVu Sans"],
                    "font.size": 10,
                    "axes.unicode_minus": False,
                    "axes.spines.top": False,
                    "axes.spines.right": False,
                    "axes.edgecolor": "#d5dde7",
                    "axes.labelcolor": "#42536b",
                    "text.color": "#203149",
                    "xtick.color": "#526278",
                    "ytick.color": "#526278",
                    "svg.fonttype": "path",
                }
            )
            return name
    raise RuntimeError("需要中文字体，设置 REPRO_FONT 指向本地字体文件。")


if __name__ == "__main__":
    import json

    info = inspect()
    info["font"] = configure_fonts()
    info["git"] = subprocess.check_output([find_git(), "--version"], text=True).strip()
    print(json.dumps(info, indent=2, ensure_ascii=False))
