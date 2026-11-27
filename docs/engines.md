# 图像处理与引擎交付

系统把文件技术检查、视觉审批和引擎验证分开记录。PNG 通过尺寸与透明度检查，不代表其风格正确；Godot 能导入预览场景，也不代表素材已在你的完整游戏中验收。

## 图像处理

原始生成结果先保留，再生成规范化 PNG。规范化保留完整源画布，按比例缩放并居中补边，不裁切、不拉伸。像素画使用最近邻采样，其他图片使用 Lanczos。要求透明的资产保留透明画布；要求不透明的资产合成到指定 `background`（默认白色），转换记录写入生成来源。不要用这一步修复角色比例、错误构图或错误视角。

应用输入支持单帧 PNG、JPEG、WebP，单文件上限 32 MiB、16 百万像素、单边 8192 像素；生成适配器对单张参考图和输出采用更严格的 20 MiB 边界。GIF 或动画 WebP 不会静默取第一帧，需要先明确整理为帧序列或精灵表。

技术检查覆盖：

- 文件可解码、目标尺寸、非空画面、透明或不透明要求。
- 像素画二值 alpha，避免缩放造成模糊透明边缘。
- 可选 `max_colors` 和 `palette_policy: "exact"`；严格调色板模式要求该风格已经定义非空颜色表。
- 可选 `min_occupancy` / `max_occupancy`，以可见 alpha 像素占整张画布的比例衡量。
- 画布触边、颜色接近度和疑似明暗色底边缘提示。这些是提示，不会自动判定审美失败；颜色接近度仅使用明确标记的有限采样。

`inspect_image` 返回每项检查的严重程度。只有失败的 `error` 项阻止技术通过。反馈中的 `visual_review: "not_performed"` 是固定事实。

## 通用交付包

每次导出写入全新的目录；完整文件生成后才将临时目录改为最终名称。原路径已存在时失败，不覆盖旧交付。生成失败会清理该次临时目录。

| 文件 | 用途 |
| --- | --- |
| `assets/*.png` | 审批对应的原始输出字节，导出前复核 SHA-256 |
| `atlas/atlas.png`、`atlas.json` | 单页图集、未裁切的帧尺寸和锚点 |
| `animations.json` | 可选动画的帧顺序、帧率、循环设置 |
| `contact-sheet.png` | 缩略比较图；不是原生尺寸验收 |
| `preview.html` | 无网络依赖的原生尺寸画布预览，可切换缩放、背景、锚点和动画播放 |
| `manifest.json` | 项目摘要、固定资产规格、来源与评审记录、文件校验清单 |

图集按稳定顺序排布，不旋转、不裁掉透明边，不改变源锚点；默认在四周复制两像素边缘，降低相邻纹理采样串色。单页边长最大 8192 像素，最多 256 项；超出时明确失败，需要减少本批资产。当前版本不会暗中降采样或切成不可追踪的多页图集。

校验清单包含包内所有文件，`manifest.json` 自身除外。校验能够发现文件缺失、额外文件、字节变化、图集帧越界、源像素不同、锚点和动画参数不一致；哈希不是签名，不能证明作者身份。完整的生成尝试、预算与历史版本仍在项目数据库中，交付包不能替代工作区备份。

## 精灵表动画

在资产 `spec` 中添加：

```json
{
  "width": 256,
  "height": 128,
  "transparent": true,
  "pixel_art": true,
  "pivot": [0.5, 1.0],
  "animation": {
    "columns": 4,
    "rows": 2,
    "frame_count": 8,
    "fps": 8,
    "name": "walk",
    "loop": true
  }
}
```

帧按从左到右、从上到下的顺序读取。原图尺寸必须能整除网格；未指定 `frame_count` 时读取所有单元格。`fps` 必须大于 0 且不超过 120；一个网格最多 1024 格。每帧使用相同画布、锚点，源图在图集中保留完整尺寸。图集附加 `asset-slug__0000` 等帧名，命名冲突会阻止导出。

本模块整理已存在的帧，不会自动推断运动、修正四肢、生成骨骼或保证脚底稳定。

## Godot 4

Godot 包额外生成：

- `project.godot` 与可运行的 `preview.tscn`。
- 每个静态资产的 `AtlasTexture` 资源。
- 动画资产的 `SpriteFrames` 资源与自动播放的 `AnimatedSprite2D`。
- 可滚动的原生尺寸展示场景，避免大画布被默默缩小。

资源通过当前 [Godot AtlasTexture](https://docs.godotengine.org/en/stable/classes/class_atlastexture.html) 和 [SpriteFrames](https://docs.godotengine.org/en/stable/classes/class_spriteframes.html) 的原生属性表示。打开 `project.godot` 即可查看，也可把相应 PNG、图集和资源复制进自己的工程。

`validate_export(..., "godot")` 首先核对完整清单和图集像素，再验证所有原生资源与工具的无脚本模板逐字一致。随后仅把必要资源复制到临时目录，调用安装的 Godot 编辑器：

```sh
godot --headless --path /path/to/temporary/project --editor --import
godot --headless --path /path/to/temporary/project --quit-after 3
```

每个进程最多 45 秒；记录返回码、引擎版本、日志与时间。命令格式依据 [Godot 命令行文档](https://docs.godotengine.org/en/stable/tutorials/editor/command_line_tutorial.html)。验证不会运行上传的任意脚本、插件、GDExtension，也不会把 `.godot` 缓存写进不可变交付目录。可用 `AIGA_GODOT_BIN` 指定受信任的本机 Godot 4 编辑器可执行文件。

未安装编辑器时返回 `status: "unavailable"`，同时保留已经完成的 `structural: "passed"`。通过时表示真实编辑器完成导入和预览场景启动；它不等同于 GPU 渲染截图检验、真实设备测试、游戏关卡可读性检查或美术总监批准。

## Phaser

Phaser 包使用 [官方 Loader 支持的 JSON Hash 图集](https://docs.phaser.io/phaser/concepts/loader)，同时提供 `animations.json` 与 `phaser-example.js`。图集 key 固定为 `game-art`，动画 key 为 `<asset-slug>-<animation-name>`。在你已安装 Phaser 的项目中调用示例加载函数；文件不下载第三方运行时或从 CDN 执行脚本。

当前内置验证会检查图集像素、所有帧的源画布与锚点、帧序列和时间参数，但没有运行你的 Phaser 游戏。因此返回 `structural: "passed"`、`status: "unavailable"`、`engine_execution: "unavailable"`。不要把结构通过转写为引擎验收通过。

## 验证范围

`tests/test_imaging.py` 覆盖透明/空图/尺寸/调色板/占用率、无损源保留、确定性图集、边缘像素复制及切片顺序。`tests/test_exporters.py` 覆盖完整交付、失败清理、来源哈希错误、路径与额外文件拒绝、重新修改清单也不能注入原生脚本、动画元数据，以及检测到 Godot 时的真实导入和启动。运行命令：

```sh
PYTHONPATH=src python -m unittest discover -s tests -p 'test_imaging.py' -v
PYTHONPATH=src python -m unittest discover -s tests -p 'test_exporters.py' -v
```

这些验证不包含付费图像模型调用，也不对生成图片的审美做自动认证。
