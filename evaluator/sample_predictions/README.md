# 合成预测样例

本目录只包含固定间隔生成的预测区间，用于验证提交格式、曲线和下载流程。这些记录不是算法性能结果，也不含真实事件编号。每个 Mission 共 10 条记录，从对应年份 2 月 1 日 12:00 UTC 起，每分钟一条，持续 5 秒。

在真实数据模式中选择对应 Mission。Mission1 与 Mission2 使用默认窗口。Mission3 的样例窗口为 2000-01-01T00:00:00Z 至 2004-01-01T00:00:00Z。命中数取决于本地标签，样例没有预设命中率。

演示模式使用独立的 `demo_data/`，可验证 8 次命中和 2 次误报。在平台根目录运行 `uv run --frozen python evaluator/scripts/check_prediction_samples.py`，缺少真实数据时只验证演示指标及合成输入格式。可选环境变量 `ESA_TEST_SAMPLES_DIR` 仅供本地回归验证使用，指向包含 manifest.json 和相应测试 CSV 的外部目录，网页始终只提供仓库内的合成样例。
