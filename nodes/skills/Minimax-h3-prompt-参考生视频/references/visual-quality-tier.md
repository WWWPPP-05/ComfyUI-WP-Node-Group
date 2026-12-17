# 角色视觉档位与质感词库

本文件补足本包在「角色视觉媒介 / 肤质 / 材质 / 面部微表情控制」上的空白，用于在整体基调与镜头正文中写出**可执行的角色质感**，而不是只写「写实 CG / 电影感 / 真人 / 三渲二」几个笼统词。

**来源**：移植自导演向提示词方法库的「三大角色视觉档位」设计，经本包交付格式（整体基调 / 参考图绑定 / 叙事顺序 / 镜头 / 音效 / 负面约束）适配。本文件是**风格与质感参考**，不引入新交付段落、不改动契约 I1–I21 的任何硬规则；本包已有的风格预设（`style-presets.md`）、表演子层（`performance-layer.md`）、运镜库（`camera-motion-layer.md`）继续各自负责其领域。

---

## 一、为什么需要视觉档位（先理解再选）

「写实 CG」这个词对 H3 来说不够——它无法区分「FF7RE 式风格化半写实 3DCG」和「院线实拍真人质感」，导致角色皮肤要么 CG 塑料、要么真人 AI 法令纹翻车。本文件用**三套互不混用的视觉档位**锁定角色质感：

| 档位 | 触发条件 | 一句话目标 |
| --- | --- | --- |
| **默认 3DCG 档** | 用户未指定三渲二或真人时默认采用 | FF7RE 式风格化半写实 3DCG，角色是同一个雕塑三维模型，材质与环境有可信物理响应 |
| **游戏内三渲二实机建模档** | 用户提「三渲二 / 3渲2 / 二次元3D建模」或点名《鸣潮》《绝区零》《崩坏：星穹铁道》实机模型 | 游戏内无 UI 实时 3D 角色模型（cel-shaded），保持三维体积、不退化为 2D 立绘 |
| **真人电影档** | 用户提「真人 / 真人电影 / 实拍 / 电影质感真人」 | 院线大画幅实拍质感（ARRI Alexa 65 / 35mm 胶片），彻底杜绝 AI 真人四大通病 |

**铁律：三套档位独立、绝不混用词条。** 选了 3DCG 就不写「photorealistic / real actor / live-action」；选了三渲二就不写 FF7RE、皮下散射、写实毛孔；选了真人就不写 CG / cel-shaded / 动画模型。

---

## 二、默认 3DCG 档（FFVII REMAKE 严格 CG 档）

### 核心锁定（按优先级）

1. **CG 媒介与完整世界**：首镜明确 `fully computer-generated character animation, FFVII REMAKE-inspired stylized character CG`。人物、头发、服装、环境属于同一个三维动画世界，接受一致光照与运动。禁止「真人脸贴进 CG 身体」的混合观感。
2. **角色雕塑与身份**：清晰轮廓、面部体积、衣层厚度；细节不吞没大形。保留用户角色的年龄、身形、五官、发型，不统一尖下巴、大眼、年轻脸。
3. **柔哑皮肤与受控散射**：`soft matte CG skin shader; controlled subsurface scattering; fine natural skin microstructure`——柔哑漫反射为主、局部小面积受控高光、薄处逆光轻微透光。
4. **面颊底色**：面颊底色与原肤色协调，默认不额外加重腮红；说话、微笑、强情绪都保持同一 CG 模型与柔哑散射皮肤。
5. **发型与衣装**：`clean volumetric hair sections`（主发束体积稳定、高光顺发向移动、不变头盔或塑料条）；`realistic fabric thickness, natural gravity-driven folds, precise structural seams`（布/皮/金属分开响应）。
6. **方向性柔光**：`large diffused cinematic key light; gentle ambient fill; soft gradual shadow transitions`——指明主光来源/方向/面积，用柔和过渡塑形，不抹平明暗。

### 3DCG 档整体基调写法示例

```text
整体基调：FF7RE 式风格化半写实 3DCG，角色与环境同属完整三维动画世界，柔哑皮肤与受控皮下散射，方向性柔光塑形、柔和明暗过渡，电影景深，动态运动模糊，……（接天光氛围 / 色彩主调，见 color-material-anchor.md）
```

---

## 三、游戏内三渲二实机建模档

### 核心锁定

1. **三维建模体积**：锁定真实三维建模的几何体积与空间透视，与半写实 3DCG、真人档明确区分。
2. **SDF 面部二分卡通光影**：`clean 2-tone SDF facial ramp`（平滑二分面部色阶），**无鼻翼与眼窝的脏黑自阴影**。
3. **纯净卡通肤质**：`pure matte cel-shaded skin, no pores`——纯净无毛孔哑光卡通表面，面颊底色克制。
4. **三维几何发束**：`sculpted 3D hair clumps with specular band`——三维几何发束配条带状天使环高光。
5. **风格化 PBR + 卡通着色混合**：锐利金属高光切面、干脆皮革反光、立体建模衣褶。
6. **极细本色描线与硬边轮廓光**：`fine colored outlines & crisp rim light`。

### 三渲二档的排除项

- 不写 FF7RE、subsurface scattering（皮下散射）、写实皮肤毛孔词条。
- 不写 flat 2D illustration、splash art、平面手绘番剧——保持三维体积，不退化为 2D 立绘。

### 三渲二档整体基调写法示例

```text
整体基调：游戏内三渲二实机 3D 角色模型，SDF 平滑二分卡通面部光影，纯净无毛孔哑光卡通肤质，三维几何发束与条带高光，风格化 PBR 金属与皮革材质，极细本色描线配硬边轮廓光，……（接天光氛围 / 色彩主调）
```

---

## 四、真人电影档（院线实拍质感）

这是最易翻车的档位，核心是**杜绝 AI 真人四大通病**：

| 通病 | 锁定写法（写入提示词的可见结果） |
| --- | --- |
| ① 深法令纹 / 面部沟壑雕刻感 | `youthful supple cheek volume, completely smooth and flat nasolabial transition, zero nasolabial folds or marionette lines`——平滑饱满面颊、柔和平坦鼻唇过渡；说话/哭泣/情绪爆发均以极小下颌开合（`minimal jaw drop`）+ 松弛嘴角 |
| ② 油腻 / 塑料反光皮肤 | `natural matte skin finish with subtle micro-texture, zero oily sheen or plastic specular glare`——自然哑光微绒肤质，额头/鼻梁/颧骨呈温润漫反射 |
| ③ 高对比 / 高饱和 | `heavily desaturated low-saturation cinema color grade, smooth logarithmic highlight roll-off, lifted milky shadows`——重度去饱和低对比电影调色；对红围巾、红电话亭、暖色街灯等高危色彩物强制加 `muted / pale / dusty` 降饱和修饰 |
| ④ 用力过猛 / 木讷面瘫 | 中下脸平滑锁死 + 上脸/眼部/泪水/呼吸多拍演进（见下） |

### 真人档「克制 ≠ 面瘫」多拍微表情法则

**严禁把 `FACS` / `AU1` / `AU7` 等学术编号写进最终提示词正文**——会触发模型面部抽动伪影。必须转译为可见解剖微动作：

- **上脸区（承担 70% 情绪）**：瞳孔微扩、视线提前躲闪/拒绝直视、下眼睑 1 毫米收紧、眼眶水光积蓄 → 眨眼时单滴眼泪滚落面颊（`a single clear teardrop overflows the lower lash line and rolls slowly down the smooth cheek`）。禁止眼球乱转、瞪裂眼眶；也禁止整镜眼神死板无变化。
- **眉额区（10%）**：仅允许内眉 1 毫米极轻聚拢或微提（`inner brows draw slightly together`），额头皮肤保持平滑。禁止双眉大幅跳动、拧八字眉、额头川字纹。
- **中脸区（法令纹绝对禁区）**：锁死鼻唇沟与苹果肌挤压，仅允许压抑哭泣/急促呼吸的鼻翼毫厘轻张（`nostrils flare subtly`）+ 急促鼻息。
- **下脸颈部（20%）**：极小下颌开合说话、下唇缘微颤两次（`lower lip margin quivers twice`）、双唇用力抿紧压哭、喉结一次明显吞咽（`throat contracts in a tight swallow`）。

**3–4 秒近景必须包含 3–4 个按序演进的微表情节拍**，不能只有一张脸。

### 真人档整体基调写法示例

```text
整体基调：院线级大画幅电影实拍质感，35mm 胶片 / ARRI Alexa 65 光学语言，自然哑光微绒肤质零油腻高光，平滑饱满鼻唇过渡无深法令纹，重度去饱和低对比电影调色、对数高光柔和滚降，内敛克制银幕演技，……（接天光氛围 / 色彩主调）
```

---

## 五、档位决策流程（写入本包工作流）

1. 抽取八要素后，先判角色视觉档位：默认 3DCG；用户提「三渲二 / 3渲2 / 二次元3D建模 / 鸣潮 / 绝区零 / 崩铁」→ 三渲二档；用户提「真人 / 真人电影 / 实拍 / 电影质感真人」→ 真人档。
2. 档位确定后，把对应「核心锁定」词条落实为整体基调 + 首镜正文，**不要只写档位名**。
3. 风险镜就地强化：可辨口型的说话、微笑、强情绪、脸部近景、彩光照脸、快速动作——补肤质/平滑度/材质锚。
4. 三档词条互不混用；本文件不覆盖用户明确指定的外观、年龄、服装、能力。

---

## 六、与现有规则的关系

- 表演层 `performance-layer.md` 的「六轨 + 40 情绪 + 四档强度」仍是通用表演规则；本文件真人档的「多拍微表情」只在高精度近景文戏与真人档启用时叠加，不替代六轨。
- 风格预设 `style-presets.md` 的「风格质感」维度（写实 CG / 热血动漫 / 国风写实等）负责**类型**，本文件负责**角色质感档位**，两者互补：先选类型，再锁档位。
- 色彩与材质锚点见 `color-material-anchor.md`。

---

## 七、三档质感词库速查表【2026-11-28 补全】

上文是「怎么选档位、锁定什么」，本节给「每档的具体词条 + 要写出的画面结果」。每稿选与可见材料、场地、情绪有关的**短组合**，不整库粘贴。

### 1. 默认 3DCG 档词库（优先顺序：CG 模型身份 → 柔哑皮肤 → 方向性柔光 → 材质独立响应 → 调色稳定）

| 类别 | 精选英文词 | 要写出的画面结果 |
| --- | --- | --- |
| 三维模型 | premium AAA character CG; clean high-fidelity 3D geometry | 同一雕塑角色有清楚轮廓、面部体积、衣层厚度；细节不吞没大形 |
| 皮肤 | soft matte CG skin shader; controlled subsurface scattering; fine natural skin microstructure | 柔哑漫反射为主、局部受控高光、薄处逆光轻微透光；保留原肤色年龄 |
| 面颊 | even neutral cheek pigmentation | 面颊底色与原肤色协调，不因说话/微笑加两团粉红；不抹掉指定妆容/伤痕 |
| 发型 | clean volumetric hair sections; soft continuous anisotropic reflections | 主发束体积稳定、高光顺发向移动，不变头盔或塑料条 |
| 衣装 | realistic fabric thickness; gravity-driven folds; precise structural seams | 织纹尺度合景别、缝线附着、边缘有厚度、受力处褶皱；布/皮/金属分开 |
| 柔光 | large diffused cinematic key light; gentle ambient fill; soft gradual shadow transitions | 指明主光来源/方向/面积，柔和过渡塑形，补光只留必要暗部 |
| 高光空间 | smooth filmic highlight roll-off; preserved highlight/shadow detail; soft contact shadows | 亮部平顺收束不泛白，接触处合理阴影，前中后景分离 |
| 调色 | clean neutral color balance; cinematic color separation; realistic skin color reproduction | 同场镜头一致白平衡，肤色底层稳定，主色与强调色有主次 |

### 2. 三渲二实机建模档词库（优先顺序：三维体积 → SDF 二分光影 → 纯净肤质 → 发束高光 → 材质分离 → 描线轮廓）

| 类别 | 精选英文词 | 要写出的画面结果 |
| --- | --- | --- |
| 建模体积 | in-game 3D cel-shaded character model; solid 3D geometry with spatial perspective | 保持真实三维体积与透视，不退化为 2D 立绘 / splash art |
| 面部光影 | clean 2-tone SDF facial ramp | 平滑二分面部色阶，无鼻翼与眼窝脏黑自阴影 |
| 肤质 | pure matte cel-shaded skin, no pores | 纯净无毛孔哑光卡通表面，面颊底色克制 |
| 发束 | sculpted 3D hair clumps with specular band | 三维几何发束配条带状天使环高光 |
| 材质 | stylized PBR mixed with cel-shading; sharp metal specular facets; crisp leather reflection | 锐利金属高光切面、干脆皮革反光、立体建模衣褶 |
| 描线轮廓 | fine colored outlines & crisp rim light | 极细本色描线与利落硬边轮廓光 |

### 3. 真人电影档词库（优先顺序：平滑鼻唇 → 哑光肤质 → 低饱和低对比 → 内敛微表情）

| 类别 | 精选英文词 | 要写出的画面结果 |
| --- | --- | --- |
| 面部平滑 | youthful supple cheek volume; completely smooth flat nasolabial transition; zero nasolabial folds or marionette lines | 平滑饱满面颊、柔和平坦鼻唇过渡，说话/哭泣/情绪爆发均极小下颌开合 |
| 肤质 | natural matte skin finish with subtle micro-texture; zero oily sheen or plastic specular glare | 自然哑光微绒肤质，额头/鼻梁/颧骨温润漫反射，无蜡像油汗 |
| 影调 | heavily desaturated low-saturation cinema color grade; smooth logarithmic highlight roll-off; lifted milky shadows | 重度去饱和低对比电影调色，对数高光柔和滚降，灰阶暗部 |
| 高危色物 | muted / pale / dusty（红围巾、红电话亭、暖色街灯等） | 高危饱和物强制降饱和，杜绝 HDR 橙红肤色与高饱和 AI 滤镜感 |
| 摄影质感 | ARRI Alexa 65 / 35mm film optical language | 院线大画幅实拍光学质感（不写 photorealistic 之类矛盾词） |

**三档铁律重申**：三档词库独立、互不混用——3DCG 不写真人/实拍词，三渲二不写 FF7RE/皮下散射/毛孔，真人不写 CG/cel-shaded/动画模型。
