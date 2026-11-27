# 设计来源与许可

本仓库是独立实现。没有把若干 Skill 的正文拼接成一个大型提示词，也没有引入相互竞争的任务状态机。

以下公开项目用于前期设计研究：

| 参考 | 本项目吸收的方法 |
|---|---|
| [NewenergyEric/art-director-skill](https://github.com/NewenergyEric/art-director-skill) | 冻结方向、分层规则、明确参考图角色、保持团队视觉记忆 |
| [Atmosaero/art-director-loop](https://github.com/Atmosaero/art-director-loop) | 中性候选、独立评审、留出题目、对未校准评分保持克制 |
| [mrjoshuahoward/artpipelinetool](https://github.com/mrjoshuahoward/artpipelinetool) | 将主观判断与确定性执行分开，数据库管理尝试、依赖与交付状态 |
| [cuteyuchen/game-art-pipeline](https://github.com/cuteyuchen/game-art-pipeline) | 规范样本先行，生成与后处理分离，实际文件和引擎回读 |
| [ybuild-ai/ai-game-art-pipeline-skill](https://github.com/ybuild-ai/ai-game-art-pipeline-skill) | 按静态道具、关键帧、运动需求区分制作路径 |
| [gamedev-skills/awesome-gamedev-agent-skills](https://github.com/gamedev-skills/awesome-gamedev-agent-skills) | 依照任务加载专门的引擎与资产知识，避免一次塞入全部规则 |

这里的参考是方法上的吸收，**不是源代码依赖声明，也不是对这些项目效果的排名**。本次实现未复制上述项目的代码、图片或 Skill 正文，因此没有把许可未明确的内容带进本仓库。今后如果直接移植具体源文件，应在锁定提交后单独审查许可证并保留所需归属说明。

运行依赖通过 pyproject.toml 声明，由各自许可证约束。系统字体仅在运行时读取，不随本仓库重新分发。示例插画由本仓库原创的程序配方生成。用户上传的参考图和第三方模型输出不因本软件采用 MIT License 就自动获得额外的商业使用权。

供应商接口依据及核实日期列在 [生成后端](providers.md)，Godot/Phaser 文件结构与验证边界列在 [引擎交付](engines.md)。
