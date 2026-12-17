# References 阅读指引（Reading Guide）

> 本目录各文件共用以下定位约定，为避免逐文件重复，统一在此声明。各文件正文不再复述。

## 通用定位声明

1. **本包三层架构**：契约层（SKILL.md「不变量契约」I1–I28 是唯一硬规则源）→ 校验层（`自检_提示词包.py` 机器校验）→ 台账层（`lessons.md` 事故台账，一案一行）。references 目录下的文件是**写作参考与素材库**，不是硬规则源；与契约冲突时一律以契约为准。
2. **不新增交付段落**：本目录所有文件都**不引入新的交付段落、不改动契约 I1–I28 硬规则**。最终交付格式恒为六段式：整体基调 / 参考图绑定 / 叙事顺序 / 镜头 / 音效 / 负面约束（分段包为「总控卡 + N 段」）。
3. **来源**：多数文件移植自导演向提示词方法库的方法论，经本包交付格式适配。正反例为原创文字设计练习，只说明"怎样定位与修正问题"，不是唯一答案；用户明确要求与实际参考图优先。
4. **历史修订与实测事故**：本目录正文不再携带修订史与事故案情，统一查 `lessons.md`（台账一案一行）。

## 各文件分工速查

| 文件 | 管什么 | 与谁互补 |
| --- | --- | --- |
| `format-and-template.md` | 完整提示词格式规范 + 可填模板 | 唯一格式/模板权威源 |
| `impact-frame-rules.md` | 冲击帧结构规则 | `vfx-design.md`（特效质感） |
| `audio-mixing-rules.md` | 音效分层规则 | `format-and-template.md`（音效写法） |
| `style-presets.md` | 风格预设与三层决策 | `visual-quality-tier.md`（角色档位） |
| `contamination-guard.md` | 内容污染防护 | 全包通用禁项 |
| `performance-layer.md` | 表演子层（六轨词库） | `camera-motion-layer.md`（运镜） |
| `camera-motion-layer.md` | 运镜库选型 | `shot-size-planning.md`（景别） |
| `segment-splitting.md` | 单场景拆段规则 | `story-segmentation.md`（故事级编排） |
| `shot-size-planning.md` | 景别决策 | `camera-motion-layer.md` |
| `story-segmentation.md` | 故事级分段编排 | `segment-splitting.md` |
| `scene-direction-playbook.md` | 场面调度与节奏 | `continuity-ledger.md`（连续性） |
| `continuous-motion.md` | 动作连续推进（I27） | `continuity-ledger.md` |
| `continuity-ledger.md` | 空间连续性台账（I8） | `scene-direction-playbook.md` |
| `dialog-pacing.md` | 台词与气口规划（I20） | `performance-layer.md` |
| `visual-quality-tier.md` | 角色视觉档位词库 | `style-presets.md` |
| `color-material-anchor.md` | 色彩与材质锚点 | `style-presets.md` |
| `visual-craft-rules.md` | 画面工艺铁律（I28） | `cinematic-aesthetics.md` |
| `vfx-design.md` | 特效设计方法论 | `impact-frame-rules.md` |
| `scene-research.md` | 参考片研究（可选/受限） | — |
| `aesthetic-design.md` | 审美设计（组织） | `cinematic-aesthetics.md`（主张） |
| `cinematic-aesthetics.md` | 电影镜头美学（主张） | `aesthetic-design.md` |
| `director-style-library.md` | 导演风格库 | `cinematic-aesthetics.md` |
| `exemplar-skeleton.md` | 优质案例反推骨架 | `format-and-template.md` |
| `hook-and-logic-design.md` | 钩子链/故事逻辑/镜头语义 | `continuity-ledger.md` |
