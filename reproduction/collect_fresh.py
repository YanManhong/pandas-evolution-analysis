"""Optional online collection in a separate directory. Never alters the group snapshot."""

import argparse
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from reproduce import unpack
from validate_raw_data import END, REPO, START


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--data-dir", type=Path, required=True)
    cli.add_argument("--sample", action="store_true", help="只取 11 月 30 日提交，不进入全量流程")
    args = cli.parse_args()
    destination = args.data_dir.resolve()
    if destination.exists() and any(destination.iterdir()):
        cli.error("请使用空目录，以免将不同日期的快照混合。")
    destination.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="v5-collect-") as folder:
        base, _ = unpack(Path(folder))
        cmd = [
            sys.executable,
            "-B",
            str(base / "src/collection/collect_data.py"),
            "--data-dir",
            str(destination),
            "--repo",
            REPO,
            "--end",
            END,
            "--timeout",
            "35",
        ]
        if args.sample:
            cmd += ["--collect", "commits", "--start", "2026-11-30T00:00:00Z", "--max-retries", "0"]
        else:
            cmd += ["--collect", "all", "--start", START]
            if not (os.getenv("GITHUB_TOKEN") or os.getenv("GH_TOKEN")):
                print(
                    "未检测到环境变量认证，程序还会检查本地 .env。匿名限流时将停止，保留已取回的数据。",
                    flush=True,
                )
                cmd += ["--max-retries", "0"]
        result = subprocess.run(cmd)
        if result.returncode:
            sys.exit("采集未完成。请保留日志，不要将部分数据当成完整快照。")
        print("单日样本已保存。" if args.sample else "全量采集已结束，请用 --mode fresh 重新核验。")


if __name__ == "__main__":
    main()
