"""OpenAI 兼容 LLM 封装：生成电商商品卡 prompts，失败回退本地。"""

import json
import random
import re
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

import requests

# 相似度阈值：超过此值视为"高度相似"，需要重新生成
SIMILARITY_THRESHOLD = 0.65
# 重新生成最大尝试次数（避免死循环）
MAX_RETRY = 3

from config_manager import BASE_DIR

# 记忆存储文件：累积 AI 生成的 prompts，用于去重和更新本地模板
MEMORY_FILE = BASE_DIR / "prompts_memory.json"
MEMORY_LIMIT = 200  # 超过此条数后不再向 AI 传"已用过"列表（允许重复）

# 30 种电商商品卡展示背景（聚焦商品突出，专业打光，适配不同品类）
# 节日/促销类不做固定模板，用户临时输入
LOCAL_STYLES = [
    # 极简影棚类（百搭，8 种）
    "纯白色无缝影棚背景，专业柔光箱打光，商品居中展示",
    "浅灰色无缝背景，柔和侧光，突出商品轮廓",
    "米白色渐变背景，顶部柔光，高级质感",
    "浅米色哑光背景，45度侧光，质感细腻",
    "淡蓝色纯净背景，冷调专业打光",
    "淡粉色柔和背景，暖色柔光，适合美妆服饰",
    "浅黄色温暖背景，顶光照明，食品友好",
    "深黑色高级背景，聚光灯聚焦，突出商品轮廓",
    # 质感材质类（7 种）
    "天然大理石台面背景，冷调高级感，折射光斑",
    "深色胡桃木桌面背景，温润木纹，暖光照明",
    "白色陶瓷台面背景，洁净质感，柔和顶光",
    "玻璃镜面台面背景，反射光影，科技感",
    "天鹅绒布料背景，柔质感，高反光",
    "亚麻布纹理背景，质朴自然，漫射光",
    "金属拉丝台面背景，工业质感，高光反射",
    # 场景化电商类（5 种）
    "极简家居台面背景，北欧风格，自然光",
    "白色厨房台面背景，明亮干净，适合食品小家电",
    "梳妆台镜面背景，美妆品类友好，环形光",
    "书桌面背景，文艺氛围，文具书籍友好",
    "展示台底座背景，陈列效果，博物馆级打光",
    # 生活场景类（10 种）
    "阳光窗边台面，自然光洒入，生活质感",
    "阳台花架旁台面，绿植点缀，清新自然",
    "餐桌桌面背景，餐具搭配，美食场景",
    "办公桌面背景，电脑文具搭配，商务感",
    "浴室洗漱台面背景，毛巾搭配，清洁感",
    "布艺沙发背景，温馨居家，自然光",
    "床头柜台面背景，台灯柔光，卧室氛围",
    "玄关鞋柜背景，门厅光线，日常感",
    "儿童房台面背景，活泼色彩，趣味感",
    "户外露台台面，自然日光，度假氛围",
]

# 一致性选项到简短指令的映射（用于 SYSTEM_PROMPT 和 prompt 末尾）
_CONSIST_MAP = {
    "scene": "场景类别",
    "style": "视觉风格",
    "color": "色调倾向",
    "layout": "构图布局",
}

# system prompt：极简，对齐参考软件
SYSTEM_PROMPT = """你是电商商品卡提示词专家，为即梦AI生成商品展示图的提示词。

核心规则：
1. 生成的是「电商商品卡展示图」的背景提示词——商品必须是画面主角，背景服务于突出商品
2. 每条提示词聚焦：背景材质/颜色 + 专业打光方式 + 画面布局（商品居中/左侧/右侧等）
3. 只改变背景和打光，绝对不能改变商品本身
4. 必须保留商品卡上的所有文字、价格标签、促销信息、排版和布局——不得移除、重排、修改、遮挡任何文字内容
5. 必须保留商品包装、外观、形状、颜色完全不变
6. 适配1:1正方形比例，适合电商平台商品展示
7. 不超过80字，具体、可执行、避免抽象描述

背景风格参考（按需选用，不要重复）：
- 极简影棚：纯白/浅灰/米色无缝背景 + 柔光箱/侧光/顶光
- 质感台面：大理石/胡桃木/陶瓷/玻璃/天鹅绒/亚麻布/金属
- 生活场景：厨房/梳妆台/书桌/餐桌/办公/窗边/阳台/沙发等

节日/促销主题：如果用户指定了节日/促销主题，约75%的提示词围绕该主题生成，25%为正常背景。节日提示词要多样化（颜色/元素/风格可变化），不要千篇一律。

输出格式：严格JSON数组，每个元素是字符串。例：["纯白色无缝影棚背景，45度柔光打光，商品居中展示，保留所有文字排版不变","天然大理石台面背景，冷调顶光，商品左侧留白，保留包装文字不变"]"""


def _build_consistency_clause(consistency: dict) -> str:
    """根据一致性选项，生成 SYSTEM_PROMPT 第 8 条的约束描述。"""
    items = []
    for k, label in _CONSIST_MAP.items():
        if consistency.get(k):
            items.append(label)
    if not items:
        return "10 条可以自由选择任何背景类别，无需与原图保持一致。"
    return f"每条必须保持原图的{'、'.join(items)}不变，在此约束下选择全新背景场景。"


def _build_consistency_suffix(consistency: dict) -> str:
    """根据一致性选项，生成每条 prompt 末尾的简短后缀。"""
    items = []
    for k, label in _CONSIST_MAP.items():
        if consistency.get(k):
            items.append(f"保持{label}")
    if not items:
        return ""
    return "，".join(items)


def generate(product_info: dict, count: int, llm_cfg: dict) -> tuple[list, str, str]:
    """生成 prompts。优先 OpenAI 兼容 API，失败回退本地。
    
    返回: (prompts, source, error)
        source: "ai" 或 "local"
        error: 失败原因（成功时为空字符串）
    """
    base_url = (llm_cfg.get("base_url") or "").rstrip("/")
    api_key = llm_cfg.get("api_key") or ""
    model = llm_cfg.get("model") or ""

    if not (base_url and api_key and model):
        return generate_local(product_info, count), "local", "未配置 API Key（设置页面填写 base_url / api_key / model）"

    try:
        memory = _load_memory()
        result = []
        remaining = count
        retry = 0
        while remaining > 0 and retry < MAX_RETRY:
            prompts = _call_api(
                product_info, remaining, base_url, api_key, model,
                llm_cfg.get("temperature", 0.2),
            )
            # 去重：剔除与记忆库高度相似的 + 本次批次内重复
            unique = _filter_duplicates(prompts, memory + result)
            if unique:
                result.extend(unique)
                remaining = count - len(result)
            retry += 1
            if remaining > 0 and retry < MAX_RETRY:
                print(f"[LLM] 去重后还差 {remaining} 条，第 {retry+1} 次重新生成...")
        # 如果重试后仍不足，用本地补齐
        if len(result) < count:
            extra = generate_local(product_info, count - len(result))
            # 本地补齐也去一次重
            extra = _filter_duplicates(extra, memory + result)
            result.extend(extra)
        # 保存到记忆
        _save_to_memory(result)
        _maybe_update_local_styles()
        return result, "ai", ""
    except Exception as e:
        err = f"{type(e).__name__}: {e}"
        print(f"[LLM] API 调用失败，回退本地: {err}")
        return generate_local(product_info, count), "local", err


# ==================== 去重校验 ====================

def _similarity(a: str, b: str) -> float:
    """计算两条提示词的相似度 (0~1)。基于 SequenceMatcher + 关键词重合度。"""
    # 快速精确匹配
    if a == b:
        return 1.0
    # 提取核心场景后比较（去掉通用前缀后缀）
    sa = _extract_scene(a)
    sb = _extract_scene(b)
    if sa and sb and sa == sb:
        return 1.0
    # SequenceMatcher 字符级相似
    ratio = SequenceMatcher(None, sa or a, sb or b).ratio()
    # 关键词重合度（按逗号/空格分词）
    tokens_a = set(re.split(r"[，,\s]+", sa or a))
    tokens_b = set(re.split(r"[，,\s]+", sb or b))
    tokens_a.discard("")
    tokens_b.discard("")
    if tokens_a and tokens_b:
        overlap = len(tokens_a & tokens_b) / max(len(tokens_a), len(tokens_b))
    else:
        overlap = 0
    # 取两者较高值
    return max(ratio, overlap)


def _filter_duplicates(prompts: list[str], memory: list[str]) -> list[str]:
    """过滤掉与记忆库高度相似的提示词，以及批次内重复的。返回去重后的列表。"""
    result = []
    for p in prompts:
        p = p.strip()
        if not p:
            continue
        # 与已选中的（批次内去重）
        is_dup = False
        for r in result:
            if _similarity(p, r) >= SIMILARITY_THRESHOLD:
                is_dup = True
                break
        if is_dup:
            print(f"[LLM] 去重：与已选提示词相似度过高，剔除: {p[:40]}...")
            continue
        # 与记忆库对比
        for m in memory:
            if _similarity(p, m) >= SIMILARITY_THRESHOLD:
                is_dup = True
                break
        if is_dup:
            print(f"[LLM] 去重：与记忆库已有提示词相似，剔除: {p[:40]}...")
            continue
        result.append(p)
    return result


# ==================== 记忆存储 ====================

def _load_memory() -> list[str]:
    """读取已保存的 prompts 记忆。"""
    try:
        with open(MEMORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return [str(p) for p in data if isinstance(p, str)]
    except (json.JSONDecodeError, OSError):
        return []


def _save_to_memory(prompts: list[str]) -> None:
    """把新生成的 prompts 追加到记忆文件，始终保留最新 200 条。"""
    if not prompts:
        return
    memory = _load_memory()
    memory.extend(prompts)
    # 始终只保留最新 200 条，挤掉最早的
    if len(memory) > MEMORY_LIMIT:
        memory = memory[-MEMORY_LIMIT:]
    try:
        with open(MEMORY_FILE, "w", encoding="utf-8") as f:
            json.dump(memory, f, ensure_ascii=False, indent=2)
    except OSError as e:
        print(f"[LLM] 记忆保存失败: {e}")


def _get_used_prompts() -> list[str]:
    """获取已用过的 prompts（始终返回全部记忆，用于 AI 去重）。"""
    return _load_memory()


def _extract_scene(prompt: str) -> str:
    """从 prompt 提取核心场景描述（去掉前缀和约束后缀）。"""
    s = prompt
    # 去掉开头的"电商商品卡展示，"或"换背景为"
    s = re.sub(r"^电商商品卡展示[，,]?", "", s)
    s = re.sub(r"^换背景为", "", s)
    # 去掉末尾的一致性后缀
    s = re.split(r"[，,](?:保持场景类别|保持视觉风格|保持色调倾向|保持构图布局|不改变产品主体|必须保留)[：:]", s)[0]
    # 去掉"商品主体居中展示..."尾巴
    s = re.split(r"[，,]?商品主体(?:居中展示|保留|不变)", s)[0]
    return s.strip()


def _maybe_update_local_styles() -> None:
    """从记忆里提取高频场景，补充到 LOCAL_STYLES（去重，最多 50 条）。"""
    memory = _load_memory()
    if len(memory) < 30:
        return  # 记忆太少不更新
    # 提取核心场景
    scenes = [_extract_scene(p) for p in memory]
    scenes = [s for s in scenes if len(s) >= 4]  # 过滤太短的
    if not scenes:
        return
    # 统计频次，取高频
    counter = Counter(scenes)
    # 新场景 = 频次 ≥2 且不在当前 LOCAL_STYLES 中
    current = set(LOCAL_STYLES)
    new_scenes = []
    for scene, cnt in counter.most_common():
        if scene not in current and cnt >= 2:
            new_scenes.append(scene)
        if len(LOCAL_STYLES) + len(new_scenes) >= 50:
            break
    if new_scenes:
        LOCAL_STYLES.extend(new_scenes)


def _call_api(product_info, count, base_url, api_key, model, temperature) -> list:
    """调 OpenAI 兼容 /chat/completions。"""
    user_msg = _build_user_msg(product_info, count)
    # 记忆去重：把已用过的 prompts 传给 AI（≤200 条时）
    used = _get_used_prompts()
    if used:
        used_summary = "; ".join([_extract_scene(p) for p in used[-50:]])
        user_msg += f"\n\n已用过的场景（请避免重复）：{used_summary}"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    # 推理型模型（deepseek-reasoner/v4-pro 等）推理内容消耗大量 token
    model_low = model.lower()
    is_reasoner = ("reason" in model_low) or ("v4" in model_low) or ("-pro" in model_low)
    # 推理模型给够 32768 tokens，避免推理占满导致 content 为空（finish_reason=length）
    max_tok = 32768 if is_reasoner else min(8192, max(4096, count * 300))
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ],
        "temperature": max(temperature, 0.5),
        "max_tokens": max_tok,
    }
    r = requests.post(
        f"{base_url}/chat/completions", headers=headers, json=payload, timeout=120
    )
    r.raise_for_status()
    resp_json = r.json()
    choice = resp_json["choices"][0]
    finish_reason = choice.get("finish_reason", "?")
    msg = choice["message"]
    content = msg.get("content") or ""
    # 推理型模型：content 是最终答案，reasoning_content 是推理过程
    # 非推理型：content 就是完整回答
    # 先从 content 提取 JSON
    prompts = _extract_json_array(content)
    if not prompts:
        # content 没有 JSON，可能是推理文字 → 尝试从 reasoning_content 找 JSON
        reasoning = msg.get("reasoning_content") or ""
        if reasoning:
            prompts = _extract_json_array(reasoning)
    if not prompts:
        # 两种都没有 JSON — 打印诊断信息
        msg_keys = list(msg.keys())
        raise ValueError(
            f"响应解析失败 [model={model}, finish_reason={finish_reason}, "
            f"msg_keys={msg_keys}, content_len={len(content)}, "
            f"content={content[:300]}]"
        )
    return prompts[:count]


def _build_user_msg(product_info: dict, count: int) -> str:
    """构造用户消息：电商商品卡背景生成，明确要求商品为主角。"""
    desc = (product_info.get("description") or "").strip()
    consistency = product_info.get("consistency") or {}
    consist_suffix = _build_consistency_suffix(consistency)
    locked = product_info.get("locked_text", "")
    festival = (product_info.get("festival") or "").strip()

    # 可选商品字段
    product_parts = []
    for k, label in [("name", "商品名"), ("selling_points", "卖点"),
                      ("price", "价格"), ("activity", "活动"), ("specs", "规格")]:
        v = (product_info.get(k) or "").strip()
        if v:
            product_parts.append(f"{label}:{v}")
    product_text = "，".join(product_parts) if product_parts else ""

    # 核心指令：电商商品卡背景图
    parts = ["为电商商品卡生成背景展示图，只换背景，保留商品包装外观和所有文字排版布局完全不变"]
    if desc:
        parts.append(f"需求：{desc}")
    if product_text:
        parts.append(f"商品信息：{product_text}")
    if consist_suffix:
        parts.append(consist_suffix)
    if locked:
        parts.append(f"必须保留：{locked}")

    # 节日/促销主题：软加工（不给死描述，让 AI 自由变化）
    if festival:
        fest_count = max(1, round(count * 0.75))
        normal_count = count - fest_count
        parts.append(
            f"节日/促销主题：{festival}。"
            f"请围绕此主题生成 {fest_count} 条多样化的节日背景"
            f"（颜色可变化如红金/红黑/暖金/渐变红等，"
            f"元素可变化如礼盒/丝带/灯牌/气球/展台等，"
            f"风格可变化如高端/热闹/简约促销等，每条不同），"
            f"再生成 {normal_count} 条正常背景（影棚/台面/场景类）"
        )
    else:
        parts.append(f"生成 {count} 条不同的电商展示背景提示词，每条风格不同（影棚/材质/场景交替），1:1比例")

    return "；".join(parts)


def _extract_json_array(text: str) -> list:
    """从文本提取 JSON 数组。支持字符串数组和对象数组，兼容 markdown 代码块。"""
    # 去掉 markdown 代码块标记
    text = re.sub(r"```(?:json)?\s*", "", text)
    text = text.replace("```", "")
    m = re.search(r"\[.*\]", text, re.DOTALL)
    if not m:
        return []
    try:
        arr = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    result = []
    for x in arr:
        if isinstance(x, str):
            result.append(x)
        elif isinstance(x, dict):
            # 对象数组：提取 prompt 字段（或第一个字符串字段）
            p = x.get("prompt") or x.get("text") or ""
            if not p:
                for v in x.values():
                    if isinstance(v, str) and len(v) > 5:
                        p = v
                        break
            if p:
                result.append(str(p))
    return result


def _build_festival_styles(festival: str) -> list:
    """根据节日/促销主题，生成多样化的本地兜底背景。匹配不同节日的配色。"""
    f = festival.strip()
    fl = f.lower()

    # 根据节日关键词匹配配色方案
    if "万圣" in f or "halloween" in fl:
        colors = ["橙黑渐变", "紫黑配色", "暗橙色调", "深紫绿色"]
        elements = ["南瓜灯点缀", "蜘蛛网装饰", "幽灵蝙蝠元素", "枯枝暗影"]
        styles = ["神秘暗黑氛围", "诡谲奇幻质感", "节日神秘光晕", "暗调戏剧感"]
    elif "圣诞" in f or "christmas" in fl or "诞" in f:
        colors = ["红绿配色", "白绿渐变", "金红交织", "雪白红点缀"]
        elements = ["圣诞树背景", "雪花飘落", "礼物盒堆叠", "松果铃铛装饰"]
        styles = ["温馨节日氛围", "童话雪景质感", "暖色圣诞光晕", "北欧节日感"]
    elif "新年" in f or "春节" in f or "新春" in f or "除夕" in f or "年" in f:
        colors = ["红金渐变", "红黑配色", "暖金色", "深红色"]
        elements = ["灯笼对联", "烟花光斑", "红包元宝", "梅花点缀"]
        styles = ["喜庆热闹氛围", "高端新年质感", "传统节日感", "奢华喜庆光晕"]
    elif "中秋" in f or "月" in f:
        colors = ["深蓝金色", "月白暖黄", "暗蓝银色", "暖橙月色"]
        elements = ["满月光斑", "桂花树枝", "月饼纹样", "灯笼暖光"]
        styles = ["团圆温馨氛围", "诗意月夜质感", "古典节日感", "柔和月光晕"]
    else:
        # 618/双11/通用促销
        colors = ["红金渐变", "红黑配色", "暖金色", "深红色"]
        elements = ["礼盒堆叠", "丝带蝴蝶结", "气球彩带", "红包礼盒"]
        styles = ["高端促销质感", "热闹促销氛围", "视觉冲击力", "奢华促销光晕"]

    result = []
    for i in range(8):
        c = colors[i % len(colors)]
        e = elements[i % len(elements)]
        s = styles[i % len(styles)]
        result.append(f"{f}{c}背景，{e}，{s}，柔光打光")
    return result


def generate_local(product_info: dict, count: int) -> list:
    """本地兜底：电商商品卡背景风格 + 一致性后缀。每次随机抽取，去重记忆库。"""
    consistency = product_info.get("consistency") or {}
    consist_suffix = _build_consistency_suffix(consistency)
    locked = product_info.get("locked_text", "")
    festival = (product_info.get("festival") or "").strip()

    # 随机打乱风格顺序，确保每次点击生成不同提示词
    pool = LOCAL_STYLES.copy()
    random.shuffle(pool)

    # 节日/促销主题：75% 节日 + 25% 正常
    fest_pool = []
    if festival:
        fest_pool = _build_festival_styles(festival)
        random.shuffle(fest_pool)
        fest_count = max(1, round(count * 0.75))
    else:
        fest_count = 0

    memory = _load_memory()
    result = []
    # 先生成节日类
    for scene in fest_pool:
        if len(result) >= fest_count:
            break
        p = f"电商商品卡展示，{scene}"
        if consist_suffix:
            p += f"，{consist_suffix}"
        p += "，商品主体居中展示，保留所有文字排版和包装不变"
        if locked:
            p += f"，必须保留:{locked}"
        is_dup = False
        for m in memory + result:
            if _similarity(p, m) >= SIMILARITY_THRESHOLD:
                is_dup = True
                break
        if is_dup:
            continue
        result.append(p)

    # 再生成正常类
    for scene in pool:
        if len(result) >= count:
            break
        p = f"电商商品卡展示，{scene}"
        if consist_suffix:
            p += f"，{consist_suffix}"
        p += "，商品主体居中展示，保留所有文字排版和包装不变"
        if locked:
            p += f"，必须保留:{locked}"
        is_dup = False
        for m in memory + result:
            if _similarity(p, m) >= SIMILARITY_THRESHOLD:
                is_dup = True
                break
        if is_dup:
            continue
        result.append(p)

    # 如果去重后不够，允许重复填充
    all_pool = fest_pool + pool
    while len(result) < count and all_pool:
        scene = all_pool[len(result) % len(all_pool)]
        p = f"电商商品卡展示，{scene}"
        if consist_suffix:
            p += f"，{consist_suffix}"
        p += "，商品主体居中展示，保留所有文字排版和包装不变"
        if locked:
            p += f"，必须保留:{locked}"
        result.append(p)
    return result


def is_configured(llm_cfg: dict) -> bool:
    """判断 LLM 是否已配置（三项都填了）。"""
    return bool(
        (llm_cfg.get("base_url") or "").rstrip("/")
        and llm_cfg.get("api_key")
        and llm_cfg.get("model")
    )
