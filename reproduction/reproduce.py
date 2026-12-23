"""One-command replay of pandas-evolution-analysis v5, without modifying the archives."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from check_environment import HERE, configure_fonts, find_git, inspect
from compare_results import audit
from rebuild import prepare
from validate_raw_data import (
    REPO,
    digest,
    fingerprint,
    git_check,
    read_table,
    sample_check,
    save,
)

ROOT = HERE.parent
ARCHIVES = {
    "pandas-analysis-delivery-v5.zip": "a3919669df6305a4d35045a3a285e4f6c099465019d82b856a98ccde63dbbfa2",
    "processed.zip": "757e1ffa4f383c19f3561001106c761d84edd6a97526def487b8892b8f28e3a0",
}


def unpack(folder):
    for filename, sha in ARCHIVES.items():
        path = ROOT / filename
        if digest(path) != sha:
            raise ValueError("交付包指纹不符，停止在执行代码之前：" + filename)
        with zipfile.ZipFile(path) as z:
            z.extractall(folder)
    return folder / "pandas-evolution-analysis", folder / "processed"


def fetch_history(cache, head):
    if not re.fullmatch("[0-9a-f]{40}", head):
        raise ValueError("Git 版本号不合法。")
    cache.parent.mkdir(exist_ok=True, parents=True)
    git = [
        find_git(),
        "-c",
        "http.version=HTTP/1.1",
        "-c",
        "protocol.version=0",
        "-c",
        "credential.helper=",
    ]
    if not cache.exists():
        subprocess.run(git + ["init", "--bare", str(cache)], check=True)
    git += ["-C", str(cache)]
    if (
        not (cache / "HEAD").is_file()
        or subprocess.check_output(git + ["rev-parse", "--is-bare-repository"], text=True).strip()
        != "true"
    ):
        raise ValueError("联网获取历史时请指定独立的 Git 裸仓库缓存。")
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1")
    if subprocess.run(
        git + ["cat-file", "-e", head + "^{commit}"], env=env, capture_output=True
    ).returncode:
        subprocess.run(
            git
            + [
                "fetch",
                "--no-tags",
                "--filter=tree:0",
                "https://github.com/" + REPO + ".git",
                "refs/heads/main:refs/reproduction/upstream",
            ],
            env=env,
            check=True,
            timeout=300,
        )
    subprocess.run(git + ["update-ref", "refs/reproduction/v5", head], check=True, env=env)


def run_tests(base, out):
    log = out / "tests.log"
    counts = {}
    with log.open("w", encoding="utf-8") as f:
        for name, directory in [("v5", base), ("reproduction", HERE)]:
            p = subprocess.run(
                [sys.executable, "-B", "-m", "unittest", "discover", "-v", "-s", "tests"],
                cwd=directory,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            f.write(p.stdout.replace(str(base), "<V5>").replace(str(ROOT), "<project>"))
            match = re.search(r"Ran (\d+) tests?", p.stdout)
            if p.returncode or not match or "skipped=" in p.stdout:
                raise RuntimeError("测试未全部运行或未通过，详见 tests.log。")
            counts[name] = int(match[1])
    if counts["v5"] != 58 or counts["reproduction"] < 18:
        raise RuntimeError("测试数量异常。")
    return counts


def execute(args, temp):
    out = args.output.resolve()
    if out.exists() and any(out.iterdir()):
        raise ValueError("输出目录非空，请指定新的 --output，保留此前结果。")
    out.mkdir(parents=True, exist_ok=True)
    base, processed = unpack(temp)
    os.environ.setdefault("MPLCONFIGDIR", str(temp / "matplotlib"))
    sys.path.insert(0, str(base))
    manifest = json.loads((base / "results/reports/analysis_manifest.json").read_text())
    orig = manifest["git_verification"]
    raw = args.raw.resolve() if args.raw else out / "unavailable"
    if args.mode != "tables" and not args.raw:
        raise ValueError("snapshot 或 fresh 模式需要 --raw 指向原始目录。")
    if args.mode == "tables" and args.raw:
        raise ValueError("请显式选择 --mode snapshot 或 --mode fresh。")
    if args.mode == "tables" and not args.git_cache:
        raise ValueError("请指定 --git-cache。首次使用可同时指定 --fetch-git。")
    checks = fingerprint(raw, manifest, args.mode == "snapshot", out / "input_hashes.json")
    environment = inspect()
    environment["font"] = configure_fonts()
    environment["git"] = subprocess.check_output([find_git(), "--version"], text=True).strip()
    save(out / "environment.json", environment)
    print("1/5 检查依赖、输入指纹和自动化测试", flush=True)
    tests = run_tests(base, out)
    print(
        "2/5 "
        + ("读取清洗表" if args.mode == "tables" else "导出清洗表")
        + "，重算月表与十张分析表",
        flush=True,
    )
    dataset, quality, supplement = prepare(
        args.mode, processed if args.mode == "tables" else raw, base, out / "data"
    )
    cache = args.git_cache.resolve() if args.git_cache else raw.parent / "git-history/pandas.git"
    if args.fetch_git:
        fetch_history(cache, orig["head"])
    print("3/5 比较 Git 历史与提交集合", flush=True)
    git = git_check(cache, orig["head"], read_table(out / "data/processed/commits.csv"), out)
    samples = sample_check(args.samples, dataset) if args.samples else {}
    if args.samples and not samples:
        raise ValueError("指定的抽查目录没有可用样本。")
    save(out / "public_checks.json", samples)
    from unittest.mock import patch

    from src.analysis.metrics import summarize
    from src.analysis.run_analysis import file_digest
    from src.forecasting import run_forecast
    from src.visualization import plot_results

    print("4/5 重算历史统计、重绘 13 张图、验证选模和回测", flush=True)
    reports = out / "results/reports"
    reports.mkdir(parents=True)
    summary = summarize(dataset)
    save(reports / "analysis_summary.json", summary)
    new_manifest = dict(
        generated_at=datetime.now(timezone.utc).isoformat(),
        checks=dataset["checks"],
        git_verification=git,
        mode=args.mode,
        analysis_inputs={p.name: file_digest(p) for p in (out / "data/analysis").glob("*.csv")},
        source_archives=ARCHIVES,
        supplemental_data=supplement,
        study=dataset["scope"],
    )
    save(reports / "analysis_manifest.json", new_manifest)
    # Replace only the font selector for this process. Keep all v5 algorithms intact.
    with patch.object(plot_results, "configure", configure_fonts):
        figures, _ = plot_results.render_all(dataset, summary, out / "results/figures")
        forecast = run_forecast.run(out)
    for where, n in [("figures", 13), ("forecast/figures", 4)]:
        for ext in ("png", "svg"):
            if len(list((out / "results" / where).glob("*." + ext))) != n:
                raise RuntimeError("图表数量不符。")
    print("5/5 对比数值、分析预测误差并撰写报告", flush=True)
    comparisons = audit(base, out, processed)
    save(out / "comparison.json", comparisons)
    from error_analysis import analyze
    from report import write_report

    details = analyze(out)
    info = dict(
        mode=args.mode,
        tests=tests,
        git=git,
        source=checks,
        public=samples,
        supplement=supplement,
        environment=environment,
        quality=quality["checks"],
        comparison=comparisons,
        forecast=forecast["selected_models"],
        summary=summary,
        diagnostics=details,
        figures=figures,
        created_at=new_manifest["generated_at"],
    )
    save(out / "audit.json", info)
    write_report(out, info)
    save(
        out / "output_sha256.json",
        {p.relative_to(out).as_posix(): digest(p) for p in sorted(out.rglob("*")) if p.is_file()},
    )
    print("报告已保存到", out / "复现与预测误差分析.html")
    if not comparisons["all_equal"]:
        print("对比发现差异，请查看 comparison.json 中的 exceptions。", flush=True)
    if (
        not comparisons["primary_equal"]
        or any(r["categorical_changes"] or r["unmatched_keys"] for r in comparisons["forecast"])
    ) and args.mode != "fresh":
        raise RuntimeError("数值对比有差异，详见 comparison.json。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("tables", "snapshot", "fresh"), default="tables")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--git-cache", type=Path)
    parser.add_argument("--fetch-git", action="store_true")
    parser.add_argument("--samples", type=Path)
    parser.add_argument("--raw", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="v5-repro-") as folder:
        execute(args, Path(folder))


if __name__ == "__main__":
    main()
