# pandas-evolution-analysis

基于 GitHub 数据挖掘的 pandas 开源项目演化规律分析与趋势预测。研究对象为
`pandas-dev/pandas`，研究期 2023-01 至 2026-11（47 个完整自然月，UTC）。课程项目，与 pandas 官方无关。

## 当前状态

- 数据采集、质量修复、Git 默认分支历史核验：已完成。
- 历史规律分析与可视化（13 张图 + 图文报告）：已完成（v4）。
- 趋势预测与历史回测（移动平均 / 指数平滑 / ARIMA，滚动选模 + 外层回测）：已完成（v5）。
- 独立复现与预测误差分析：已完成（`reproduction/`）。
- 最终课程论文与答辩材料：**待整理**。

## 快速上手

进入项目根目录（含本 README 的目录）。首次先看 [START_HERE.md](START_HERE.md)。

### 1. 数据采集（需 GitHub Token，可选代理）

```powershell
Copy-Item .env.example .env      # 填入 GITHUB_TOKEN（必要时填 GITHUB_PROXY）
python src/collection/collect_data.py --check-network
python src/collection/collect_data.py
```

采集输出：`data/raw/*.jsonl`（原始响应）、`data/processed/*.csv`（清洗表）、
`data/processed/data_quality_report.json`（质量报告）。Token 配置步骤见
`src/collection/TOKEN_SETUP.md`。

### 2. 历史分析

```powershell
python -m unittest discover -s tests -v
python -m src.analysis.run_analysis
```

只用分析 CSV 离线重画（无需 Token / 网络 / 原始正文）：

```powershell
python -m src.visualization.plot_results
```

图表与报告：`results/figures/`、`results/reports/analysis_report.html`。
字段定义见 `data/analysis/DATA_DICTIONARY.md`。

### 3. 趋势预测

```powershell
python -m src.forecasting.run_forecast
```

报告与结果：`results/forecast/forecast_report.html`、`future_selected.csv`。
设计说明见 `docs/forecast-design.md`。

## 核心结果（截至 2026-11）

| 指标 | 数值 |
|---|---|
| 研究期提交（Git 与 API SHA 一致） | 8,932 |
| 新增纯 Issue（排除 PR） | 5,071 |
| 新建 PR | 13,396 |
| 版本发布（含预发布） | 36 |
| 可区分贡献身份（含匿名邮件） | 4,341 |

预测（未来三个月为模型估计，非观测值）：月度 Commit 数 2026-12 约 327、2027-01 约 304、
2027-02 约 298；月度纯 Issue 新增数分别约 69、70、70。预选模型：Commit 的 ARIMA(2,0,0)、
Issue 的 ARIMA(1,1,1)；外层测试 RMSE 分别为 111.98 与 21.55，参考带覆盖明显不足 90%，已如实披露。

## 目录结构

```
├── src/
│   ├── collection/     # 采集 + 质量校验 + Git 历史核验
│   ├── processing/     # 构建分析数据
│   ├── analysis/       # 历史统计指标与报告
│   ├── forecasting/    # 基准/指数平滑/ARIMA 与回测
│   └── visualization/  # 静态图表（PNG/SVG）
├── data/
│   ├── processed/      # 清洗后的五张明细表 + 月度表 + 质量报告
│   └── analysis/       # 十张分析表 + 数据字典
├── results/            # 报告（HTML/MD）、图表、预测 CSV
├── reproduction/       # 独立复现与误差敏感性分析（含证据与测试）
├── docs/               # 设计文档（采集/分析/预测）
├── tests/              # 回归测试
├── requirements-*.txt  # 分阶段依赖清单（requirements.txt 汇总）
└── START_HERE.md       # 交付查看指引
```

## 数据口径（重要）

- 时间统一 UTC；月度表为自然月，左闭右开 `[2023-01-01, 2026-12-01)`。
- Issues API 同时返回 PR，统计纯 Issue 时必须筛选 `is_pull_request=False`。
- `state`/`comments`/`stars`/`forks` 为采集时快照，不能当作历史时点值；历史积压未精确重建（不填 0）。
- 审查评论未补采（`review_comments` 为空），未进入预测指标。
- 贡献身份 ≠ 自然人数（账号/匿名邮件合并，机器人数排除规则见数据字典）。
- 预测只使用 `commit_count` 与 `issue_created`，按时间顺序划分训练/验证/测试，不随机打乱。

## 复现与验收

- 复现与误差分析：见 [reproduction/REPRODUCTION.md](reproduction/REPRODUCTION.md) 与 [RESULTS.md](reproduction/RESULTS.md)。
- 完整验收清单、研究问题与项目方案见 `docs/project-guidance.md`。

## 安全

不要把 `.env`、GitHub Token、代理认证信息或原始数据正文提交到仓库。`.env`、`data/raw/`、
`data/backups/`、`data/git-history/` 均已被 `.gitignore` 忽略。
