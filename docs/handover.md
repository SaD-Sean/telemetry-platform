# 公共平台开发指南

平台维护控制台、设备注册、实验配置、数据分发、离线检测调度及评估。仿真与反馈服务通过 API 接入，各自维护业务页面。服务之间通过平台接口交换数据。

## 本地验证

在仓库根目录执行以下命令。评估器支持独立启动，演示模式使用合成数据。

```sh
uv sync --frozen
uv run --frozen python evaluator/app.py
```

平台联调需要可访问的仿真服务或本机仿真组件。参见[启动方式和公共接口](data-api.md)。集成测试应使用专用的测试服务。完整的 ESA 标签校验需要按[评估器说明](../evaluator/README.md)提供本地数据。

## 分支与审核

所有人通过 PR 更新 `main`。普通协作者提交的变更需要至少一位有写权限的其他维护者批准，推送新修改后需要重新审核。仓库管理员可自行合并。主分支不允许强制推送或删除。

首次参与请从当前仓库全新克隆。若本地有历史不同的旧副本，保留原目录，另建工作目录。只迁移经过检查的源文件，避免将旧分支、标签或整个 Git 历史推送到本仓库。

## 提交变更

从最新的 `main` 建立个人分支。已有个人分支可先同步 `origin/main`。

```sh
git fetch origin
git switch -c dev-feature origin/main
# 修改并测试
uv run --frozen python -m pytest -q
git status --short
git add -p
git diff --cached --check
git commit -m "说明本次修改"
git push -u origin HEAD
gh pr create --base main --fill
```

如有新文件，请按路径明确添加。PR 中说明接口、数据库及兼容性变化，并附测试结果。通过 PR 合并到 `main`，部署由有权限的维护者独立执行。

## 提交前检查

- 保留通用接口及合成样例。真实设备地址、账号、密钥和发布工具存放在代码库外。
- 检查截图、日志和测试数据，避免包含实验记录、真实标注、内部路径或服务地址。
- 不将数据集、实验数据库、私有配置、备份和未发表的实验结果提交到仓库。
- 修改接口时同步更新[模块说明](architecture.md)、[前端约定](frontend-apps.md)、[设备协议](websocket.md)或[离线数据集规范](offline-dataset-v1.md)。
