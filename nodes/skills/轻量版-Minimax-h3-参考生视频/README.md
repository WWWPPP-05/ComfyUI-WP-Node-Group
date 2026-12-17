# Minimax H3 Prompt Director（轻量版）

将简短视频指令扩写为 Minimax H3 参考生视频完整提示词的技能包。**输出格式与完整版完全一致**（整体基调 / 参考图绑定 / 核心表现 / 叙事顺序 / 分镜时间轴 / 冲击帧 / 音效分层 / 负面约束），但规则精简、去冗余，上下文占用大幅缩减。

## 与完整版的区别

| 维度 | 完整版 | 轻量版 |
|---|---|---|
| SKILL.md | ~65KB | ~13KB |
| references/ | 24 个文件 | 8 个合并文件 |
| templates/ | 3 个（含 8 个重复示例） | 3 个（1 个通用骨架） |
| 硬规则（I1–I27） | 完整 | **全部保留**（核心语义） |
| 输出格式 | 六段式 | **完全一致** |
| 事故叙述/修订注记 | 冗长 | 压缩为台账要点 |

## 使用方式
1. 将本文件夹放入 skills 目录。
2. 用户给出简短指令。
3. 技能按 `SKILL.md` 工作流抽取要素、选择风格、绑定参考图、排时间轴、插入冲击帧、设计音效。
4. 输出可直接粘贴的完整提示词。

## 设计边界
- 只复用参考案例的结构、格式、规则、参数范围。
- 不复用案例专有角色、台词、牌匾文字、道具符号、具体剧情。
- 用户未提供的内容用通用描述或占位符，不臆造 IP 设定。

## 文件结构
```text
轻量版-Minimax-h3-参考生视频/
├── SKILL.md                 # 入口：不变量契约 I1–I27 + 工作流 + 输出契约
├── README.md
├── lessons.md               # 事故台账（一案一行）
├── references/              # 8 个合并文件
│   ├── distilled-format.md      # 格式规范（六段式+编号+零虚构+输出骨架）
│   ├── segment-splitting.md     # 分段规则（帧数配对+切点+枚举表）
│   ├── camera-motion-layer.md   # 运镜库+景别+调度
│   ├── performance-layer.md     # 表演层+动作连续
│   ├── style-presets.md         # 风格+审美+镜头语言
│   ├── vfx-design.md            # 特效+冲击帧+音效
│   ├── hook-and-logic-design.md # 钩子+台词+连续性+防污染
│   └── story-segmentation.md    # 故事编排+导演风格+案例密度
├── templates/
│   ├── full-prompt-template.md
│   ├── segment-pack-template.md
│   └── short-command-intake.md
├── checklists/
│   └── quality-gate.md
└── examples/
    └── generic-optimization-example.md
```

## 校验
交付前运行 `自检_提示词包.py`（Comfyui_WP_Node_Group 包根），FAIL=0 才输出。本轻量版沿用同一校验脚本（不另建），契约 I1–I27 语义一致。
