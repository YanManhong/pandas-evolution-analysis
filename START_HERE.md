# 查看本轮交付

## v5 新增趋势预测（2026-12-13）

先打开 `results/forecast/forecast_report.html`：包含两项核心指标的模型比较、滚动测试、未来三个月估计及 4 张新图（PNG/SVG）。最终选定模型的预测数据在 `results/forecast/future_selected.csv`；完整参数、输入与输出哈希在 `forecast_manifest.json`。

未来值不是观测数据。参考带在后期测试中的覆盖明显不足，报告已如实说明；不能把它当成有覆盖保证的概率预测区间。预测与回测已完成，最终课程论文和答辩材料仍需整理。

复现预测：`python -m src.forecasting.run_forecast`。本机项目隔离依赖已准备好；其他电脑的依赖清单为 `requirements-forecast.txt`。不需要 Token、原始正文或 Git 缓存。

## v4 历史分析

1. 用浏览器打开 `results/reports/analysis_report.html`，查看完整文字分析、13 张图和每项统计限制。它是离线图文报告，解压后无需启动服务器。
2. 图表原文件位于 `results/figures/`，每张同时提供 PNG 和 SVG；SVG 中字体转为路径，便于在其他电脑或论文中显示中文。
3. 分析数据在 `data/analysis/`，核心月度表为 `monthly_metrics.csv`。先读同目录 DATA_DICTIONARY.md，再选择列进行分析。

## 离线重画

在项目根目录运行：

```powershell
python -m src.visualization.plot_results
```

此命令只需要交付包中的分析 CSV、现有 NumPy、Matplotlib 和可用中文字体，不需要 Token、Git 缓存、网络或完整原始正文。已验证全部统计数值及 13 张 PNG 可以从这些 CSV 精确复现。

## 从原始记录重新统计

当前本机原目录中保留了 data/raw 和 data/git-history，运行：

```powershell
python src/collection/verify_git_history.py --offline
python -m src.analysis.run_analysis
```

提交包为控制体积，未包含大型原始正文、Git 缓存和本地 .env。其他机器若需从原始记录完整重算，应先用采集脚本获取数据并进行 Git 核验；也可使用团队保存的原始数据快照。已经生成的报告和分析 CSV 可以直接查看、复核及重画。

## 本轮状态

- 研究期提交的 Git/API SHA 集合一致：8,932 条。
- 47 个完整月，13 张真实数据统计图，46 项测试通过。
- 历史精确积压未重建；Issue 关闭统计为快照最后关闭时间；审查评论未用于分析。不能将缺失值填为 0。
- v4 完成历史分析和可视化；v5 另行完成移动平均、指数平滑、ARIMA、外层回测和未来预测，见上方独立报告。
- 使用 GitHub 账号/邮件身份而不是自然人数；2026 年仅有 11 个月；相关性不是因果。

依赖清单见 requirements.txt（汇总）或 requirements-analysis.txt（仅分析）。本轮使用已有环境，没有安装新组件。
