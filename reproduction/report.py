"""Portable Chinese report, with the most important chart embedded."""

from base64 import b64encode
from html import escape

from error_analysis import FAMILIES, LABELS
from validate_raw_data import read_table

STYLE = """
*{box-sizing:border-box}body{margin:0;color:#19344a;background:#f0f4f5;font:16px/1.82 -apple-system,'PingFang SC','Microsoft YaHei',sans-serif}
main{max-width:1000px;padding:52px 6%;margin:auto;background:white}h1,h2,h3{line-height:1.4}h1{font-size:34px;margin:15px 0}
h2{font-size:23px;border-top:1px solid #cbd9df;padding-top:23px;margin:38px 0 12px}
h3{font-size:18px;margin:25px 0 7px}small,figcaption{color:#486477;font-size:14px}
b,a,strong{color:#00665f}a{text-underline-offset:3px}aside{background:#eaf6f3;padding:16px 20px;border-left:4px solid #007c70}
p{margin:10px 0 15px}figure{margin:16px 0}img{display:block;width:100%}div{overflow:auto}
table{width:100%;font-size:14px;border-collapse:collapse;line-height:1.6;font-variant-numeric:tabular-nums}
td,th{padding:9px;border-bottom:1px solid #e1e8ed;text-align:right;white-space:nowrap}td:first-child,th:first-child{text-align:left}
th{background:#ecf2f5;color:#24445e}code{overflow-wrap:anywhere;font-size:.9em}details{padding:9px 0}summary{cursor:pointer;color:#106761}
@media(max-width:650px){main{padding:25px 5%}h1{font-size:26px}}@media print{main{padding:0}body{background:white;font-size:10.5pt}h2,h3{break-after:avoid}tr,figure,aside{break-inside:avoid}table{font-size:9pt}details{display:none}div{overflow:visible}}
"""


def write_report(out, info):
    html = []
    add = html.append

    def table(head, rows):
        add(
            "<div><table><thead><tr>"
            + "".join("<th>" + escape(x) + "</th>" for x in head)
            + "</tr></thead><tbody>"
        )
        for row in rows:
            add("<tr>" + "".join("<td>" + escape(str(x)) + "</td>" for x in row) + "</tr>")
        add("</tbody></table></div>")

    def num(x):
        return "无样本" if x is None else f"{x:.2f}"

    mode = info["mode"]
    label = {"tables": "清洗表重建", "snapshot": "原始快照复现", "fresh": "重新采集数据复算"}[mode]
    d = info["diagnostics"]
    c = info["comparison"]
    git = info["git"]
    env = info["environment"]
    quality = info["quality"]
    tests = info["tests"]
    peak = next(
        r for r in d["commit_count"]["models"] if r["family"] == d["commit_count"]["family"]
    )
    add(f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>pandas 实验复现与预测误差分析</title><style>{STYLE}</style><main>
    <small>开源软件基础　 /　 {label}　 /　 pandas-dev/pandas　 ·　 {info["created_at"][:10]} UTC</small>
    <h1>pandas 实验复现与预测误差分析</h1>
    <p>研究区间为 2023 年 1 月至 2026 年 11 月，共 47 个完整月。用小组 v5 作为对照，检查数据处理与预测能否复现，再分析哪些月份对模型表现影响最大。</p>""")
    if mode == "tables":
        extra = info["supplement"]
        add(f"""<aside><strong>本轮从清洗表开始，未取得组员的完整原始 JSONL 快照。</strong>
        以 processed.zip 的五张明细表为起点，重新统计基础月表。v5 另外提供作者 ID、机器人和预发布标记，以及 {extra["old_issue_closures"]:,} 条跨期关闭、{extra["old_pr_merges"]} 条跨期合并记录。涉及这些字段的结果为一致性检验，不能据此断言原始数据没有遗漏。</aside>""")
    elif mode == "snapshot":
        add(
            "<aside>已核对四个 JSONL 与 metadata.json 的大小和 SHA-256，重跑五类清洗导出。原清单未记录贡献者快照的指纹，该项另用导出结果比较。</aside>"
        )
    else:
        add(
            "<aside>本轮基于新采集的 API 数据，与原采集日期不同。快照字段的变化和删除、重开等事件可能引入差异。请结合文件对比表判断。</aside>"
        )
    add(f"""<h2>一　复现范围与数据证据</h2>
    <p>独立读取 Git 版本 <code>{git["head"]}</code> 的 {git["full_reachable_commit_objects"]:,} 个可达提交。按 UTC 过滤作者时间和提交时间后，检查了 {git["git_count"]:,} 个提交编号及作者时间戳。Git 和清洗表之间缺失 {len(git["missing_from_git"]) + len(git["missing_from_api"])} 条，作者时间差异 {git["timestamp_mismatches"]} 条。此结论只覆盖该版本可达的提交。</p>""")
    s = info["summary"]
    t = s["totals"]
    table(
        ["指标", "提交", "纯 Issue 新增", "新建 PR", "版本发布"],
        [
            [
                "全期合计",
                *[
                    f"{t[k]:,}"
                    for k in ("commit_count", "issue_created", "pr_created", "release_count")
                ],
            ]
        ],
    )
    add(
        f"""<p>数据质量检查通过 {sum(quality.values())}/{len(quality)} 项。基础月表与分析月表逐月核对 4 项指标，共 188 个值。历史统计摘要与 v5 的数值比较{"通过" if c["summary_equal"] else "有差异"}。摘要浮点比较使用 10⁻¹⁰ 的绝对和相对容差。</p>"""
    )
    add("<h3>逐年对照</h3>")
    table(
        ["年份", "月数", "提交", "月均提交", "新增纯 Issue", "新建 PR", "合并 PR", "发布"],
        [
            [
                x["year"],
                x["months"],
                x["commit_count"],
                num(x["commits_per_month"]),
                x["issue_created"],
                x["pr_created"],
                x["pr_merged"],
                x["release_count"],
            ]
            for x in s["annual"]
        ],
    )
    add(
        "<small>2026 年仅覆盖前 11 个月。比较年度活跃度时可先看月均值，注意各年覆盖的月份不同。</small>"
    )
    if info["public"]:
        add("<h3>独立联网抽查</h3>")
        sample = info["public"]
        if "releases" in sample:
            r = sample["releases"]
            add(
                f"<p>公开接口返回 {r['rows']} 条版本记录，筛出研究期内 {r['in_window']} 条，版本标签、发布时间和预发布状态{'均相符' if r['match'] else '存在差异'}。</p>"
            )
        if "commits_day" in sample:
            r = sample["commits_day"]
            add(
                f"<p>2026 年 11 月 30 日取回 {r['rows']} 条提交，清洗表按作者时间筛出 {r['expected']} 条，编号和时间{'均相符' if r['match'] else '存在差异'}。接口的提交时间和作者时间有可能跨日。</p>"
            )
        if "issues_page" in sample:
            r = sample["issues_page"]
            add(
                f"<p>Issues 首页 {r['rows']} 条记录中，符合跨期关闭定义的 {r['old_closures']} 条，编号及最后关闭时间吻合 {r['matching_old_closures']} 条。这是固定页抽查，不能推断全量覆盖率。</p>"
            )
        if "pulls_p6" in sample:
            r = sample["pulls_p6"]
            add(
                f"<p>按创建时间倒序抽查 PR 列表第 6 页，在研究期内创建的 {r['in_window']} 条记录中，编号、创建时间和截止前合并时间相符 {r['matching']} 条。忽略截止日及以后的合并。</p>"
            )
    add("<h3>分析表逐行对照</h3>")
    table(
        ["分析文件", "原行数", "复算行数", "整行差异数¹", "字节相同"],
        [
            [
                r["name"],
                r["reference"],
                r["reproduced"],
                r["added"] + r["removed"],
                "是" if r["same_bytes"] else "否",
            ]
            for r in c["analysis"]
        ],
    )
    add(
        "<small>¹ 忽略顺序，保留重复次数。不同内容分别计作移除和新增。时间先后跨越研究起点的关闭与合并记录在重建时另行追加，因此行序可能变化。</small>"
    )
    add(
        "<h2>二　重跑预测与误差核对</h2><p>先用 24 个月训练，接下来 11 个月验证选模，最后 12 个月滚动测试。每个目标比较 15 组配置。每种选定配置在 10 个起点预测未来 1、2、3 个月。下表每行包含 30 组预测，月份存在重叠。MAE 表示平均绝对误差，RMSE 对大幅偏差更敏感，两者单位均为每月事件数。</p>"
    )
    table(
        ["目标", "模型", "MAE", "RMSE", "平均有符号误差"],
        [
            [
                label,
                FAMILIES[r["family"]] + ("（预选）" if r["family"] == d[k]["family"] else ""),
                num(r["mae"]),
                num(r["rmse"]),
                num(r["bias"]),
            ]
            for k, label in LABELS.items()
            for r in d[k]["models"]
        ],
    )
    add("<h3>与小组原始预测结果的逐项对照</h3>")
    table(
        ["文件", "复算行数", "缺失或多余键", "超差单元格", "最大绝对差"],
        [
            [
                r["name"],
                r["reproduced"],
                r["unmatched_keys"],
                r["cells_outside_tolerance"],
                f"{max(r['max_abs_difference'].values(), default=0):.7f}",
            ]
            for r in c["forecast"]
        ],
    )
    add(
        '<p>模型、日期、步长与选择标志按原值核对。误差指标、预测值和参考带采用 0.001 绝对容差。求解器参数与警告只记录变动数量。原始预测和非负截断值分列比较，同一次预测可能计两格。详见 <a href="comparison.json">完整对照</a>。</p>'
    )
    for r in c["forecast"]:
        changes = [item for item in r["exceptions"] if item["column"] == "prediction"]
        if changes:
            if all(item.get("selected_configuration") is False for item in changes):
                add("<p>以下偏差均出现在验证阶段未入选的配置中，保留原有容差并逐项记录。</p>")
            add(
                f"<p>{escape(r['name'])} 中有 {len(changes)} 条点预测超差，以下最多展示前 6 条。</p>"
            )
            table(
                ["目标 / 模型 / 训练截止 / 步长", "原值", "复算", "差值绝对值"],
                [
                    [
                        " / ".join(i["key"]),
                        f"{i['reference']:.6f}",
                        f"{i['reproduced']:.6f}",
                        f"{i['delta']:.6f}",
                    ]
                    for i in changes[:6]
                ],
            )
    if c["primary_equal"]:
        add(
            "<p><b>主要结果复现通过。</b> 分析表内容、验证候选排名所用指标及选择标记、测试和未来预测满足上述标准。清洗表重建模式下，五张基础明细直接沿用交付包，不计作独立复现。</p>"
        )
    else:
        add("<p><b>主要结果存在差异。</b> 需结合输入数据版本和 comparison.json 排查。</p>")
    future = read_table(out / "results/forecast/future_selected.csv")
    add("<h3>重新拟合后的三个月估计</h3>")
    table(
        ["预测月份", "提交量", "新增纯 Issue"],
        [
            [m]
            + [
                num(
                    float(
                        next(
                            x["prediction"] for x in future if x["month"] == m and x["target"] == k
                        )
                    )
                )
                for k in LABELS
            ]
            for m in sorted({r["month"] for r in future})
        ],
    )
    add("<small>以上是模型估计。误差参考带未获得可靠的未来覆盖保证。</small>")
    add("<h2>三　哪些月份影响了预测排名？</h2>")
    add(
        f"""<p>把 2026 年 9 月和 10 月两个提交高峰单独拿出来。它们占预选模型 {peak["n"]} 组提交预测中的 {peak["peak_pairs"]} 组，贡献了总平方误差的 <b>{peak["peak_sse_share"]:.1%}</b>。下表固定原有模型与参数，只从评分中剔除这两个目标月，比较剩余预测误差。</p>"""
    )
    table(
        ["提交量模型", "全部 RMSE", "高峰平方误差占比", "其余月份 RMSE"],
        [
            [
                FAMILIES[m["family"]],
                num(m["rmse"]),
                f"{m['peak_sse_share']:.1%}",
                num(m["remaining_rmse"]),
            ]
            for m in d["commit_count"]["models"]
        ],
    )

    def best(metric):
        return FAMILIES[min(d["commit_count"]["models"], key=lambda r: r[metric])["family"]]

    add(
        f"<p>完整测试期内 RMSE 最低的是{best('rmse')}，剔除两个目标月后最低的是{best('remaining_rmse')}。这是观察到高峰后的敏感性分析，只用于解释误差来源。保留全部月份的原始测试结果和事先选定的模型。</p>"
    )
    add("<h3>每次只去掉一个目标月，模型排名还稳定吗？</h3>")
    add(
        '<p>对 12 个测试月份逐一检查。每次从评分中移除所有预测该月的记录，再计算四个模型的 RMSE。保留原训练数据和已生成的预测，衡量单月对排名的影响。<a href="diagnostics/omit_each_month.csv">逐月结果</a></p>'
    )
    for k, label in LABELS.items():
        group = d[k]["omit_each_month"]
        family = d[k]["family"]
        changed = [r for r in group if family not in r["winners"].split("|")]
        note = "、".join(
            r["omitted_month"]
            + "（"
            + "、".join(FAMILIES[w] for w in r["winners"].split("|"))
            + "最优）"
            for r in changed
        )
        add(
            f"<p><b>{label}</b>　预选模型在 {len(group) - len(changed)}/{len(group)} 次计算中取得最低 RMSE（含并列）。"
            + ("排名变化对应的移除月份为 " + note + "。" if note else "")
            + "</p>"
        )
    image = b64encode((out / "diagnostics/errors_by_month.png").read_bytes()).decode()
    add(
        f'<figure><img alt="两项预选模型的逐月误差热图" src="data:image/png;base64,{image}"><figcaption>图 1　预测值减实际值。两个目标分别使用各自的色阶，单位为次或条。每次只使用训练截止月及之前的观测。</figcaption></figure>'
    )
    for k, label in LABELS.items():
        v = d[k]["largest"]
        add(
            f"<p><b>{label}最大偏差。</b> 用截至 {v['train_end']} 的历史提前 {v['horizon']} 个月预测 {v['month']}，给出 {v['prediction']:.2f}，实际为 {v['actual']:.0f}，{'低估' if v['error'] < 0 else '高估'} {v['abs_error']:.2f}。同月有 {v['prs']} 个新 PR、{v['releases']} 次版本发布，无法单凭同期数据判定原因。</p>"
        )
    add(
        "<h3>比较相同目标月份</h3><p>各步长覆盖的月份并不完全一样。取三种步长的交集，即 2026 年 2 月至 9 月的 8 个月，便于比较相同月份内的表现。由于训练窗口和目标月重叠，这些观察不能作为独立样本进行显著性推断。</p>"
    )
    table(
        ["预测目标", "提前月数", "各自10个月 MAE", "共同8个月 MAE", "各自10个月 RMSE"],
        [
            [label, r["horizon"], num(r["mae"]), num(r["matched_mae"]), num(r["rmse"])]
            for k, label in LABELS.items()
            for r in d[k]["horizons"]
        ],
    )
    add(
        "<h3>发布月与其余月份</h3><p>先对同一个目标月的各次绝对误差取均值，再对每月等权平均，避免一个月因被预测三次而获得三倍权重。发布月份包含预发布。两组规模不平衡，结果只用于描述。</p>"
    )
    table(
        ["目标", "当月有发布", "月份数", "月均绝对误差"],
        [
            [label, "是" if r["release_month"] else "否", r["months"], num(r["mean_month_mae"])]
            for k, label in LABELS.items()
            for r in d[k]["by_release"]
        ],
    )
    add(f"""<h2>四　复现环境与证据</h2>
    <p>{env["os"]} / {env["machine"]}，Python {env["python"]}，{escape(env["git"])}，字体 {escape(env["font"])}。原项目 {tests["v5"]} 项测试和新增 {tests["reproduction"]} 项测试通过。原始导入分支有独立的小样本测试，其结果不混入实证统计。</p>
    <p><a href="tests.log">测试日志</a>　<a href="environment.json">环境</a>　<a href="input_hashes.json">输入指纹</a>　<a href="git_verification.json">提交核验</a>　<a href="public_checks.json">联网抽查</a>　<a href="diagnostics/errors.csv">回测误差</a>　<a href="diagnostics/model_sensitivity.csv">高峰分析</a>　<a href="results/forecast/forecast_report.html">预测报告</a>　<a href="results/reports/analysis_summary.json">历史统计</a></p>
    <details><summary>浏览 13 张重新绘制的历史统计图</summary>""")
    for fig in info["figures"]:
        add(
            f'''<figure><img loading="lazy" src="results/figures/{escape(fig["png"])}" alt="{escape(fig["title"])}"><figcaption>{escape(fig["caption"])}</figcaption></figure>'''
        )
    add(
        "</details><p><small>测量对象为 pandas 开源社区。作者身份不等同独立自然人数，纯 Issue 也包含建议和使用问题。统计期未覆盖 2026 年 12 月，未重建历史积压或完整关闭与重开事件。</small></p></main></html>"
    )
    (out / "复现与预测误差分析.html").write_text("".join(html), encoding="utf-8")
