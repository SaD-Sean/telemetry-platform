# 离线数据集格式与数据访问接口 v1.0

第 1、2 节规定数据提供方交付的文件格式。第 3 至 7 节保留早期接口设计与联调计划。现行公共平台与板卡使用下述 WebSocket 分块协议，设备端文件缓存仍属预案。文档版本不写入数据集。

### 当前公共平台实现

在控制台打开「数据集管理」。可上传 ZIP 或导入暂存区下的直接子目录。默认暂存区为运行目录下的 `dataset-inbox/`，可用 `DATASET_INBOX` 指定。若本机数据集和平台仓库同级，在平台根目录启动时可使用以下命令。

```sh
uv sync --frozen
DATASET_INBOX="$PWD/../dataset" .venv/bin/python run_system.py
```

平台先复制数据再校验。原目录保持不变。相同名称和版本只能关联同一份内容。版本索引与引用保存在运行目录的 `projects.sqlite3`，平台副本位于 `datasets/{版本内部ID}/`。仅未被引用的版本允许删除。浏览器上传还受反向代理请求体大小限制，大文件优先走暂存目录。

新建离线实验时选定数据集版本，此后不能更换。每轮可选不同的通道和 UTC 起止时间。波形预览对长序列保留分段极值，实际检测使用完整原始记录。事件快捷定位默认向两端各扩展事件跨度的四分之一加 15 分钟，并裁剪至数据集范围，运行前可调整。

本地验证检测器以每个通道前 20 条记录中的有效值估计中位数及 MAD，以绝对偏差作为评分，超过 8 × 1.4826 × MAD 时告警。至少需要 21 条记录。跨批次保留状态，结果按轮次存入实验目录下的 `offline/`。目前离线结果仅在离线工作台回看。ESA 离线评估和反馈优化待接入。

#### 使用已注册的检测设备

1. 在离线实验中选择已注册设备及算法。平台从设备的 WebSocket 地址派生同一主机和端口的 `/v1/offline`，核对协议、算法、版本、通道数量和数据类型。板卡在线接口继续使用 `/v1/stream`。
2. 选择通道和时间范围，点击「自动初始化」。每通道从范围起点取前 10,000 个非空值（可调），保留中间缺测行，每通道最多读取 100,000 行用于校准。手动选择有代表性的正常时段，平台不会用故障标注筛选校准样本。当前 SMED 支持数值型连续、离散和未知语义通道，需要至少 1,000 个有效评分。
3. Monitor 返回逐通道校准报告和 JSON 配置。平台校验后将可用通道存入实验配置版本，首版自动启用。后续初始化新增版本，在「本轮配置」中选择使用。未通过校准的通道可查看原因，检测前应取消勾选。手工导入时 `config_version` 要与归档版本一致。
4. 选取检测范围，预估检测点数并开始检测。各通道从指定范围内晚于校准结束时间的第一条记录开始，允许选取配置中的部分通道。校准耗尽整个区间时需重新选择时间范围。检测按原始采样顺序和纳秒时间戳发送，每块最多 8,192 点，收到确认后发送下一块。协议为 `ns-le-v1`，不按真实时间等待。平台不向设备传送标注或整个数据集目录。
5. 在「离线检测轮次」中查看进度、取消或回看。每轮记录设备、算法、配置版本及摘要、数据集版本和各通道实际起止时间。平台在 `offline/{轮次ID}/` 中写入各通道的 Parquet 结果（timestamp、score、alarm、ready、missing）及告警开闭记录 `events.jsonl`（有告警时）。未就绪或缺测时评分和告警状态为空。只有设备确认输入完整且各通道统计一致的轮次可回看。设备忙时会拒绝新任务，在线任务抢占时离线任务中断，需手动重试。离线任务不覆盖在线运行配置。

时间接口用十进制字符串传递 UTC 纳秒，范围包含起点、不含终点。网页输入的结束时间包含该采样点，由前端转换。

| 已实现的接口 | 功能 |
|---|---|
| GET /api/datasets、GET /api/datasets/inbox | 列出已登记版本及暂存目录 |
| POST /api/datasets | 请求头 X-Dataset-Action 取 import。请求体为原始 ZIP，或用 directory 查询参数指定暂存区子目录，直接返回校验结果 |
| DELETE /api/datasets/{id} | 删除未引用的平台副本 |
| POST /api/projects | 离线创建时传 mode=offline 和 dataset_version_id，缺省仍为在线实验 |
| GET /projects/{pid}/api/offline | 当前实验固定版本、通道和事件 |
| POST /projects/{pid}/api/offline/estimate、wave | 按 channels、start_ns、end_ns 预估数据量或预览单通道波形。estimate 可附加 config_id 扣除校准区间。wave 可附带 run_id 查询参数 |
| POST /projects/{pid}/api/offline/initialize | 提交通道、起止时间、system_id 和可选 sample_limit，返回 202 和任务 id，初始化不计入检测轮次 |
| GET、POST /projects/{pid}/api/offline/runs | GET 返回 runs 和最近一次 initialization。POST 提交通道和时间范围，远端检测可传 config_id，省略时使用当前启用版本 |
| POST /projects/{pid}/api/offline/runs/{rid}/cancel | 按任务 id 取消当前初始化或检测 |

## 1. 目录与使用方式

每个目录交付一个版本。JSON 使用 UTF-8，波形和时间标注使用 Parquet。以下示例包含一个连续通道、一个枚举通道和一次同时影响两个通道的故障。

```text
dataset/
├── metadata.json             # 数据集说明
├── channels.json             # 通道定义
├── channels/                 # 每个通道一个文件
│   ├── gyro.x.parquet
│   └── mode.parquet
├── labels.parquet            # 事件、通道与影响时间
└── anomaly_types.json        # 事件类别与背景
```

前三项必需。提供标注时，最后两个文件必须同时存在。无标注时同时省略。数据提供方无需制作文件索引、切分长文件或指定训练与测试范围。

| 参与方 | 职责 |
|---|---|
| 数据提供方 | 转换原始数据，保留采样时间、数据类型和通道语义，声明标注完整性 |
| 公共平台 | 导入校验、分配内部 ID、建立索引、保管标注、调度实验和评估结果 |
| 实验创建者 | 选择数据集版本、时间范围、目标通道、检测设备、算法及配置版本 |
| 检测服务 | 接收授权范围内的遥测和必要通道信息，按原始时序批量计算，返回评分、运行状态和告警 |
| 反馈智能体 | 经平台 API 读取允许使用的波形、标注和结果，按通道诊断并按配置版本累计证据 |

```mermaid
flowchart LR
  A[标准数据集] --> B[平台校验与登记]
  B --> C[选择版本、通道和时间范围]
  C -->|遥测和通道信息| D[设备批量检测]
  D -->|评分、状态、告警| E[平台评估]
  B -->|事件及标注完整性| E
  E --> F[反馈智能体诊断]
  F -->|分析和候选策略| G[平台实验记录]
```

离线运行不依赖仿真智能体。算法参数、权重、阈值、告警规则、结果和优化策略均独立于原始数据集。

## 2. 文件格式

### 2.1 metadata.json

只定义以下六个字段。示例覆盖 UTC 2024 年 1 月 1 日 00:00:00 至 00:00:05，含首尾两个采样时间。

```json
{
  "name": "姿态遥测联调样例",
  "version": "1.0.0",
  "description": "人工构造的角速度和工作模式数据，包含一次姿态控制故障。",
  "start_time": "1704067200000000000",
  "end_time": "1704067205000000000",
  "labels_complete": true
}
```

| 字段 | JSON 类型 | 必填 | 含义 |
|---|---|---|---|
| `name` | string | 是 | 数据集名称 |
| `version` | string | 是 | 数据内容版本，按字符串保存。修改波形、通道定义或标注后发布新版本 |
| `description` | string | 否 | 数据来源、任务背景、转换说明或已知限制 |
| `start_time` | string | 是 | 所有通道最早一条采样记录的 UTC Unix 纳秒时间戳 |
| `end_time` | string | 是 | 所有通道最晚一条采样记录的 UTC Unix 纳秒时间戳，包含该时刻 |
| `labels_complete` | boolean | 有标注时必填 | 数据集范围内是否已完整标注，不能用字符串代替布尔值 |

平台导入时检查起止时间与各文件的时间戳极值一致。末行值为 null 时仍保留其采样时间。不同通道可以覆盖不同时间段。平台分配内部 `dataset_id`，提供方无需填写。

**标注完整性决定未标注区间如何评价。**

| 文件状态 | labels_complete | 评价方式 |
|---|---|---|
| 两个标注文件均存在 | true | 有效观测中扣除已标注事件及不可评价区间，其余按正常处理 |
| 两个标注文件均存在 | false | 未标注区间未知。仅在明确标注为 normal 的有效区间统计误报，按已知异常评价命中与漏报 |
| 两个标注文件均不存在 | 省略 | 可运行检测、查看评分和告警，无法依据真值判定误报、漏报或优化效果 |

完整审核后确认没有事件时，使用有四列定义的空标注表和 `{"events":[]}`，并设为 true。缺一个标注文件或有标注却未声明完整性时，导入应报错。无标注时不能仅凭布尔值断言全程正常。

### 2.2 channels.json

顶层 `channels` 数组登记通道。文件通过 `channel_id` 关联，例如 `gyro.x` 对应 `channels/gyro.x.parquet`。点号属于标识本身。

```json
{
  "channels": [
    {
      "channel_id": "gyro.x",
      "name": "X 轴角速度",
      "description": "卫星绕 X 轴的角速度",
      "subsystem": "AOCS",
      "group": "gyroscope",
      "unit": "deg/s",
      "data_type": "float64",
      "semantic_type": "continuous",
      "sampling_type": "periodic",
      "sample_rate_hz": 1,
      "attributes": {}
    },
    {
      "channel_id": "mode",
      "name": "工作模式",
      "subsystem": "AOCS",
      "data_type": "int32",
      "semantic_type": "categorical",
      "sampling_type": "event_driven",
      "attributes": {
        "enum_map": {"0": "待机", "1": "运行", "2": "安全模式"}
      }
    }
  ]
}
```

| 字段 | 类型 | 用途 |
|---|---|---|
| `channel_id` | string | 必填，版本内唯一，必须与波形文件名去掉 .parquet 后一致 |
| `name` | string | 显示名称 |
| `description` | string | 物理含义和业务说明 |
| `subsystem` | string | 所属子系统 |
| `group` | string | 通道分组 |
| `unit` | string | 物理单位 |
| `data_type` | string | 必填，必须与 value 的实际存储类型一致 |
| `semantic_type` | string | 必填，说明数值含义，无法确定时填 unknown |
| `sampling_type` | string | 采样机制，建议显式声明，无法确定时填 unknown |
| `sample_rate_hz` | number | 已知时填写正的标称采样频率，实际采样时间以波形为准 |
| `attributes` | object | 扩展属性，如枚举映射 enum_map，JSON 键为编码的字符串形式 |

采样机制可取 `periodic`（固定周期）、`irregular`（不规则）、`event_driven`（事件触发）或 `unknown`（未知）。周期采样不代表波形周期性。通道的检测角色由实验选择，波形特征由实际数据分析得到。

### 2.3 channels/{channel_id}.parquet

每个通道一个文件，仅含以下两列。不要保存额外的 DataFrame 索引。

| 列 | 类型 | 可空 | 含义 |
|---|---|---|---|
| `timestamp` | int64 | 否 | UTC Unix 纳秒时间戳，同一通道严格递增 |
| `value` | 该通道的 data_type | 是 | 原始遥测值，缺失用 Parquet null |

支持的存储类型为 `float32`、`float64`、`int32`、`int64`、`uint32`、`uint64`、`boolean`。保留原始类型和符号位。下表描述典型搭配。

| semantic_type | 语义 | 常用存储类型 | 示例 |
|---|---|---|---|
| continuous | 连续量 | float32 / float64 | 角速度、电压 |
| discrete | 离散数值量 | int32 / int64 | 档位、设备数量 |
| boolean | 开关量 | boolean | 加热器开关 |
| categorical | 枚举量 | int32 | 工作模式 |
| counter | 计数量 | uint32 / uint64 | 复位累计次数 |
| bitmask | 状态字 | uint32 / uint64 | 故障标志位 |
| unknown | 语义未知 | 保留支持的原始类型 | 匿名通道 |

**gyro.x.parquet** 每秒一条记录。

| timestamp | value |
|---:|---:|
| 1704067200000000000 | 0.12 |
| 1704067201000000000 | 0.13 |
| 1704067202000000000 | 0.87 |
| 1704067203000000000 | 0.92 |
| 1704067204000000000 | 0.14 |
| 1704067205000000000 | null |

**mode.parquet** 仅在初始状态和模式切换时记录。

| timestamp | value |
|---:|---:|
| 1704067200000000000 | 1 |
| 1704067203000000000 | 2 |
| 1704067204000000000 | 1 |

保留不规则采样和通道间的时间差。缺值记录与该时刻没有采样记录含义不同。不要用 0、-1 或 9999 代替缺值。导入时不插值、不对齐、不重采样、不归一化。算法需要的预处理在实验中记录。

### 2.4 labels.parquet

每行描述一次事件在一个通道上的一个影响区间。通过 `event_id` 查事件属性，通过 `channel_id` 查原始波形。

| 列 | 类型 | 可空 | 规则 |
|---|---|---|---|
| `event_id` | string | 否 | 非空，在本版本的事件数组中有且仅有一个对应对象 |
| `channel_id` | string | 条件允许 | 普通事件指定通道。仅全局通信中断等明确的全局事件可用 null |
| `start_time` | int64 | 否 | 影响开始时间，UTC Unix 纳秒 |
| `end_time` | int64 | 否 | 影响结束时间，UTC Unix 纳秒，含该时刻 |

| event_id | channel_id | start_time | end_time |
|---|---|---:|---:|
| E001 | gyro.x | 1704067202000000000 | 1704067203000000000 |
| E001 | mode | 1704067203000000000 | 1704067203000000000 |

- 标注使用**闭区间** `[start_time, end_time]`，开始不得晚于结束。两者相等表示点事件。示例中角速度受影响两点，工作模式受影响一点，合计一次故障。
- 同一次物理故障跨通道共用事件编号，各通道时间可以不同。同类故障再次发生使用新编号。仅凭时间重叠不合并事件。
- 同一事件在同一通道可有多个不连续区间。拒绝完全重复的行，同一事件同一通道的重叠区间应提示并按并集统计。不同事件允许重叠，按事件分别统计，按时长取并集。
- 事件不应超出数据集时间范围。区间内没有有效采样时保留标注并提示不可评价，不能直接判为漏报。

### 2.5 anomaly_types.json

顶层 `events` 数组每个事件仅登记一次。示例的两行时间标注共用一个事件对象。

```json
{
  "events": [
    {
      "event_id": "E001",
      "category": "anomaly",
      "fault_type": "attitude_control_fault",
      "description": "姿态控制故障，角速度异常后进入安全模式。"
    }
  ]
}
```

| 字段 | 类型 | 必填 | 含义 |
|---|---|---|---|
| `event_id` | string | 是 | 版本内唯一，关联 labels.parquet 的一行或多行 |
| `category` | string | 是 | 事件评价类别，见下表 |
| `fault_type` | string | 否 | 数据提供方已知的故障类型，可沿用原始分类编码 |
| `description` | string | 否 | 已知事件背景或故障说明 |

| category | 含义 | 默认评价方式 |
|---|---|---|
| `anomaly` | 真实异常 | 在可评价范围内判断命中与漏报 |
| `rare_event` | 稀有的非故障事件 | 单独统计，不计普通误报 |
| `communication_gap` | 通信中断 | 排除对应不可观测区间 |
| `normal` | 已确认正常 | 部分标注时提供明确的误报评价范围 |

缺少故障原因时仅填写两个必填字段即可。无需提前标注波形形态、方向和幅度。评估时先排除不可观测数据，显式正常与异常冲突应提示修正。稀有事件与已确认异常重叠时保留异常评价。部分标注中未知时段由完整性和区间共同判定，无需另设事件类别。

## 3. 公共平台访问接口

以下是拟新增的 v1 接口，统一返回 UTF-8 JSON，文件下载除外。路径中的 `{D}` 代表 `/api/datasets/{dataset_id}/versions/{version}`。数据集是全局资源，实验用不可变引用绑定数据，工作台和反馈智能体仍走实验作用域。所有读写先检查调用者对相应资源的权限。

### 3.1 注册与查询

| 方法 | 路径 | 输入和返回 |
|---|---|---|
| POST | `/api/datasets` | 提交平台暂存目录 ID，启动异步校验。202 返回 `import_id, status` |
| GET | `/api/dataset-imports/{import_id}` | 返回 `status, errors`。成功时附 `dataset_id, version, dataset_digest` |
| GET | `/api/datasets` | 分页列出已就绪版本，按数据集 ID 和版本字符串排序，返回基本信息和通道数 |
| GET | `{D}` | 返回 `metadata, dataset_digest, channel_count, has_labels`。has_labels 由标注文件是否成对存在决定 |
| GET | `{D}/channels` | 分页返回通道描述及 `rows, start_ns, end_ns` |
| GET | `{D}/segments` | 按单通道及时间范围分页返回平台生成的逻辑读取区间，不暴露文件系统路径 |
| GET | `{D}/samples` | 单通道范围预览，原始点按时间升序，以 JSON 返回 |
| GET | `{D}/annotations` | 评估和反馈服务读取相交事件，保留原始边界，另给出裁剪范围 |
| POST | `{D}/read-plans` | 平台调度器生成批量读取计划，返回文件授权、范围和缓存标识 |
| GET | `/api/dataset-read-plans/{plan_id}/parts/{part_id}` | 受权服务获取单个 Parquet 数据块，支持字节范围续传 |

**注册请求示例**

```http
POST /api/datasets
Content-Type: application/json

{"staging_id":"upload-001"}
```

第一版由运维或上传服务将数据放到平台受控暂存区，`staging_id` 由平台映射到目录。客户端不能提交任意服务器路径。上传和解压流程独立于格式规范，ZIP 不作为读取格式。

导入任务遵循 `queued → validating → ready / failed`。仅在文件校验、索引和目录登记全部成功后对外可见。首次导入由平台分配内部 ID，后续版本由导入流程关联已有数据集。平台根据相对路径及各文件内容计算版本摘要，建立通道和时间索引，不改写原目录。已存在同一 ID 和版本且摘要一致时返回已有登记，内容冲突时报 `VERSION_CONFLICT`，禁止覆盖。异步阶段发现的冲突记录在导入任务的 errors 中。实验引用中的版本不可原地更换。

### 3.2 时间查询与分页

**文件与接口的时间边界不同。** 文件中的采样范围和事件两端均包含。为方便连续分页，接口查询沿用 `[start_ns, end_ns)`，含起点、不含终点。时间参数和 JSON 时间字段使用纳秒整数字符串，服务端按整数比较。读取全量时，查询上界为 metadata.end_time 加 1 纳秒，用足够宽的整数处理。示例全量上界为 `1704067205000000001`。

- 样本满足 `start_ns <= timestamp < end_ns`。相邻查询可以共用边界，不重复读取。
- 事件相交条件为 `start_time < end_ns 且 end_time >= start_ns`。按通道查询同时返回适用的全局事件。
- 返回的原始和裁剪事件仍用闭区间。裁剪起点取 `max(start_time, start_ns)`，终点取 `min(end_time, end_ns - 1)`。直接在时间戳数组上取闭区间时，左端取第一个不小于起点的位置，右端取第一个大于终点的位置。
- 预览中 int64、uint64 的 value 用十进制字符串避免精度损失，其余类型保留 JSON 数字、布尔值或 null。批量读取保留原始 Parquet 类型。

`segments`、`samples`、`annotations` 必填 `channel_id, start_ns, end_ns`，起点必须小于上界，所含时间必须位于数据集声明范围内。无匹配记录返回 200 和空数组。所有分页接口统一使用 `after` 和 `limit`。首次省略 after，默认每页 100 条，最大 1000 条。游标由服务端生成，只能在原查询条件下续读，不允许复用到其他版本。结果中 `has_more=false` 时 `next_cursor=null`。

```http
GET /api/datasets/demo-sat/versions/1.0.0/samples?channel_id=gyro.x&start_ns=1704067202000000000&end_ns=1704067204000000000&limit=100
```

```json
{
  "records": [
    {"timestamp":"1704067202000000000","value":0.87},
    {"timestamp":"1704067203000000000","value":0.92}
  ],
  "has_more":false,
  "next_cursor":null
}
```

事件查询以区间相交为准，不能只按开始时间筛选。下例查询 gyro.x 的第 3 秒至第 5 秒（不含第 5 秒），返回第 2 秒开始的事件。服务端同时返回该通道同一事件的全部生效区间是否位于本次查询范围内。

```json
{
  "has_labels":true,
  "labels_complete":true,
  "records":[
    {
      "event_id":"E001",
      "channel_id":"gyro.x",
      "category":"anomaly",
      "fault_type":"attitude_control_fault",
      "description":"姿态控制故障，角速度异常后进入安全模式。",
      "start_time":"1704067202000000000",
      "end_time":"1704067203000000000",
      "clip_start_time":"1704067203000000000",
      "clip_end_time":"1704067203000000000",
      "fully_in_range":false
    }
  ],
  "has_more":false,
  "next_cursor":null
}
```

`fully_in_range` 只描述查询边界。评估器还须检查运行状态、缺值和采样有效性。无标注时返回 `has_labels=false` 和空列表，调用方不得据此判为零漏报。

### 3.3 批量读取计划

大任务不逐点请求 samples。调度器从已绑定的实验和轮次生成以下请求。示例读取第 1 秒至第 5 秒，不含第 5 秒。

```http
POST /api/datasets/demo-sat/versions/1.0.0/read-plans
Content-Type: application/json
```

```json
{
  "project_id":"project-01",
  "run_id":"run-01",
  "channels":["gyro.x"],
  "start_ns":"1704067201000000000",
  "end_ns":"1704067205000000000",
  "split":null,
  "context_start_ns":"1704067201000000000"
}
```

- `channels` 为非空、无重复的通道 ID 数组。所有通道都必须存在并属于该轮授权范围。多变量算法应一次声明所有依赖通道。
- `split` 选填 train、validation、test 或 null。指定集合时请求范围必须完整落在其中一个区间。null 表示探索任务，不能绕过已划定的测试集隔离。跨集合查询只允许有权限的人工预览。
- `context_start_ns` 默认等于 start_ns。需要预热时可以更早，但不能越过授权范围或跨集合读取。预热区间只用于初始化，不计入评分指标。禁止为检测当前点读取未来点。
- 平台从轮次取得设备、算法和配置版本，校验数据集版本及任务状态，防止通过修改请求引用其他实验。至少一个所选通道没有输入记录时返回 `NO_DATA` 并列明通道，避免静默少算。

**201 返回示例**　下列两块均从同一个 gyro.x.parquet 按任务范围生成。长度和摘要同样是占位示意。

```json
{
  "plan_id":"plan-01",
  "run_id":"run-01",
  "dataset_id":"demo-sat",
  "version":"1.0.0",
  "dataset_digest":"<已登记的版本摘要>",
  "expires_at":"2030-01-01T00:00:00Z",
  "parts":[
    {
      "part_id":"p1",
      "channel_id":"gyro.x",
      "start_ns":"1704067201000000000",
      "end_ns":"1704067203000000000",
      "rows":2,
      "size_bytes":1100,
      "sha256":"<裁剪后的第一块摘要>"
    },
    {
      "part_id":"p2",
      "channel_id":"gyro.x",
      "start_ns":"1704067203000000000",
      "end_ns":"1704067205000000000",
      "rows":2,
      "size_bytes":1100,
      "sha256":"<裁剪后的第二块摘要>"
    }
  ]
}
```

计划按通道、时间升序列出传输块。整个通道文件位于授权范围内可以复用原文件。部分相交时，平台须先裁剪并重新编码为相同结构的 Parquet，再计算实际传输字节的长度和摘要。禁止下发未授权时段、标注、划分明细或服务器本地路径。不得把样本时间范围直接当作 Parquet 文件的字节范围。

文件接口成功返回 200，全量响应类型为 `application/vnd.apache.parquet`。支持单个 `Range: bytes=起点-终点` 请求，成功返回 206 和 Content-Range，字节终点包含在内。ETag 对应实际传输块摘要。续传必须确认 ETag 一致，完整校验通过后才发布到本地缓存。计划过期或任务取消后停止读取，重新生成计划时重新检查权限。

### 3.4 失败响应

同步请求失败使用 HTTP 状态码及以下结构。导入任务的 errors 数组使用同一错误对象，文件和行号在可定位时返回，行号从 1 开始。

```json
{
  "error": {
    "code":"DUPLICATE_TIMESTAMP",
    "message":"同一通道存在重复采样时间",
    "channel_id":"gyro.x",
    "file":"channels/gyro.x.parquet",
    "row":2
  }
}
```

| 状态 | 错误码示例 | 调用方处理 |
|---|---|---|
| 400 / 422 | `INVALID_RANGE`、`INVALID_SCHEMA`、`INVALID_CURSOR`、`NO_DATA` | 修正输入或重新选择范围 |
| 403 | `ACCESS_DENIED`、`SPLIT_VIOLATION` | 拒绝跨实验、越权或跨数据集划分访问 |
| 404 | `DATASET_NOT_FOUND`、`CHANNEL_NOT_FOUND` | 核对数据集版本及通道 |
| 409 | `VERSION_CONFLICT`、`DATASET_NOT_READY` | 更换版本或等待导入完成 |
| 410 / 416 | `PLAN_EXPIRED`、`INVALID_BYTE_RANGE` | 重建计划或重新获取文件长度 |
| 500 / 503 | `CHECKSUM_MISMATCH`、`STORAGE_UNAVAILABLE` | 停止消费损坏的数据，校验来源后有限重试 |

## 4. 平台与远程检测服务器如何交换数据

平台持有数据集和标注。检测设备只见任务所需的遥测与算法配置。平台主动建立到检测服务的 WebSocket 连接，检测服务无需反向连接平台或另开 HTTP 监听端口。第 3 节的文件读取接口供平台内部或有权限的读取服务使用。

| 顺序 | 方向 | 数据与动作 |
|---|---|---|
| 1 | 平台 → 设备 | 先确认支持离线批处理，再发送任务 ID、轮次 ID、算法与配置版本、时间范围、通道信息及传输块清单 |
| 2 | 设备 → 平台 | 按内容摘要检查缓存，返回缺少的 part_id 和已确认的字节偏移 |
| 3 | 平台 → 设备 | 仅发送缺失块。每段传输关联任务、块 ID、字节偏移和长度，文件内容走二进制帧 |
| 4 | 设备 → 平台 | 确认连续接收位置，完整块校验通过后可用。失败的临时文件不能参与检测 |
| 5 | 设备本地 | 同通道按时间顺序分批读取。跨传输块保持窗口和告警状态，跨轮次重新初始化。多通道按任务配置对齐 |
| 6 | 设备 → 平台 | 批量返回检测结果和完成状态。平台校验结果与轮次、通道及输入时间范围一致后再评估 |

现有 [在线 WebSocket 协议](websocket.md) 未定义以上离线消息。此表规定数据边界和交互顺序，具体消息编码、流量控制、取消和重试由后续传输协议定义。未声明批处理能力的设备不能接收离线任务。

### 4.1 算法侧读取约定

平台和设备端实现可不同，但对算法暴露相同的读取语义。以下为 Python 伪代码，参数均为已经过授权的任务内容。

```python
for channel_id in task.channels:
    state = detector.initialize(channel_id, task.config)
    for batch in reader.iter_batches(
        plan_id=task.plan_id,
        channel_id=channel_id,
        start_ns=task.context_start_ns,
        end_ns=task.end_ns,
        batch_rows=65536,
    ):
        # batch 按时间升序，包含 timestamp、value
        state, outputs = detector.process_batch(state, batch)
        writer.write(outputs, evaluate_from_ns=task.start_ns)
    writer.finish(channel_id, state, task.end_ns)
```

该示例适用于独立通道。联合算法由同一任务读取多个通道，显式声明对齐策略、容差、缺失值策略和预热范围。读取器不得按行号强行配对不同采样率的通道。无论批次大小如何，读到的原始点顺序与集合必须一致。

### 4.2 缓存与复用

- **遥测块缓存**按实际文件 SHA-256 识别，保存版本摘要、通道、区间和来源通道文件。只复用当前任务已授权的块。内容相同的文件无需重传，每次实验仍单独记录。
- **评分缓存**至少绑定输入版本摘要、全部依赖通道与时间范围、预热上下文或初始状态、预处理、算法实现版本、模型版本、评分参数和随机种子。任一依赖变化即失效。无法证明规则与评分互相独立时，重新计算。
- **告警回放**只有在评分不受阈值或后处理影响时才可直接复用评分。修改评分窗口、训练模型或输入对齐策略时需重新评分。
- **结果归属**缓存只减少计算和传输。每次执行仍生成独立 run_id，记录所用缓存、数据来源和配置快照。结果不得写回数据集目录。

## 5. 与现有评估、反馈接口的衔接

现有 [公共平台数据接口](data-api.md) 使用实验作用域 `/projects/{project_id}/api/`。离线模式建议通过同一作用域提供结果查询，底层可以读取文件索引，无需将数百万个采样点逐条插入 SQLite。

| 对象 | 离线模式最少需要保留的信息 |
|---|---|
| 实验与轮次 | `mode=offline`、dataset_id、version、dataset_digest、run_id、时间范围、预热范围、split、配置版本、通道映射和预处理版本 |
| telemetry | 原始 channel_id、timestamp、value。按需生成当前轮次的 session_id 和 seq |
| ground-truth | 事件 ID、原始与裁剪区间、标注覆盖状态。按第 2.1 节区分确认正常与未知区间 |
| detector-status | 运行、预热、中断、错误状态及有效性。不能从没有告警推断服务正常 |
| scores | 时间、通道、ready 和可空评分。跳步或未评分不能写成零 |
| alerts | 通道、告警起止时间、跨块状态和窗口末尾是否仍处于告警中 |
| metrics / feedback | 评估口径、可评价时间、参与事件、排除原因、诊断及候选策略对应的原始轮次 |

**实验划分**　split 属于实验配置。由实验指定训练、验证、测试范围，集合互不重叠，同一事件不拆到不同集合。独立测试结果不进入反馈优化、阈值选择或提示词。未划分时仅用于探索性检测。

**时间转换**　关联原始点使用 `(dataset_id, version, channel_id, timestamp)`。映射到实验流时使用 `(run_id, session_id, seq)`，保存可逆映射。已有在线接口的 t_s 使用 Unix 秒，不能用浮点秒代替离线精确主键。算法若需要相对秒数，先做整数减法再除以 10⁹。

**缺测处理**　规则采样通道可按声明频率检查缺口。缺失时长不能计为正常观测。不规则采样通道若未定义时间权重或最大保持时间，只报告点数和可确定的事件指标，不能直接用点数除以假定采样率。需要规则网格的算法或评估器，必须先选择并记录适配策略，否则明确返回不支持。

**长序列评估**　当前在线评估模型有窗口和单轮时长限制，详见 [evaluation/models.py](../backend/evaluation/models.py)。离线适配需要处理跨窗口事件、未解除告警和分段指标汇总。不能将各窗口的召回率简单平均，也不能把跨边界的一个故障当作多个故障。

**反馈累计**　沿用按配置版本和通道逐轮累计的行为。相同区间被多次执行时，执行记录逐次保留。若报告实际覆盖范围，另按数据集版本、通道取时间区间并集，事件按原始事件 ID 统计。不得把重跑次数当作独立实验场景数。不同集合的评价结果分开保存。

## 6. 首版验收用例

以下以第 2 节的样例起点为第 0 秒，默认算法全程运行。查询范围用相对秒表示。

| 用例 | 操作 | 预期 |
|---|---|---|
| 批量读取 | 读取 gyro.x 的 [1, 5) | 返回第 1、2、3、4 秒，共 4 点 |
| 跨块连续性 | 分别读取 [1, 3) 和 [3, 5) | 第 3 秒仅进入第二块，拼接后无漏点或重复 |
| 多通道事件 | 查询完整 E001 | gyro.x 两点，mode 一点，事件级只计一次 |
| 点异常 | 查询 mode 的 [3, 4) 和 [2, 3) | 前者命中第 3 秒的点事件，后者不命中 |
| 故障截断 | 查询 gyro.x 的 [3, 5) | 保留 E001 原始边界，裁剪后仅第 3 秒，标为不完整 |
| 末尾缺值 | 读取至数据集最后一条记录 | 第 5 秒 value 为 null，保留时间，不计为正常观测 |
| 部分标注 | labels_complete 改为 false，只有 E001 | 未标注区间未知，无确认正常时间，误报率不可评价 |
| 无标注 | 同时移除两个标注文件和完整性字段 | 允许检测，不报告真实漏报率和误报率 |
| 完整且无事件 | 标注表为空、事件数组为空、完整性为 true | 有效观测按正常评价，无真实异常时召回率不可评价 |
| 标注关联 | 缺一个标注文件、事件编号无定义或数组中编号重复 | 拒绝导入并定位问题 |
| 类型校验 | 将 mode 的 data_type 改为 boolean，文件仍为 int32 | 报告声明类型与实际类型不一致 |
| 数据错误 | 第二条采样时间改成第一条时间 | 注册失败，返回文件、通道和行号 |
| 不可变版本 | 用不同内容重新注册同 ID 和版本 | 拒绝覆盖，旧实验仍可追溯 |
| 缓存命中 | 同一任务输入再次执行 | 已校验的授权块无需重传，产生新的轮次记录 |
| 状态连续 | 同一输入分别按 1、2、6 行分批运行 | 确定性算法在相同初始化下评分和告警一致 |
| 数据隔离 | 设备尝试读取标签或授权范围以外的数据 | 拒绝访问 |

## 7. 实施顺序

1. 先实现标准目录校验器、版本登记、通道和时间范围读取，以第 6 节作为联调基准。
2. 再接入离线实验绑定、读取计划、WebSocket 文件传输与检测端缓存。
3. 最后接入批量结果、ESA 分段评估及反馈智能体。先验证一个确定性算法的批量与逐点结果一致，再扩大数据规模。
