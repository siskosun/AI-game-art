# 生成来源与参考图

AI Game Art 将每次生成保存为独立尝试。先冻结风格、提示词、参考图内容哈希和预算，再调用来源。来源负责取得真实图片；主流程归档原图、确定性缩放、技术检查和视觉评审。生成成功不等于通过评审。

## 已实现的四种来源

| 来源 | 实际行为 | 无密钥能否使用 | 参考图 |
|---|---|---|---|
| `procedural` | Pillow 执行原创固定图标配方，输出透明 PNG | 能 | 不支持，传入即明确拒绝 |
| `external` | 写出生成简报和参考图片包，等待外部工具出图并上传 | 能 | 复制每张真实参考图并保留角色、哈希 |
| `openai` | 调用 Images API；有参考图时切换到图片编辑端点 | 不能 | 所有图片以 `image[]` 文件字段真实上传，角色写入提示词 |
| `comfyui` | 上传图片、绑定可信工作流、提交一次、按任务 ID 查询历史和队列 | 自建服务通常无需 API 密钥 | 必须在工作流中逐张绑定，并与输出计算链相连 |

“已配置”仅表示必要配置存在，不能证明服务器可达、账户有额度或模型已安装。密钥不进入项目数据库、导出包和网页响应。当前适配器不自动下载模型、不训练 LoRA，也不宣称任何模型是最优模型。

## 程序化示例

`recipe` 支持 `potion`、`gem`、`coin`、`shield`、`star`、`lantern`、`envelope`、`leaf`、`mushroom`、`chest`、`key`。这些是有限的代码绘图配方，适合测试工作流、简单 UI 图标和确定性复现。自由文本提示词会被保存，但不会由 AI 理解或执行。

可设置 `palette`（十六进制 RGB 列表）、`pixel_art`、`transparent`，以及显式种子。相同版本配方和输入产生相同 PNG 字节。技术检查、视觉批准仍需分别完成。配方不会读取或忽略给定的参考图；需要参考图约束时请选择其他来源。

## 外部工具桥接

选择 `external` 后，尝试进入 `awaiting_input`。尝试工作目录包含 `generation-brief.json` 和按内容哈希命名的参考图片。使用宿主 Agent 的图片工具、已有商业平台或人工绘图工具执行简报。生成后上传到**同一个尝试**，以保留风格版本、提示词和参考图关系。

外部出图的模型、成本、种子只有在真实可知时填写。上传动作不会自动证明参考图被外部模型使用，也不会自动产生视觉批准记录。

## OpenAI Images

在启动服务的环境中设置：

```bash
export OPENAI_API_KEY='由你的密钥管理方式提供'
export OPENAI_IMAGE_MODEL='账户当前可用的图片模型名'
```

请求可用 `model` 覆盖默认图片模型。适配器要求明确选择模型，不使用容易过期的隐式默认型号。`OPENAI_BASE_URL` 可改为兼容服务的 HTTPS `/v1` 基础地址；只有 loopback 地址允许 HTTP。兼容服务仍须满足此处的 Images 请求和 base64 响应契约。不要在地址中放用户名、密码、查询密钥。

每次请求只生成一张图片，固定 PNG 输出。支持的选项：

| 选项 | 值与行为 |
|---|---|
| `size` | `1024x1024`、`1536x1024`、`1024x1536` 或 `auto`；未填按资产长宽比选择标准尺寸 |
| `quality` | `auto`、`low`、`medium`、`high`、`xhigh`、`max`；具体型号未支持的值会由 API 拒绝 |
| `background` | `transparent`、`opaque`、`auto`；未填按资产透明要求决定 |
| `input_fidelity` | 仅对已明确支持此参数的 `gpt-image-1.5`，及低档的 `gpt-image-1-mini` 开放；新型号省略 |

目标资产的 `width`、`height` 与模型原生尺寸分开保存。主流程保留模型原图，再缩放到资产画布。透明背景仍要检查真实 alpha；接口参数不能保证结果符合美术规范。

编辑请求最多支持 16 张参考图，单图最多 20 MiB，总计最多 40 MiB，这是本工具的边界。角色顺序与上传顺序一致。此版本支持参考图编辑；不包含局部蒙版 UI、视频生成、SVG/GIF 模型输出或训练接口。图片必须通过 PNG/JPEG/WebP 解码验证。

Images 接口没有此工具可用的可复现 seed 参数；传入 seed 会明确报错。使用量只记录 API 返回的 token 字段，`actual_cost` 保持未知，不能据此推算账单。声明的预算估计由主流程单独管理。

## ComfyUI

先独立启动可信 ComfyUI 服务并安装你选用的模型，然后设置：

```bash
export AIGA_COMFYUI_URL='http://127.0.0.1:8188'
export AIGA_COMFYUI_WORKFLOW='/absolute/path/to/workflow.json'
```

工作流必须是 **API 格式**，每个节点含 `class_type` 和 `inputs`；画布编辑器格式不能直接提交。只有服务端环境变量选择工作流文件，普通任务不能上传任意工作流或替换服务地址。

包内提供两个基于内置节点的起点：

- `src/gameart/providers/workflows/sd15-text.json`：使用已安装 SD 1.5 checkpoint 的文生图。
- `src/gameart/providers/workflows/sd15-reference.json`：一张参考图经缩放、VAE 编码后执行 img2img。它继承参考画面的布局和像素条件，不是身份训练或 IP-Adapter 风格模型。

这两个模板需要将请求 `model` 设为 ComfyUI `checkpoints` 中实际存在的完整文件名。原生尺寸、采样参数应按模型调整。模板不附带 checkpoint；测试验证了请求契约，没有宣称在任何未知 GPU 或 checkpoint 上运行成功。

安装后的模板目录可用以下方式定位：

```python
from importlib.resources import files
print(files("gameart.providers").joinpath("workflows/sd15-text.json"))
```

### 工作流绑定

占位符必须占据一个完整的 JSON 输入值。数值替换后仍为数值；不能把占位符拼进一句文字中。

| 占位符 | 绑定值 |
|---|---|
| `__PROMPT__` | 本次冻结的完整提示词 |
| `__NEGATIVE_PROMPT__` | 负面提示词；请求非空时工作流必须绑定 |
| `__WIDTH__`、`__HEIGHT__` | 目标画布尺寸，必须绑定 |
| `__MODEL__` | 请求中的 checkpoint/模型名；模板使用此标记时必填 |
| `__SEED__` | 显式种子，或从本次尝试 ID 确定性推导的种子 |
| `__REF_0__`、`__REF_1__`… | `/upload/image` 实际返回的输入图路径，按参考图顺序对应 |

每张参考图都必须有占位符。工作流须只有一个常规 `SaveImage`/`PreviewImage` 输出节点，或通过 `options.output_node` 指定输出节点；适配器检查参考图节点确实连接到该输出的依赖链。多输出任务应明确给出 `output_node` 和 `output_index`，索引默认 0。一个尝试归档一张指定输出；动画可按帧建立任务或先导入已有帧图集。

角色如何转换为控制网、风格适配器、姿态或图生图约束取决于你配置的工作流。工具不会把“上传了参考图”描述为“模型保证身份一致”。自定义节点与 checkpoint 由 ComfyUI 管理；只对你信任的工作流运行该后端。

### 提交与恢复

提交使用 `/prompt`，回执的 `prompt_id` 存为任务 ID。后续只读取 `/history/{prompt_id}`、`/queue` 和 `/view`。图片下载固定来自配置的 ComfyUI 服务，不会跟随历史记录中的任意外部 URL。

状态语义：

- `pending`：已取得任务 ID，或任务仍在 ComfyUI 队列中。
- `succeeded`：输出下载完成，验证并归档了真实图片。
- `failed`：明确的本地验证失败、提交前连接失败、工作流拒绝或已确认的执行错误。
- `unknown`：提交后断网/超时、服务端 5xx、回执缺失、任务从队列与历史同时消失、已生成输出暂时取不回来。

`unknown` 不会触发第二次提交。已有任务 ID 时继续查询；无回执时在服务端以尝试的 `client_id` 或 `extra_data.ai_game_art.attempt_id` 对照队列。查明后导入已生成图片或明确记录失败。清空历史会失去自动核对依据。

ComfyUI 通常不返回货币账单，真实成本保持未知。相同种子不构成跨 GPU、节点版本和模型版本的字节级复现保证；请保存原始图片、checkpoint 版本与工作流内容哈希。

## 请求边界与验证证据

所有提交只有一次 HTTP 请求，没有隐式重试。客户端连接超时 10 秒、普通请求超时 180 秒，JSON 响应与图片下载有大小上限。客户端禁止重定向，不把密钥带到重定向目标。图片最多 16,777,216 像素；损坏图片、动画容器、伪装格式和路径穿越描述会被拒绝。

`tests/test_providers.py` 使用 `httpx.MockTransport` 检查真实序列化请求、multipart 参考字节、错误状态分类、无重复提交、队列恢复、大小限制和秘密脱敏。它验证适配器契约，不是付费模型实测或显卡端到端验收。外部生成是否达到目标画风需要真实任务评审。

## 官方接口依据

接口核对日期：2026-11-27。模型名称、权限和服务约束会变化，部署时以官方资料与账户实际回执为准。

- [OpenAI：创建图片](https://developers.openai.com/api/reference/resources/images/methods/generate)
- [OpenAI：编辑图片](https://developers.openai.com/api/reference/resources/images/methods/edit)
- [ComfyUI：服务路由](https://docs.comfy.org/development/comfyui-server/comms_routes)
- [ComfyUI：HTTP 与历史查询示例](https://docs.comfy.org/development/comfyui-server/api-examples)
