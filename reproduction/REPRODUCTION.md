# pandas 数据复现与预测误差分析

**本次结果从清洗表开始。** 研究对象为 [pandas-dev/pandas](https://github.com/pandas-dev/pandas)，研究期从 2023 年 1 月到 2026 年 11 月，共 47 个完整月。对照版本为[小组主分支 fccebf6](https://github.com/YanManhong/pandas-evolution-analysis/tree/fccebf668ceb99cc6bf2da1e512c4cca41c5098c) 中的 `pandas-analysis-delivery-v5.zip` 和 `processed.zip`。

[查看实测结果和新增分析](RESULTS.md) · [数据对照](evidence/comparison.json) · [独立 Git 核验](evidence/git_verification.json) · [逐月误差图](evidence/errors_by_month.png)

## 复现到哪一步

| 运行方式 | 数据起点 | 可以核对的内容 |
| --- | --- | --- |
| `tables`（已运行） | 5 张清洗明细表和 v5 补充字段 | 重算基础月表、10 张分析表、历史摘要、预测与误差。可独立比对 Git 历史 |
| `snapshot`（待原始目录） | 小组留存的原始记录 | 对照原始文件指纹，重新导出 5 张清洗明细，再执行后续步骤 |
| `fresh`（采集受限） | 在另一日期从 GitHub 重新采集的记录 | 对比数据随采集时间发生的变化。即使重采成功也不能证明与原快照逐字节相同 |

原始 JSONL 没有随 v5 一同分发。两次全量采集尝试均收到 GitHub HTTP 403 限流响应。已另行获取的公开样本仅用于抽查。原始导入程序通过了独立小样本测试，尚未在小组的完整原始目录上运行。

清洗明细缺少 GitHub 作者 ID、机器人和预发布标记，以及研究期开始前创建、研究期内关闭的 2,765 条 Issue 和合并的 94 条 PR。程序从 v5 的 `commit_authors.csv`、`releases.csv`、`issue_closures.csv`、`pr_merges.csv` 补齐这些值。相关结果用于检验处理逻辑的一致性。程序不从清洗表伪造 API 原始文件。

## 快速运行

以下命令从小组仓库根目录执行。保留两个原名 ZIP 文件，程序在临时目录解压，执行前核对 SHA-256。已有的结果目录不会被覆盖。示例使用 macOS 或 Linux、Python 3.12、Git 和中文字体。安装依赖时使用这里的锁定清单。

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r reproduction/requirements-lock.txt
.venv/bin/python -m pip check
.venv/bin/python reproduction/check_environment.py
```

首次获取 Git 历史并运行清洗表复现，只需要这一条命令。

```sh
.venv/bin/python -B reproduction/reproduce.py --fetch-git --git-cache ../pandas-history.git --output ../pandas-tables
```

打开输出目录下的 `复现与预测误差分析.html`。离线重跑时去掉 `--fetch-git`，同时换一个空的输出目录。联网获取 Git 历史时使用独立的裸仓库缓存。程序读取[固定版本 d1724c6](https://github.com/pandas-dev/pandas/commit/d1724c6569d882790fee4e1f692f2d18107b756b) 所能到达的所有提交对象，不使用浅克隆。Git 缓存不含完整的代码文件树。

通过 `REPRO_GIT` 可指定 Git 可执行文件，通过 `REPRO_FONT` 可指定中文字体文件。若有本次抽查文件，追加 `--samples /path/to/samples`。目录内应包含 `commits_day.jsonl`、`issues_page.jsonl`、`pulls_p6.jsonl`、`releases.jsonl` 中至少一个，来源及抽查日期见[公开核验记录](evidence/public_checks.json)。默认复现不依赖这些样本，时间变化会导致同一页的记录变化。

## 收到小组原始快照后

优先使用小组 **2026 年 12 月 10 日修复后** 的 `data/raw` 整个目录，保留文件名、编码和换行。下列是程序需要的六个文件。前五项共 942,654,587 字节，具体指纹见[输入清单](evidence/input_hashes.json)。

| 文件 | v5 记录的字节数 | 用途 |
| --- | ---: | --- |
| `commits.jsonl` | 41,419,175 | 提交、作者与日期 |
| `issues.jsonl` | 162,128,573 | 区分纯 Issue 与 PR、计算创建和最后关闭 |
| `pulls.jsonl` | 738,291,636 | PR 创建和合并 |
| `releases.jsonl` | 814,216 | 版本与预发布状态 |
| `metadata.json` | 987 | 原仓库、时间区间和采集信息 |
| `contributors.jsonl` | 原清单未记录 | 重新导出贡献者快照，记录本次指纹，逐行对比贡献者清洗表 |

```sh
.venv/bin/python -B reproduction/reproduce.py --mode snapshot --raw ../data/raw --git-cache ../pandas-history.git --output ../pandas-snapshot
```

原始数据放在仓库外。程序在输出区创建临时目录链接以调用 v5 导出函数，结束时解除链接。运行环境需支持目录符号链接。校验失败后先检查 `input_hashes.json`，不要手改指纹。原清单没有记录贡献者 JSONL 的指纹，只能核对导出内容。不要提交原始正文、个人邮箱、访问令牌或本地环境文件。

## 另行联网采集

原始快照无法取得时可独立重采。v5 采集程序会读取当前环境中已有的 `GITHUB_TOKEN` 或 `GH_TOKEN`，也可读取本机未跟踪的 `.env`。公开接口未认证的额度可能不足。全量采集须使用独立的空目录，只有采集完成并生成元数据、通过质量检查后，才执行下一条命令。

```sh
.venv/bin/python -B reproduction/collect_fresh.py --data-dir ../pandas-new
.venv/bin/python -B reproduction/reproduce.py --mode fresh --raw ../pandas-new/raw --git-cache ../pandas-history.git --output ../pandas-fresh
```

仅试连时可给采集命令加 `--sample` 并使用另一个空目录，这只读取 2026 年 11 月 30 日的提交。重新采集使用新的快照时间，标签、重开记录、贡献者身份和合并状态可能会变。Git 对照仍固定在原研究版本。

## 验收与排错

1. 比较原 Git 历史与清洗表中的提交编号集合及作者时间。作者时间和提交时间均须位于 UTC 区间 `[2023-01-01, 2026-12-01)`。
2. 依次运行 8 项清洗表检查、4 项分析表检查，对照两种月表的 47 × 4 个值。整行比较保留重复次数，另记字节和行序是否相同。
3. 保留 v5 的验证选模和滚动测试方法。按目标、配置、预测起点与步长对齐，检查实际值、时间先后、缺失或重复键。历史摘要浮点容差为绝对和相对各 10⁻¹⁰。预测值、指标和参考带的绝对容差为 0.001。求解器参数和警告单独计数。
4. `comparison.json` 的 `primary_equal` 检查历史摘要、数据表、候选指标、已选配置的验证预测、测试和未来预测。`all_equal` 同时要求未入选候选的验证预测也满足数值标准。退出成功仍需查看这两个字段。重采模式容许因数据版本造成的结果差异，Git 与基础质量检查仍须通过。
5. `audit.json` 保存本次汇总，`tests.log` 保存两组测试记录，`output_sha256.json` 覆盖本轮其余文件。每次运行有独立时间戳，图形字体和 SVG 标识符也可能不同。跨机器复核应读数值对照表。

只运行新增测试可用以下命令。完整运行另会执行 v5 的 58 项测试。

```sh
.venv/bin/python -B -m unittest discover -s reproduction/tests -v
```

## 新增代码的职责

| 文件 | 功能 |
| --- | --- |
| [reproduce.py](reproduce.py) | 校验交付包、组织执行、保护历史结果、保存证据 |
| [check_environment.py](check_environment.py) 和 [锁定依赖](requirements-lock.txt) | 报告环境差异，检查 Git 和中文绘图字体 |
| [collect_fresh.py](collect_fresh.py) | 调用原采集器，把新数据写入独立目录 |
| [validate_raw_data.py](validate_raw_data.py) | 原始快照、Git 和公开样本的交叉核验 |
| [rebuild.py](rebuild.py) | 执行原始导出或清洗表重建，对照月度指标 |
| [compare_results.py](compare_results.py) | 逐行、逐指标和逐预测对比，保留超差明细 |
| [error_analysis.py](error_analysis.py) | 高峰敏感性、逐月排除、相同步长覆盖月份、发布月分组 |
| [report.py](report.py) 和 [tests](tests) | 生成离线中文报告，检验输入、对照和误差计算 |
