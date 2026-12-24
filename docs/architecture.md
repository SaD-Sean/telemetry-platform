# 公共平台模块与数据流

日常启动使用 `uv run --frozen python run_system.py`。启动器负责协调独立仿真服务、平台后端和 ESA 评估服务。也可配置已有的仿真服务，详见[服务配置](data-api.md)。

## 从一次实验看代码

1. 实验控制台从 `backend/api/projects.py` 创建实验，`backend/projects.py` 管理各实验的目录、数据库连接和运行实例。
2. 检测管理先登记设备，再在设备内添加检测算法。设备和部署信息由 `backend/detectors/` 管理。配置版本归属具体实验，切换算法后可恢复该实验上次为相应算法选中的版本。
3. `backend/app.py` 为每个实验装配路由与生命周期。`backend/experiments.py` 管理仿真会话、检测任务和停止流程。仿真服务的设备发现、采样与数据流适配在 `backend/simulation/`。
4. 公共平台记录样本，将检测输入交给本地检测器或通过 `backend/detectors/websocket.py` 发往检测设备，由同一模块校验返回结果和告警区间。通信格式见 [WebSocket 协议](websocket.md)。
5. `backend/storage/database.py` 保存实验和评分，`recorder.py` 管理实时回放缓存与 CSV 录制。`backend/evaluation/worker.py` 调度评分，`adapter.py` 组装评估输入并调用仓库内的 [ESA 评估服务](../evaluator/README.md)。工作台通过 `backend/api/data.py` 和 `backend/api/evaluation.py` 查询数据。
6. `backend/core.py` 保存共享的数据字段定义、文件路径和 WebSocket 连接策略。

## 后端维护位置

以下路径均相对于 `backend/`。接口层负责请求参数、响应格式和服务调用，数据库操作留在对应业务或存储模块中。

| 维护事项 | 接口 | 实现 |
| --- | --- | --- |
| 设备注册、设备内的检测算法 | `api/detectors.py` | `detectors/registry.py` 管理设备及其算法，`detectors/models.py` 定义检测器接口 |
| 配置版本与对比 | `api/configs.py` | `configs/versions.py` 定义输入并管理版本，`configs/store.py` 保存数据 |
| 从设备读取配置 | `api/configs.py` | `configs/device.py` 校验设备响应、算法版本和 SHA-256 摘要 |
| 历史算法与逐通道方案 | `api/detectors.py` 中的 `register_legacy` | `detectors/legacy/` 保留已有算法 ID、设备能力同步、方案版本和历史实验解析 |
| 实验增删改查 | `api/projects.py` | `projects.py` |
| 仿真启停、录制和回放 | `api/simulation.py` | `simulation/control.py` |
| 遥测、真值、分数、告警和指标 | `api/data.py` | `storage/queries.py` |
| 评估记录分页和导航 | `api/evaluation.py` | `evaluation/worker.py` |

首个配置版本自动启用。再次从设备读取相同内容时复用已有版本。后续新增的版本需要显式启用。启用操作只更新实验选择，下一轮运行由检测端确认版本和配置摘要。反馈智能体只读分析已完成轮次，不自动更新配置。

## 前端维护位置

| 目录 | 维护范围 |
| --- | --- |
| frontend/shell | 实验工作台、导航、页面挂载、公共样式 |
| frontend/projects | 实验控制台 |
| frontend/detectors | 检测设备与算法管理 |
| frontend/configs | 当前实验的配置版本 |
| frontend/data | 数据接口查询 |
| frontend/evaluator | 评估记录选择、详情联动、重试与清理 |
| frontend/feedback | 服务缺席时的提示页，启用后由 backend/api/feedback.py 代理独立模块 |
| frontend/vendor | 本地第三方依赖及许可 |

仿真页面由独立仿真仓库维护。平台通过 `backend/api/frontend.py` 代理其资源，并将旧静态地址映射到新目录。页面入口与权限边界见[前端分工](frontend-apps.md)。

## 运行数据与兼容性

- 默认数据目录为 `runs/`，可通过 `--run-dir` 指定代码仓库外的路径。历史实验录制文件保存在数据目录下的 `recordings/`，其余实验保存在 `projects/<id>/recordings/`。若存在旧录制文件，升级前请备份并从旧代码目录迁移。
- 整个平台使用 `python run_system.py` 启动。单独启动后端请使用 `python -m backend` 或 `uvicorn backend.app:app`，原有 `telemetry_monitor` 入口已移除。
- 独立启动 ESA 使用 `uv run python evaluator/app.py`。若部署脚本写死了旧目录，更新为 `evaluator/`。若旧目录中另存了本地提交数据，发布前核对目录挂载。
- 在仓库根目录运行 `uv run --frozen python -m pytest -q`。平台与评分测试分别位于 `tests/platform/` 和 `tests/evaluator/`。离线实验工具在 `tools/`。服务部署与运行配置由环境维护者单独管理。
