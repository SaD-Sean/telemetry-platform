# 公共平台接口与联调

仿真服务负责设备模型、故障注入和仿真页面。公共平台负责实验调度、遥测转发、算法登记、数据存储及 ESA 评估。每个业务页面独立维护，只通过平台读取实验数据。页面切换时保留仿真曲线和任务状态。

## 分开运行

在仿真仓库运行 `uv run --frozen python -m simulation_agent --port 18102`。在公共平台仓库运行以下命令。

```sh
uv run --frozen python run_system.py --simulation-url http://127.0.0.1:18102
```

也可设置环境变量 `SIMULATION_URL`。此模式下平台不读取仿真仓库，仿真服务可以单独重启。中断的任务会记录错误，需新开一轮。仿真离线时仍可在工作台查询历史数据和评估。联调测试用 `TEST_SIMULATION_URL=http://127.0.0.1:18102 uv run --frozen python -m pytest -q`，请指向专用测试服务。

本地一键启动时，先在仿真仓库执行 `uv sync --frozen`，再到平台执行 `uv run --frozen python run_system.py`。启动器默认用同级 simulation-agent 的虚拟环境启动子进程，自动分配回环端口。自定义路径用 `SIMULATION_DIR`。可选 Basilisk 需在仿真仓库执行 `uv sync --project basilisk_runtime --frozen --python 3.13`，然后给启动仿真服务的命令加 `--basilisk`。

## 查询顺序

1. 全局 `GET /api/projects` 返回 projects，`GET /api/detection-systems` 返回各设备及其检测算法。实验版本通过 `GET /api/projects/{project_id}/configs` 读取。检测管理和服务地址见 [README](../README.md)。
2. 从实验链接取得 project_id。下表所有路径都加前缀 `/projects/{project_id}/api/`。先查询 runs，取 records 中的 run_id。单独启动的设备也列为一轮，编号等于 session_id。
3. 选定 run_id 后查询所需的数据。用 session_id 和 seq 对齐样本和标签。不同设备的采样率可能不同。时间戳 t_s 是 Unix 秒。跨实验查询其他实验的轮次会返回 404。

| GET 路径 | 参数 | 数据含义 |
| --- | --- | --- |
| devices | 无 | 设备、采样率、通道和故障定义 |
| agent | 无 | 联调进度、最新分数、检测器状态 |
| runs | offset、limit | 最近轮次及每台设备的 session_id，下一页传 next_offset |
| telemetry | run_id，可选 sensor | 无标签样本，含 values 和 context |
| ground-truth | run_id，可选 sensor | 同序号的 is_anomaly 与 faults，检查 effective 判断故障是否生效 |
| scores | run_id | 仅返回检测器实际提供的分数。ready=false 或 value=null 不计入有效评分 |
| alerts | run_id | 提交评估的最终预测区间，含 channel、start_s、end_s、evaluation_id |
| metrics | run_id | detector_metrics 为检测端指标，records 为各评估窗口的状态及 ESA 指标 |
| configurations | run_id | 启动时的配置快照和检测器版本。设备独立运行或旧数据可能缺少版本 |
| evaluations | 可选 sensor | 平台评估列表 |
| evaluations/{id} | 无 | 单份评估状态和结果链接 |

telemetry、ground-truth、scores、alerts、metrics 的 limit 默认为 100，最大 1000。第一页省略 after。has_more 为真时将 next_cursor 原样传给 after，保持轮次和过滤条件不变。游标与设备序号各有用途，分页时不要用 seq 代替游标。没有上报分数时 records 为空。运行中的临时告警从 agent 查，最终区间在提交评估后出现。清理评估会移除对应报告与区间。

```sh
base="http://127.0.0.1:8000/projects/$PROJECT_ID/api"
curl "$base/runs?limit=10"
curl "$base/telemetry?run_id=$RUN_ID&sensor=gyroscope&limit=20"
curl "$base/metrics?run_id=$RUN_ID"
```

## 控制和服务边界

- 仿真页调用平台的 POST run、run/pause、run/resume、run/stop、faults 控制单台设备。POST agent/run 启动联调，agent/stop 提前结束。实时页面使用 GET stream，无标签订阅使用 GET stream?labels=false。
- 平台向可信仿真服务请求 /frontend/view.html、/frontend/index.js 、/frontend/chart.js 和 /frontend/simulation.css，通过同源地址提供给浏览器。脚本具备工作台页面权限，只配置受信任的内部服务。服务默认仅监听回环地址，未内置身份验证。
- 平台通过仿真服务 /v1/session 逐设备请求样本。每个实验会话在 session_channels 中保存通道和单位快照，供历史复评。旧会话首次打开时，平台按同名设备的当前目录补录，无法恢复之前未保存的通道变更。
- 平台过滤故障标签后向检测端转发样本，通过[单条 WebSocket](websocket.md) 接收评分和告警。检测端无需访问仿真仓库或数据库。
- 配置接口只读，不会改写运行参数。反馈页通过同项目下 GET /api/feedback/results 读取回放结果，可选 evaluation_id，指定编号不存在时返回空案例。平台从工作区确定项目，拒绝额外的项目参数。

## 仿真服务接入

- 工作台请求项目下的 GET /api/devices，平台向可信仿真服务请求 GET /v1/devices。返回以设备 ID 为键的对象，设备提供 label、unit、channels、groups、default_rate_hz 和 defaults。groups 中通道的 id 必须唯一并与 channels 一致。设备和通道 ID 使用字母、数字、下划线或短横线，以字母或数字开头，最多 64 个字符。
- 启动和刷新设备页时发现设备。实验运行中保留原目录，结束后刷新页面加载变化。单个平台进程使用一个 SIMULATION_URL。设备目录不代表板卡已有对应的通道配置。
- 仿真服务通过 POST /v1/settings/validate 校验单台设备的设置，返回补全后的配置或 HTTP 422。平台只处理设备、采样率、时长和录制模式等通用字段，其他字段原样交给服务。故障指令由仿真服务校验。
- 独立部署时请同时更新两端以支持上述协议。仿真服务的前端模块使用同源代理，调用方只需开放公共平台地址。修改仿真模型不要求重新打包平台。

### 反馈分析与手动试算

GET /api/feedback/results 返回项目轮次目录、当前轮次诊断及同设备、同算法、同配置的去重分析。指定 evaluation_id 只切换选中轮次。后台扫描与页面读取均不发起优化。

POST /api/feedback/optimize?evaluation_id=ID 配合 X-Feedback-Action 请求头取值 preview，由工作台的 optimizeFeedback 方法发起。平台按当前项目转发，拒绝浏览器指定其他项目。此操作只做历史参数回放，不写配置版本，不发送设备指令。

反馈模块还可在人工触发时将 X-Feedback-Action 设为 deepseek，启动异步分析。任务进度随当前评估的反馈结果返回。preview 仅试算本地参数。两种请求均无配置写入权限，密钥由独立反馈服务读取。
