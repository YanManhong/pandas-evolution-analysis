# 分析数据字典

区间：UTC `[2023-01-01, 2026-12-01)`，47 个完整自然月。文件采用 UTF-8 BOM，便于 Excel 打开中文。原始文件和基础清洗表不被覆盖。

## monthly_metrics.csv

| 字段 | 定义与限制 |
|---|---|
| month | UTC 自然月，YYYY-MM |
| commit_count | 默认分支中作者时间落在当月的可观察提交数，包含机器人；核心预测目标 |
| active_developers | 当月至少一次提交、排除明确机器人的作者身份数，不等于自然人数 |
| issue_created | 当月创建的纯 Issue 数，排除所有 PR；核心预测目标 |
| issue_closed | 全部已保存纯 Issue 中，最后 closed_at 落在当月的记录数，包含区间前创建记录；不代表完整关闭/重开事件吞吐量，不作为历史预测协变量 |
| pr_created | 当月创建 PR 数 |
| pr_merged | 全部已保存 PR 中 merged_at 落在当月的记录数，包含区间前创建记录 |
| release_count | published_at 落在当月的 Release 数，包含预发布，不含草稿 |
| bot_commit_count | GitHub type=Bot 或账号以 [bot] 结尾的提交数 |
| active_authors_including_bots | 当月全部作者身份数量，作为机器人规则影响的对照 |
| first_observed_authors | 本观察区间中首次出现于当月的非明确机器人作者身份；不是首次向 pandas 贡献的人数 |
| email_only_commit_count | 无关联 GitHub 账号、只能以规范化邮件哈希识别的提交数 |
| issue_backlog | 空值：没有精确重建历史积压，禁止补成 0 |
| backlog_status | not_reconstructed |
| is_complete_month | 是否完整自然月；当前 47 行均为 True |

后续核心单变量预测只读取 commit_count 和 issue_created，并按月份顺序划分训练/验证/测试集。当前所有图表均为历史统计，尚无预测值。

## 作者和贡献分布

commit_authors.csv 每行一条研究期提交，保留 SHA、作者时间、月份、author_key、公开账号名或匿名代号、机器人标志和识别依据。contributors.csv 按研究期作者身份汇总，包含提交数、窗口内首次/末次观察时间、活跃月份数。

author_key 优先 GitHub 账号 ID，其次 login，最后为规范化作者邮件的 SHA-256，不输出邮件明文。相同账号的不同邮件可按账号 ID 合并；缺少账号关联时，同一人的多种邮件仍可能成为多个身份。不能仅凭名字合并身份。明确机器人被排除于活跃作者、Top 10 占比和 Gini 的作者分布，但仍保留在总体提交量中。未能识别的机器人可能残留，应披露。

Top 10 占比的分母是研究期内非明确机器人提交数 8,719，不是 Contributors API 的仓库累计贡献次数。

## 生命周期表

- issue_lifecycle.csv：仅包含研究期内创建的纯 Issue。observed_closed_before_cutoff 表示最后 closed_at 早于截止时点；days_to_close 仅对这些记录计算，其他保留空值。observation_days 是截至最后关闭或截止日的观察时长，不宣称重建了真实首次关闭或历史状态。闭合样本分布有选择偏差，不能泛化为全部 Issue 的平均处理效率。
- pr_lifecycle.csv：仅包含研究期内创建的 PR。days_to_merge 仅对截止前存在 merged_at 的样本计算。未合并、截止后合并保留空值。审查评论没有参与本轮分析，字段为空，状态 not_used_in_analysis，不能解释为 0 次评论。
- issue_closures.csv：研究期内可观察最后关闭的所有纯 Issue；created_before_start 标出早年创建的跨期记录。
- pr_merges.csv：研究期内所有可观察合并 PR；同样标出跨期创建记录。

## 标签与发布

- issue_labels.csv：研究期创建纯 Issue 的采集快照标签频次；每个 Issue 每个标签只计一次，多标签合计可超过 Issue 数。无标签单列，所有 Issue 不等同于 Bug。
- releases.csv：研究期发布记录、正式/预发布标记，以及与前一个研究期版本的间隔；首个版本前序间隔为空。
- release_windows.csv：纳入研究区间内能完整观察的发布前 7 个 UTC 日期和后 7 个 UTC 日期，排除发布当天。分别统计提交、PR 创建，图中除以 7 得日均量。窗口可能重叠，不独立，不得解释为发布的因果效应。

## 质量与追溯

statistical_scope.json 保存机器可读口径；results/reports/analysis_manifest.json 保存数据文件 SHA-256、Git 集合核验、运行时间和依赖版本。原始数据及代码可复现本轮分析，但本轮未精确重建积压、完整审查行为、代码增删行或历史快照。
