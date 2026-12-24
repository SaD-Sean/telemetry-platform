# 实验工作台前端协作

同一实验使用同一个工作台，入口为 `/projects/{project_id}/`。打开实验后，侧栏按需加载子应用。仿真服务提供页面文件，平台通过 HTTP 转发。两个仓库可分开部署。表中路径以两个仓库的上级目录为起点。

| 维护范围 | 相对工作目录的文件 | 直接打开 |
| --- | --- | --- |
| 仿真智能体 | simulation-agent/frontend/ 下的 view.html、index.js、chart.js、simulation.css | ?tab=simulation |
| 反馈智能体 | feedback-agent/frontend/index.js | ?tab=feedback |
| 实验配置版本 | telemetry-platform/frontend/configs/index.js | ?tab=configs |
| 公共数据查询 | telemetry-platform/frontend/data/index.js | ?tab=data |
| 侧栏、应用注册和生命周期 | telemetry-platform/frontend/shell/portal.js | 所有页面 |
| 内置评估器与实验状态 | telemetry-platform/frontend/evaluator/index.js 与 shell/index.html | ?tab=evaluator |

## 常驻页面

仿真智能体是默认入口，兼容旧链接 ?tab=generator。原生成器的设备配置、仿真任务、故障注入、曲线和本地运行测试均在 simulation-agent/frontend 内维护。仿真模块通过 /static/apps/simulation/ 加载。公共平台只提供容器及模块代理。仿真服务的 index.js 导出 mount 和 unmount，接收 domElement、projectId、apiBase、navigate。模块在 Shadow DOM 内加载自己的模板、图表和样式，所有实验请求使用 apiBase。离开工作台时卸载数据流、计时器和观察器，页面切换时保留数据流、表单和图表。评估器由平台维护，仿真结束后通过 evaluation_id 打开本轮结果。

## 按需加载的页面

反馈模块由平台代理独立反馈服务的四个前端资源。未配置服务时显示未启用提示。数据接口支持选择轮次、分页查询和查看请求路径。页面无需引入公共组件库，实验数据统一从[平台接口](data-api.md)读取。

使用浏览器原生 ES 模块。工作台从本地 vendor 加载 single-spa 6.0.3 的 mountRootParcel，无需 CDN 或前端构建。新模块在 portal.js 的 apps 数组登记键名、标题和图标路径，创建 frontend/键名/index.js。各模块导出 async mount(props) 和 async unmount(props)。

- domElement 是当前模块的容器。仅在这里查询和更新节点。容器使用 Shadow DOM，复用 style.css 和主题变量。局部样式留在各自目录。
- projectId 来自实验路径。evaluationId 指向评估记录，可以为空。仿真轮次 run_id、设备会话 session_id 和评估记录 id 各有用途，不可混用。
- read("/api/evaluations") 自动补上实验前缀，返回 JSON。离开页面时 signal 中止请求。卸载时自行清除订阅、定时器和外部监听。反馈页和数据接口页随切换重建。
- navigate("evaluator", id) 打开对应评估。selectEvaluation(id) 更新当前记录和地址，刷新后可恢复。跨模块通过这些接口传递上下文。

## 数据接口

读接口均以 /projects/{project_id} 为前缀，使用 GET。后端由 projects.py 选择实验实例，再由 server.py 和 experiments.py 读取数据。前端模块在同一页面执行，样式隔离不承担权限控制。只加载受信任的模块。

| 相对路径 | 用途 |
| --- | --- |
| /api/devices | 设备键名和显示信息 |
| /api/agent | 现有仿真运行状态、检测器和当前轮次 |
| /api/trials | 最近 50 轮仿真，使用 evaluation_id 关联评估 |
| /api/evaluations | 分页结果，支持 limit、offset。navigation=true 时返回 current，current_id 指定记录 |
| /api/evaluations/{id} | 单条评估摘要，跨实验或记录不存在时返回 404 |

新增数据时先约定字段、单位、缺失值和记录关联方式，再扩展后端及 apps/data 的查询项，最后由使用方接入。避免直接依赖另一子应用的 DOM 或数据库表。

## 本地联调

在 telemetry-platform 仓库根目录执行以下命令，用临时目录隔离本次实验数据。

```sh
uv run --frozen python run_system.py --port 18763 --esa-port 18764 --run-dir "$(mktemp -d)"
```

1. 打开 http://127.0.0.1:18763/ ，使用内置检测器新建实验 A 和 B。
2. 在 A 的仿真智能体选择陀螺仪，设置 5 秒并开始。切换至反馈智能体，确认只读展示已完成轮次或暂无结果的提示，返回后检查同一轮运行完成。
3. 点击查看本轮结果，刷新后核对地址中的 evaluation_id。在数据接口查询选中记录，核对检测器版本和指标。
4. 打开 B 的评估器，确认没有 A 的记录。使用 ?tab=generator 打开实验，确认进入仿真智能体。
5. 折叠侧栏并使用浏览器前进、后退，检查页面和选中记录。完成后用 Ctrl+C 停止本地服务。
