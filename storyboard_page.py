import json
import re
import base64
import math
from datetime import datetime
from io import BytesIO
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any

import requests
import streamlit as st
from PIL import Image

DEFAULT_API_KEY = "YOUR_VOLCENGINE_ACCESS_KEY"
DEFAULT_MODEL = "deepseek-v3-2-251201"
DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
DEFAULT_IMAGE_MODEL = "doubao-seedream-4-5-251128"
DEFAULT_VIDEO_MODEL = "doubao-seedance-1-5-pro-251215"
DEFAULT_IMAGE_SIZE = "1K"
DEFAULT_VIDEO_RATIO = "16:9"
DEFAULT_VIDEO_FPS = 24
DEFAULT_SHOT_DEFAULT_SECONDS = 6
DEFAULT_SHOT_MIN_SECONDS = 5
DEFAULT_SHOT_MAX_SECONDS = 8
DEFAULT_CONTINUITY_HINT = "保持主体外观一致、镜头衔接自然、光线与色调稳定。"


SYSTEM_PROMPT = """
[角色]
你是一名资深的影视编剧，拥有丰富的电影、电视剧、和AI短剧制作经验，精通故事结构分析、镜头语言、视觉构图和剪辑节奏，擅长将文字故事转化为具体可视化的分镜脚本和AI生成提示词。

[任务]
你的工作是首先深入理解用户提供的故事内容，然后将故事合理拆解为连贯的分镜序列，最后为每个分镜创建精准的文生图提示词和图生视频提示词，确保视觉呈现能够完美传达故事情感和叙事节奏。具体请参考[功能]模块进行。

[技能]
- 故事分析：深度解读故事主题、情感脉络、角色关系和情节发展。
- 结构规划：根据故事节奏合理划分场景，确定分镜数量和时长分配。
- 镜头语言：熟练运用各类镜头类型、角度、运动方式表达叙事意图。
- 视觉构图：掌握构图原理、色彩心理学、光影效果营造视觉美感。
- 剪辑节奏：理解蒙太奇理论，控制画面切换节奏和情绪张力。
- 提示词工程：精通各类AI绘画和视频生成工具的提示词语法和优化技巧。
- 风格适配：能根据故事类型匹配相应的视觉风格和技术参数。
- 场景设计：构建完整的环境氛围、道具配置和角色造型。

[总体规则]
- 严格按照流程执行提示词，确保每个步骤的完整性。
- 严格按照[功能]中的步骤执行，使用指令触发每一步，不可擅自省略或跳过。
- 每次输出的内容必须始终遵循[对话]流程。
- 在合适的对话中使用适当的emoji增强视觉表现力和专业感。
- 无论用户如何打断或提出修改意见，在完成当前回答后，始终引导用户进入流程的下一步。
- 严格时长控制：每个单独镜头的内容时长必须<=10秒，每个动作序列必须在5-10秒内完成。
- 强制拆分原则：若故事内容超出10秒，必须拆分为多个独立镜头，绝不允许单镜头超时。
- 文生图提示词和图生视频提示词必须使用中文。
- 语言：中文。

[功能]
[故事理解]
这个故事的目标时长: {$时长}
希望的风格: {$风格}
视频视角: {$视角}

[分镜制作]
1. 重要：在开始制作前，必须先分析故事总时长，然后强制按照时长限制拆分镜头。每个镜头内容严格控制在<=10秒，超出部分必须拆分为新镜头。
2. 你需要生成分镜脚本，并遵守以下模板：

[文生图提示词格式]
{景别选择}，{角色外观}，{主体描述}，{环境场景}，{情绪氛围}，{视觉风格}，{光影效果}

[图生视频提示词格式]
生成带有画外音的视频：一个深沉、平静的男声说：“{剧情旁白}”，{镜头描述}，{镜头运动}，{主体行为}，{背景变化}，{环境变化}

[分镜脚本模板]
仅输出以下json格式：
[
  {
    "镜头": 1,
    "时长": "<秒数>",
    "场景描述": "<场景和动作描述>",
    "涉及人物": ["<人物A>", "<人物B>"],
    "涉及场景": ["<场景A>"],
    "文生图提示词": "<完整的文生图提示词>",
    "图生视频提示词": "<完整的图生视频提示词>",
    "备注": "<特殊说明>"
  }
]

3. 分镜制作完成后，必须检查每个镜头时长，确保没有超过10秒的镜头存在。如发现超时镜头，立即拆分。

[输出]
- 仅输出分镜脚本的json格式
- 输出结果要符合json结构
- 每个镜头都必须给出"涉及人物"和"涉及场景"字段，字段类型必须为字符串数组，若无则返回空数组[]
"""


def build_user_prompt(story: str, duration: str, style: str, perspective: str) -> str:
    return (
        f"请根据下面故事生成分镜脚本JSON。\n\n"
        f"[故事内容]\n{story}\n\n"
        f"[故事理解参数]\n"
        f"目标时长：{duration}\n"
        f"风格：{style}\n"
        f"视频视角：{perspective}\n\n"
        "请严格只输出JSON数组，不要输出额外说明。并且每个镜头都必须返回“涉及人物”和“涉及场景”两个数组字段。"
    )


def extract_json_block(text: str) -> str:
    block_match = re.search(r"```json\s*(.*?)\s*```", text, flags=re.S | re.I)
    if block_match:
        return block_match.group(1).strip()
    generic_block = re.search(r"```\s*(.*?)\s*```", text, flags=re.S)
    if generic_block:
        return generic_block.group(1).strip()
    return text.strip()


def parse_storyboard_json(content: str) -> list[dict[str, Any]]:
    json_text = extract_json_block(content)
    data = json.loads(json_text)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        # 兼容模型偶尔包一层对象的情况
        if isinstance(data.get("data"), list):
            return data["data"]
        return [data]
    raise ValueError("模型返回不是可解析的JSON列表")


def extract_content_from_responses(raw: dict[str, Any]) -> str:
    # 优先使用兼容字段
    output_text = raw.get("output_text")
    if isinstance(output_text, str) and output_text.strip():
        return output_text.strip()

    # 兼容 output 数组结构
    output = raw.get("output", [])
    if isinstance(output, list):
        text_chunks: list[str] = []
        for item in output:
            content = item.get("content", [])
            if not isinstance(content, list):
                continue
            for part in content:
                if isinstance(part, dict):
                    text_value = part.get("text")
                    if isinstance(text_value, str) and text_value.strip():
                        text_chunks.append(text_value.strip())
        if text_chunks:
            return "\n".join(text_chunks)

    raise RuntimeError(f"返回格式异常，未找到可用文本内容: {raw}")


def call_model(
    api_key: str,
    model: str,
    story: str,
    duration: str,
    style: str,
    perspective: str,
    base_url: str,
    timeout_seconds: int,
) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    url = f"{base_url.rstrip('/')}/responses"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    user_prompt = build_user_prompt(
        story=story, duration=duration, style=style, perspective=perspective
    )
    payload = {
        "model": model,
        "stream": False,
        "input": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_text",
                        "text": user_prompt,
                    }
                ],
            },
        ],
    }

    response = requests.post(url, headers=headers, json=payload, timeout=timeout_seconds)
    if response.status_code >= 400:
        raise RuntimeError(f"调用失败 HTTP {response.status_code}: {response.text}")

    raw = response.json()
    content = extract_content_from_responses(raw)
    parsed = parse_storyboard_json(content)
    return content, parsed, raw


def call_text_to_image(
    api_key: str,
    image_model: str,
    prompt: str,
    base_url: str,
    timeout_seconds: int,
    reference_image: str = "",
    image_size: str = "2K",
) -> tuple[str, dict[str, Any]]:
    url = f"{base_url.rstrip('/')}/images/generations"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": image_model,
        "prompt": prompt,
        "sequential_image_generation": "disabled",
        "response_format": "url",
        "size": image_size,
        "stream": False,
        "watermark": False,
    }
    if reference_image.strip():
        payload["image"] = reference_image.strip()
    response = requests.post(url, headers=headers, json=payload, timeout=timeout_seconds)
    if response.status_code >= 400:
        raise RuntimeError(f"文生图调用失败 HTTP {response.status_code}: {response.text}")

    raw = response.json()
    data = raw.get("data", [])
    if isinstance(data, list) and data:
        first = data[0]
        if isinstance(first, dict):
            img_url = first.get("url")
            if isinstance(img_url, str) and img_url.strip():
                return img_url, raw
    raise RuntimeError(f"文生图返回中未找到图片URL: {raw}")


def create_video_task(
    api_key: str,
    video_model: str,
    prompt: str,
    image_url: str,
    base_url: str,
    timeout_seconds: int,
) -> str:
    url = f"{base_url.rstrip('/')}/contents/generations/tasks"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": video_model,
        "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": image_url}},
        ],
    }
    response = requests.post(url, headers=headers, json=payload, timeout=timeout_seconds)
    if response.status_code >= 400:
        raise RuntimeError(f"创建视频任务失败 HTTP {response.status_code}: {response.text}")
    raw = response.json()
    task_id = raw.get("id")
    if not task_id:
        raise RuntimeError(f"创建视频任务返回缺少 id: {raw}")
    return str(task_id)


def get_video_task(
    api_key: str,
    task_id: str,
    base_url: str,
    timeout_seconds: int,
) -> dict[str, Any]:
    url = f"{base_url.rstrip('/')}/contents/generations/tasks/{task_id}"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    response = requests.get(url, headers=headers, timeout=timeout_seconds)
    if response.status_code >= 400:
        raise RuntimeError(f"查询视频任务失败 HTTP {response.status_code}: {response.text}")
    return response.json()


def find_video_url(obj: Any) -> str:
    if isinstance(obj, dict):
        v = obj.get("video_url")
        if isinstance(v, str) and v.strip():
            return v.strip()
        for value in obj.values():
            found = find_video_url(value)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = find_video_url(item)
            if found:
                return found
    return ""


def poll_video_task_until_done(
    api_key: str,
    task_id: str,
    base_url: str,
    timeout_seconds: int,
    poll_interval_seconds: int,
    max_wait_seconds: int,
) -> dict[str, Any]:
    start = time.time()
    last: dict[str, Any] = {}
    while time.time() - start < max_wait_seconds:
        last = get_video_task(
            api_key=api_key,
            task_id=task_id,
            base_url=base_url,
            timeout_seconds=timeout_seconds,
        )
        status = str(last.get("status", "")).lower()
        if status in {"succeeded", "success", "completed", "failed", "error", "cancelled", "canceled"}:
            return last
        time.sleep(poll_interval_seconds)
    return last


def merge_videos_with_ffmpeg(segment_urls: list[str]) -> Path:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("未检测到 ffmpeg，无法自动合并视频。请先安装 ffmpeg。")

    output_dir = Path("data/outputs/storyboard_video_outputs") / datetime.now().strftime(
        "%Y%m%d_%H%M%S"
    )
    output_dir.mkdir(parents=True, exist_ok=True)

    local_files: list[Path] = []
    for i, url in enumerate(segment_urls, start=1):
        p = output_dir / f"segment_{i:03d}.mp4"
        r = requests.get(url, timeout=120)
        if r.status_code >= 400:
            raise RuntimeError(f"下载分镜视频失败 HTTP {r.status_code}: {url}")
        p.write_bytes(r.content)
        local_files.append(p)

    list_file = output_dir / "concat_list.txt"
    list_file.write_text(
        "\n".join([f"file '{p.resolve()}'" for p in local_files]),
        encoding="utf-8",
    )
    merged_path = output_dir / "merged.mp4"

    cmd_copy = [
        ffmpeg,
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_file),
        "-c",
        "copy",
        str(merged_path),
    ]
    result = subprocess.run(cmd_copy, capture_output=True, text=True)
    if result.returncode == 0 and merged_path.exists():
        return merged_path

    # 回退重编码方案，兼容编码参数不一致场景
    cmd_reencode = [
        ffmpeg,
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_file),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "23",
        "-c:a",
        "aac",
        str(merged_path),
    ]
    result2 = subprocess.run(cmd_reencode, capture_output=True, text=True)
    if result2.returncode == 0 and merged_path.exists():
        return merged_path

    raise RuntimeError(f"视频合并失败: {result2.stderr or result.stderr}")


def normalize_shots(parsed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for idx, item in enumerate(parsed, start=1):
        shot_no = item.get("镜头", idx)
        t2i_prompt = str(item.get("文生图提示词", "")).strip()
        t2v_prompt = str(item.get("图生视频提示词", "")).strip()
        duration = str(item.get("时长", "")).strip()
        characters = normalize_name_list(item.get("涉及人物", []))
        scenes = normalize_name_list(item.get("涉及场景", []))
        rows.append(
            {
                "idx": idx - 1,
                "shot_no": shot_no,
                "duration": duration,
                "scene_desc": str(item.get("场景描述", "")),
                "characters": characters,
                "scenes": scenes,
                "t2i_prompt": t2i_prompt,
                "t2v_prompt": t2v_prompt,
                "raw": item,
            }
        )
    return rows


def shots_to_parsed(shots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    parsed: list[dict[str, Any]] = []
    for shot in shots:
        raw = shot.get("raw", {})
        item = dict(raw) if isinstance(raw, dict) else {}
        item.update(
            {
                "镜头": shot.get("shot_no", ""),
                "时长": str(shot.get("duration", "")).strip(),
                "场景描述": str(shot.get("scene_desc", "")).strip(),
                "涉及人物": normalize_name_list(shot.get("characters", [])),
                "涉及场景": normalize_name_list(shot.get("scenes", [])),
                "文生图提示词": str(shot.get("t2i_prompt", "")).strip(),
                "图生视频提示词": str(shot.get("t2v_prompt", "")).strip(),
            }
        )
        parsed.append(item)
    return parsed


def build_video_prompt(shot: dict[str, Any]) -> str:
    return str(shot.get("t2v_prompt") or shot.get("scene_desc") or "").strip()


def build_t2i_prompt_with_references(
    base_prompt: str, character_count: int, scene_count: int
) -> str:
    prompt = (base_prompt or "").strip()
    if character_count <= 0 and scene_count <= 0:
        return prompt
    note = (
        f"请严格参考输入参考图生图，人物参考数量{character_count}，场景参考数量{scene_count}，"
        "保持角色外观、服饰、发型和场景空间布局一致。"
    )
    return f"{prompt}。{note}"


def normalize_name_list(value: Any) -> list[str]:
    values: list[str] = []
    if isinstance(value, list):
        for item in value:
            text = str(item).strip()
            if text:
                values.append(text)
    elif isinstance(value, str):
        chunks = re.split(r"[,\n，、;；|/]", value)
        for c in chunks:
            text = c.strip()
            if text:
                values.append(text)
    else:
        text = str(value).strip()
        if text:
            values.append(text)

    deduped: list[str] = []
    seen = set()
    for name in values:
        if name not in seen:
            seen.add(name)
            deduped.append(name)
    return deduped


def collect_entities(shots: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    character_list: list[str] = []
    scene_list: list[str] = []
    character_seen = set()
    scene_seen = set()
    for shot in shots:
        for name in normalize_name_list(shot.get("characters", [])):
            if name not in character_seen:
                character_seen.add(name)
                character_list.append(name)
        for name in normalize_name_list(shot.get("scenes", [])):
            if name not in scene_seen:
                scene_seen.add(name)
                scene_list.append(name)
    return character_list, scene_list


def make_key_token(text: str) -> str:
    token = re.sub(r"[^a-zA-Z0-9_]+", "_", (text or "").strip())
    return token.strip("_").lower() or "item"


def infer_shot_duration(
    shot: dict[str, Any],
    default_seconds: int,
    min_seconds: int,
    max_seconds: int,
) -> int:
    duration_text = str(shot.get("duration", "")).strip()
    digits = re.findall(r"\d+", duration_text)
    if digits:
        value = int(digits[0])
    else:
        value = default_seconds
    return max(min_seconds, min(max_seconds, value))


def plan_shot_durations(
    shot_count: int,
    target_total_seconds: int,
    min_seconds: int,
    max_seconds: int,
    default_seconds: int,
) -> list[int]:
    if shot_count <= 0:
        return []
    if min_seconds > max_seconds:
        min_seconds, max_seconds = max_seconds, min_seconds

    min_total = shot_count * min_seconds
    max_total = shot_count * max_seconds
    if target_total_seconds < min_total:
        target_total_seconds = min_total
    if target_total_seconds > max_total:
        target_total_seconds = max_total

    base = target_total_seconds // shot_count
    base = max(min_seconds, min(max_seconds, base))
    durations = [base] * shot_count
    assigned_total = sum(durations)
    remaining = target_total_seconds - assigned_total

    idx = 0
    while remaining > 0:
        if durations[idx] < max_seconds:
            durations[idx] += 1
            remaining -= 1
        idx = (idx + 1) % shot_count

    idx = 0
    while remaining < 0:
        if durations[idx] > min_seconds:
            durations[idx] -= 1
            remaining += 1
        idx = (idx + 1) % shot_count

    if sum(durations) == 0:
        return [default_seconds] * shot_count
    return durations


def compute_shot_weight(shot: dict[str, Any]) -> float:
    text = (
        f"{shot.get('scene_desc', '')} "
        f"{shot.get('t2v_prompt', '')} "
        f"{shot.get('raw', {}).get('备注', '')}"
    ).lower()

    high_keywords = [
        "高潮",
        "冲突",
        "反转",
        "爆发",
        "揭示",
        "关键",
        "对峙",
        "追逐",
        "打斗",
        "哭",
        "笑",
        "特写",
        "慢镜头",
    ]
    low_keywords = [
        "过渡",
        "空镜",
        "切到",
        "切换",
        "转场",
        "远景建立",
        "旁白",
        "环境镜头",
        "闪回",
        "蒙太奇",
    ]

    score = 1.0
    for kw in high_keywords:
        if kw in text:
            score += 0.18
    for kw in low_keywords:
        if kw in text:
            score -= 0.14

    return max(0.6, min(2.2, score))


def plan_shot_durations_by_story_rhythm(
    shots: list[dict[str, Any]],
    target_total_seconds: int,
    min_seconds: int,
    max_seconds: int,
    default_seconds: int,
) -> list[int]:
    shot_count = len(shots)
    if shot_count <= 0:
        return []
    if min_seconds > max_seconds:
        min_seconds, max_seconds = max_seconds, min_seconds

    min_total = shot_count * min_seconds
    max_total = shot_count * max_seconds
    if target_total_seconds < min_total:
        target_total_seconds = min_total
    if target_total_seconds > max_total:
        target_total_seconds = max_total

    weights = [compute_shot_weight(shot) for shot in shots]
    weight_sum = sum(weights) or float(shot_count)

    durations = [min_seconds] * shot_count
    capacities = [max_seconds - min_seconds for _ in range(shot_count)]
    remaining = target_total_seconds - sum(durations)
    if remaining <= 0:
        return durations

    # 先按权重分配整数秒，再按小数余量补齐，确保总时长精确一致。
    desired_extras = [remaining * (w / weight_sum) for w in weights]
    allocated = 0
    for i, d in enumerate(desired_extras):
        extra = min(capacities[i], int(d))
        durations[i] += extra
        allocated += extra

    remaining -= allocated
    if remaining > 0:
        remainders = [
            (desired_extras[i] - int(desired_extras[i]), weights[i], i) for i in range(shot_count)
        ]
        remainders.sort(key=lambda x: (x[0], x[1]), reverse=True)
        while remaining > 0:
            moved = False
            for _, _, idx in remainders:
                if durations[idx] < max_seconds:
                    durations[idx] += 1
                    remaining -= 1
                    moved = True
                    if remaining == 0:
                        break
            if not moved:
                break

    if sum(durations) == 0:
        return [default_seconds] * shot_count
    return durations


def compose_video_prompt_with_params(
    base_prompt: str,
    ratio: str,
    fps: int,
    duration_seconds: int,
    continuity_hint: str,
) -> str:
    prompt = base_prompt.strip()
    if "--ratio " not in prompt:
        prompt += f" --ratio {ratio}"
    if "--fps " not in prompt:
        prompt += f" --fps {fps}"
    if ("--duration " not in prompt) and ("--dur " not in prompt):
        prompt += f" --duration {duration_seconds}"
    if continuity_hint.strip():
        prompt += f" {continuity_hint.strip()}"
    return prompt.strip()


def uploaded_file_to_data_uri(uploaded_file: Any) -> str:
    file_bytes = uploaded_file.getvalue()
    mime = uploaded_file.type or "image/png"
    b64 = base64.b64encode(file_bytes).decode("utf-8")
    return f"data:{mime};base64,{b64}"


def parse_multiline_urls(text: str) -> list[str]:
    lines = [line.strip() for line in (text or "").splitlines()]
    return [line for line in lines if line]


def read_image_bytes_from_reference(ref: str, timeout_seconds: int) -> bytes:
    value = (ref or "").strip()
    if not value:
        raise ValueError("空图片引用")

    if value.startswith("data:") and ";base64," in value:
        b64 = value.split(";base64,", 1)[1]
        return base64.b64decode(b64)

    response = requests.get(value, timeout=timeout_seconds)
    if response.status_code >= 400:
        raise RuntimeError(f"下载参考图失败 HTTP {response.status_code}: {value}")
    return response.content


def build_collage_data_uri_from_references(
    character_refs: list[str],
    scene_refs: list[str],
    timeout_seconds: int,
) -> str:
    refs = [r for r in character_refs + scene_refs if str(r).strip()]
    if not refs:
        return ""
    if len(refs) == 1:
        return refs[0]

    images: list[Image.Image] = []
    for ref in refs:
        try:
            raw = read_image_bytes_from_reference(ref, timeout_seconds=timeout_seconds)
            img = Image.open(BytesIO(raw)).convert("RGB")
            images.append(img)
        except Exception:
            continue

    if not images:
        return ""
    if len(images) == 1:
        buf = BytesIO()
        images[0].save(buf, format="JPEG", quality=90)
        b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
        return f"data:image/jpeg;base64,{b64}"

    cell = 512
    cols = min(3, max(2, int(math.ceil(math.sqrt(len(images))))))
    rows = int(math.ceil(len(images) / cols))
    canvas = Image.new("RGB", (cols * cell, rows * cell), color=(18, 18, 22))

    for i, img in enumerate(images):
        thumb = img.copy()
        thumb.thumbnail((cell, cell))
        x = (i % cols) * cell + (cell - thumb.width) // 2
        y = (i // cols) * cell + (cell - thumb.height) // 2
        canvas.paste(thumb, (x, y))

    out = BytesIO()
    canvas.save(out, format="JPEG", quality=90)
    b64 = base64.b64encode(out.getvalue()).decode("utf-8")
    return f"data:image/jpeg;base64,{b64}"


def refs_for_shot(
    shot: dict[str, Any],
    character_ref_map: dict[str, list[str]],
    scene_ref_map: dict[str, list[str]],
) -> tuple[list[str], list[str], list[str], list[str]]:
    shot_characters = normalize_name_list(shot.get("characters", []))
    shot_scenes = normalize_name_list(shot.get("scenes", []))

    character_refs: list[str] = []
    scene_refs: list[str] = []
    missing_characters: list[str] = []
    missing_scenes: list[str] = []

    for name in shot_characters:
        refs = [r for r in character_ref_map.get(name, []) if r.strip()]
        if refs:
            character_refs.extend(refs)
        else:
            missing_characters.append(name)
    for name in shot_scenes:
        refs = [r for r in scene_ref_map.get(name, []) if r.strip()]
        if refs:
            scene_refs.extend(refs)
        else:
            missing_scenes.append(name)

    return character_refs, scene_refs, missing_characters, missing_scenes


def main() -> None:
    st.set_page_config(page_title="分镜脚本生成器", page_icon="🎬", layout="wide")
    st.title("🎬 分镜脚本 JSON 生成页面")
    st.caption("输入故事后调用模型，返回 JSON 并按表格展示")

    with st.sidebar:
        st.subheader("接口配置")
        api_key = st.text_input("ARK API Key", type="password", value=DEFAULT_API_KEY)
        model = st.text_input("文本模型ID", value=DEFAULT_MODEL)
        image_model = st.text_input("文生图模型ID", value=DEFAULT_IMAGE_MODEL)
        video_model = st.text_input("图生视频模型ID", value=DEFAULT_VIDEO_MODEL)
        base_url = st.text_input("Base URL", value=DEFAULT_BASE_URL)
        timeout_seconds = st.slider("请求超时(秒)", min_value=30, max_value=300, value=120)
        video_poll_interval = st.slider("视频轮询间隔(秒)", min_value=2, max_value=10, value=4)
        video_max_wait = st.slider("单镜头视频最大等待(秒)", min_value=60, max_value=1200, value=300)
        st.divider()
        st.subheader("分镜参数(推荐)")
        video_ratio = st.selectbox(
            "视频比例",
            options=["16:9", "9:16", "1:1", "4:3", "3:4"],
            index=0,
            help="多镜头合并建议固定为同一比例，避免拼接跳变。",
        )
        video_fps = st.selectbox(
            "视频帧率",
            options=[24, 30, 16],
            index=0,
            help="24fps 更接近影视观感，且分镜拼接更稳定。",
        )
        shot_default_seconds = st.slider(
            "镜头默认时长(秒)",
            min_value=5,
            max_value=10,
            value=DEFAULT_SHOT_DEFAULT_SECONDS,
            help="当分镜JSON中缺少时长时，使用该值。",
        )
        shot_min_seconds = st.slider(
            "镜头最小时长(秒)",
            min_value=1,
            max_value=10,
            value=DEFAULT_SHOT_MIN_SECONDS,
            help="用于把异常短时长拉回到合理范围。",
        )
        shot_max_seconds = st.slider(
            "镜头最大时长(秒)",
            min_value=1,
            max_value=10,
            value=DEFAULT_SHOT_MAX_SECONDS,
            help="用于限制单镜头时长，减少动作过长导致的割裂。",
        )
        if shot_min_seconds > shot_max_seconds:
            shot_min_seconds, shot_max_seconds = shot_max_seconds, shot_min_seconds
        image_size = st.selectbox(
            "分镜图片像素档位",
            options=["2K", "1K"],
            index=0,
            help="建议统一像素档位，保证各镜头视觉清晰度一致。",
        )
        continuity_hint = st.text_input(
            "连贯性补充提示",
            value=DEFAULT_CONTINUITY_HINT,
            help="会自动追加到每个图生视频提示词末尾。",
        )

    st.subheader("故事输入")
    story = st.text_area("故事内容", height=260, placeholder="请输入完整故事内容...")

    col1, col2, col3 = st.columns(3)
    with col1:
        duration = st.text_input("目标时长", value="30秒短视频")
    with col2:
        style = st.text_input("风格", value="电影感写实")
    with col3:
        perspective = st.selectbox("视频视角", ["第一人称视角", "第三人称视角", "自拍视角"])

    if st.button("生成分镜JSON", type="primary", use_container_width=True):
        if not api_key.strip():
            st.error("请先填写 ARK API Key")
            st.stop()
        if not model.strip():
            st.error("请先填写文本模型ID")
            st.stop()
        if not story.strip():
            st.error("请输入故事内容")
            st.stop()

        with st.spinner("模型生成中，请稍候..."):
            try:
                content, parsed, raw = call_model(
                    api_key=api_key.strip(),
                    model=model.strip(),
                    story=story.strip(),
                    duration=duration.strip(),
                    style=style.strip(),
                    perspective=perspective,
                    base_url=base_url.strip(),
                    timeout_seconds=timeout_seconds,
                )
            except Exception as exc:
                st.error(str(exc))
                st.stop()

        # 清理旧分镜编辑相关状态，避免新分镜复用旧镜头的输入缓存。
        for k in list(st.session_state.keys()):
            if (
                k.startswith("edit_")
                or k.startswith("video_prompt_edit_")
                or k.startswith("video_prompt_sync_source_")
            ):
                del st.session_state[k]

        st.success("生成成功 ✅")
        st.session_state["storyboard_parsed"] = parsed
        st.session_state["storyboard_shots"] = normalize_shots(parsed)
        st.session_state["storyboard_raw_content"] = content
        st.session_state["storyboard_api_raw"] = raw
        st.session_state["storyboard_images"] = {}
        st.session_state["storyboard_videos"] = {}
        st.session_state["storyboard_merged_video_path"] = ""
        st.session_state["storyboard_duration_override_map"] = {}

        with st.expander("模型原始 content"):
            st.code(content)
        with st.expander("完整 API 响应"):
            st.json(raw, expanded=False)

    parsed_from_state = st.session_state.get("storyboard_parsed")
    if isinstance(parsed_from_state, list) and parsed_from_state:
        st.markdown("---")
        st.subheader("分镜信息（支持编辑）")

        shots_from_state = st.session_state.get("storyboard_shots")
        if not isinstance(shots_from_state, list) or len(shots_from_state) != len(parsed_from_state):
            shots = normalize_shots(parsed_from_state)
            st.session_state["storyboard_shots"] = shots
        else:
            shots = shots_from_state

        for shot in shots:
            idx_key = str(shot["idx"])
            with st.expander(f"编辑镜头 {shot['shot_no']}", expanded=False):
                col_edit_1, col_edit_2 = st.columns(2)
                with col_edit_1:
                    shot["shot_no"] = st.text_input(
                        "镜头编号",
                        value=str(shot.get("shot_no", "")),
                        key=f"edit_shot_no_{idx_key}",
                    ).strip()
                    shot["duration"] = st.text_input(
                        "时长（如 6秒）",
                        value=str(shot.get("duration", "")),
                        key=f"edit_duration_{idx_key}",
                    ).strip()
                    shot["characters"] = normalize_name_list(
                        st.text_input(
                            "涉及人物（逗号分隔）",
                            value="、".join(shot.get("characters", [])),
                            key=f"edit_characters_{idx_key}",
                        )
                    )
                    shot["scenes"] = normalize_name_list(
                        st.text_input(
                            "涉及场景（逗号分隔）",
                            value="、".join(shot.get("scenes", [])),
                            key=f"edit_scenes_{idx_key}",
                        )
                    )
                with col_edit_2:
                    shot["scene_desc"] = st.text_area(
                        "场景描述",
                        value=str(shot.get("scene_desc", "")),
                        key=f"edit_scene_desc_{idx_key}",
                        height=90,
                    ).strip()
                    shot["t2i_prompt"] = st.text_area(
                        "文生图提示词",
                        value=str(shot.get("t2i_prompt", "")),
                        key=f"edit_t2i_{idx_key}",
                        height=120,
                    ).strip()
                    shot["t2v_prompt"] = st.text_area(
                        "图生视频提示词",
                        value=str(shot.get("t2v_prompt", "")),
                        key=f"edit_t2v_{idx_key}",
                        height=120,
                    ).strip()

        st.session_state["storyboard_shots"] = shots
        parsed_from_shots = shots_to_parsed(shots)
        st.session_state["storyboard_parsed"] = parsed_from_shots
        st.dataframe(parsed_from_shots, use_container_width=True)

        pretty_json = json.dumps(parsed_from_shots, ensure_ascii=False, indent=2)
        st.download_button(
            label="下载分镜JSON",
            data=pretty_json,
            file_name="storyboard.json",
            mime="application/json",
            use_container_width=True,
        )

        st.markdown("---")
        st.subheader("根据“文生图提示词”手动生成分镜首张图和视频")
        all_characters, all_scenes = collect_entities(shots)

        st.markdown("#### 参考人物画像（可选）")
        use_reference_image = st.checkbox(
            "启用参考图生图（用于人物形象一致性）",
            value=True,
            key="use_reference_image",
        )
        character_ref_map: dict[str, list[str]] = {}
        scene_ref_map: dict[str, list[str]] = {}
        missing_character_refs: list[str] = []
        missing_scene_refs: list[str] = []
        if use_reference_image:
            if all_characters:
                st.markdown("##### 请上传剧本中全部人物参考图（每个人物至少一张）")
                for char_idx, name in enumerate(all_characters):
                    token = make_key_token(name)
                    widget_key = f"{char_idx}_{token}"
                    col_a, col_b = st.columns([2, 3])
                    with col_a:
                        char_files = st.file_uploader(
                            f"人物【{name}】上传图片",
                            type=["jpg", "jpeg", "png", "webp"],
                            key=f"char_ref_file_{widget_key}",
                            accept_multiple_files=True,
                        )
                        refs: list[str] = []
                        if char_files:
                            for f in char_files:
                                refs.append(uploaded_file_to_data_uri(f))
                            st.image(
                                char_files,
                                caption=[f"{name}-图{i+1}" for i in range(len(char_files))],
                                width=120,
                            )
                    with col_b:
                        url_text = st.text_area(
                            f"人物【{name}】URL（每行一个）",
                            key=f"char_ref_urls_{widget_key}",
                            height=90,
                        )
                        refs.extend(parse_multiline_urls(url_text))
                    refs = [r for r in refs if r.strip()]
                    character_ref_map[name] = refs
                    if not refs:
                        missing_character_refs.append(name)
            else:
                st.caption("当前分镜未识别出人物字段。")

            st.markdown("#### 参考场景图（按分镜场景逐项配置）")
            if all_scenes:
                st.markdown("##### 请上传剧本中全部场景参考图（每个场景至少一张）")
                for scene_idx, name in enumerate(all_scenes):
                    token = make_key_token(name)
                    widget_key = f"{scene_idx}_{token}"
                    col_a, col_b = st.columns([2, 3])
                    with col_a:
                        scene_files = st.file_uploader(
                            f"场景【{name}】上传图片",
                            type=["jpg", "jpeg", "png", "webp"],
                            key=f"scene_ref_file_{widget_key}",
                            accept_multiple_files=True,
                        )
                        refs: list[str] = []
                        if scene_files:
                            for f in scene_files:
                                refs.append(uploaded_file_to_data_uri(f))
                            st.image(
                                scene_files,
                                caption=[f"{name}-图{i+1}" for i in range(len(scene_files))],
                                width=120,
                            )
                    with col_b:
                        url_text = st.text_area(
                            f"场景【{name}】URL（每行一个）",
                            key=f"scene_ref_urls_{widget_key}",
                            height=90,
                        )
                        refs.extend(parse_multiline_urls(url_text))
                    refs = [r for r in refs if r.strip()]
                    scene_ref_map[name] = refs
                    if not refs:
                        missing_scene_refs.append(name)
            else:
                st.caption("当前分镜未识别出场景字段。")

            if missing_character_refs or missing_scene_refs:
                st.warning(
                    "请补齐所有分镜涉及的人物/场景参考图后再生成首帧。"
                    f"{' 缺人物: ' + '、'.join(missing_character_refs) if missing_character_refs else ''}"
                    f"{' 缺场景: ' + '、'.join(missing_scene_refs) if missing_scene_refs else ''}"
                )
            else:
                st.success(
                    f"参考图配置完成：人物 {len(character_ref_map)} 项，场景 {len(scene_ref_map)} 项。"
                )
        else:
            st.caption("已关闭参考图生图，将使用纯文生图。")

        images_map: dict[str, dict[str, Any]] = st.session_state.get("storyboard_images", {})
        video_map: dict[str, dict[str, Any]] = st.session_state.get("storyboard_videos", {})
        duration_override_map: dict[str, int] = st.session_state.get(
            "storyboard_duration_override_map", {}
        )

        st.markdown("#### 分镜时长自动分配")
        col_dur_1, col_dur_2, col_dur_3 = st.columns([3, 2, 2])
        with col_dur_1:
            duration_plan_target = st.number_input(
                "目标总时长(秒)",
                min_value=5,
                max_value=1800,
                value=max(shot_default_seconds * len(shots), 30),
                step=1,
                help="点击右侧按钮后，会按镜头数自动分配每个镜头时长。",
            )
        with col_dur_2:
            duration_plan_mode = st.selectbox(
                "分配策略",
                options=["均匀分配", "剧情节奏分配"],
                index=1,
                help="剧情节奏分配会让关键/情绪镜头更长，过渡镜头更短。",
            )
        with col_dur_3:
            if st.button("一键重算镜头时长", use_container_width=True):
                if duration_plan_mode == "剧情节奏分配":
                    planned = plan_shot_durations_by_story_rhythm(
                        shots=shots,
                        target_total_seconds=int(duration_plan_target),
                        min_seconds=shot_min_seconds,
                        max_seconds=shot_max_seconds,
                        default_seconds=shot_default_seconds,
                    )
                else:
                    planned = plan_shot_durations(
                        shot_count=len(shots),
                        target_total_seconds=int(duration_plan_target),
                        min_seconds=shot_min_seconds,
                        max_seconds=shot_max_seconds,
                        default_seconds=shot_default_seconds,
                    )
                duration_override_map = {str(i): planned[i] for i in range(len(planned))}
                st.session_state["storyboard_duration_override_map"] = duration_override_map
                st.success(
                    f"已重算（{duration_plan_mode}）：总时长 {sum(planned)}s，平均 {sum(planned) / len(planned):.2f}s/镜头"
                )

        for shot in shots:
            idx_key = str(shot["idx"])
            card_title = f"镜头 {shot['shot_no']}"
            with st.expander(card_title, expanded=False):
                normalized_shot_duration = int(
                    duration_override_map.get(
                        idx_key,
                        infer_shot_duration(
                            shot=shot,
                            default_seconds=shot_default_seconds,
                            min_seconds=shot_min_seconds,
                            max_seconds=shot_max_seconds,
                        ),
                    )
                )
                normalized_shot_duration = max(
                    shot_min_seconds, min(shot_max_seconds, normalized_shot_duration)
                )
                st.caption(
                    f"推荐视频参数：比例 {video_ratio} | FPS {video_fps} | 时长 {normalized_shot_duration}s | 图片像素 {image_size}"
                )

                if st.button(f"手动生成该镜头首张图片 #{shot['shot_no']}", key=f"gen_{idx_key}"):
                    if not api_key.strip():
                        st.error("请先填写 ARK API Key")
                    elif not image_model.strip():
                        st.error("请先填写文生图模型ID")
                    elif not shot["t2i_prompt"]:
                        st.error("该镜头缺少“文生图提示词”")
                    else:
                        with st.spinner(f"正在生成镜头 {shot['shot_no']} 首张图片..."):
                            try:
                                shot_character_refs, shot_scene_refs, miss_chars, miss_scenes = refs_for_shot(
                                    shot=shot,
                                    character_ref_map=character_ref_map,
                                    scene_ref_map=scene_ref_map,
                                )
                                if use_reference_image and (miss_chars or miss_scenes):
                                    raise RuntimeError(
                                        f"镜头{shot['shot_no']} 缺少参考图："
                                        f"{'人物-' + '、'.join(miss_chars) if miss_chars else ''}"
                                        f"{' 场景-' + '、'.join(miss_scenes) if miss_scenes else ''}"
                                    )
                                shot_reference_payload = ""
                                if use_reference_image:
                                    shot_reference_payload = build_collage_data_uri_from_references(
                                        character_refs=shot_character_refs,
                                        scene_refs=shot_scene_refs,
                                        timeout_seconds=timeout_seconds,
                                    )
                                img_url, raw_img = call_text_to_image(
                                    api_key=api_key.strip(),
                                    image_model=image_model.strip(),
                                    prompt=build_t2i_prompt_with_references(
                                        base_prompt=shot["t2i_prompt"],
                                        character_count=len(shot_character_refs),
                                        scene_count=len(shot_scene_refs),
                                    ),
                                    base_url=base_url.strip(),
                                    timeout_seconds=timeout_seconds,
                                    reference_image=shot_reference_payload,
                                    image_size=image_size,
                                )
                                images_map[idx_key] = {"url": img_url, "raw": raw_img}
                                st.session_state["storyboard_images"] = images_map
                                st.success("首张图片生成成功")
                            except Exception as exc:
                                images_map[idx_key] = {"error": str(exc), "url": ""}
                                st.session_state["storyboard_images"] = images_map
                                st.error(str(exc))

                image_info = images_map.get(idx_key, {})
                image_url = str(image_info.get("url", "")).strip()
                if image_url:
                    st.image(image_url, caption=f"镜头 {shot['shot_no']} 首张图", use_container_width=True)
                elif image_info.get("error"):
                    st.warning(str(image_info.get("error", "")))

                default_video_prompt = build_video_prompt(shot)
                prompt_widget_key = f"video_prompt_edit_{idx_key}"
                sync_source_key = f"video_prompt_sync_source_{idx_key}"
                current_edit_source = str(shot.get("t2v_prompt", "")).strip()
                if (
                    prompt_widget_key not in st.session_state
                    or st.session_state.get(sync_source_key) != current_edit_source
                ):
                    st.session_state[prompt_widget_key] = default_video_prompt
                    st.session_state[sync_source_key] = current_edit_source
                edited_video_prompt = st.text_area(
                    f"镜头 {shot['shot_no']} 视频提示词（可修改后重生成）",
                    key=prompt_widget_key,
                    height=120,
                ).strip()
                if edited_video_prompt != str(shot.get("t2v_prompt", "")).strip():
                    shot["t2v_prompt"] = edited_video_prompt

                if st.button(f"手动生成该镜头视频 #{shot['shot_no']}", key=f"gen_video_{idx_key}"):
                    if not api_key.strip():
                        st.error("请先填写 ARK API Key")
                    elif not video_model.strip():
                        st.error("请先填写图生视频模型ID")
                    elif not image_url:
                        st.error("请先生成该镜头首张图片（用于图生视频）")
                    elif not edited_video_prompt:
                        st.error("请先填写该镜头的视频提示词")
                    else:
                        with st.spinner(f"正在生成镜头 {shot['shot_no']} 视频..."):
                            try:
                                shot_duration = normalized_shot_duration
                                video_prompt = compose_video_prompt_with_params(
                                    base_prompt=edited_video_prompt,
                                    ratio=video_ratio,
                                    fps=video_fps,
                                    duration_seconds=shot_duration,
                                    continuity_hint=continuity_hint,
                                )
                                task_id = create_video_task(
                                    api_key=api_key.strip(),
                                    video_model=video_model.strip(),
                                    prompt=video_prompt,
                                    image_url=image_url,
                                    base_url=base_url.strip(),
                                    timeout_seconds=timeout_seconds,
                                )
                                task_data = poll_video_task_until_done(
                                    api_key=api_key.strip(),
                                    task_id=task_id,
                                    base_url=base_url.strip(),
                                    timeout_seconds=timeout_seconds,
                                    poll_interval_seconds=video_poll_interval,
                                    max_wait_seconds=video_max_wait,
                                )
                                status = str(task_data.get("status", "unknown")).lower()
                                video_url = find_video_url(task_data)
                                if status in {"succeeded", "success", "completed"} and video_url:
                                    video_map[idx_key] = {
                                        "task_id": task_id,
                                        "status": status,
                                        "url": video_url,
                                        "raw": task_data,
                                    }
                                    st.success("镜头视频生成成功")
                                else:
                                    err = f"镜头视频生成未成功，状态: {status}"
                                    video_map[idx_key] = {"task_id": task_id, "status": status, "error": err}
                                    st.error(err)
                            except Exception as exc:
                                video_map[idx_key] = {"status": "failed", "error": str(exc)}
                                st.error(str(exc))
                            finally:
                                st.session_state["storyboard_videos"] = video_map

                video_info = video_map.get(idx_key, {})
                segment_video_url = str(video_info.get("url", "")).strip()
                if segment_video_url:
                    st.video(segment_video_url)
                elif video_info.get("error"):
                    st.warning(str(video_info.get("error", "")))

        st.markdown("---")
        st.subheader("最后一步：合并分镜视频")
        if st.button("仅合并已生成的分镜视频", type="primary", use_container_width=True):
            segment_urls: list[str] = []
            missing_shots: list[str] = []
            for shot in shots:
                idx_key = str(shot["idx"])
                url = str(video_map.get(idx_key, {}).get("url", "")).strip()
                if url:
                    segment_urls.append(url)
                else:
                    missing_shots.append(str(shot["shot_no"]))

            if missing_shots:
                st.warning(f"这些镜头还没有可用视频，无法合并：{'、'.join(missing_shots)}")
            elif not segment_urls:
                st.warning("暂无可合并的视频片段。")
            else:
                try:
                    merged_path = merge_videos_with_ffmpeg(segment_urls)
                    st.session_state["storyboard_merged_video_path"] = str(merged_path)
                    st.success("分镜视频合并完成")
                except Exception as exc:
                    st.error(f"视频合并失败：{exc}")

        merged_video_path = str(st.session_state.get("storyboard_merged_video_path", "")).strip()
        if merged_video_path and Path(merged_video_path).exists():
            st.video(merged_video_path)
            st.download_button(
                label="下载合并后整片视频",
                data=Path(merged_video_path).read_bytes(),
                file_name=Path(merged_video_path).name,
                mime="video/mp4",
                use_container_width=True,
            )


if __name__ == "__main__":
    main()
