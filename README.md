# 遥测实验公共平台

本仓库维护统一工作台、项目管理、检测器接入、实验存储、公共接口和 ESA 评估。反馈页通过项目 API 和独立反馈服务加载。

协作流程见[开发指南](docs/handover.md)。设备访问、发布授权和运行数据由部署环境单独管理。

## 获取和启动

在 macOS 或 Linux 上使用 Python 3.12 及以上版本和 uv。在平台仓库根目录执行以下命令，示例假设本机已有兼容的仿真服务。

```sh
uv sync --frozen
uv run --frozen python run_system.py --simulation-url http://127.0.0.1:18102
```

访问 http://127.0.0.1:8000/ 。单独运行平台测试可执行 `uv run --frozen python -m pytest -q`。也可独立启动仿真服务，详见[公共平台接口与联调](docs/data-api.md)。

## 目录与入口

日常启动使用 `uv run --frozen python run_system.py`。仿真服务和平台可分别部署，见[服务配置和数据查询](docs/data-api.md)。

| 位置 | 用途 |
| --- | --- |
| [backend/](backend/) | 公共平台服务，详见[模块与数据流](docs/architecture.md) |
| [tests/](tests/) | 平台与 ESA 评估服务的回归测试 |
| [frontend/](frontend/) | 工作台、实验管理、评估器和数据查询，见[前端分工](docs/frontend-apps.md) |
| [WebSocket 协议](docs/websocket.md) | 设备配置、遥测、评分与告警 |
| [evaluator/](evaluator/README.md) | ESA 评估服务和示例数据 |
| [docs/](docs/) | 当前接口与协作说明 |
| [tools/](tools/) | 可选演示、离线验证 |
| runs/ | 本地实验数据库、评估结果和验收输出，不提交到 Git |

## 实验工具

在仓库根目录执行。常规平台启动无需运行这些命令。

| 用途 | 命令 |
| --- | --- |
| [WebSocket 本地演示](docs/websocket.md) | `uv run --frozen python -m tools.websocket` |
| 在已运行的本地验证平台上发起短实验 | `uv run --frozen python -m tools.run_episode fault` |

## 检测管理

1. **检测管理**。在 [设备列表](http://127.0.0.1:8000/algorithms) 登记设备，进入设备的「管理算法」，填写检测算法的名称、ID 和版本。设备由当前页面确定。一个算法代表 Monitor 这样的完整服务。
2. **实验控制台**。新建实验时选择检测设备，再从该设备的算法中选择一项。待授权设备可以提前配置实验，授权后才能运行。
3. **实验工作台 → 配置版本**。在具体实验内导入完整的 UTF-8 配置文件，支持 JSON、YAML、TOML，上限 256 KiB。平台保存原文与 SHA-256 摘要。请勿包含密钥。由检测端解释通道、参数与规则。
4. **切换与回滚**。首版自动启用，后续版本可查看、下载、对比或启用。切换只影响本实验的下一轮。同一设备与算法在不同实验中可使用相同版本号。编辑实验更换算法后，切回原算法可找回原配置。
5. **评估**。每个版本显示本实验最近一次完成评估的事件精确率、召回率及 F0.5。无有效指标时显示横线。原有实验已经绑定的旧版配置会随实验迁移。

### 配置协议

| 方法 | 接口 | 作用 |
| --- | --- | --- |
| GET | /api/detection-systems | 设备列表，每台设备包含 algorithms |
| POST / PUT | /api/detector-devices | 登记设备、修改设备名称 |
| POST | /api/detector-devices/{endpoint}/algorithms | 在设备中登记 name、algorithm、version |
| GET / POST | /api/projects/{project}/configs | 查询实验配置和评估，或导入 system_id、version、format、content、source 和 note |
| POST | /api/projects/{project}/configs/device?system_id={id} | 读取板卡配置，按摘要去重，首版自动启用 |
| GET | /api/projects/{project}/configs/{id}?compare={other} | 原文、摘要及可选的文本差异 |
| PUT | /api/projects/{project}/configs/{id}/active | 选择本实验下轮运行的配置 |

实验 detector 使用 `{"adapter":"system","algorithm":"monitor","system_id":"设备下的算法记录ID"}`。config_id 在实验中启用配置后由平台维护。WebSocket 的 start 携带 algorithm_id、system_version、configuration。configuration 包括 id、version、format、sha256、content。检测端校验并加载后，在 ready 返回 system_version、config_id、config_sha256。三者必须与本轮绑定一致，缺失或不匹配都会在发送遥测前停止。旧实验保留历史记录。

本地运行 `uv run --frozen python -m tools.websocket`，启动器自动注册 monitor-demo 1.0 并导入[示例文件](tools/websocket/monitor-demo.json)。该格式仅供本机演示，真实板卡使用自身的配置格式。

### 可信设备

已配置的 `--agent-url` 与 `DETECTOR_AGENT_ENDPOINTS` 自动出现在设备列表。手动登记的新设备默认待授权，管理员将完整地址加入环境变量后重启平台生效。以下为两个独立示例地址，按需替换。

```sh
export DETECTOR_AGENT_ENDPOINTS='{"lab":{"url":"ws://192.0.2.8:8101/v1/stream"}}'
export DETECTOR_ALLOWED_URLS='["ws://192.0.2.9:8101/v1/stream"]'
uv run --frozen python run_system.py
```

两种方式不要重复登记同一个设备 ID。请限制控制台访问范围。登记不会向设备安装算法。

## 反馈智能体

将有权限访问的 feedback-agent 仓库与本仓库并列放置，run_system.py 使用独立进程和动态回环端口启动反馈服务。FEEDBACK_DIR 可指定仓库位置，FEEDBACK_URL 可指定已运行的内部服务。未安装反馈服务时，基础平台仍可使用。

浏览器通过 `/static/feedback/` 加载模块，通过实验 API 获取反馈结果。服务契约见[数据接口](docs/data-api.md)。授权信息只在运行环境中配置。
