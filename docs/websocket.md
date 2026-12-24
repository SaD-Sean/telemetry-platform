# WebSocket 检测协议 v1

## 本机体验

在 telemetry-platform 目录执行 `uv run --frozen python -m tools.websocket`，打开终端打印的实验链接。演示程序使用独立的 runs/ws-demo 目录，只监听本机。选择陀螺仪，输入 6 秒开始仿真。查看任务栏的连接详情、各轴分数与告警，结束后打开评估器。在数据接口选择异常分数和对应轮次并查询。按 Ctrl+C 停止演示。

| 地址 | 用途 |
| --- | --- |
| http://127.0.0.1:18763 | 公共平台 |
| http://127.0.0.1:18764 | ESA 评估 |
| ws://127.0.0.1:18765/v1/stream | 平台和检测设备之间的唯一连接 |

检测端由 tools/websocket/peer.py 模拟。monitor-demo 内部为陀螺仪 X、Z 轴计算相邻点差值，为 Y 轴计算绝对值。delta-demo 计算同通道相邻样本绝对差，默认阈值 0.002，仅为验证传输。无前值或当前值缺失时返回 ready=false、value=null。突变开始和恢复可能各产生一条告警。该示例没有实现 SMED 或在线更新。

## 接入现有平台

运营者通过环境变量登记可信服务，重启平台后在「检测管理」进入该设备注册检测算法，再在实验内导入配置。也可将完整 WebSocket 地址传给 --agent-url 作为默认服务，默认算法 ID 沿用 smed。

```sh
export DETECTOR_AGENT_ENDPOINTS='{"board":{"url":"wss://device.example/v1/stream"}}'
uv run --frozen python run_system.py
```

每轮实验独占一条连接。首次打开配置页时，平台另建短连接发送 get_configuration，附带 protocol、stream_id、algorithm_id 和 system_version。板卡返回 configuration，包含上述标识及 format、content、sha256。平台校验摘要后存档。此服务仅用于可信内网。

## 消息流程

每轮新建一条连接，双方使用 UTF-8 JSON 文本，每条消息都含 type 和相同的 stream_id（本轮 run_id）。如无明确说明，设备不应假定固定的消息批次大小。

1. 平台发送 start，包含 protocol=1、algorithm_id、inputs。每项提供 device_id、sensor、sample_rate_hz 和 channels。
2. 设备返回 ready 和 protocol=1。检测系统任务还须按[配置协议](../README.md#配置协议)确认 system_version、config_id 和 config_sha256。平台随后才启动采样。
3. 平台发送 telemetry，samples 列表含设备编号、session_id、从 0 开始的 seq、Unix 秒 t_s、values 等。故障真值保留在平台。设备按传感器分别校验序号和会话。
4. 设备随时推送 results，items 可混合 score、alert、metrics。score 包含 channel（如 gyroscope.x）、session_id、seq、timestamp、ready、value。按通道严格递增，时间戳对应采样时刻。alert 使用已有 opened 和 closed 格式，时间为带时区的 ISO 8601。metrics 中仅一条 final=true。
5. 采样结束或人工提前结束时，平台排空发送队列后发 finish，final_seq 为每个设备最后的序号。设备先关闭未结束告警并发送最终指标，再发 completed。字段包括 algorithm_version、result_count（全部 items 总数）、input_complete=true 及 inputs。每个设备报告 device_id、session_id、received_samples 和 processed_samples。
6. 平台核对采样和处理计数、结果条数、告警区间以及最终指标，再提交 ESA。设备可用 error 和 message 报错。连接中断、积压超限或协议错误会使该轮失败，不自动重放。

平台采样与网络发送分离，待发队列上限 2048 帧，每次最多打包 32 帧。结果在连接上主动推送，工作台约每秒刷新一次。连接关闭时设备应释放该轮资源。

## 读取结果

在 /projects/{project_id} 前缀下使用 GET。

- /api/agent 返回 episode.websocket_url、score_count、latest_scores 及现有告警和指标。
- /api/trials/{run_id}/scores?limit=100&after=-1 返回 records、has_more 和 next_cursor。下一页将 next_cursor 原样传给 after。游标为事件序号，可能跳过告警及性能记录。每页最多 1000 条。
- /api/evaluations 继续读取 ESA 评估结果。分数仅用于回放分析，评估使用设备回传的告警区间。
