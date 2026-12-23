# 数据来源与使用顺序

研究仓库为 pandas-dev/pandas，区间为 UTC `[2023-01-01T00:00:00Z, 2026-12-01T00:00:00Z)`。2026 年 12 月未纳入完整月份统计。

## 目录

- `raw/`：官方 API 响应、元信息和核验证据。主要事件文件追加去重，贡献者是完整刷新后的累计身份快照。
- `processed/`：原有采集清洗表和四类创建/发布事件的基础月度表，不被本轮分析覆盖。
- `analysis/`：按课程方案生成的分析数据，月度表使用 commit_count、active_developers、issue_created、issue_closed、pr_created、pr_merged、release_count 等标准字段。后续分析和预测以此处数据字典为准。
- `git-history/`：默认分支的本地 Git 提交对象缓存，tree:0 不含代码文件；不纳入提交包。
- `backups/`：修复前 CSV 和元信息备份，不纳入提交包。

## 使用

已采集并完成 Git 核验的本机，可在项目根目录运行：

```powershell
python -m src.analysis.run_analysis
```

它只读原始数据，生成 analysis 表和 results 图文报告。不会重新采集 GitHub 数据。

首次获取数据的其他环境：先按根目录 README 配置自己的 Token/代理并完成采集，再运行 `python src/collection/verify_git_history.py`，最后运行分析。已有 Git 缓存可用 `--offline` 核验，无需联网。Git 命令保留证书验证，仅按单次命令配置 OpenSSL/TLS，不修改全局设置。

## 已验证和未验证的边界

Git 本地默认分支可达提交对象 40,085 个，研究口径内 8,932 个 SHA 与 API 集合完全一致。该结论不扩展为所有分支、被删除提交或完整软件开发活动。纯 Issue 搜索计数 5,071 与本地一致；PR 搜索索引比直接接口少 16 条，保留直接 API 获取的实际记录并披露来源差异。

历史积压未重建。Issue 关闭统计采用已保存快照的最后 closed_at，不能代替完整关闭/重开事件史。标签、当前状态、评论和累计贡献均为采集快照。分析输出按区间截止裁切时间事件，不将未来关闭/合并时间提前使用。

空白值代表缺失或不可可靠计算，不代表 0。详见 analysis/DATA_DICTIONARY.md、statistical_scope.json 和 results/reports/analysis_report.md。
