# AI Game Art

把美术方向、参考图、资产生成、独立评审和引擎交付放在同一个可追溯的项目中。

**本地优先的 2D 游戏美术工作台。** 提供中文网页界面、CLI 和 MCP。三种入口使用同一套状态与质量门槛，避免多套 Skill 各自维护项目状态。

![AI Game Art 本地工作台，显示程序配方生成的待评审示例素材](docs/assets/studio.png)

## 快速开始

需要 Python 3.11 或更新版本。

~~~bash
git clone https://github.com/siskosun/AI-game-art.git
cd AI-game-art
python -m venv .venv
# macOS / Linux
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -e .
aiga --data ./art-workspace serve
~~~

打开 **http://127.0.0.1:7890**。点击「载入示例」即可建立「林间邮局」项目并生成真实的本地道具图片。

示例是明确标注的程序配方插画，无需 API 密钥、不会产生模型调用费用，也不代表 AI 模型的画质。示例初始资产均待评审，系统不伪造美术负责人批准。

也可以完全使用命令行：

~~~bash
aiga --data ./art-workspace demo
aiga --data ./art-workspace projects
aiga --data ./art-workspace providers
~~~

项目数据保存在指定目录内，包括 SQLite、原图、处理后图片、生成记录、审核和导出。关闭应用再打开不会丢失。不要把该目录提交到公开代码仓库。

## 已实现的流程

1. **定义方向**：发布带有调色板、分层规则、参考图及角色标签的风格版本。项目、类别、系列、实体规则按资产解析。
2. **规划资产**：定义尺寸、透明度、像素风、锚点、提示词、规范样本和依赖。已有任务固定使用原版本；迁移需明确执行。
3. **生成或导入**：程序配方、外部工具导入、OpenAI Images、ComfyUI。参考图按实际字节传入支持它的模型接口，不以文字路径代替。
4. **技术检查**：保留原图，确定性适配画布，检查尺寸、透明度、空图、可配置的色数等。检查结果与视觉判断分别保存。
5. **视觉评审**：批准或返修，记录理由；Agent 不得用同一声明身份做自己的独立评审。多候选盲评隐藏生成者信息，冻结图片和规则指纹。
6. **交付**：仅导出已批准且依赖未过期的资产。提供 Godot 工程、Phaser 图集、通用素材包、离线预览和来源清单。
7. **验证和追溯**：校验文件内容，运行可用的真实引擎检查。原图、处理参数、规则版本、依赖、成本口径和评审记录保留。

### 三类结果不混淆

| 结果 | 含义 | 不代表 |
|---|---|---|
| 技术检查通过 | 图片满足本次声明的文件与画布要求 | 美术风格优秀、角色身份正确 |
| 视觉批准 | 某位声明的评审者提交了批准及理由 | 系统认证了真人身份 |
| 引擎验证通过 | 对应引擎检查实际执行并通过 | 所有设备适配、完整游戏体验或商业可用性 |

## 生成后端

| 后端 | 配置 | 作用 |
|---|---|---|
| 程序配方 | 无 | 可复现的透明道具插画和流程演示 |
| 外部导入 | 无 | 使用宿主 Agent、画师或其他工具生成，再上传真实输出 |
| OpenAI Images | OPENAI_API_KEY、OPENAI_IMAGE_MODEL | 文生图和参考图编辑；需明确预算 |
| ComfyUI | AIGA_COMFYUI_URL、AIGA_COMFYUI_WORKFLOW | 运行配置好的 API 工作流，上传参考图并查询队列 |

模型名称由操作者明确配置，避免默认型号过时或擅自选择昂贵型号。密钥只从服务进程环境读取。详细配置、工作流占位符和能力限制见 [生成后端](docs/providers.md)。

~~~bash
# 使用你的当前可用模型名称，不要照抄占位文字
export OPENAI_API_KEY='your-key'
export OPENAI_IMAGE_MODEL='your-available-image-model'
aiga --data ./art-workspace serve
~~~

应用不执行模型训练、不管理 GPU 集群，也不内置商业供应商账户。其他模型可以通过「外部导入」立即使用，或实现同一适配器接口接入。

## 成本、并发与失败恢复

- 发起调用前，数据库事务先预留声明的预计费用。超过项目预算则不提交。
- 幂等键防止同一请求重复创建；同一个资产同一时刻最多有一个活动生成任务。
- SQLite 事务和工作租约保证多个工作进程不会同时认领同一任务。
- 请求超时、进程退出或响应不确定时保留未知状态，**不会自动重投付费请求**。有任务 ID 时查询原任务；也可导入已找到的结果，或调查后登记失败。
- 没有供应商实际费用时，保留估算口径。预算统计不是供应商账单。
- 程序配方也不能静默忽略图片参考；需要继承规范样本的资产应使用支持参考图的后端。

单独运行后台工作进程：

~~~bash
aiga --data ./art-workspace worker
aiga --data ./art-workspace worker --once
~~~

网页服务已经内置一个工作进程，一般不需要额外启动。

## CLI 与自动化

所有 JSON 参数从文件读取，避免在 Shell 中转义长提示词。

~~~bash
aiga --data ./art-workspace project-create --file examples/project.json
aiga --data ./art-workspace style-publish PROJECT_ID --file examples/style.json
aiga --data ./art-workspace asset-add PROJECT_ID --file examples/asset.json
aiga --data ./art-workspace generate ASSET_ID --file examples/generate.json --run
aiga --data ./art-workspace asset ASSET_ID
aiga --data ./art-workspace brief ASSET_ID
aiga --data ./art-workspace review ATTEMPT_ID --file examples/review.json
aiga --data ./art-workspace export PROJECT_ID --target godot --validate --zip
~~~

PROJECT_ID、ASSET_ID、ATTEMPT_ID 替换为上一条命令实际返回的 ID。不要在未看图的情况下直接运行示例批准请求。完整参数运行 aiga --help。

HTTP 文档在运行服务后的 /docs。变更请求须带 X-AIGA-Request: 1。接口均调用同一领域服务。

## 接入 Agent / MCP

以本地 stdio MCP 服务接入支持 MCP 的宿主：

~~~json
{
  "mcpServers": {
    "ai-game-art": {
      "command": "/absolute/path/to/.venv/bin/aiga",
      "args": ["--data", "/absolute/path/to/art-workspace", "mcp"]
    }
  }
}
~~~

Windows 将 command 改为虚拟环境的 Scripts/aiga.exe。宿主负责环境变量配置。

[Agent 使用入口](skills/ai-game-art/SKILL.md) 是本仓库的配套规范，支持渐进读取；不会自动安装到个人 Skill 目录。工具既能返回结构化任务，也能读取实际图片。进行独立视觉评审时应启用新的评审上下文，只传入冻结规范、图片和评审标准。

## 引擎与动画

- Godot：真实 PNG、图集、资源和可运行场景；安装 Godot 后，可执行隔离副本中的无头导入与启动检查。
- Phaser：标准图集 JSON 和动画元数据，可供现有 Phaser 项目加载；离线预览可直接打开。
- Generic：原生分辨率 PNG、联系表、离线预览、元数据和来源清单。
- 规则网格动画：在资产 spec.animation 中定义 columns、rows、fps、name、loop；帧从实际图像切分，不通过随机图片拼出虚假连贯动作。

详细格式和验证边界见 [引擎交付](docs/engines.md)。

## 盲评与验证效果

多候选比较随机排序并只显示中性字母标签。评审需对所有候选分别给出一致性、可读性和身份保持评分与理由。完成后才揭示映射。已登记的留出主题不能在同一项目中重复冒充新主题。

它是组织评审和保留证据的工具，不会把同一模型的自评包装成独立人类结论，也没有未经校准的“8.5 分即最好”门槛。如何对照原始工作流、组合工具与商业方案，见 [评测方法](docs/benchmark.md)。

~~~bash
aiga benchmark trials.jsonl
~~~

汇总保留失败任务、缺失费用和未执行的引擎验收；同模型比较与不同模型的端到端产品比较分别统计。

## 备份与恢复

~~~bash
aiga --data ./art-workspace backup ./art-backup.zip
aiga --data ./restored-workspace restore ./art-backup.zip
~~~

备份使用一致的 SQLite 快照，包含原图和生成证据，所有条目都带校验值。恢复只允许空目录。导出包是派生物，恢复后可重建；原有导出记录保留为历史。正在执行或等待执行的任务恢复为待确认，避免重复调用旧任务。

## 运行边界

默认只监听 127.0.0.1。跨机器访问须配置强随机 AIGA_TOKEN，并自行使用 HTTPS 反向代理；网页中的令牌只保存在当前页面内存。没有多用户登录、团队权限分级或真人身份认证，本版本定位为单个可信操作者/Agent 的工作台。它不适合直接暴露在公共互联网。

上传只接受受限尺寸的 PNG/JPEG/WebP；不执行上传的脚本、SVG 或 ComfyUI 自定义节点安装。ComfyUI 工作流来自操作者本机配置，请仅使用可信工作流。远程调用只访问明确配置的服务。

## 开发与验证

~~~bash
python -m unittest discover -s tests -v
python -m compileall -q src
~~~

架构与状态约束见 [架构](docs/architecture.md)。验证记录见 [发布验证](docs/verification.md)。尚未配置密钥的商业模型，只能报告契约测试，不能报告真实付费调用成功。不能据此声称本工具的审美质量已经超过其他工具。

本仓库以统一状态和可测试执行层重新实现。研究来源及许可处理见 [设计来源](docs/design-sources.md)。未复制未明确授权项目的代码或 Skill 正文。

MIT License.
