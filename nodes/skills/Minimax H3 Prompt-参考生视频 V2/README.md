# Minimax H3 Prompt Director V2

一个用于将简短视频指令扩写为 Minimax H3 参考生视频完整提示词的技能文件夹。

> **本包为「Minimax H3 Prompt-参考生视频」的瘦身优化版（V2）**。规则零删减、输出格式逐字不变；仅去重归档、契约脱水。历史修订史与实测事故案情统一查 `lessons.md`（台账），契约正文只保留当前生效规则。

## 使用方式

1. 将本文件夹放入你的 skills 目录。
2. 用户给出简短指令。
3. 技能按 `SKILL.md` 工作流抽取要素、选择风格、绑定参考图、排时间轴、插入冲击帧、设计音效。
4. 输出一个可直接粘贴的完整提示词（或「总控卡 + N 段」分段包）。

## 设计边界

- 只复用参考案例的**结构、格式、规则、参数范围**。
- 不复用案例中的专有角色、台词、牌匾文字、道具符号、具体剧情。
- 用户未提供的内容使用通用描述或占位符，不臆造 IP 设定。

## 三层架构

1. **契约层**：`SKILL.md`「不变量契约」I1–I28 是全包唯一硬规则源，违反任一条即废包重写。
2. **校验层**：`自检_提示词包.py`（位于 Comfyui_WP_Node_Group 包根）对分段包做确定性校验，FAIL 即不得交付。
3. **台账层**：`lessons.md` 记录全部实测事故（一案一行），规则正文不再携带案情叙述。

## 文件结构

```text
minimax-h3-prompt-director-v2/
├── SKILL.md                       # 契约层（I1–I28）+ 工作流 + 输出契约
├── README.md                      # 本文件
├── lessons.md                     # 台账层（事故一案一行，全部历史归档于此）
├── references/
│   ├── _reading-guide.md          # 各文件通用定位声明与分工速查
│   ├── format-and-template.md     # 格式规范 + 可填模板（合并 distilled-format 与 full-prompt-template）
│   ├── impact-frame-rules.md      # 冲击帧规则
│   ├── audio-mixing-rules.md      # 音效分层规则
│   ├── style-presets.md           # 风格预设（三层决策）
│   ├── contamination-guard.md     # 内容污染防护
│   ├── performance-layer.md       # 表演子层（六轨词库）
│   ├── camera-motion-layer.md     # 运镜库
│   ├── segment-splitting.md       # 长片分段规则
│   ├── shot-size-planning.md      # 景别规划库
│   ├── story-segmentation.md      # 故事级分段编排
│   ├── scene-direction-playbook.md# 场面调度与节奏
│   ├── continuous-motion.md       # 动作连续推进（I27）
│   ├── continuity-ledger.md       # 空间连续性台账（I8）
│   ├── dialog-pacing.md           # 台词与气口规划（I20）
│   ├── visual-quality-tier.md     # 角色视觉档位词库
│   ├── color-material-anchor.md   # 色彩与材质锚点
│   ├── visual-craft-rules.md      # 画面工艺铁律（I28）
│   ├── vfx-design.md              # 特效设计方法论
│   ├── scene-research.md          # 参考片研究（可选/受限）
│   ├── aesthetic-design.md        # 审美设计（组织）
│   ├── cinematic-aesthetics.md    # 电影镜头美学（主张）
│   ├── director-style-library.md  # 导演风格库
│   ├── exemplar-skeleton.md       # 优质案例反推骨架
│   └── hook-and-logic-design.md   # 钩子链/故事逻辑/镜头语义
├── templates/
│   ├── segment-pack-template.md   # 分段包模板（含最优组合枚举表）
│   └── short-command-intake.md    # 简短指令采集与缺省策略
├── checklists/
│   └── quality-gate.md            # 人工终审项（机器可判项已上收契约+脚本）
└── examples/
    ├── generic-optimization-example.md   # 2 个代表性完整样例 + 8 类结构速查
    └── 女神_15s_重写示例_足版.md          # 完整 15s 样例（exemplar-skeleton 引用）
```

## 核心文件说明

- `SKILL.md`：技能入口，定义三层架构、不变量契约 I1–I28、何时使用、工作流、输出契约与关键原则。
- `references/_reading-guide.md`：references 目录各文件的通用定位声明与分工速查表（去重后统一收于此）。
- `references/format-and-template.md`：完整提示词格式规范（规则层）+ 可填模板（模板区），是格式/模板的唯一权威源。
- `references/impact-frame-rules.md`：冲击帧定义、必须满足、禁止事项、标准写法与检查清单。
- `references/audio-mixing-rules.md`：音效分层原则与标准格式。
- `references/style-presets.md`：可选风格预设与关键词。
- `references/contamination-guard.md`：防止复用参考案例专有内容的规则。
- `references/performance-layer.md`：表演子层规则；按场景启用，用六条表演轨道把情绪写成可见的连续表演。
- `references/camera-motion-layer.md`：运镜选型知识库（逐条原文，不可精简）。
- `references/visual-craft-rules.md`：画面工艺铁律；光源动机/物理雾双检/五层色彩/软化预算/质感锚点/反廉价化。
- `templates/segment-pack-template.md`：分段包模板，含「最优组合枚举表」（机器枚举硬数据，不可精简）。
- `templates/short-command-intake.md`：简短指令采集与缺省策略（流程核心）。
- `checklists/quality-gate.md`：输出前人工终审项（机器可判的结构性检查已由契约 I1–I28 + 校验脚本覆盖）。
- `examples/generic-optimization-example.md`：不含案例专有内容的通用优化示例（2 个代表性样例 + 8 类结构速查表）。

## V2 相对 V1 的变化

| 项 | V1 | V2 |
| --- | --- | --- |
| 契约层 | I1–I28 正文混入修订史+案情 | 脱水，只留当前生效规则（修订史/案情归 lessons.md） |
| 格式/模板 | distilled-format.md + full-prompt-template.md 两份 | 合并为 format-and-template.md 一份 |
| references 定位声明 | 24 文件各自重复 | 收敛到 _reading-guide.md |
| quality-gate | 573 行（含机器可判项） | 精简为人工终审项 |
| examples | 8 示例 + 根目录散落示例 | 2 样例 + 8 类速查表 + 示例归位 examples/ |
| 规则条数 | I1–I28 | I1–I28（零删减） |
| 输出格式 | 六段式 | 六段式（逐字不变） |

## 最小使用示例

用户输入：

```text
角色A在废墟释放能量大招，命中目标B胸口核心，0.2秒冲击帧，热血写实CG，7秒。
```

技能输出（完整示例见 `examples/generic-optimization-example.md` 示例 1）：

```text
整体基调：热血动漫爆发感融合好莱坞写实CG，UE5电影渲染，HDR光追，真实物理，厚重风暴天光，体积云雾烟尘，电影景深，动态运动模糊，节奏蓄-冲-爆-收，全程无字幕、无水印。

参考图绑定（@ImageN 编号=参考图上传顺序，从 @Image1 开始连续编号）：
- @Image1（主体绑定）：主体角色A，严格锁定参考图外观、服装结构、配色与识别特征；施法时服装可被狂风与能量气流吹动破损，但角色外观不得漂移；表情冷冽、专注、强势。
- @Image2（招式/特效绑定）：核心能量大招，保留参考图中的能量颜色、旋转结构、雷电/冲击波形态与核心光效。
- @Image3（目标绑定）：目标单位B，锁定体型、材质、关键发光部位与攻击姿态，胸口核心为本次命中点。
- @Image4（场景环境绑定）：指定废墟战场，固定破损街区、残垣、地面裂纹、烟尘与火光；所有镜头发生在同一场景中；固定构件不漂浮、不遮挡角色与特效。
- @Image5（冲击帧绑定）：严格参考本图结构，遵循 Impact Frame 规则；核心大招正面命中目标B胸口核心的顶点瞬间，仅0.2s静态定格，帧内无运动、无变形、无慢动作；画风二选一——A 主体与目标保留写实外观与识别色、背景抽空纯黑、命中点单点爆闪，或 B 主体与目标压深色单色轮廓、仅保留识别色作强调；禁纯黑无细节剪影；结束后立刻切回写实CG。
- 标签用途映射：@Image1 锁定图1主体角色A的外观；@Image2 锁定图2大招特效结构；@Image3 锁定图3目标单位B的外观；@Image4 锁定图4废墟战场场景；@Image5 锁定图5冲击帧结构。

叙事顺序：主体蓄能近景 → 大招爆发硬切 → 纯能量视角高速突进 → 命中胸口核心冲击帧 → 核心爆裂与破坏反馈 → 远景收束。

镜头1｜0.0–1.8s｜主体侧前方近景蓄能
……（完整分镜见 examples/generic-optimization-example.md）

音效设计（无BGM，电影分层混音，峰值卡点对准3.6–3.8s冲击帧）：
……

负面约束：不出现字幕与水印；主体外观不漂移；冲击帧不做成连续动画、慢动作或爆炸过程；冲击帧特效不得遮挡主体与目标的轮廓与识别色；不复用参考案例专有角色、台词、牌匾文字与道具符号。
```
