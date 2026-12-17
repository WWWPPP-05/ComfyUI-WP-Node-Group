# -*- coding: utf-8 -*-
"""
自检_提示词包.py —— H3 分段提示词包机器校验层【2026-11-24 三层架构改造新增】

对应 SKILL.md「不变量契约」I1/I2/I3/I5/I6/I7/I9/I10/I20/I21 的可机器判定部分
（I4 绑定零虚构、I8 空间几何需比对参考图像素/三维推演，超出纯文本判定能力，不在此列）；
I19 分段包公共信息上收（公共基调/公共绑定/公共负面只在总控卡写一次）的判定亦在本脚本。【2026-11-27 公共信息上收新增】

用法：
  python 自检_提示词包.py <总控卡分段包.md路径>
退出码：0 = 无 FAIL（可有 WARN）；1 = 存在 FAIL，不得交付。

判级说明：
  [FAIL] 违反不变量，必须回改提示词包后重跑
  [WARN] 机器计数/启发式命中，含合法豁免场景，按提示复核即可
  [PASS] 通过
"""
import re
import sys
import io
from pathlib import Path

# 仅当 stdout 是标准 TextIOWrapper（带 .buffer）时才做 UTF-8 重定向；
# 被 import 复用时（如提示词对话节点），ComfyUI-Manager 会把 sys.stdout 换成
# ComfyUIManagerLogger（无 .buffer），此处无条件访问 .buffer 会 AttributeError。
# 防御：无 .buffer 时跳过重定向，由调用方负责隔离。
if hasattr(sys.stdout, "buffer"):
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

# 帧数 -> 整秒（向上吸附 ceil，对齐官方 align_frame_count；9s=226 而非 209，保证出片不偏短）
FRAME_TABLE = {73: 3, 107: 4, 124: 5, 158: 6, 175: 7, 192: 8, 226: 9,
               243: 10, 277: 11, 294: 12, 328: 13, 345: 14, 362: 15}
SUB_T = re.compile(r"^[-*]?\s*(\d+(?:\.\d+)?)s?\s*[–—~\-]\s*(\d+(?:\.\d+)?)s\s*(?:[：:【\[]|$)")  # 兼容「X–Ys【峰值/冲击帧标记】：」格式【2026-11-24 带标记子段漏计修订】
SHOT_T = re.compile(r"^镜头\s*(\d+)\s*[｜|]\s*(\d+(?:\.\d+)?)s?\s*[–—~\-]\s*(\d+(?:\.\d+)?)s")  # s? 兼容「3s–7s」整数起点写法【2026-11-24 单份25s事故修复】
MUTE_WORDS = ("静默", "静音", "完全无声", "归零")
LIP_WORDS = ("嘴唇轻启", "嘴唇微张", "欲言又止地张嘴", "开口欲言", "做出道歉姿态", "做出念白", "做出呼喊姿态", "张嘴")
REENTRY_WORDS = ("重新", "再次", "又一遍", "重复一遍")
# I7 事件唯一性计数对象：动作态动词（正文叙述里出现即计一次）
ACTION_VERBS = ("视线交汇", "交汇", "相碰", "擦肩", "转身", "停步", "低头", "视线移回", "视线抬起")


def load_text(text):
    """纯文本解析入口：接受提示词包全文文本（不落盘），返回 (text, head, segs)。

    供「提示词对话节点」复用——节点 import 本模块后直接把模型生成的文本喂进来跑校验，
    避免复刻解析逻辑造成口径漂移。【2026-11-24 节点校验闭环新增】
    """
    parts = text.split("---")
    head = parts[0]
    segs = []
    # 标题式切分正则：以「【段N 提示词】」为边界，捕获段正文（供 --- 分块后块内二次切分复用）
    SEG_TITLE_RE = re.compile(r"【段(\d+)\s*提示词】")

    def _split_by_title(blob):
        """把一块文本按「【段N 提示词】」标题切分成多个段；无标题时返回空列表。"""
        out = []
        matches = list(SEG_TITLE_RE.finditer(blob))
        for i, m in enumerate(matches):
            start = m.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(blob)
            out.append({"no": int(m.group(1)), "text": blob[start:end].strip(), "title": m.group(0)})
        return out

    # 兼容两种分段格式：【2026-11-24 修复：支持「【段N 提示词】」标题式，无 --- 分隔符】
    # 【2026-11-28 自动拆分只拆出1段修复：--- 分块后，块内可能仍含多个「【段N 提示词】」
    #   标题紧挨衔接（如「总控卡 + --- + 段1..段24」混合格式）。旧实现对每块只 re.search
    #   一次取首个段号后就把整块当一个段，段2..段24 全部被吞进段1，且 segs 已非空导致
    #   后续标题式二次切分被跳过——结果 24 段坍缩成 1 段。改为：每块先按标题二次切分，
    #   切不出标题的块再回退旧格式判定（段内带「整体基调/参考图绑定」或「叙事顺序+镜头1」）。】
    for p in parts[1:]:
        titled = _split_by_title(p)
        if titled:
            segs.extend(titled)
            continue
        m = re.search(r"段\s*(\d+)\s*提示词", p)
        if m:
            segs.append({"no": int(m.group(1)), "text": p.strip(), "title": m.group(0)})
    if not segs:
        # 标题式兜底：全文（含 parts[0] 也可能混入段标题的极端情况）按标题切分
        titled = _split_by_title(text)
        if titled:
            segs = titled
            head = text[: text.find(segs[0]["title"])]
    if not segs:
        # 第三种格式：【--- 分隔 + 各段直接以「整体基调：」开头，无段标题】（25s v4 实测格式）【2026-11-24 v4 格式支持新增】
        # 【2026-11-27 公共信息上收修订：公共基调/绑定/负面上收总控卡后，段内不再有基调/绑定块——
        #   新格式段以「叙事顺序 + 镜头1」识别（段内可能带「段内新增绑定」区，在叙事顺序之前）】
        for p in parts[1:]:
            old_style = re.search(r"^整体基调[：:]", p, re.M) and re.search(r"^参考图绑定", p, re.M)
            new_style = re.search(r"^叙事顺序[：:]", p, re.M) and re.search(r"镜头\s*1\s*[｜|]", p)
            if old_style or new_style:
                segs.append({"no": len(segs) + 1, "text": p, "title": f"段{len(segs)+1}（---分隔无标题式）"})
    if not segs:
        # 单份完整提示词格式【2026-11-24 单份25s事故新增：无总控卡/无分段，整体作为一个段跑内容类检查】
        if re.search(r"^整体基调[：:]", text, re.M) and re.search(r"^镜头\s*1\s*[｜|]", text, re.M):
            # 排除 --- 多段式误入单份模式（多段各有整体基调时不应合并为单份）
            n_tones = len(re.findall(r"^整体基调[：:]", text, re.M))
            if n_tones <= 1:
                segs = [{"no": 1, "text": text, "title": "单份完整提示词", "single": True}]
                head = ""
    if not segs and parts[0].startswith("【总控卡】"):
        head = parts[0]
    return text, head, segs


def load(path):
    """文件路径入口：读文件后走 load_text 纯文本解析。"""
    text = Path(path).read_text(encoding="utf-8")
    return load_text(text)


def check_total_duration(segs, rep):
    """I14 总时长上限：单份完整提示词末时刻 >15s 由 FAIL 降为 WARN。【2026-11-24 单份25s事故新增】
    【2026-11-24 10s 误分段修订：阈值 7s→15s——用户拍板「>15s 才默认分段；≤15s 且未明确要求分段则不分段」。
    2026-12-04 单段无上限：单段不再封顶，>15s 仅提示超出训练区间、不拦截。】"""
    if not segs or not segs[0].get("single"):
        return
    last = 0.0
    for m in re.finditer(r"镜头\s*\d+\s*[｜|]\s*(\d+(?:\.\d+)?)s?\s*[–—~\-]\s*(\d+(?:\.\d+)?)s", segs[0]["text"]):
        last = max(last, float(m.group(2)))
    if last > 15.0:
        rep.append(("WARN", "I14", f"单份完整提示词总时长 {f2s(last)}s > 15s——超出训练区间上界，质量无官方保障；单段不再封顶，按单份继续执行"))


def get_tone(seg_text):
    m = re.search(r"^整体基调：(.+?)$", seg_text, re.M)
    return m.group(1).strip() if m else None


def get_binding_block(seg_text):
    m = re.search(r"参考图绑定（[^）]*）：\n(.*?)\n叙事顺序", seg_text, re.S)
    return m.group(1).strip() if m else None


def get_public_binding_block(head):
    """I19 公共参考图绑定区：总控卡「公共参考图绑定区：」标记行之后、下一个总控卡区段之前的绑定块。
    【2026-11-27 公共信息上收新增：公共绑定只在总控卡写一次，段内不再全量重复】"""
    if not head:
        return None
    m = re.search(
        r"公共参考图绑定区[：:][^\n]*\n(.*?)"
        r"(?=\n\s*[-*]\s*(?:公共负面约束基线|非首段负面附加|切点清单|冲击帧|峰值|整体基调|参考图登记|分段预算表|总时长|全局画幅锁定)[：:]|\Z)",
        head, re.S)
    if not m:
        return None
    blk = m.group(1).strip()
    return blk if blk else None


def get_common_neg_baseline(head):
    """I19 公共负面约束基线 + 非首段负面附加（单行，总控卡承载；段内负面只写段专项）。
    【2026-11-27 公共信息上收新增】"""
    if not head:
        return ""
    parts = []
    m = re.search(r"公共负面约束基线[：:]\s*(.+)$", head, re.M)
    if m:
        parts.append(m.group(1).strip())
    m2 = re.search(r"非首段负面附加[：:]\s*(.+)$", head, re.M)
    if m2:
        parts.append(m2.group(1).strip())
    return "\n".join(p for p in parts if p)


def get_seg_binding_lines(seg_text):
    """段内新增绑定行（@ImageN（…）开头的条目行），用于 I3/I4 公共上收口径的段内差异核对。
    【2026-11-27 公共信息上收新增】"""
    lines = []
    for line in seg_text.splitlines():
        if re.match(r"\s*[-*]\s*@Image\d+（", line):
            lines.append(line.strip())
    return lines


def get_audio_lines(seg_text):
    m = re.search(r"音效设计（[^）]*）：\n((?:[-*].+\n?)+)", seg_text)
    return m.group(1) if m else ""


def get_body_lines(seg_text):
    """叙事顺序之后的镜头+子段正文（不含绑定/音效/负面）"""
    m = re.search(r"叙事顺序：.*?\n(.*?)\n音效设计", seg_text, re.S)
    return m.group(1) if m else ""


def f2s(x):
    x = round(float(x), 2)
    return f"{x:g}"


SECS_TO_FRAMES = {3: 73, 4: 107, 5: 124, 6: 158, 7: 175, 8: 192, 9: 226,
                  10: 243, 11: 277, 12: 294, 13: 328, 14: 345, 15: 362}
SECS_OPTIONS = tuple(sorted(SECS_TO_FRAMES))  # (3..15)


def best_combo(declared, min_segs=1, max_segs=20, exact_n=None):
    """组合择优：给定声明总时长（整秒），枚举段数×段长组合，返回 Σ帧÷24 与声明残差最小的方案。

    【2026-11-24 组合择优新增】此前 I1 只查「帧数合法+总时长=段和」不查最优性，
    须枚举找最小残差组合而非"按当前拆分执行并接受缓冲"。
    优先级：段数少优先（切点少、衔接成本低），段数相同再比残差小，残差相同比段长均衡（spread 小）。
    返回 (段数, 残差, [(段秒, 帧), ...], 帧和, 实算秒)，无可行组合返回 None。
    【2026-12-04 15s 放宽 + 向上吸附】段长区间 3..15s（SECS_OPTIONS），lo/hi 上界 15*n；
    吸附方向由就近改为向上（对齐官方 align_frame_count），实际时长≥声明、不再偏短，
    残差阈值放宽到 <1.0s（播放器 floor 显示不差；就近吸附的 0.5s 阈值会误把 19s 拆成 3 段）。
    【2026-12-16 固定段数枚举新增】exact_n 非 None 时只枚举「段数==exact_n」（用户固定「分N段」时
    「段数少优先」让位于段数硬约束，禁均分）；exact_n 可突破未固定时的 6 段枚举上限。"""
    best = None  # (n, rdiff, spread, pairs, total_frames, real)
    if exact_n is not None:
        n_lo = n_hi = exact_n
    else:
        n_lo, n_hi = min_segs, max_segs
    for n in range(n_lo, n_hi + 1):
        if exact_n is None and n > 6:
            break  # 段数超过 6 不再枚举（15s 段下 6 段已可覆盖 90s；更大 n 由剪枝+声明秒约束自然规避）
        lo, hi = 3 * n, 15 * n
        if declared < lo or declared > hi:
            continue
        for combo in _iter_combos(n, declared):
            frames = [SECS_TO_FRAMES[s] for s in combo]
            total_frames = sum(frames)
            real = total_frames / 24.0
            rdiff = abs(declared - real)
            spread = max(combo) - min(combo)
            if rdiff < 1.0 and (best is None or (n, rdiff, spread) < (best[0], best[1], best[2])):
                best = (n, rdiff, spread, list(zip(combo, frames)), total_frames, real)
    if best is None:
        return None
    n, rdiff, spread, pairs, total_frames, real = best
    return (n, rdiff, pairs, total_frames, real)


def _iter_combos(n, declared):
    """枚举 n 个 3–15s 整秒、和为 declared 的全部非递减分段组合（组合数，去重排列）。

    15s 放宽后 SECS_OPTIONS 从 5 项扩到 13 项，全排列枚举会爆炸；
    用非递减约束按整数划分（composition）展开，只在可行区间内枚举，结果与全排列等价但更快。"""
    if n <= 0:
        return
    lo_s, hi_s = 3, 15

    def rec(parts, remaining, slots, start):
        if slots == 1:
            if start <= remaining <= hi_s:
                yield tuple(parts) + (remaining,)
            return
        for s in range(start, hi_s + 1):
            rest = remaining - s
            if rest < lo_s * (slots - 1) or rest > hi_s * (slots - 1):
                continue
            yield from rec(parts + [s], rest, slots - 1, s)

    yield from rec([], declared, n, lo_s)


def check_frame_budget(head, segs, rep):
    rows = re.findall(r"段\s*(\d+)\s*[｜|]\s*执行填\s*(\d+)\s*帧\s*[｜|]\s*提示词写\s*(\d+)\s*s\s*[｜|]\s*全局\s*([\d.]+)\s*[–—~\-]\s*([\d.]+)\s*s", head)
    if not rows:
        rep.append(("FAIL", "I1", "总控卡未解析到「分段预算表」行（帧数前置格式）"))
        return
    ok = True
    prev_end = 0.0
    for no, frames, secs, g0, g1 in rows:
        frames, secs = int(frames), int(secs)
        if frames not in FRAME_TABLE:
            rep.append(("FAIL", "I1", f"段{no} 帧{frames} 不在整秒配对表（3–15s，向上吸附）"))
            ok = False
        elif FRAME_TABLE[frames] != secs:
            rep.append(("FAIL", "I1", f"段{no} 帧{frames} 应配 {FRAME_TABLE[frames]}s，预算表写 {secs}s"))
            ok = False
        if abs(float(g0) - prev_end) > 0.01:
            rep.append(("FAIL", "I1", f"段{no} 全局起点 {f2s(g0)}s 与上段末尾 {f2s(prev_end)}s 不连续"))
            ok = False
        # 全局跨度必须等于该段整秒（2026-12-16 30s/5段 段5 全局写 20–30s 却配 5s 漏检修订）
        if abs((float(g1) - float(g0)) - secs) > 0.01:
            rep.append(("FAIL", "I1", f"段{no} 全局跨度 {g0}–{g1}s（{f2s(float(g1) - float(g0))}s）≠ 提示词写 {secs}s——全局跨度必须等于该段整秒"))
            ok = False
        prev_end = float(g1)
    total = sum(int(r[1]) for r in rows)
    # I1 扩充：总控卡声明总时长必须等于各段整秒之和（25s v4 实测：声明 25s 只分了 23s，还编"余2s并入尾平台"伪解释）【2026-11-24 v4 修订】
    m_total = re.search(r"总时长[：:]\s*(\d+)\s*s", head)
    if m_total:
        declared = int(m_total.group(1))
        seg_sum = sum(int(r[2]) for r in rows)
        if declared != seg_sum:
            rep.append(("FAIL", "I1", f"总控卡声明总时长 {declared}s ≠ 各段整秒之和 {seg_sum}s（缺 {declared - seg_sum}s——禁止'余Ns并入尾平台'类伪解释：帧数按 17k+5 网格吸附无弹性；须重新分配整秒直至补齐）"))
            ok = False
        # I1 扩充：实际帧时长对账（00035 实测：声明 25s、581 帧实算 24.208s、差 0.79s——旧向上公式超 632、旧就近公式亏 581；现改为向上吸附对齐官方 align_frame_count，实际≥声明；换算公式只保帧数合法、不保总长对齐；整秒之和对账通过≠帧实算对账通过）【2026-11-24 00035 修订】
        real = total / 24.0
        rdiff = abs(declared - real)
        # I1 扩充：组合择优【2026-11-24 组合择优新增】——枚举最小残差组合，替代"按当前拆分执行并接受缓冲"。
        # 10s 误分段包实测：6+4=265 帧=11.04s 残差 1.04s 超限，而 5+5=248 帧=10.33s 残差 0.33s 才是合规最优。
        # 固定段数枚举：总控卡「分段数：N」即用户固定段数，按 exact_n 重新枚举最优（2026-12-16 30s/5段 预算全错修订）
        m_nseg = re.search(r"分段数[：:]\s*(\d+)", head)
        exact_n = int(m_nseg.group(1)) if m_nseg else None
        best = best_combo(declared, exact_n=exact_n)
        if rdiff >= 1.0:
            msg = (f"实际帧时长对账：声明 {declared}s ≠ 帧数实算 {f2s(real)}s（差 {f2s(rdiff)}s）——网格步长 17 帧≈0.71s，整秒组合必有残差，须枚举最小残差组合")
            if best:
                secs_str = "+".join(str(s) for s, _ in best[2])
                msg += (f"；组合择优：{secs_str}={best[3]} 帧={f2s(best[4])}s 残差 {f2s(best[1])}s <1.0s 才是合规最优（当前拆分非最优，应改用此组合）")
            else:
                if exact_n is not None:
                    msg += f"；固定段数 {exact_n} 下机器枚举无 <1.0s 可行组合——须改声明总时长或改段数"
                else:
                    msg += "；机器枚举无 <1.0s 可行组合——须增加段数或改声明总时长"
            rep.append(("FAIL", "I1", msg))
            ok = False
        elif best and best[1] < rdiff - 0.001:
            secs_str = "+".join(str(s) for s, _ in best[2])
            rep.append(("WARN", "I1", f"实际帧时长对账通过（残差 {f2s(rdiff)}s），但存在更优组合 {secs_str}={best[3]} 帧={f2s(best[4])}s 残差 {f2s(best[1])}s——建议择优（非强制）"))
        else:
            rep.append(("PASS", "I1", f"实际帧时长对账：{total} 帧={f2s(real)}s，与声明 {declared}s 残差 {f2s(rdiff)}s <1.0s，且为最小残差组合"))
    if ok:
        rep.append(("PASS", "I1", f"预算表 {len(rows)} 段全配对合规，帧数和 {total}（成片验收：成片总帧数应等于此值，超出即执行侧秒数吸附）"))


def check_time_coverage(seg, rep, budget=None):
    shots, subs = [], []
    for line in seg["text"].splitlines():
        line = line.strip()
        m = SHOT_T.match(line)
        if m:
            shots.append((int(m.group(1)), float(m.group(2)), float(m.group(3))))
        m = SUB_T.match(line)
        if m:
            subs.append((float(m.group(1)), float(m.group(2))))
    if not shots:
        rep.append(("FAIL", "I2", f"段{seg['no']} 未解析到「镜头N｜X–Ys」行"))
        return
    if abs(shots[0][1]) > 0.01:
        rep.append(("FAIL", "I2", f"段{seg['no']} 首镜头起点 {f2s(shots[0][1])}s ≠ 0.0s"))
    prev = shots[0][1]
    for no, a, b in shots:
        if abs(a - prev) > 0.01:
            rep.append(("FAIL", "I2", f"段{seg['no']} 镜头{no} 起点 {f2s(a)}s 与上一镜头末尾 {f2s(prev)}s 有空洞/重叠"))
        prev = b
    last = shots[-1][2]
    # 【2026-11-24 00035 修订】原要求段末整秒收尾；现允许 0.5s 步长（镜头切至 X.5s 适配段实际帧秒 6.583/5.167 等）
    if abs(last * 2 - round(last * 2)) > 0.001:
        rep.append(("FAIL", "I2", f"段{seg['no']} 段末 {f2s(last)}s 非 0.5s 步长（原整秒收尾已放宽，适配 00035 帧实算时间轴）"))
    for a, b in subs:
        if b <= a:
            rep.append(("FAIL", "I2", f"段{seg['no']} 子段 {f2s(a)}–{f2s(b)}s 区间非法（b≤a）"))
    rep.append(("PASS", "I2", f"段{seg['no']} 镜头链 0.0→{f2s(last)}s 连续整秒收尾"))
    # I2 扩充：镜头时间轴末值不得超段实际秒（00035 实测：旧 158 封顶口径下 7s 段实际 6.58s，镜头3 写至 7.0s，末 0.4s 内容被吃掉，段尾平台提前落地→衔接缝节奏压缩感；现 7s=175 帧=7.29s）【2026-11-24 00035 修订】
    # 【2026-11-24 10s 分段2 新探针修订：段内前 3 行无「执行填N帧」时回退用总控卡预算表帧数——新包形制把帧数只写在预算表，段内不重复，导致超限检查被静默跳过（实测段2 镜头链 0→10s 塞进 124 帧=5.17s 的段）；同时把音效/子段时间戳并入超限判定（音效行同写至 10.0s）】
    m_f = re.search(r"执行填\s*(\d+)\s*帧", seg.get("title", "") + "\n" + "\n".join(seg["text"].splitlines()[:3]))
    frames_ref, src = None, "段内"
    if m_f:
        frames_ref = int(m_f.group(1))
    elif budget and seg["no"] in budget:
        frames_ref = int(budget[seg["no"]])
        src = "总控卡预算表"
    if frames_ref:
        real_sec = frames_ref / 24.0
        tmax = last
        for a, b in subs:
            if b > tmax:
                tmax = b
        over = tmax - real_sec
        if over > 0.01:
            rep.append(("FAIL", "I2", f"段{seg['no']} 镜头/音效时间轴最大末值 {f2s(tmax)}s 超段实际秒 {f2s(real_sec)}s（{frames_ref}帧/24fps，帧数取自{src}，超 {f2s(over)}s）——被吃内容导致段尾平台提前落地、衔接节奏压缩；镜头/音效末值须 ≤ 段实际秒（如 175 帧段切至 7.0s、124 帧段切至 5.0s）"))
        else:
            rep.append(("PASS", "I2", f"段{seg['no']} 镜头/音效时间轴最大末值 {f2s(tmax)}s ≤ 段实际秒 {f2s(real_sec)}s（帧数取自{src}）"))


def check_binding(head, segs, rep):
    """I3 绑定标签。【2026-11-27 公共信息上收修订；2026-12-04 绑定下沉修订】
    分段包新格式（绑定下沉）：各段自带「参考图绑定（本段绑定…）」块，只登记/绑定本段
    实际投喂的参考图子集——@ImageN=本段绑定子集按公共上传顺序从 1 重新连续编号；
    段间绑定块差异属合法设计（各段绑定子集不同），跨段一致性按「图N」（公共区上传顺序）
    核对：同一公共图在各段绑定块的映射描述须逐字一致。
    旧格式（总控卡「公共参考图绑定区」上收）：公共绑定只在总控卡写一次并在此校验。
    单份提示词：沿用段内绑定区块口径。"""
    pub = get_public_binding_block(head)
    if pub is None:
        # 单份/新格式（绑定下沉）/旧格式路径：段内绑定区块口径
        blocks = {}
        missing = []
        for seg in segs:
            blk = get_binding_block(seg["text"])
            if blk is None:
                missing.append(seg["no"])
                continue
            nums = [int(n) for n in re.findall(r"@Image(\d+)（", blk)]
            if nums != list(range(1, len(nums) + 1)):
                rep.append(("FAIL", "I3", f"段{seg['no']} @Image 编号非从 1 连续：{nums}（绑定下沉：@ImageN=本段绑定子集本地编号，从 1 连续、禁沿用全片全局编号跳号）"))
            if "标签用途映射" not in blk:
                rep.append(("FAIL", "I3", f"段{seg['no']} 绑定区块缺「标签用途映射」行"))
            for n in nums:
                if f"@Image{n} 锁定" not in blk:
                    rep.append(("WARN", "I3", f"段{seg['no']} 映射行缺 @Image{n} 的锁定条目"))
            blocks[seg["no"]] = blk
        if not blocks:
            rep.append(("FAIL", "I3", f"段{missing} 全部缺「参考图绑定」区块——无任何参考图绑定行，绑定下沉后各段须自带绑定块（本段未绑定任何图除外）"))
            return
        if missing:
            rep.append(("WARN", "I3", f"段{missing} 缺「参考图绑定」区块——绑定下沉：本段未绑定任何参考图属合法省略；若该段实际绑定有图，须补（本段登记+绑定行+映射）"))
        # 跨段「图N」一致性（绑定下沉配套）：同一公共图在各段绑定块的映射描述须逐字一致
        frag = {}
        for seg in segs:
            for mm in re.finditer(r"@Image\d+\s*锁定\s*图(\d+)([^；;\n]*)", seg["text"]):
                gno = int(mm.group(1))
                gfrag = mm.group(2).strip()
                frag.setdefault(gno, {}).setdefault(gfrag, []).append(seg["no"])
        drift = [gno for gno, variants in frag.items() if len(variants) > 1]
        for gno in drift:
            seg_lists = [v for vs in frag[gno].values() for v in vs]
            rep.append(("WARN", "I3", f"公共图{gno} 跨段绑定描述不一致（出现于段{seg_lists}）——各段绑定子集不同属合法，但同一公共图的映射描述须逐字一致"))
        # 段内「图N」本地重编号越界检查【2026-12-05 段内本地图号修订】：段内出现的「图N」序号
        #   必须 ≤ 本段绑定图数（登记条数），禁出现超出本段图数的全局上传序号（本段2图却冒「图4」）。
        for seg in segs:
            blk = blocks.get(seg["no"])
            if blk is None:
                continue
            # 本段登记条数：从「参考图登记（本段）/参考图登记」行的 @ImageN=… 条目数取（优先本段登记行，回退绑定块内登记行）
            reg_line = ""
            for line in seg["text"].splitlines():
                if "参考图登记" in line:
                    reg_line = line
                    break
            reg_cnt = len(re.findall(r"@Image\d+", reg_line)) if reg_line else 0
            if reg_cnt <= 0:
                # 无登记行则回退用绑定行数（@ImageN（…）条目数）作为本段图数上限
                reg_cnt = len(re.findall(r"@Image(\d+)（", blk))
            # 段内所有「图N」序号（绑定块内 + 正文/镜头/映射行里的「图N」称谓）
            gnums = [int(n) for n in re.findall(r"图(\d+)", seg["text"])]
            if gnums:
                gmax = max(gnums)
                if gmax > reg_cnt:
                    rep.append(("FAIL", "I3", f"段{seg['no']} 出现「图{gmax}」但本段仅绑定 {reg_cnt} 图——段内「图N」必须为本段本地重编号（图1..图{reg_cnt}），禁出现全局上传序号（本段2图却冒「图{gmax}」即越界）"))
        if not drift and frag:
            all_nums = [int(n) for b in blocks.values() for n in re.findall(r"@Image(\d+)（", b)]
            top = max(all_nums) if all_nums else 0
            rep.append(("PASS", "I3", f"{len(blocks)} 段绑定块（绑定下沉：本段绑定子集本地编号 @Image1..{top}），{len(frag)} 张公共图跨段映射一致"))
        return
    # I19 公共上收模式：公共绑定区在总控卡校验一次
    nums = [int(n) for n in re.findall(r"@Image(\d+)（", pub)]
    if nums != list(range(1, len(nums) + 1)):
        rep.append(("FAIL", "I3", f"总控卡公共参考图绑定区 @Image 编号非从 1 连续：{nums}"))
    else:
        rep.append(("PASS", "I3", f"公共参考图绑定区 @Image1..{max(nums) if nums else 0} 连续（总控卡承载，段内不重复）"))
    if "参考图登记" not in pub:
        rep.append(("FAIL", "I3", "总控卡公共参考图绑定区缺「参考图登记」行"))
    if "标签用途映射" not in pub:
        rep.append(("FAIL", "I3", "总控卡公共参考图绑定区缺「标签用途映射」行"))
    else:
        for n in nums:
            if f"@Image{n} 锁定" not in pub:
                rep.append(("WARN", "I3", f"公共参考图绑定区映射行缺 @Image{n} 的锁定条目"))
    pub_max = max(nums) if nums else 0
    add_lines = {}
    for seg in segs:
        if get_binding_block(seg["text"]) is not None:
            rep.append(("FAIL", "I3", f"段{seg['no']} 含整块「参考图绑定」区——公共绑定已上收总控卡（I19），段内不得重复公共绑定区块"))
            continue
        for line in get_seg_binding_lines(seg["text"]):
            n = int(re.match(r"[-*]\s*@Image(\d+)（", line).group(1))
            if n <= pub_max:
                rep.append(("FAIL", "I3", f"段{seg['no']} 段内绑定 @Image{n} 与公共区槽位重复——公共绑定行不得在段内重复（I19），段内只写首次登场的新槽位"))
            else:
                add_lines.setdefault(n, {}).setdefault(line, []).append(seg["no"])
                if f"@Image{n} 锁定" not in seg["text"]:
                    rep.append(("WARN", "I3", f"段{seg['no']} 新增绑定 @Image{n} 无对应「标签用途映射」条目（段内须补「@Image{n} 锁定图N…」映射）"))
    add_nums = sorted(add_lines.keys())
    if add_nums and add_nums != list(range(pub_max + 1, pub_max + 1 + len(add_nums))):
        rep.append(("FAIL", "I3", f"段内新增绑定编号 {add_nums} 未接续公共区 {pub_max} 连续编号（跳号）"))
    for n, variants in add_lines.items():
        if len(variants) > 1:
            seg_lists = [v for vs in variants.values() for v in vs]
            rep.append(("WARN", "I3", f"段内新增绑定 @Image{n} 跨段不逐字一致（出现于段{seg_lists}）——同槽位新增行在出现的各段间须逐字一致"))
    if not add_lines:
        rep.append(("PASS", "I3", "段内零重复公共绑定，各段只含差异内容（公共绑定由总控卡承载，投喂时拼接）"))


def check_tone(head, segs, rep):
    # 总控卡基调区合法形态：①同行「- 整体基调逐字复制区：{文本}」②「- 整体基调逐字复制区：」换行后「整体基调：{文本}」
    # 【2026-11-24 误报修复：兼容两种形态】
    master = None
    m = re.search(r"整体基调逐字复制区[：:]\s*(.+?)$", head, re.M)
    if m and m.group(1).strip():
        master = m.group(1).strip()
    else:
        m2 = re.search(r"整体基调逐字复制区[：:][^\n]*\n\s*(?:[-*]\s*)?(?:整体基调[：:])?\s*(.+?)$", head, re.M)
        if m2 and m2.group(1).strip():
            master = m2.group(1).strip()
    if master:
        # 剥离可能被吞进 master 的「整体基调：」/「- 」前缀（\s* 会跨换行）
        master = re.sub(r"^(?:[-*]\s*)?(?:整体基调[：:])?\s*", "", master).strip()
    if not master:
        rep.append(("FAIL", "I5", "总控卡缺「整体基调逐字复制区」行"))
        return
    # 【2026-11-27 公共信息上收修订：基调上收总控卡（I19），段内不应再写——
    #   一致的段=旧格式冗余 WARN（不拦旧包），不一致的段=口径分裂 FAIL】
    dup, diff = [], []
    for seg in segs:
        t = get_tone(seg["text"])
        if t is None:
            continue
        if t == master:
            dup.append(seg["no"])
        else:
            diff.append(seg["no"])
    if diff:
        rep.append(("FAIL", "I5", f"段{diff} 整体基调与总控卡基调区不一致（公共基调已上收总控卡：一致的段也不应再写，不一致即口径分裂）"))
    if dup:
        rep.append(("WARN", "I5/I19", f"段{dup} 重复整体基调（逐字一致但属冗余）——公共基调已上收总控卡「整体基调逐字复制区」，段内不应重复，投喂时由公共块拼接"))
    if not dup and not diff:
        rep.append(("PASS", "I5", f"{len(segs)} 段均未重复整体基调（公共基调由总控卡承载，投喂时拼接）"))


def check_reentry(segs, rep):
    hits, seen = [], set()
    for seg in segs[1:]:
        body = get_body_lines(seg["text"])
        for line in body.splitlines():
            line = line.strip()
            for w in REENTRY_WORDS:
                if w in line and (seg["no"], w, line) not in seen:
                    seen.add((seg["no"], w, line))
                    hits.append((seg["no"], w, line[:60]))
    if hits:
        for no, w, ctx in hits:
            rep.append(("WARN", "I6", f"段{no} 疑似承接区/正文重触发措辞「{w}」：{ctx}…（承接区只写完成态保持）"))
    else:
        rep.append(("PASS", "I6", "未检出「重新/再次/又一遍」类重触发措辞"))


def check_verb_uniqueness(segs, rep):
    full_body = "\n".join(get_body_lines(s["text"]) for s in segs)
    for v in ACTION_VERBS:
        n = full_body.count(v)
        if n >= 2:
            rep.append(("WARN", "I7", f"动作动词「{v}」全包出现 {n} 次动作态（I7 上限 1 次，偷看被抓类豁免至 2；其余应改写为状态延续）"))
    rep.append(("PASS", "I7", "事件唯一性计数完成（上方 WARN 为计数命中，含合法例外，按提示复核）"))


def check_dialog(segs, rep, common_neg=""):
    """I9 台词一致。【2026-11-27 公共信息上收修订】
    台词口径声明（无台词/口型同步）上收总控卡公共负面约束基线后，
    口径判据改为「公共基线 + 段内文本」合并口径；正文开口词检查仍只查段内正文。"""
    bad = []
    for seg in segs:
        body = get_body_lines(seg["text"])
        for w in LIP_WORDS:
            if w in body:
                bad.append((seg["no"], w))
    # 台词口径一致性【2026-11-24 克苏鲁包修订：段3 自造台词"这、这是什么东西？"且音效行复述台词，其余三段声明无台词——I9 只查"声明无台词段的正文开口词"，声明有台词段免查，但包内口径分裂=台词是生成侧自加非用户指令；全包台词口径须统一】
    def stance(seg):
        return (common_neg + "\n" + seg["text"]) if common_neg else seg["text"]
    has_dialog_segs = [seg["no"] for seg in segs if ("台词" in stance(seg) and "无台词" not in stance(seg) and "不生成清晰说话口型" not in stance(seg))]
    no_dialog_segs = [seg["no"] for seg in segs if ("无台词" in stance(seg) or "不生成清晰说话口型" in stance(seg))]
    if has_dialog_segs and no_dialog_segs:
        rep.append(("FAIL", "I9", f"包内台词口径分裂：段{has_dialog_segs} 含台词/口型同步描述，段{no_dialog_segs} 声明无台词——台词须来自用户指令；用户未给台词时全包统一无台词（台词段改写为喉结滚动/倒吸气/瞳孔收缩等替代轨道）"))
    for no, w in bad:
        rep.append(("FAIL", "I9", f"段{no} 无台词场景正文含开口类动作词「{w}」（灰区词诱导凭空台词）"))
    if not bad:
        nd = sum(1 for s in segs if "无台词" in stance(s))
        rep.append(("PASS", "I9", f"{nd}/{len(segs)} 段声明无台词，正文未检出开口类动作词"))


def check_dialog_budget(segs, rep):
    """I20 台词时长与气口预算（WARN 级）：语速超限、真空措辞、长句无气口、段尾台词未落气口。
    【2026-11-27 台词时长预算修订】15s 天气播报 5 段实测：段2-5 各 6-9 字压进 0.8s 窗口（10+字/秒），
    模型不遵守压缩窗口、按自然语速（约4-5字/秒）把台词拉长占满整段，台词后约1.2s 真空区即兴编词——
    段4 全段胡话、段5 复述段4 台词。窗口过短既无效又制造"在说但没词"的诱导区。
    【2026-11-27 通用化修订】语速按语体/情绪取档、气口按标点取档（references/dialog-pacing.md），
    故除窗口语速外，另查「长句无停顿标点」与「非末段段尾台词未以句末标点收口」两类气口缺失。"""
    QUOTE_RE = re.compile(r"[“\"「]([^”\"」]{2,})[”\"」]")
    VACUUM_WORDS = ("语速平稳过渡", "语气平稳过渡")
    INTERNAL_PAUSE = "，。！？…、；：—"
    SENT_END = "。！？…～~"
    overfast, vacuum, no_breath, cut_end = [], [], [], []
    for i, seg in enumerate(segs):
        body = get_body_lines(seg["text"])
        lines = [l.strip() for l in body.splitlines() if l.strip()]
        last_dialog_line = None
        for line in lines:
            if QUOTE_RE.search(line):
                last_dialog_line = line
        for line in lines:
            s = line
            m_time = SUB_T.match(s)
            if not m_time:
                continue
            a, b = float(m_time.group(1)), float(m_time.group(2))
            window = b - a
            if window <= 0:
                continue
            if any(w in s for w in VACUUM_WORDS):
                vacuum.append((seg["no"], s[:40]))
            for qm in QUOTE_RE.finditer(s):
                text = qm.group(1)
                # 字数：去空白与标点后按字符计（中文1字1符，数字按字符数≈口语读音字数）
                chars = len(re.sub(r"\W+", "", text))
                if chars <= 0:
                    continue
                speed = chars / window
                if speed > 5.0:
                    overfast.append((seg["no"], text, chars, window, speed))
                # 气口：较长台词无任何停顿标点 → 一口气读完，无呼吸点
                if chars >= 12 and not any(p in text for p in INTERNAL_PAUSE):
                    no_breath.append((seg["no"], text, chars))
        # 段尾台词未落气口：非末段的最后一条引号台词未以句末标点收口 → 疑似在段界被切断
        if last_dialog_line is not None and i < len(segs) - 1:
            qms = list(QUOTE_RE.finditer(last_dialog_line))
            if qms and not qms[-1].group(1).endswith(tuple(SENT_END)):
                cut_end.append((seg["no"], qms[-1].group(1)))
    for no, text, chars, window, speed in overfast[:10]:
        tail = "…" if len(text) > 20 else ""
        rep.append(("WARN", "I20", f"段{no} 台词「{text[:20]}{tail}」{chars}字压在 {f2s(window)}s 说话窗口（{f2s(speed)}字/秒）——自然播报约4-5字/秒，窗口过短模型不遵守，会按自然语速拉长占满整段并诱发真空区即兴台词；说话窗口应 ≥ 台词字数÷5字/秒，或加长时段/删减台词"))
    if not overfast:
        rep.append(("PASS", "I20", "各段台词说话窗口语速 ≤5字/秒（无窗口过短提示）"))
    for no, text, chars in no_breath[:10]:
        tail = "…" if len(text) > 20 else ""
        rep.append(("WARN", "I20", f"段{no} 台词「{text[:20]}{tail}」{chars}字无任何停顿标点——一口气读完无气口，不符合自然说话节奏；应在语义停顿处断句并配气口（逗号≈0.2-0.3s、句号≈0.4-0.6s）"))
    if not no_breath:
        rep.append(("PASS", "I20", "台词均含停顿标点（无长句无气口提示）"))
    for no, text in cut_end[:10]:
        tail = "…" if len(text) > 20 else ""
        rep.append(("WARN", "I20", f"段{no} 末台词「{text[:20]}{tail}」未以句末标点（。！？…）收口——疑似在段界被切断；段界应落在气口处，每段末台词须收口完整，不留半句给下段"))
    if not cut_end:
        rep.append(("PASS", "I20", "非末段段尾台词均以句末标点收口（无段界切断提示）"))
    for no, ctx in vacuum[:10]:
        rep.append(("WARN", "I20", f"段{no} 台词后时段含真空措辞「{ctx}…」——\"在说但没词\"的含糊描写，模型会读作即兴编词许可（15s 天气播报实测段2-5 该措辞致段4 胡话）；应改为\"双唇合拢、保持安静，仅余呼吸与环境底噪\"等明确收口措辞"))
    if not vacuum:
        rep.append(("PASS", "I20", "未检出台词后真空措辞"))


def check_camera_continuity(segs, rep):
    """I21 景别机位段间连续：段末镜头景别 vs 下段首镜头景别一致；承接区显式锁景别，禁软引用；段内禁 ping-pong 横跳。
    【2026-11-27 景别连续修订】15s 天气播报5段实测：每段"中景承接→近景播报"重复切换，
    段末近景与下段头中景错位，拼接点硬切致画面抽搐；承接区写"机位与上段末一致"软引用、
    正文写"端坐姿态"全身画面语言，H3 生成中景而非上段末近景。
    【2026-11-27 通用化修订】景别由叙事功能决定、允许多景别，故仅拦"无叙事驱动的 A→B→A 横跳"，
    不拦段内单向景别推进（全景→中景→近景）与全片单景别。"""
    CAMERA_WORDS = ("近景", "中景", "特写", "全景", "远景", "中近景", "中远景", "半身", "全身")
    SOFT_REF = ("与上段末一致", "机位一致")
    seg_shots = []
    for seg in segs:
        body = get_body_lines(seg["text"])
        shots = []
        for p in re.split(r"(?=^镜头\s*\d+\s*[｜|])", body, flags=re.M):
            m = re.match(r"镜头\s*(\d+)\s*[｜|]", p)
            if not m:
                continue
            shot_no = int(m.group(1))
            cam = next((w for w in CAMERA_WORDS if w in p), None)
            shots.append((shot_no, cam, p))
        seg_shots.append((seg["no"], shots))
    jump, soft, pingpong = [], [], []
    for seg_no, shots in seg_shots:
        cams = [c for _, c, _ in shots if c]
        # A→B→A（或 A→B→A→B 前段）即无叙事驱动的横跳；单向推进（A→B→C）不拦
        for k in range(len(cams) - 2):
            if cams[k] == cams[k + 2] and cams[k] != cams[k + 1]:
                pingpong.append((seg_no, cams))
                break
    for i in range(len(seg_shots) - 1):
        seg_no, shots = seg_shots[i]
        next_no, next_shots = seg_shots[i + 1]
        if not shots or not next_shots:
            continue
        last_cam, first_cam = shots[-1][1], next_shots[0][1]
        if last_cam and first_cam and last_cam != first_cam:
            jump.append((seg_no, next_no, last_cam, first_cam))
        first_text = next_shots[0][2]
        if any(w in first_text for w in SOFT_REF) and not first_cam:
            soft.append(next_no)
    for a, b, ca, cb in jump:
        rep.append(("WARN", "I21", f"段{a}末景别「{ca}」与段{b}首景别「{cb}」不一致——段边界景别跳变致拼接硬切；景别切换应在段内完成、段末停在目标景别后下段直接延续"))
    if not jump:
        rep.append(("PASS", "I21", "各段间景别衔接一致（段末景别=下段首景别，或未声明景别）"))
    for no, cams in pingpong:
        # 【2026-12-16 升级 FAIL】A→B→A 横跳=无叙事驱动的景别反复，判定已排除单向推进与单景别，
        #   是「技术分镜」最典型废片病症，从 WARN 提为硬门槛。
        rep.append(("FAIL", "I21", f"段{no} 景别序列「{'→'.join(cams)}」出现 A→B→A 横跳——无叙事驱动的景别反复，易致画面抽搐；应由叙事节拍驱动单向变化，或在段内落定后保持"))
    if not pingpong:
        rep.append(("PASS", "I21", "各段内景别无 A→B→A 横跳（单向推进或单景别不拦）"))
    for no in soft:
        rep.append(("WARN", "I21", f"段{no} 承接区含「机位与上段末一致」软引用但无显式景别词——H3 按正文实质描述生成景别、软引用失效（15s 天气播报实测承接区软引用+正文端坐姿态，生成中景而非上段末近景）；应显式写景别如「近景，面部与肩部占据画面主体」"))
    if not soft:
        rep.append(("PASS", "I21", "承接区均显式锁定景别，或未使用软引用"))


def check_hook_chain(head, segs, rep):
    """I22 钩子链与跨段故事逻辑（启发式 WARN，叙事语义不可硬判）。
    【2026-12-05 钩子链设计新增】剧情/多段包：每段结尾应埋一个未决信息（钩子），
    下段开头兑现；禁每段写成自足闭合的孤立短片。仅当分段包含「钩子链清单」时核对
    「抛→接」对应是否齐全；无清单且段数≥2 时，查段尾稳定态是否带未决信息句式（启发式提示）。"""
    # 钩子链清单解析：总控卡「钩子链清单」逐行「段N→段N+1：…抛…→…接…」
    hook_lines = re.findall(r"钩子链清单[：:]?(.*?)(?=\n\s*(?:[-*]\s*)?(?:整体基调|参考图绑定|切点清单|冲击帧|峰值|负面约束|分段预算表)[：:]|\Z)", head, re.S)
    has_list = bool(hook_lines)
    if not has_list:
        # 无钩子链清单：剧情多段包提示性 WARN（不硬拦——纯动作/单一变身包本就不强制钩子链）
        if len(segs) >= 2:
            rep.append(("WARN", "I22", "分段包未设「钩子链清单」——剧情/有起承转合类应在总控卡补逐段「抛钩→接钩」对应，确保每段结尾有未决信息、下段开头兑现（纯动作/单一变身/对峙可豁免）；细节见 references/hook-and-logic-design.md"))
        return
    # 有清单：核对「抛→接」段号连续覆盖
    body = hook_lines[0]
    pairs = re.findall(r"段\s*(\d+)\s*[→\-—>]\s*段\s*(\d+)", body)
    if not pairs:
        rep.append(("WARN", "I22", "「钩子链清单」存在但未解析到「段N→段N+1」对应行——应按「段1→段2：抛X→接X」格式逐段写明"))
        return
    seg_nos = sorted({s["no"] for s in segs})
    covered_from = [int(a) for a, _ in pairs]
    # 段N（N≥1 且非末段）都应有抛钩条目
    expect = [n for n in seg_nos if n < max(seg_nos)]
    missing = [n for n in expect if n not in covered_from]
    if missing:
        rep.append(("WARN", "I22", f"钩子链清单缺段{missing} 的抛钩条目（这些段结尾未声明钩子，可能写成自足闭合段、无追看动力）"))
    # 抛→接 配对是否相邻连续（段N 抛钩应接给段N+1）
    nonadj = [(a, b) for a, b in pairs if int(b) != int(a) + 1]
    if nonadj:
        rep.append(("WARN", "I22", f"钩子链存在非相邻配对 {nonadj}——抛钩应紧接下一段兑现（段N 抛→段N+1 接），跨段跳接会切断追看节奏"))
    if not missing and not nonadj:
        rep.append(("PASS", "I22", f"钩子链清单覆盖 {len(pairs)} 组「抛→接」、相邻连续，跨段叙事咬合齐全"))


def check_camera_overload(segs, rep):
    """I23 运镜数量（启发式 WARN）：一个镜头内塞多种运镜=等于没运镜，观众感受不到任何一个。
    【2026-12-05 镜头语言语义新增】hook-and-logic-design.md 2.3 铁律：一个节奏单元一个主运镜，
    最多一个物理连续的第二运动。这里检测单个镜头块内同时出现 ≥2 个「互斥」的运镜动词
    （推近/拉远/环绕/横移/升降/甩镜/摇臂/急推/子弹时间/螺旋/翻滚/俯仰摇等）。
    注：固定机位是「无运镜」，不计入冲突；跟拍与横移常伴生，属「物理连续第二运动」故放宽。"""
    # 运镜动词（互斥型，一个镜头应只出现其一）
    MOTION_VERBS = ("推近", "拉远", "环绕", "横移", "升降", "甩镜", "摇臂", "急推", "子弹时间",
                    "螺旋", "翻滚", "俯摇", "仰摇", "上摇", "下摇", "移焦", "希区柯克", "变焦推", "变焦拉", "航拍", "无人机")
    hit_any = False
    for seg in segs:
        body = get_body_lines(seg["text"])
        if not body:
            continue
        groups = re.split(r"(?=^镜头\s*\d+)", body, flags=re.M)
        for g in groups:
            m = re.match(r"镜头\s*(\d+)", g)
            if not m:
                continue
            shot = int(m.group(1))
            found = [v for v in MOTION_VERBS if v in g]
            if len(found) >= 2:
                hit_any = True
                # 【2026-12-16 升级 FAIL】一个镜头塞 ≥2 种互斥运镜等于没运镜；
                #   MOTION_VERBS 全为互斥型，跟拍+横移类物理连续第二运动已放宽，判定精准，从 WARN 提为硬门槛。
                rep.append(("FAIL", "I23", f"段{seg['no']} 镜头{shot} 同时出现 {len(found)} 种运镜「{'、'.join(found)}」——一个节奏单元一个主运镜，塞多种运镜等于没运镜；应保留一个主运镜、其余删去或拆到后续镜头"))
    if not hit_any:
        rep.append(("PASS", "I23", "各镜头均未出现多种互斥运镜并存（一个镜头一个主运镜）"))


def check_dangling_gaze(segs, rep):
    """I23 悬空视线（启发式 WARN）：角色看向画外某方向后，下一镜必须给出「看到了什么」。
    【2026-12-05 镜头语言语义新增】hook-and-logic-design.md 2.4 视线引导铁律：只写「她望向远方」
    却不给远方内容=悬空视线，观众困惑（除非是刻意的悬念钩）。
    这里检测：某镜头出现「望向/看向/抬头望/凝视着/目光投向 + 画外/远方/上方/门外/窗外」，
    但同一镜头内或紧邻下一镜头没有「看到的内容」（除非段末为悬念钩）。"""
    GAZE_WORDS = ("望向", "看向", "抬头望", "抬头看", "凝视着", "凝视", "目光投向", "目光转向",
                  "望向画外", "看向画外", "望向远方", "看向远方", "望门外", "看向门外", "望窗外", "看向窗外")
    REVEAL_WORDS = ("只见", "映入眼帘", "看到", "看清", "显现", "出现", "原来是", "赫然")
    hit_any = False
    for seg in segs:
        body = get_body_lines(seg["text"])
        if not body:
            continue
        groups = re.split(r"(?=^镜头\s*\d+)", body, flags=re.M)
        shots = []
        for g in groups:
            m = re.match(r"镜头\s*(\d+)", g)
            if m:
                shots.append((int(m.group(1)), g))
        for i, (shot_no, g) in enumerate(shots):
            has_gaze = any(w in g for w in GAZE_WORDS)
            if not has_gaze:
                continue
            # 本镜头内已揭示 → 不算悬空
            if any(w in g for w in REVEAL_WORDS):
                continue
            # 紧邻下一镜头揭示 → 不算悬空
            next_reveals = False
            if i + 1 < len(shots):
                next_reveals = any(w in shots[i + 1][1] for w in REVEAL_WORDS)
            if next_reveals:
                continue
            hit_any = True
            rep.append(("WARN", "I23", f"段{seg['no']} 镜头{shot_no} 出现「望向/凝视画外」但后续未给出看到的内容——悬空视线令观众困惑；应在本镜或下一镜写清「看到了什么」，除非这是刻意的悬念钩（段末悬念钩可豁免）"))
    if not hit_any:
        rep.append(("PASS", "I23", "未检出悬空视线（望向/凝视后均有揭示，或无视线引导镜头）"))


def check_state_inheritance(segs, rep):
    """I25 段间状态继承（启发式 WARN）：灯光/服装造型/情感弧线的跨段连续。
    【2026-12-05 段间状态继承新增】补充 continuity-ledger（物理状态）与 I22（叙事因果）之外的空白：
    (1) 灯光突变：上段「冷调/夜/昏暗」等灯光锚，下段无过渡直接变「暖调/白昼/明亮」，且无转变词（入夜/天亮）；
    (2) 服装/造型突变：上段出现「长发/红衣/披风」等造型锚，下段无因变成「短发/白衣/无披风」，且无「剪发/换衣」调度；
    (3) 情感弧线断裂：上段末「愤怒/哭泣/激动」等强情绪，下段承接区无过渡直接「平静/微笑」，且无「冷静下来/擦泪」过渡词。
    均仅 WARN——段间可能因省略而跳变（明确省略允许），按提示复核是否写了过渡调度。"""
    LIGHT_COOL = ("冷调", "冷灰", "冷光", "冷暗", "夜", "昏暗", "暗淡", "幽暗", "昏黄", "暗紫", "压暗", "暗沉", "冷黑", "黑影")
    LIGHT_WARM = ("暖调", "暖光", "白昼", "明亮", "阳光", "金辉", "晨光", "亮起", "昼")
    LIGHT_TRANS = ("入夜", "天亮", "天黑", "黎明", "黎明", "转暗", "转亮", "灯亮", "天亮")
    COSTUME = ("长发", "短发", "红衣", "白衣", "披风", "斗篷", "长裙", "短裙", "铠甲", "西装", "马尾", "盘发", "散发", "戴帽", "帽子", "眼镜", "口罩", "耳环", "项链", "戒指", "手套", "靴子", "布鞋", "高跟鞋")
    COSTUME_TRANS = ("剪发", "剪短", "换衣", "换装", "脱下", "披上", "戴上", "摘下", "卸下", "更衣", "换发型", "束发", "散开")
    EMOTION_HIGH = ("愤怒", "暴怒", "哭泣", "泪流", "痛哭", "激动", "嘶吼", "怒吼", "崩溃", "绝望", "狂笑", "恐惧", "惊恐", "颤抖")
    EMOTION_LOW = ("平静", "冷静", "微笑", "浅笑", "淡然", "安详", "放松", "释然", "轻松")
    EMOTION_TRANS = ("冷静下来", "平复", "擦泪", "抹泪", "止住眼泪", "深吸一口气", "平复呼吸", "缓过来", "恢复平静", "镇定")
    hit_any = False
    for i in range(len(segs) - 1):
        a, b = segs[i], segs[i + 1]
        ta = get_body_lines(a["text"])
        tb = get_body_lines(b["text"])
        if not ta or not tb:
            continue
        # (1) 灯光：上段冷、下段暖，且无转变词
        if any(w in ta for w in LIGHT_COOL) and any(w in tb for w in LIGHT_WARM) and not any(w in tb for w in LIGHT_TRANS):
            hit_any = True
            rep.append(("WARN", "I25", f"段{a['no']}→段{b['no']} 灯光疑似突变：上段冷调/昏暗，下段直接暖调/明亮且无「入夜/天亮/灯亮」等转变词——灯光状态应写显式过渡，否则拼接处光色跳变突兀"))
        # (2) 服装造型：上段出现某造型、下段消失，且无换装调度（仅对「发型/披风/眼镜」等强可辨项做启发）
        for item in ("长发", "短发", "披风", "斗篷", "眼镜", "口罩", "马尾", "盘发", "帽子", "铠甲", "高跟鞋"):
            if item in ta and item not in tb:
                if not any(w in tb for w in COSTUME_TRANS):
                    hit_any = True
                    rep.append(("WARN", "I25", f"段{a['no']}→段{b['no']} 造型「{item}」疑似无因消失（上段有、下段无，且无剪发/换衣/摘下等调度）——造型状态应跨段继承，除非剧情明示改变"))
        # (3) 情感弧线：上段末强情绪、下段无过渡直接平静
        if any(w in ta for w in EMOTION_HIGH) and any(w in tb for w in EMOTION_LOW) and not any(w in tb for w in EMOTION_TRANS):
            hit_any = True
            rep.append(("WARN", "I25", f"段{a['no']}→段{b['no']} 情感弧线疑似断裂：上段强情绪（愤怒/哭泣/激动），下段直接平静/微笑且无「冷静下来/擦泪/平复」过渡——情绪应写显式过渡或省略说明，否则角色情绪无因跳变"))
    if not hit_any:
        rep.append(("PASS", "I25", "段间灯光/造型/情感状态未见无过渡突变（跨段继承正常，或已写显式转变调度）"))


def check_cinematic(segs, rep):
    """I26 电影镜头美学（启发式 WARN）：只拦确定性可判的审美纪律翻车，不判「美不美」。
    【2026-12-05 镜头美学新增】cinematic-aesthetics.md 铁律：一场戏一个色彩主张、一个构图主导主张、
    焦段基调统一，禁无理由横跳。这里检测同一段内：
    (1) 光色主张横跳：同段既出现冷调词又出现暖调词（且无入夜/天亮等转变词）；
    (2) 构图主张冲突：同段既出现「对称」又出现「斜角/荷兰角」这类相反构图（一个镜头一个主导主张）。
    仅 WARN——可能因剧情明示转变而合法，按提示复核。"""
    COLOR_COOL = ("冷调", "冷灰", "冷光", "冷暗", "冷白", "冷蓝", "低饱和", "去饱和", "暗调", "幽暗", "昏暗", "冷峻")
    COLOR_WARM = ("暖调", "暖光", "暖黄", "暖金", "金辉", "高饱和", "橙红", "暖色", "金黄", "明亮")
    COLOR_TRANS = ("入夜", "天亮", "天黑", "黎明", "转暗", "转亮", "灯亮", "转暖", "转冷", "日夜交替")
    # 相反构图对
    COMPOSITION_CONFLICT = (("对称", "斜角"), ("对称", "荷兰角"), ("对称", "手持"), ("负空间", "对称"))
    hit_any = False
    for seg in segs:
        body = get_body_lines(seg["text"])
        if not body:
            continue
        # (1) 光色横跳：同段冷+暖并存，且无转变词
        if any(w in body for w in COLOR_COOL) and any(w in body for w in COLOR_WARM) and not any(w in body for w in COLOR_TRANS):
            hit_any = True
            rep.append(("WARN", "I26", f"段{seg['no']} 光色主张疑似横跳：同段既出现冷调词又出现暖调词，且无「入夜/天亮/转暖」等转变词——一场戏一个色彩主张，禁无理由跨镜换色温"))
        # (2) 构图冲突：同段出现相反构图对
        for ca, cb in COMPOSITION_CONFLICT:
            if ca in body and cb in body:
                hit_any = True
                rep.append(("WARN", "I26", f"段{seg['no']} 构图主张疑似冲突：同段既出现「{ca}」又出现「{cb}」——一个镜头一个主导构图主张，禁堆相反构图（除非剧情明示机位风格切换）"))
    if not hit_any:
        rep.append(("PASS", "I26", "未检出光色/构图主张无因横跳（一场戏一个审美主张）"))


def check_continuous_motion(segs, rep):
    """I27 动作连续推进（启发式 WARN）：治「画面运动过程中角色僵住/停顿」。
    【2026-12-05 动作连续新增】continuous-motion.md 三条硬纪律：①运动进行中禁半静态状态词；
    ②写过程不写结果；③子段间无缝交棒。机器只能确定性判第①条的一半（半静态词是否出现、
    是否落在合法豁免区），②③需语义裁量。故本探针只做：
    (1) 半静态状态词命中：正文出现「悬停/定格/停滞/静止/僵住/停住/凝滞/凝固/悬停半空/停在半空」，
        但该镜头/子段非冲击帧、非段尾稳定平台、非叙事停顿 → WARN；
    (2) 子段末态结果词：子段正文末尾落「未散/已散/已成/已落/已现」等完成体结果词 → WARN（写结果不写过程）。
    仅 WARN——「悬停」可能是刻意的叙事停顿（对视/震惊），按提示复核是否落合法豁免区。"""
    # 半静态状态词（运动进行中禁用；冲击帧「静态定格」/段尾「运动趋停」/叙事停顿为合法豁免）
    STATIC_WORDS = ("悬停", "定格", "停滞", "静止", "僵住", "停住", "凝滞", "凝固", "悬停半空", "停在半空", "停格", "定住")
    # 合法豁免信号：冲击帧标记、段尾稳定收尾、叙事停顿（对视/震惊/回神/对峙）
    LEGAL_SIGNALS = ("冲击帧", "静态定格", "帧内无动画", "稳定平台", "动作平台", "运动趋停", "收尾", "停稳",
                     "对视", "震惊", "回神", "对峙", "瞬间静止", "画面静止", "停了一拍", "僵持")
    # 子段末态完成体结果词（写结果不写过程的信号）
    RESULT_WORDS = ("未散", "已散", "已成", "已落", "已现", "已收", "已定", "已停", "已稳", "已成定局")
    hit_static, hit_result = [], []
    for seg in segs:
        body = get_body_lines(seg["text"])
        if not body:
            continue
        # 按镜头组切分，逐镜头查半静态词（区分合法豁免区）
        groups = re.split(r"(?=^镜头\s*\d+)", body, flags=re.M)
        for g in groups:
            m = re.match(r"镜头\s*(\d+)", g)
            if not m:
                continue
            shot = int(m.group(1))
            for w in STATIC_WORDS:
                if w in g:
                    # 该镜头内是否落在合法豁免区（冲击帧/段尾平台/叙事停顿）
                    if any(sig in g for sig in LEGAL_SIGNALS):
                        continue
                    hit_static.append((seg["no"], shot, w, g.strip()[:40]))
                    break
        # 子段末态结果词：逐行查完成体结果词（写结果不写过程的信号）
        for line in body.splitlines():
            s = line.strip()
            if not SUB_T.match(s):
                continue
            # 只在子段正文末尾 20 字内查结果词（开头是动作直述）
            tail = s[-20:]
            for w in RESULT_WORDS:
                if w in tail:
                    hit_result.append((seg["no"], w, s[:40]))
                    break
    for no, shot, w, ctx in hit_static[:12]:
        rep.append(("WARN", "I27", f"段{no} 镜头{shot} 出现半静态状态词「{w}」且未见冲击帧/段尾平台/叙事停顿豁免：{ctx}…（运动进行中禁悬停/定格/停住——H3 读到状态词会把角色停在「维持该状态」，直到下一动作动词才动，成片即「停顿」；应改写为进行体如「仍在翻卷下落」「身形持续起伏」「灵光一明一灭流转」）"))
    if not hit_static:
        rep.append(("PASS", "I27", "未检出运动进行中的半静态状态词（悬停/定格/停住均落合法豁免区或未出现）"))
    for no, w, ctx in hit_result[:12]:
        rep.append(("WARN", "I27", f"段{no} 子段末尾含完成体结果词「{w}」：{ctx}…（写结果不写过程——模型在结果态上等下一指令即停顿；应写持续过程如「灵力自指尖涌向掌心、越聚越亮」，禁只写「灵光已成」）"))
    if not hit_result:
        rep.append(("PASS", "I27", "子段未见末态完成体结果词（动作写进行过程而非只写结果）"))
    # ③ 段尾「动作中间态」/承接区「启动新动作」检测【2026-12-05 接缝动作跳变修订】：
    #    段尾子段写了「正在进行中」的动作中间态（如「巨口正缓缓张开、尚未咆哮」）会被 latent 硬锁为下段头帧、
    #    与下段承接区对不上 → 接缝动作跳变；承接区（段N≥2 镜头1）写了新动作启动（咆哮/猛扑/扑击）同样越界。
    #    只对分段包（segs>1）做；末段段尾无「下段头」可对，跳过段尾检测、但承接区检测照做。
    MID_ACTION_WORDS = ("正缓缓", "正慢慢", "尚未", "还未", "即将", "就要", "刚要", "正欲", "正待", "逐渐", "缓缓张开", "缓缓抬起", "缓缓举起", "缓缓转头")
    CARRY_NEW_ACTION = ("咆哮", "猛扑", "扑击", "扑前", "扑向", "冲撞", "前冲", "冲出", "跃起", "腾空跃", "挥爪", "挥拳", "砸下", "砍下", "刺出", "斩下")
    # 动作悬置（FAIL）：身体部位被卡在做了一半的动作上——「停在半空/停在唇边」或「尚未+身体动作动词」；
    # 信息悬置（合法）写「视线锁定/某物尚未出现」，不写身体动作动词【2026-12-16 动作悬置升 FAIL 修订】
    SUSPEND_BODY = ("停在半空", "悬在半空", "停在唇边", "抬到一半", "举到一半", "张到一半", "转了一半")
    SUSPEND_ACT = ("伸手", "松手", "入口", "翻转", "咬下", "起身", "落地", "转身", "抬起", "举起", "放下", "落下", "站起", "跨出", "踏出", "挥手", "挥拳", "张开口", "开口", "睁眼", "触碰", "摘下", "落定", "脱身", "脱困", "散去", "脱出", "逼停")
    hit_seam = []
    action_suspend = []
    for idx, seg in enumerate(segs):
        if len(segs) <= 1:
            break
        body = get_body_lines(seg["text"])
        if not body:
            continue
        groups = re.split(r"(?=^镜头\s*\d+)", body, flags=re.M)
        shot_groups = [g for g in groups if re.match(r"镜头\s*\d+", g)]
        if not shot_groups:
            continue
        is_last_seg = (idx == len(segs) - 1)
        # 段尾子段（最后一个镜头组的正文）——只在非末段检查（末段段尾是成片结尾、无下段头可对）
        if not is_last_seg:
            last_shot = shot_groups[-1]
            # 取最后镜头的正文（去掉镜头标题行），找「动作中间态」信号
            lines = [l.strip() for l in last_shot.splitlines() if l.strip()]
            body_lines = [l for l in lines if not SHOT_T.match(l)]
            tail_text = " ".join(body_lines)
            if any(w in tail_text for w in MID_ACTION_WORDS):
                hit_seam.append((seg["no"], "段尾动作中间态", tail_text[:50]))
            # 动作悬置升 FAIL：身体部位停半空，或「尚未」后紧跟身体动作动词（信息悬置如「尚未看清/尚未出现」不含身体动作动词，不误报）
            if any(w in tail_text for w in SUSPEND_BODY):
                action_suspend.append((seg["no"], tail_text[:60]))
            else:
                m_sus = re.search(r"尚未[^。；\n]{0,6}(" + "|".join(SUSPEND_ACT) + ")", tail_text)
                if m_sus:
                    action_suspend.append((seg["no"], tail_text[:60]))
        # 承接区（段N≥2 的第一个镜头）——所有非首段都查
        if idx > 0:
            first_shot = shot_groups[0]
            first_title = first_shot.splitlines()[0] if first_shot.splitlines() else ""
            if any(w in first_shot for w in CARRY_NEW_ACTION):
                hit_seam.append((seg["no"], "承接区启动新动作", first_title[:50]))
    for no, kind, ctx in hit_seam[:12]:
        rep.append(("WARN", "I27", f"段{no} {kind}：{ctx}…（段尾平台须「趋停」到稳定可锁定态、禁写「正在进行中」的动作中间态——半张口的中间帧被 latent 硬锁为下段头致接缝跳变；承接区只延续上段末稳定态、禁启动新动作。段尾埋钩子用「信息悬置」如视线锁定/意图未决，禁用「动作悬置」如卡在做了一半的动作上）"))
    if not hit_seam and not action_suspend:
        rep.append(("PASS", "I27", "段尾未见动作中间态、承接区未启动新动作（段尾趋停、承接续稳定态，接缝边界清晰）"))
    for no, ctx in action_suspend[:12]:
        rep.append(("FAIL", "I27", f"段{no} 段尾出现「动作悬置」（把角色卡在做了一半的动作上）：{ctx}…（段尾钩子必须「姿态定+画面稳+信息悬」——写「视线锁定/某物尚未出现/意图未决」，禁「手停在半空/尚未伸手/尚未入口」；动作中间态被 latent 硬锁为下段头帧造成接缝跳变）"))


def check_seam_audio(segs, rep):
    bad_mute, bad_peak = [], []
    for i, seg in enumerate(segs):
        audio = get_audio_lines(seg["text"])
        lines = [l.strip() for l in audio.splitlines() if l.strip()]
        is_last = (i == len(segs) - 1)
        tail = lines[-1] if lines else ""
        if not is_last:
            for w in MUTE_WORDS:
                # 排除否定句（"不归零"是合规声明，非静默描述）
                if w in tail and ("不" + w) not in tail:
                    bad_mute.append((seg["no"], w))
        for l in lines:
            m = SUB_T.match(l)
            if m and "峰值" in l and "无峰值" not in l and "无单点峰值" not in l:
                if float(m.group(1)) < 2.0:
                    bad_peak.append((seg["no"], l[:40]))
    for no, w in bad_mute:
        rep.append(("FAIL", "I10", f"段{no} 非末段段尾含「{w}」（须衰减至低频余震+底噪延续，仅末段允许静默收束）"))
    for no, l in bad_peak:
        rep.append(("FAIL", "I10", f"段{no} 音效峰值距段首 <2s：{l}…"))
    if not bad_mute and not bad_peak:
        rep.append(("PASS", "I10", "非末段无静默收尾，音效峰值均距段首 ≥2s"))


def check_audio_peak_scope(head, segs, rep):
    """I10 音效峰值 header 段内秒探针：音效设计 header「峰值卡点对准 X–Ys」的 X 必须是段内秒，
    非首段若 X ≥ 本段整秒，说明把全局秒混进了段内（首段全局起点=0、全局秒=段内秒，无法区分，故只查非首段）。
    【2026-12-16 音效 header 抄全局秒修订：测试五 段2–5 header 抄 11.0/19.0/25.5/33.0s 全局秒、
    正文却写段内 0–7s——第一轮只加了「峰值距段首<2s」探针，没加「header 段内秒」探针，故漏检】"""
    budget = {}
    for bno, bfr in re.findall(r"段\s*(\d+)\s*[｜|]\s*执行填\s*(\d+)\s*帧", head):
        secs = FRAME_TABLE.get(int(bfr))
        if secs is not None:
            budget[int(bno)] = secs
    bad = []
    for seg in segs:
        if seg["no"] == 1:
            continue
        m = re.search(r"峰值卡点对准\s*([\d.]+)", seg["text"])
        if not m:
            continue
        x = float(m.group(1))
        secs = budget.get(seg["no"])
        if secs is None or x < secs:
            continue
        bad.append((seg["no"], x, secs))
    for no, x, secs in bad:
        rep.append(("FAIL", "I10", f"段{no} 音效设计 header「峰值卡点对准 {f2s(x)}s」≥ 本段整秒 {secs}s——音效峰值时间应是段内秒（0–{secs}s），出现 ≥{secs}s 说明抄了全局秒（各段峰值时间独立从 0.0s 起算，禁沿用全局秒）"))
    if not bad:
        rep.append(("PASS", "I10", "各段音效峰值 header 均为段内秒（非首段峰值 < 本段整秒）"))


def check_bgm(segs, rep, common_neg=""):
    """I11 无BGM 声明：音效设计声明无BGM 时，负面约束必须含无背景音乐禁止项。【2026-11-24 00033 新增】
    【2026-11-24 克苏鲁包修订：声明无BGM 但音效行写"紧张悬疑配乐"且伪造"已按用户要求保留配乐"括号注记绕过负面禁词——配乐/弦乐/管弦/合成器词出现在音效行同样违规（负面约束只挡生成方向，音效行是正向指令更先中毒）】
    【2026-11-27 公共信息上收修订：无背景音乐禁止项上收总控卡「公共负面约束基线」（I19）——
    判据=「公共负面约束基线 + 段内负面约束」合并口径；单份/旧格式沿用段内负面约束口径】"""
    bad = []
    bad_audio = []
    MUSIC_WORDS = ("配乐", "弦乐", "管弦", "合成器", "BGM", "bgm", "背景音乐")
    for seg in segs:
        # 「无BGM」声明位于音效设计 header 行（get_audio_lines 只取 header 之后的行），须查全段文本
        declares_no_bgm = "无BGM" in seg["text"] or "无 BGM" in seg["text"]
        neg = ""
        # 负面约束标题兼容「负面约束：」「负面约束（…）：」两种格式（模板标题带括号注释，
        # 旧正则「负面约束[：:]」要求紧跟冒号会漏判带括号标题 → 段内负面约束提取为空 → I11 误报缺失）
        m = re.search(r"负面约束(?:（[^）]*）)?[：:]\s*(.+?)$", seg["text"], re.S)
        if m:
            neg = m.group(1)
        if common_neg:
            neg = common_neg + "\n" + neg
        has_bgm_ban = ("背景音乐" in neg) or ("BGM" in neg) or ("配乐" in neg)
        if declares_no_bgm and not has_bgm_ban:
            bad.append(seg["no"])
        # 音效行配乐词检查：声明无BGM 的段，其音效设计行含配乐类词即违规（括号注记"已按用户要求保留配乐"不能豁免——用户没说过，生成侧不得代用户决策）
        if declares_no_bgm:
            audio = get_audio_lines(seg["text"])
            for w in MUSIC_WORDS:
                if w in audio and ("无" + w) not in audio and ("不出现" + w) not in audio:
                    bad_audio.append((seg["no"], w))
    if bad:
        for no in bad:
            rep.append(("FAIL", "I11", f"段{no} 音效设计声明无BGM，但负面约束缺「无背景音乐」禁止项（分段包写入总控卡「公共负面约束基线」，段专项负面约束只补本段特有禁项——00033 实测：仅声明失效，成片出现弦乐/悬疑合成器/管弦乐）"))
    if bad_audio:
        for no, w in bad_audio:
            rep.append(("FAIL", "I11", f"段{no} 声明无BGM 但音效行含配乐类词「{w}」——音效行是正向指令优先于负面约束中毒（实测克苏鲁包：段4 音效写'紧张悬疑配乐'还加'已按用户要求保留配乐'注记，用户从未说过；全片基调已声明无BGM，须删配乐行改写环境音效）"))
    if not bad and not bad_audio:
        rep.append(("PASS", "I11", "无BGM 声明与负面约束禁止项配套齐全"))


def check_image_registry(head, segs, rep):
    """I4 配套：参考图登记。登记行存在时核对编号-用途类型（编号错位 FAIL）+ 绑定不得超出登记数。【2026-11-24 25s 测试包增强】
    【2026-11-24 第5次复发修订：单份模式 head 为空导致本检查对单份提示词完全失明——head 无登记行时回退从全文（首段文本）搜登记行】
    【2026-12-04 绑定下沉修订：分段包新格式登记行下沉到各段「参考图登记（本段）」——多段包无总控卡登记行时逐段按
    本段本地编号核对（本段绑定子集登记）；单份/总控卡登记行口径不变（兼容旧格式）。】"""
    single = bool(segs and segs[0].get("single"))
    m = re.search(r"参考图登记[：:]\s*(.+)$", head, re.M)
    scope_note = "总控卡"
    if not m:
        # 单份模式：从首段文本（绑定区附近）搜登记行
        for seg in segs:
            m2 = re.search(r"参考图登记[：:]\s*(.+)$", seg["text"], re.M)
            if m2:
                m, scope_note = m2, f"单份提示词（段{seg['no']}内）"
                break
    if m or single:
        # 旧口径（总控卡登记行 / 单份登记行）：全局登记核对（原逻辑不变，兼容旧格式）
        if not m:
            rep.append(("FAIL", "I4", "缺「参考图登记：@Image1=…（N=用户上传图数）」行——绑定槽位无唯一事实源，机器无法核对虚构槽位（2026-11-24 起单份提示词同样强制；此前单份缺登记行=机器层失明，第5次场景槽位虚构即经此路径漏过）"))
            return
        _check_registry_against(m.group(1), segs, rep, scope_note, head)
        return
    # ── 分段包新格式（绑定下沉）：登记行下沉各段，逐段按本段本地编号核对 ──
    any_block = False
    for seg in segs:
        blk = get_binding_block(seg["text"]) or ""
        if not blk:
            continue
        any_block = True
        m2 = re.search(r"参考图登记（本段）[：:]\s*(.+)$", seg["text"], re.M) \
            or re.search(r"参考图登记[：:]\s*(.+)$", seg["text"], re.M)
        if not m2:
            rep.append(("WARN", "I4", f"段{seg['no']} 绑定块缺「参考图登记（本段）」行——绑定下沉后本段绑定槽位的事实源，须补「参考图登记（本段）：@Image1=图N{对象}；…（共本段绑定数条）」"))
            continue
        _check_registry_against(m2.group(1), [seg], rep, f"段{seg['no']}（本段登记，本地编号）", "")
    if not any_block:
        rep.append(("FAIL", "I4", "缺「参考图登记」行——全包无任何绑定块与登记行（绑定下沉后各段须自带「参考图登记（本段）」行；本段未绑定任何图的段可整块省略）"))


def _check_registry_against(reg_text, segs, rep, scope_note, head):
    """登记行口径核对（总控卡全局 / 单份 / 段内本段登记共用）：登记-用途类型自洽 + 绑定不超登记数。"""
    reg_nums = [int(n) for n in re.findall(r"@Image(\d+)", reg_text)]
    if not reg_nums:
        rep.append(("WARN", "I4", f"{scope_note}参考图登记行存在但未解析到 @ImageN 编号"))
        return
    reg_max = max(reg_nums)
    # 登记行完整性：声明"共N张"但实际登记条目不足 → WARN（25s v4 实测：写共2张却只登记@Image1，段3/4 绑定@Image2 被误判溢出）【2026-11-24 v4 修订】
    m_cnt = re.search(r"共\s*(\d+)\s*[张条]", reg_text)
    if m_cnt and len(reg_nums) < int(m_cnt.group(1)):
        rep.append(("WARN", "I4", f"登记行声明「共{m_cnt.group(1)}张」但只登记了 {len(reg_nums)} 条（@Image1..{reg_max}）——登记行不完整：应逐张列出 @ImageN=对象；下方若有溢出 FAIL，先核对此项"))
    # 登记-绑定 用途类型核对：登记对象名 → 类型词
    def obj_kind(name):
        if re.search(r"兽|怪|龙|妖|魔|生物|机甲|异星", name):
            return "creature"
        if re.search(r"男|女|人|子|少女|少年|孩|老者|角色", name):
            return "person"
        if re.search(r"街|市|场|景|殿|屋|城|庭|室|空间|厅", name):
            return "scene"
        return "other"
    reg = {}
    for mm in re.finditer(r"@Image(\d+)\s*[=＝]\s*([^\n；;（(]*)", reg_text):
        reg[int(mm.group(1))] = mm.group(2).strip()
    mismatches, overflow = [], []
    pub = get_public_binding_block(head)  # 【2026-11-27 公共信息上收修订：公共绑定区与段内新增合并核对】
    for seg in segs:
        if pub:
            blk = pub + "\n" + "\n".join(get_seg_binding_lines(seg["text"]))
        else:
            blk = get_binding_block(seg["text"]) or ""
        nums = [int(n) for n in re.findall(r"@Image(\d+)（", blk)]
        if nums and max(nums) > reg_max:
            overflow.append((seg["no"], max(nums)))
        for mm in re.finditer(r"@Image(\d+)（([^）]*)绑定）", blk):
            n, usage = int(mm.group(1)), mm.group(2)
            if n in reg:
                kind = obj_kind(reg[n])
                # 场景/目标/道具类绑定用途是否与登记对象类型自洽
                if kind == "creature" and ("场景" in usage or "环境" in usage):
                    mismatches.append((seg["no"], n, f"登记为「{reg[n]}」(生物类)却绑定用途「{usage}」——编号错位：模型会拿该图当{usage}参考"))
                elif kind == "scene" and ("主体" in usage or "目标" in usage or "道具" in usage):
                    mismatches.append((seg["no"], n, f"登记为「{reg[n]}」(场景类)却绑定用途「{usage}」——编号错位"))
                elif kind == "person" and ("场景" in usage or "环境" in usage):
                    mismatches.append((seg["no"], n, f"登记为「{reg[n]}」(人物类)却绑定用途「{usage}」——编号错位"))
    for no, mx in overflow:
        rep.append(("FAIL", "I4", f"段{no} 绑定 @Image{mx} 超出登记数 @Image{reg_max}（虚构参考图槽位；无场景图时应写文字场景描述）"))
    for no, n, msg in mismatches:
        rep.append(("FAIL", "I3/I4", f"段{no} @Image{n} 编号错位：{msg}"))
    if not mismatches and not overflow:
        rep.append(("PASS", "I4", f"参考图登记 {len(reg_nums)} 张，绑定编号未超登记、登记-用途类型自洽"))


def check_binding_guard(segs, rep):
    """I4 配套（零虚构防护句 + 关键锚点具体化，WARN 启发式）：2026-12-05 神鹿分段包实测——
    主体绑定行漏写「不追加参考图未见…」防护句，且把参考图「蓬松上翘卷须尾」改写「银白长尾」、
    漏锁「金琥珀眼」，模型自由发挥致外观漂移。机器看不到图、无法判「写错形态」，但能确定性判两类缺失：
    (1) 主体/角色绑定行缺零虚构防护句（无「不追加」/「不得漂移」/「未见」关键词）；
    (2) 主体/角色绑定行缺眼睛/眼部锚点（表情表演的关键锚，漏了会导致情绪戏漂移）。
    【2026-12-16 升级】(2) 眼睛/眼部锚点缺漏提为 FAIL（确定性、无合法豁免）；(1) 零虚构防护句与
    「尾巴形态是否失真」仍为 WARN——需比图，机器不硬判。"""
    GUARD_NOVEL = ("不追加", "未见", "不虚构", "不添加", "不凭空")
    EYE = ("眼睛", "眼部", "眼眸", "眼瞳", "眼珠")
    hit = []
    for seg in segs:
        blk = get_binding_block(seg["text"]) or ""
        if not blk:
            continue
        # 逐条绑定行解析：@ImageN（用途绑定）：内容（全角括号为字面字符）
        for mm in re.finditer(r"@Image(\d+)\uFF08([^\uFF09]*绑定)\uFF09[：:]\s*([^\n]*)", blk):
            usage = mm.group(2) or ""
            body = mm.group(3) or ""
            # 仅对「主体绑定」的角色/生物/人物类绑定行做锚点检查（场景/环境绑定无需眼睛锚）
            is_subject = ("主体" in usage) or ("目标" in usage) or ("角色" in usage)
            if not is_subject:
                continue
            if not any(g in body for g in GUARD_NOVEL):
                hit.append((seg["no"], mm.group(1), "缺零虚构防护句"))
            if not any(e in body for e in EYE):
                hit.append((seg["no"], mm.group(1), "缺眼睛/眼部锚点"))
    for no, n, kind in hit:
        if kind == "缺零虚构防护句":
            rep.append(("WARN", "I4", f"段{no} @Image{n} 主体绑定行缺零虚构防护句（「外观特征不得漂移，不追加参考图未见的外观/装甲/发光器官」）——实测神鹿分段包漏写此句致模型自由发挥、外观漂移，须补写"))
        else:
            # 【2026-12-16 升级 FAIL】眼睛/眼部锚点为情绪戏最强可辨特征锚，缺了必致外观漂移；
            #   判定确定性（绑定行有无眼睛/眼部词），无合法豁免，从 WARN 提为硬门槛。
            rep.append(("FAIL", "I4", f"段{no} @Image{n} 主体绑定行缺眼睛/眼部锚点——表情表演关键锚，漏锁会导致情绪戏漂移；眼睛应写到具体颜色（如「金琥珀眼」），禁孤立词"))
    if not hit:
        rep.append(("PASS", "I4", "主体绑定行零虚构防护句与眼睛锚点齐全（形态是否与参考图逐项一致仍须比图）"))


def check_process_anchor(segs, rep):
    """I12 过程锚（启发式 WARN）：相向/接近类场景，子段须有间距/运动状态锚点，防终态吸引提前收敛。【2026-11-24 00033 新增】"""
    approaching = re.compile(r"(相向|迎面|靠近|距离.{0,6}缩短)")
    anchors = re.compile(r"(间距|相距|约.{0,4}步|距离约|保持匀速|未停下|不停步|仍在前行|仍在行走)")
    weak, has_approach = [], False
    for seg in segs:
        body = get_body_lines(seg["text"])
        if approaching.search(body):
            has_approach = True
            if not anchors.search(body):
                weak.append(seg["no"])
    if has_approach and weak:
        rep.append(("WARN", "I12", f"段{weak} 含相向/接近描写但无间距或运动状态锚点（终态吸引风险：模型会提前收敛到相遇/停步终态——00030/00033 均实测复现）"))
    elif has_approach:
        rep.append(("PASS", "I12", "接近类场景已含过程锚点"))
    else:
        rep.append(("PASS", "I12", "无接近类描写，不适用"))


CAMERA_PARAM_WORDS = ("焦距", "景深", "推近", "拉远", "横移", "跟拍", "仰拍", "俯拍", "平视", "机位", "广角", "长焦", "浅景深", "变焦", "升降", "摇镜")
# 一镜到底/长镜头场景信号词：命中即豁免 I13 镜头数下限与每镜头子段数下限（改用子段时间分层补密度）
# 【2026-12-14 长镜头场景豁免新增】——一镜到底是用户明确诉求（不切镜/镜头始终跟随），
# 镜头数下限是治"无分镜切换的结构性单薄"，但长镜头本身即无分镜的合法电影语法，不应误伤。
ONE_SHOT_WORDS = ("一镜到底", "不切镜", "长镜头", "单镜头", "镜头始终跟随", "一镜", "无切换")
PERF_TRACKS = {
    "眼神": ("视线", "目光", "瞳孔", "眼神", "看向", "望向", "瞥"),
    "面部": ("表情", "嘴角", "眉头", "脸颊", "面部", "下巴", "微笑", "抿"),
    "头肩": ("头", "肩", "颈部", "侧头", "颔首", "低头", "抬头"),
    "手部": ("手", "指尖", "袖", "握", "摊", "指", "抚"),
    "身体": ("身体", "重心", "姿态", "站", "步", "躯干", "前倾", "后仰", "僵"),
    "呼吸声音": ("呼吸", "喘", "屏息", "衣料", "布料", "脚步", "低吟"),
}


def check_content_density(segs, rep):
    """I13 内容密度：三槽结构/字数/运镜参数/表演轨道覆盖。【2026-11-24 00033+25s 密度诊断新增；同日 10s 单份密度修订：子段字数与运镜参数两项升 FAIL（算术级判定可硬拦——10s 单份实测镜头3/4 泛化运镜词+轨道3/6 漏过交付）；表演轨道维持 WARN（人物在场与否属语义裁量）】
    【2026-11-24 克苏鲁包单薄修订：新增镜头数下限 FAIL——实测 4 段各仅 1 个镜头糊满全段（5s/7s 单镜头），子段字数/运镜参数/轨道三项全绿仍结构单薄；规则=每镜头平均时长 ≤3s（5s 段 ≥2 镜头、7s 段 ≥3），v6 基准包 3-4 镜头/段全过】"""
    thin_subs, weak_camera, seg_track_cov = [], [], {}
    for seg in segs:
        body = get_body_lines(seg["text"])
        shot_no = 0
        shot_count = 0
        seg_end = 0.0
        sub_in_shot = 0
        cam_param_hits = 0
        for line in body.splitlines():
            s = line.strip()
            if SHOT_T.match(s):
                if shot_no and cam_param_hits == 0:
                    weak_camera.append((seg["no"], shot_no))
                m_shot = SHOT_T.match(s)
                shot_no = int(m_shot.group(1))
                shot_count += 1
                try:
                    seg_end = float(m_shot.group(3))
                except (ValueError, IndexError):
                    pass
                sub_in_shot = 0
                cam_param_hits = 0
                # 镜头 header 行本身含机位描写也算
                for w in CAMERA_PARAM_WORDS:
                    if w in s:
                        cam_param_hits += 1
            else:
                if s:
                    # 镜头描述行（机位/构图散文行）同样计入运镜参数计数
                    for w in CAMERA_PARAM_WORDS:
                        if w in s:
                            cam_param_hits += 1
            if SUB_T.match(s):
                sub_in_shot += 1
                is_carry = ("承接" in s) or ("延续" in s) or shot_no == 1
                if not is_carry and len(s) < 25:
                    thin_subs.append((seg["no"], shot_no, sub_in_shot, len(s), s[:40]))
                for w in CAMERA_PARAM_WORDS:
                    if w in s:
                        cam_param_hits += 1
        if shot_no and cam_param_hits == 0:
            weak_camera.append((seg["no"], shot_no))
        # 镜头数下限【2026-11-24 克苏鲁包单薄修订】
        # 一镜到底豁免【2026-12-14 长镜头场景豁免新增】：段文本命中 ONE_SHOT_WORDS 时，
        # 镜头数下限豁免——一镜到底是用户明确诉求，长镜头本身即无分镜的合法电影语法；
        # 豁免镜头数、不豁免内容密度（子段三槽/字数/运镜参数照常校验，密度由子段时间分层补足）
        is_one_shot = any(w in seg["text"] for w in ONE_SHOT_WORDS)
        if shot_count:
            needed = max(2, -(-int(seg_end) // 3))  # ceil(段秒/3)，下限2
            if is_one_shot:
                rep.append(("PASS", "I13", f"段{seg['no']} 为一镜到底/长镜头场景（{shot_count} 个镜头），镜头数下限豁免——密度由子段时间分层补足，仍须满足子段三槽/字数/运镜参数"))
            elif shot_count < needed:
                rep.append(("FAIL", "I13", f"段{seg['no']} 仅 {shot_count} 个镜头覆盖 {f2s(seg_end)}s（下限 {needed}：每镜头平均时长须 ≤3s，5s 段 ≥2、7s 段 ≥3——单镜头糊满整段=无分镜切换的结构性单薄，子段写得再长也单薄）"))
            else:
                rep.append(("PASS", "I13", f"段{seg['no']} {shot_count} 个镜头覆盖 {f2s(seg_end)}s（≥下限 {needed}）"))
        # 表演轨道覆盖率
        cov = [k for k, words in PERF_TRACKS.items() if any(w in body for w in words)]
        seg_track_cov[seg["no"]] = cov
    if thin_subs:
        for no, shot, sub, n, ctx in thin_subs[:10]:
            rep.append(("FAIL", "I13", f"段{no} 镜头{shot} 子段{sub} 仅 {n} 字（<{25}）：{ctx}…（三槽结构：动作直述+可见细节+运镜参数）——单份与分段包同标【2026-11-24 升级为 FAIL】"))
    else:
        rep.append(("PASS", "I13", f"全部非承接子段 ≥25 字"))
    if weak_camera:
        for no, shot in weak_camera[:10]:
            rep.append(("FAIL", "I13", f"段{no} 镜头{shot} 未检出含参数的运镜/景深句式（泛化词'缓慢推近'不满足，须含焦距/速度/景深/机位高度等参数）——单份与分段包同标【2026-11-24 升级为 FAIL】"))
    else:
        rep.append(("PASS", "I13", "每镜头均含参数化运镜句式"))
    # 表演轨道：生活流/情绪类至少 4 轨道（弱启发）
    all_text = "".join(get_body_lines(s["text"]) for s in segs)
    full_cov = [k for k, words in PERF_TRACKS.items() if any(w in all_text for w in words)]
    if len(full_cov) < 4:
        rep.append(("WARN", "I13", f"表演轨道仅覆盖 {len(full_cov)}/6（{','.join(full_cov)}）——生活流/情绪类应按六轨道注入（眼神/面部/头肩/手部/身体/呼吸声音）"))
    else:
        rep.append(("PASS", "I13", f"表演轨道覆盖 {len(full_cov)}/6"))


def check_segment_density(segs, rep):
    """I13 分段密度专项（仅分段包模式调用）：分段后每段内容被稀释的结构性根因——
    每段 5s 里要塞「承接→推进→峰值→平台」整条起承转合，逼得每镜头只写 1~2 子段、单镜头信息薄。
    修法是约束「弧线分配」而非「字数」：
    ①每镜头子段数下限：分段模式下每个镜头 ≥2 个子段（承接镜头除外），
      否则子段级三槽无从展开——当前 I13 只数镜头不数子段，5s 段 2 镜头各 1 子段照样全绿；
    ②每段叙事弧线节点数：叙事顺序链 ≤3 节点（承接态不计），
      禁止把「起幅→蓄能→突进→命中→反馈→收尾」6+ 节点全弧线塞进单段。
    【2026-11-24 分段密度修订】"""
    for seg in segs:
        body = get_body_lines(seg["text"])
        if not body:
            continue
        # ② 叙事弧线节点数：取「叙事顺序：」行的箭头链
        m_narr = re.search(r"叙事顺序[：:]\s*(.+)$", seg["text"], re.M)
        if m_narr:
            chain = m_narr.group(1)
            # 节点 = 按 → 或 、 切分后的非空段；承接态（含"承接"）不计入
            nodes = [n.strip() for n in re.split(r"[→>、]", chain) if n.strip()]
            nodes = [n for n in nodes if "承接" not in n]
            if len(nodes) > 3:
                rep.append(("WARN", "I13", f"段{seg['no']} 叙事顺序链 {len(nodes)} 个节点（{chain.strip()}）——分段模式每段只承担一个节奏单元，禁把整条起承转合塞进单段（承接态不计，主节奏节点 ≤3；单镜头被切碎、信息稀释的根因）"))
        # ① 每镜头子段数下限（承接镜头豁免：承接区本就只写 1 个子段的延续态）
        shot_no = 0
        sub_in_shot = 0
        is_carry_shot = False
        carry_text = ""
        thin_shots = []

        def _check_carry_empty(segno, txt):
            """③ 承接区空写检查：承接镜头虽豁免子段数下限，但必须有内容——须含"微动态+氛围"类词，
            禁纯静态"镜头平稳/机位固定"空镜头。【2026-11-24 承接区空写修订】"""
            if not txt:
                return
            static_signal = any(w in txt for w in ("镜头平稳", "机位固定", "画面延续", "画面稳定", "镜头停", "保持稳定", "机位平稳"))
            dynamic_words = ("流动", "抖动", "起伏", "渐暗", "渐亮", "扩散", "悬浮", "沉降", "翻卷", "涌动", "闪烁", "余晖", "余光", "明灭", "喘息", "呼吸", "飘", "扬", "卷", "绕", "涌动", "浮动", "颤", "微动", "余震", "余烟", "升腾", "落下", "弹起", "压暗", "低吼", "拉长")
            has_dynamic = any(w in txt for w in dynamic_words)
            if static_signal and not has_dynamic:
                rep.append(("WARN", "I13", f"段{segno} 承接区（镜头1）写成纯静态空镜头——只有\"镜头平稳/机位固定\"停死措辞、无微动态与氛围细节，每段约 1s（20% 时长）被零信息量浪费；承接区须写延续上段末态的画面细节+氛围+至少一个微动作（烟尘流动/能量余晖渐暗/呼吸起伏/毛发随风抖等）【2026-11-24 承接区空写修订】"))

        for line in body.splitlines():
            s = line.strip()
            m_shot = SHOT_T.match(s)
            if m_shot:
                if shot_no and sub_in_shot < 2 and not is_carry_shot:
                    thin_shots.append((shot_no, sub_in_shot))
                if is_carry_shot:
                    _check_carry_empty(seg["no"], carry_text)
                shot_no = int(m_shot.group(1))
                sub_in_shot = 0
                # 承接镜头判定：镜头标题含「承接/延续」，或该镜头子段文本含承接词【2026-11-24 承接区空写修订】
                is_carry_shot = ("承接" in s) or ("延续" in s)
                carry_text = s if is_carry_shot else ""
            elif SUB_T.match(s):
                sub_in_shot += 1
                if ("承接" in s) or ("延续" in s):
                    is_carry_shot = True
                if is_carry_shot:
                    carry_text += s + " "
        if shot_no and sub_in_shot < 2 and not is_carry_shot:
            thin_shots.append((shot_no, sub_in_shot))
        if is_carry_shot:
            _check_carry_empty(seg["no"], carry_text)
        # 一镜到底豁免【2026-12-14 长镜头场景豁免新增】：段文本命中 ONE_SHOT_WORDS 时，
        # 每镜头子段数下限豁免（长镜头单镜头合法）；但子段三槽/字数由 check_content_density 照常校验，
        # 密度由「单镜头内 ≥3 子段的时间分层」补足，非豁免内容密度本身。
        is_one_shot = any(w in seg["text"] for w in ONE_SHOT_WORDS)
        if is_one_shot:
            rep.append(("PASS", "I13", f"段{seg['no']} 为一镜到底/长镜头场景，每镜头子段数下限豁免（密度由子段时间分层补足）"))
        elif thin_shots:
            for no, n in thin_shots:
                rep.append(("FAIL", "I13", f"段{seg['no']} 镜头{no} 仅 {n} 个子段（分段模式每镜头 ≥2 子段：子段级三槽须充分展开，单镜头只写 1 个子段=动作直述+可见细节+运镜参数挤不进一行的稀薄）——这是分段内容稀释的直接结构病【2026-11-24 分段密度修订】"))
        else:
            rep.append(("PASS", "I13", f"段{seg['no']} 每镜头均 ≥2 子段（子段级三槽充分展开）"))


def check_axis(segs, rep):
    """I8 空间连续（方位一致性，启发式 WARN）：机器无法判定空间几何（连续性台账明示由生成侧推演），
    这里只抓两类可机械判定的浅层自相矛盾：
    (1) 同一角色的「左/右手、左/右眼、左/右侧脸」在同一镜头内冲突（如既「右手持剑」又「左手持剑」）；
    (2) 同一地标/对象在同一段内世界方向词冲突（既「朝东」又「朝西」且无转身调度行）。
    仅 WARN——方位翻转可能因「转身/调头」等显式调度行而合法，机器不硬判，按提示复核调度行是否存在。"""
    BODY_SIDE = (("左手", "右手"), ("左眼", "右眼"), ("左腿", "右腿"), ("左臂", "右臂"),
                 ("左肩", "右肩"), ("左耳", "右耳"), ("左脸", "右脸"), ("左脚", "右脚"),
                 ("左侧脸", "右侧脸"), ("左边", "右边"))
    WORLD_DIR = (("东", "西"), ("南", "北"), ("前", "后"))
    SCHEDULE = ("转身", "调头", "回头", "转体", "绕", "越轴", "换边", "绕到", "背对")
    found_any = False
    for seg in segs:
        body = get_body_lines(seg["text"])
        if not body:
            continue
        # 按镜头组切分，逐镜头查「同角色左右侧」冲突
        groups = re.split(r"(?=^镜头\s*\d+)", body, flags=re.M)
        for g in groups:
            m = re.match(r"镜头\s*(\d+)", g)
            if not m:
                continue
            shot = int(m.group(1))
            for a, b in BODY_SIDE:
                ca, cb = g.count(a), g.count(b)
                if ca and cb:
                    found_any = True
                    rep.append(("WARN", "I8", f"段{seg['no']} 镜头{shot} 同现「{a}」×{ca} 与「{b}」×{cb}——左右侧声明可能自相矛盾，请核对是否为不同角色/不同时刻，或补转身调度行"))
        # 世界方向词冲突（同段内，无显式调度行时）
        if not any(s in body for s in SCHEDULE):
            for a, b in WORLD_DIR:
                # 只取「朝/向/往 + 方位」或「方位 + 端/侧/方」这类世界方向用法，避免「前文/后文」误伤
                pa = re.findall(rf"(?:朝|向|往)\s*{a}|{a}(?:端|侧|方|边)", body)
                pb = re.findall(rf"(?:朝|向|往)\s*{b}|{b}(?:端|侧|方|边)", body)
                if pa and pb:
                    found_any = True
                    rep.append(("WARN", "I8", f"段{seg['no']} 世界方向词「{a}」与「{b}」并存且未写显式调度行（转身/调头/绕）——方位可能翻转，请核对是否越轴或遗漏调度行"))
    if not found_any:
        rep.append(("PASS", "I8", "方位一致性启发式未检出左右侧/世界方向冲突"))


def check_light_anchor(segs, rep):
    """I16 天光锚：剧情含天光转变（天黑/入夜/骤暗/黎明）时，转变点之后每段每个镜头组须带天光锚词。【2026-11-24 00034 成片事故新增】"""
    TRANSIT = ("天黑", "入夜", "骤暗", "转暗", "天色转", "入黄昏", "黎明", "天亮")
    ANCHORS = ("夜", "昏暗", "暗淡", "灯笼", "冷调", "冷光", "阴云", "乌云", "幽暗", "昏黄", "暗紫", "冷暗", "黑影", "压暗", "暗沉", "尘雾", "冷灰", "冷黑")
    # 找到转变首次出现的段号
    first_transit = None
    for seg in segs:
        body = get_body_lines(seg["text"])
        if first_transit is None and any(t in body for t in TRANSIT):
            first_transit = seg["no"]
    if first_transit is None:
        return
    weak = []
    for seg in segs:
        if seg["no"] < first_transit:
            continue
        body = get_body_lines(seg["text"])
        if not body:
            continue
        # 按镜头组切分，逐组查锚
        groups = re.split(r"(?=^镜头\s*\d+)", body, flags=re.M)
        shot_no = 0
        for g in groups:
            m = re.match(r"镜头\s*(\d+)", g)
            if not m:
                continue
            shot_no = int(m.group(1))
            if not any(a in g for a in ANCHORS):
                weak.append((seg["no"], shot_no))
    if weak:
        for no, shot in weak[:12]:
            rep.append(("WARN", "I16", f"段{no} 镜头{shot} 无天光锚词（转变点后每镜头须带 夜/昏暗/灯笼/冷调 等状态锚——00034 实测：无锚镜头成片回亮到日间）"))
    else:
        rep.append(("PASS", "I16", f"天光转变点（段{first_transit}）之后各镜头均含天光锚"))


def check_cutpoint_alignment(head, segs, rep):
    """I15 切点对齐（数值部分）：切点全局秒必须等于预算表对应段界末秒。【2026-11-24 25s v3 新增】
    语义镜像部分（承接描述=段末子段末句改写）无可靠启发式，契约措辞兜底。"""
    cuts = re.findall(r"切点(\d+)（段(\d+)/段(\d+)间）[｜|]类型：[^｜|]*[｜|]全局\s*([\d.]+)s", head)
    bounds = re.findall(r"段\s*(\d+)[｜|]执行填\s*(\d+)\s*帧[｜|]提示词写\s*(\d+)\s*s[｜|]全局\s*([\d.]+)\s*[–—~\-]\s*([\d.]+)\s*s", head)
    if not cuts:
        rep.append(("WARN", "I15", "总控卡未解析到切点清单行——切点与段界/段末态对齐无法核对"))
        return
    seg_end = {int(b[0]): float(b[4]) for b in bounds}
    bad = []
    for no, a, b, g in cuts:
        g = float(g)
        expect = seg_end.get(int(a))
        if expect is None or abs(g - expect) > 0.01:
            bad.append((no, g, expect))
    if bad:
        for no, g, expect in bad:
            rep.append(("FAIL", "I15", f"切点{no} 全局 {f2s(g)}s ≠ 段{no} 全局区间末 {f2s(expect) if expect else '未解析'}s（切点必须落在预算表段界上）"))
    else:
        rep.append(("PASS", "I15", f"{len(cuts)} 个切点全局秒均与预算表段界对齐"))


def check_impact_frame(head, segs, rep):
    """I24 冲击帧全局秒一致性：总控卡「冲击帧：全局 X–Ys，归属段N，距段首 Zs」声明，须与段N内实际冲击帧的段内秒数交叉一致。
    【2026-11-24 重新生成包实测】总控卡写"冲击帧全局 17.5–17.7s，归属段4，距段首 2.5s"，但段4 实际把冲击帧写在段内 3.5–3.7s
    （对应全局 18.5–18.7s），差整整 1s——机器层此前完全无冲击帧检查，此不一致静默漏过。"""
    m_head = re.search(r"冲击帧[：:]\s*全局\s*([\d.]+)\s*[–—~\-]\s*([\d.]+)s[，,]\s*归属段\s*(\d+).*?距段首\s*([\d.]+)s", head)
    if not m_head:
        # 无冲击帧声明（"冲击帧：无"）或格式未匹配
        if "冲击帧" in head and "无" in head.split("冲击帧", 1)[1][:8]:
            rep.append(("PASS", "I24", "总控卡声明无冲击帧，跳过一致性核对"))
        else:
            rep.append(("WARN", "I24", "总控卡未解析到冲击帧声明行（或格式非标准）——冲击帧全局秒与段内实际无法核对"))
        return
    g0, g1, seg_no, dist = float(m_head.group(1)), float(m_head.group(2)), int(m_head.group(3)), float(m_head.group(4))
    # 找段N 内实际冲击帧的段内秒数
    seg = next((s for s in segs if s["no"] == seg_no), None)
    if not seg:
        rep.append(("WARN", "I24", f"总控卡声明冲击帧归属段{seg_no}，但未找到该段正文"))
        return
    found = None
    for line in seg["text"].splitlines():
        s = line.strip()
        # 段内冲击帧子段格式：- 3.5–3.7s【冲击帧｜...】
        m = re.search(r"([\d.]+)\s*[–—~\-]\s*([\d.]+)s\s*[【\[]冲击帧", s)
        if m:
            found = (float(m.group(1)), float(m.group(2)))
            break
    if found is None:
        rep.append(("FAIL", "I24", f"总控卡声明冲击帧归属段{seg_no}，但段{seg_no} 正文未解析到「X–Ys【冲击帧】」子段——冲击帧声明与段内实际不符"))
        return
    seg_start, seg_end = found
    # 校验：总控卡"距段首 Zs"应等于段内实际冲击帧起点 seg_start
    if abs(seg_start - dist) > 0.01:
        rep.append(("FAIL", "I24", f"冲击帧全局秒声明与段内实际不一致：总控卡写「归属段{seg_no}，距段首 {f2s(dist)}s」，但段{seg_no} 实际冲击帧在段内 {f2s(seg_start)}–{f2s(seg_end)}s（距段首 {f2s(seg_start)}s，差 {f2s(seg_start - dist)}s）——冲击帧的全局位置与段内落点对不上，须对齐"))
    else:
        rep.append(("PASS", "I24", f"冲击帧全局秒一致：段{seg_no} 段内 {f2s(seg_start)}–{f2s(seg_end)}s = 距段首 {f2s(dist)}s，与总控卡声明相符"))


def check_first_seg_neg(segs, rep):
    """I19 首段负面约束不得带「非首段附加」——段1 无承接区，不应有该项。【2026-12-16 竹林烤鸡 段1 误带非首段附加修订】"""
    if not segs:
        return
    first = segs[0]
    if "非首段附加" in (first.get("text") or ""):
        rep.append(("WARN", "I19", f"段{first['no']}（首段）负面约束含「非首段附加」——段1 无承接区，该项仅段N≥2 适用，请删除"))
    else:
        rep.append(("PASS", "I19", "首段负面约束未误带「非首段附加」"))


def check_meta_leak(head, segs, rep):
    """交付净化探针：交付卡（总控卡 + 各段）禁出现生成侧元话语/草稿纸。
    【2026-12-16 元词泄露修订：测试二把「机器枚举 5+5+7+8=25s…不成立…修正」整段写进交付卡、
    测试四把「【执行提示】执行节点请填帧数…成片验收公式」写进交付卡——此前交付净化只拦了
    「对账/残差/注」，没拦机器枚举/修正/不成立/成片验收公式/执行节点请填 这类元词】"""
    META_WORDS = ("机器枚举", "机器验算", "不成立", "修正", "成片验收公式", "执行节点请填",
                  "执行提示", "禁止填秒数", "余Ns并入", "帧实算", "残差", "对账", "向上吸附",
                  "align_frame_count", "best_combo", "网格步长")
    hits = []
    for label, text in [("总控卡", head)] + [(f"段{seg['no']}", seg["text"]) for seg in segs]:
        for w in META_WORDS:
            if w in text:
                hits.append((label, w))
    for label, w in hits:
        rep.append(("FAIL", "I18", f"{label} 出现生成侧元话语「{w}」——交付卡是投喂 H3 的提示词，禁出现对账/枚举/换算/修正等生成侧草稿纸（机器枚举、残差、对账、成片验收公式、执行节点请填 等一律不得进交付卡）"))
    if not hits:
        rep.append(("PASS", "I18", "交付卡未见生成侧元话语（机器枚举/对账/残差/执行提示等）"))


def main():
    if len(sys.argv) < 2:
        print("用法: python 自检_提示词包.py <总控卡分段包.md路径>")
        return 1
    path = sys.argv[1]
    text, head, segs = load(path)
    if not segs:
        print("[FAIL] 未解析到任何「段N 提示词」区块，也不是单份完整提示词（须含「整体基调：」与「镜头1｜」结构）")
        return 1
    single = segs[0].get("single", False)
    rep = []
    # 纯「---」分隔无【段N 提示词】标题的分段包：能解析但可读性差、漏标题易致段号漂移【2026-12-16 竹林烤鸡 无段标题修订】
    if not single and any("无标题" in (seg.get("title") or "") for seg in segs):
        rep.append(("WARN", "I18", "分段包以纯「---」分隔、未写「【段N 提示词】」标题——可读性与段号定位均有风险，建议各段补「【段N 提示词】」标题"))
    if single:
        # 单份模式：跳过依赖总控卡的检查（I1 预算/I5 基调逐字），其余内容类检查全量跑【2026-11-24 单份支持新增】
        # 【2026-11-24 第5次复发修订：单份同样跑 I4 登记核对——check_image_registry 已支持 head 为空时从段内搜登记行】
        # 【2026-11-24 10s 误分段修订：单份模式无总控卡预算表，budget 传 None——此前引用未定义变量 budget 直接 UnboundLocalError，
        #   单份探针从未跑通（一进单份模式即崩），是"单份路径机器失明"的直接表现】
        check_total_duration(segs, rep)
        for seg in segs:
            check_time_coverage(seg, rep, None)
        check_binding(head, segs, rep)
        check_verb_uniqueness(segs, rep)
        check_dialog(segs, rep)
        check_dialog_budget(segs, rep)
        check_seam_audio(segs, rep)
        check_bgm(segs, rep)
        check_image_registry(head, segs, rep)
        check_binding_guard(segs, rep)
        check_process_anchor(segs, rep)
        check_axis(segs, rep)
        check_light_anchor(segs, rep)
        check_content_density(segs, rep)
        check_camera_overload(segs, rep)
        check_dangling_gaze(segs, rep)
        check_cinematic(segs, rep)
        check_continuous_motion(segs, rep)
        check_meta_leak(head, segs, rep)
    else:
        # 【2026-11-24 10s 分段2 新探针修订：从总控卡预算表提取段号→帧数映射，供 check_time_coverage 帧数回退取数】
        budget = {}
        for bno, bfr in re.findall(r"段\s*(\d+)\s*[｜|]\s*执行填\s*(\d+)\s*帧", head):
            budget[int(bno)] = int(bfr)
        check_frame_budget(head, segs, rep)
        check_cutpoint_alignment(head, segs, rep)
        check_impact_frame(head, segs, rep)
        for seg in segs:
            check_time_coverage(seg, rep, budget)
        common_neg = get_common_neg_baseline(head)  # 【2026-11-27 公共信息上收新增：I9/I11 判据并入总控卡公共负面基线】
        check_binding(head, segs, rep)
        check_tone(head, segs, rep)
        check_first_seg_neg(segs, rep)
        check_reentry(segs, rep)
        check_verb_uniqueness(segs, rep)
        check_dialog(segs, rep, common_neg)
        check_dialog_budget(segs, rep)
        check_seam_audio(segs, rep)
        check_bgm(segs, rep, common_neg)
        check_image_registry(head, segs, rep)
        check_binding_guard(segs, rep)
        check_process_anchor(segs, rep)
        check_axis(segs, rep)
        check_light_anchor(segs, rep)
        check_content_density(segs, rep)
        check_segment_density(segs, rep)
        check_camera_continuity(segs, rep)
        check_hook_chain(head, segs, rep)
        check_camera_overload(segs, rep)
        check_dangling_gaze(segs, rep)
        check_state_inheritance(segs, rep)
        check_cinematic(segs, rep)
        check_continuous_motion(segs, rep)
        check_audio_peak_scope(head, segs, rep)
        check_meta_leak(head, segs, rep)

    n_fail = sum(1 for r in rep if r[0] == "FAIL")
    n_warn = sum(1 for r in rep if r[0] == "WARN")
    print(f"==== 自检_提示词包 报告：{Path(path).name} ====")
    for lvl, inv, msg in rep:
        print(f"[{lvl}] {inv}｜{msg}")
    print(f"==== 合计：FAIL {n_fail}｜WARN {n_warn}｜{'不得交付，回改后重跑' if n_fail else '机器层通过（WARN 为启发式提示，按提示复核即可）'} ====")
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(main())
