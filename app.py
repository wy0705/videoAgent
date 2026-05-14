import time
from dataclasses import dataclass
from datetime import date, datetime
import csv
from io import StringIO
import json
from pathlib import Path
from typing import Any, Optional

import requests
import streamlit as st


DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
CREATE_TASK_PATH = "/contents/generations/tasks"
HISTORY_FILE = Path("data/history/video_history.json")
DEFAULT_API_KEY = "YOUR_VOLCENGINE_ACCESS_KEY"
DEFAULT_MODEL = "doubao-seedance-1-5-pro-251215"
DEFAULT_IMAGE_URL = "https://ark-project.tos-cn-beijing.volces.com/doc_image/seepro_i2v.png"


class SeedanceAPIError(Exception):
    def __init__(self, message: str, retryable: bool = True):
        super().__init__(message)
        self.retryable = retryable


@dataclass
class SeedanceClient:
    api_key: str
    base_url: str = DEFAULT_BASE_URL
    timeout_seconds: int = 60
    query_retry_times: int = 3

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    def create_video_task(
        self, model: str, prompt_text: str, image_url: Optional[str] = None
    ) -> str:
        url = f"{self.base_url}{CREATE_TASK_PATH}"
        content: list[dict[str, Any]] = [
            {
                "type": "text",
                "text": prompt_text,
            }
        ]
        if image_url:
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": image_url},
                }
            )

        payload = {
            "model": model,
            "content": content,
        }

        response = requests.post(
            url,
            headers=self._headers(),
            json=payload,
            timeout=self.timeout_seconds,
        )
        if response.status_code >= 400:
            raise SeedanceAPIError(
                f"创建任务失败: HTTP {response.status_code}, {response.text}"
            )

        data = response.json()
        task_id = data.get("id")
        if not task_id:
            raise SeedanceAPIError(f"创建任务返回中未找到 id: {data}")
        return task_id

    def get_task(self, task_id: str) -> dict[str, Any]:
        url = f"{self.base_url}{CREATE_TASK_PATH}/{task_id}"
        last_exc: Optional[Exception] = None
        for attempt in range(1, self.query_retry_times + 1):
            try:
                response = requests.get(
                    url,
                    headers=self._headers(),
                    timeout=self.timeout_seconds,
                )
                if response.status_code >= 400:
                    error_code = ""
                    error_message = response.text
                    try:
                        error_body = response.json()
                        error_info = error_body.get("error", {})
                        error_code = str(error_info.get("code", ""))
                        error_message = str(error_info.get("message", response.text))
                    except ValueError:
                        pass

                    retryable = response.status_code >= 500 or response.status_code == 429
                    raise SeedanceAPIError(
                        (
                            f"查询任务失败: HTTP {response.status_code}"
                            f", code={error_code or 'Unknown'}"
                            f", message={error_message}"
                        ),
                        retryable=retryable,
                    )
                return response.json()
            except (requests.exceptions.RequestException, SeedanceAPIError) as exc:
                last_exc = exc
                is_retryable = not isinstance(exc, SeedanceAPIError) or exc.retryable
                if attempt < self.query_retry_times and is_retryable:
                    # 避免瞬时网络抖动（如 SSL EOF）导致任务查询中断。
                    time.sleep(1.2 * attempt)
                    continue
                break

        if isinstance(last_exc, SeedanceAPIError):
            if last_exc.retryable:
                raise SeedanceAPIError(
                    f"查询任务异常，已重试 {self.query_retry_times} 次: {last_exc}",
                    retryable=True,
                )
            raise last_exc

        raise SeedanceAPIError(
            f"查询任务异常，已重试 {self.query_retry_times} 次: {last_exc}",
            retryable=True,
        )


def render_video_result(task_data: dict[str, Any]) -> None:
    status = get_status(task_data)
    if status in {"succeeded", "success", "completed"}:
        video_url = find_video_url(task_data)
        if video_url:
            st.success("视频生成成功，已为你展示结果。")
            st.video(video_url)
            st.markdown(f"[打开视频链接]({video_url})")
        else:
            st.warning("任务成功，但未在返回中找到 video_url，请检查原始响应。")
    elif status in {"failed", "error", "cancelled", "canceled"}:
        st.error(f"任务失败，状态: {status}")
    else:
        st.warning("任务仍在进行中，请继续查询。")


def poll_task_until_done(
    client: SeedanceClient, task_id: str, poll_interval: int, max_wait_seconds: int
) -> tuple[dict[str, Any], bool]:
    progress = st.progress(0, text="任务进行中...")
    status_placeholder = st.empty()
    raw_response_area = st.empty()

    started = time.time()
    task_data: dict[str, Any] = {}
    status = "unknown"
    stopped_by_non_retryable_error = False

    while time.time() - started < max_wait_seconds:
        try:
            task_data = client.get_task(task_id)
            status = get_status(task_data)
            elapsed = int(time.time() - started)
            status_placeholder.info(f"当前状态: `{status}` | 已等待: {elapsed}s")
            raw_response_area.json(task_data, expanded=False)
        except SeedanceAPIError as exc:
            st.warning(f"轮询异常: {exc}")
            if not exc.retryable:
                st.error("检测到明确业务错误，已停止轮询，不再继续请求。")
                stopped_by_non_retryable_error = True
                break
        except Exception as exc:
            st.warning(f"轮询异常: {exc}")

        if status in {"succeeded", "success", "completed"}:
            break
        if status in {"failed", "error", "cancelled", "canceled"}:
            break

        wait_progress = min(99, int((time.time() - started) / max_wait_seconds * 100))
        progress.progress(wait_progress, text=f"任务进行中...({wait_progress}%)")
        time.sleep(poll_interval)

    progress.progress(100, text="轮询结束")
    return task_data, stopped_by_non_retryable_error


def build_prompt(raw_prompt: str, ratio: str, fps: int, duration: int) -> str:
    # 官方示例采用将控制参数附在文本后面的方式。
    return f"{raw_prompt.strip()} --ratio {ratio} --fps {fps} --dur {duration}"


def find_video_url(obj: Any) -> Optional[str]:
    if isinstance(obj, dict):
        if isinstance(obj.get("video_url"), str):
            return obj["video_url"]
        for value in obj.values():
            url = find_video_url(value)
            if url:
                return url
    elif isinstance(obj, list):
        for item in obj:
            url = find_video_url(item)
            if url:
                return url
    return None


def get_status(task_data: dict[str, Any]) -> str:
    status = task_data.get("status")
    return str(status).lower() if status else "unknown"


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def parse_dt(value: str) -> Optional[datetime]:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def record_date(item: dict[str, Any]) -> Optional[date]:
    for key in ("updated_at", "created_at"):
        dt = parse_dt(str(item.get(key, "")))
        if dt:
            return dt.date()
    return None


def history_to_csv(records: list[dict[str, Any]]) -> str:
    output = StringIO()
    fieldnames = [
        "task_id",
        "status",
        "model",
        "prompt",
        "image_url",
        "video_url",
        "error",
        "created_at",
        "updated_at",
    ]
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    for item in records:
        writer.writerow({k: item.get(k, "") for k in fieldnames})
    return output.getvalue()


def load_history() -> list[dict[str, Any]]:
    if not HISTORY_FILE.exists():
        return []
    try:
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
        return []
    except Exception:
        return []


def save_history(records: list[dict[str, Any]]) -> None:
    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    HISTORY_FILE.write_text(
        json.dumps(records, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def upsert_record(records: list[dict[str, Any]], record: dict[str, Any]) -> None:
    task_id = record.get("task_id", "")
    if task_id:
        for idx, item in enumerate(records):
            if item.get("task_id") == task_id:
                records[idx] = {**item, **record, "updated_at": now_str()}
                return
    records.insert(0, {**record, "updated_at": now_str()})


def new_record(
    task_id: str,
    model: str,
    prompt: str,
    image_url: str,
    status: str,
    video_url: str = "",
    error: str = "",
) -> dict[str, Any]:
    ts = now_str()
    return {
        "task_id": task_id,
        "model": model,
        "prompt": prompt,
        "image_url": image_url,
        "status": status,
        "video_url": video_url,
        "error": error,
        "created_at": ts,
        "updated_at": ts,
    }


def refresh_task_record(
    client: SeedanceClient, records: list[dict[str, Any]], record: dict[str, Any]
) -> tuple[dict[str, Any], Optional[dict[str, Any]]]:
    task_id = str(record.get("task_id", "")).strip()
    if not task_id:
        return record, None
    try:
        task_data = client.get_task(task_id)
        status = get_status(task_data)
        video_url = find_video_url(task_data) or ""
        updated = {
            **record,
            "status": status,
            "video_url": video_url,
            "error": "",
            "updated_at": now_str(),
        }
        upsert_record(records, updated)
        return updated, task_data
    except Exception as exc:
        updated = {
            **record,
            "error": str(exc),
            "updated_at": now_str(),
        }
        upsert_record(records, updated)
        return updated, None


def render_history(records: list[dict[str, Any]], limit: int = 20) -> None:
    st.markdown("### 历史生成记录")
    if not records:
        st.info("暂无历史记录。")
        return

    status_options = sorted(
        {str(item.get("status", "unknown")) for item in records if item.get("status")}
    )
    all_dates = [d for d in (record_date(item) for item in records) if d is not None]
    default_start = min(all_dates) if all_dates else datetime.now().date()
    default_end = max(all_dates) if all_dates else datetime.now().date()

    col1, col2 = st.columns(2)
    with col1:
        keyword = st.text_input(
            "关键词搜索",
            value="",
            placeholder="按 task_id / 提示词 / 模型 / 错误信息",
            key="history_keyword",
        ).strip()
        only_with_video = st.checkbox("仅看已生成视频", value=False, key="history_only_video")
        start_date = st.date_input("开始日期", value=default_start, key="history_start_date")
    with col2:
        selected_status = st.multiselect(
            "状态筛选",
            options=status_options,
            default=[],
            key="history_status_filter",
        )
        sort_order = st.selectbox(
            "排序",
            options=["最近更新", "最早更新"],
            index=0,
            key="history_sort_order",
        )
        end_date = st.date_input("结束日期", value=default_end, key="history_end_date")

    display_limit = st.slider(
        "最多展示条数",
        min_value=5,
        max_value=200,
        value=limit,
        step=5,
        key="history_display_limit",
    )

    filtered = records
    if selected_status:
        status_set = {s.lower() for s in selected_status}
        filtered = [
            item for item in filtered if str(item.get("status", "")).lower() in status_set
        ]

    if only_with_video:
        filtered = [item for item in filtered if str(item.get("video_url", "")).strip()]

    if keyword:
        kw = keyword.lower()
        filtered = [
            item
            for item in filtered
            if kw in str(item.get("task_id", "")).lower()
            or kw in str(item.get("prompt", "")).lower()
            or kw in str(item.get("model", "")).lower()
            or kw in str(item.get("error", "")).lower()
        ]

    if start_date > end_date:
        st.warning("日期范围不合法：开始日期晚于结束日期，已自动交换。")
        start_date, end_date = end_date, start_date
    filtered = [
        item
        for item in filtered
        if (d := record_date(item)) is not None and start_date <= d <= end_date
    ]

    reverse = sort_order == "最近更新"
    filtered = sorted(filtered, key=lambda x: str(x.get("updated_at", "")), reverse=reverse)
    st.caption(f"筛选后共 {len(filtered)} 条记录")

    export_col1, export_col2 = st.columns(2)
    with export_col1:
        st.download_button(
            label="导出筛选结果 CSV",
            data=history_to_csv(filtered),
            file_name=f"video_history_filtered_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
            mime="text/csv",
            use_container_width=True,
        )
    with export_col2:
        st.download_button(
            label="导出全部历史 CSV",
            data=history_to_csv(records),
            file_name=f"video_history_all_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
            mime="text/csv",
            use_container_width=True,
        )

    for item in filtered[:display_limit]:
        title = (
            f"[{item.get('status', 'unknown')}] "
            f"{item.get('task_id', '无task_id')} | {item.get('updated_at', '')}"
        )
        with st.expander(title):
            st.write(f"模型: `{item.get('model', '')}`")
            st.write(f"提示词: {item.get('prompt', '')}")
            if item.get("image_url"):
                st.write(f"参考图: {item.get('image_url', '')}")
            if item.get("error"):
                st.warning(item.get("error", ""))
            video_url = item.get("video_url", "")
            if video_url:
                st.video(video_url)
                st.markdown(f"[打开视频链接]({video_url})")


def main() -> None:
    st.set_page_config(page_title="Seedance 视频生成", page_icon="🎬", layout="centered")
    st.title("🎬 Seedance 文生视频 (Streamlit)")
    st.caption("左侧标签栏切换：单任务 / 查询任务 / 批量处理 / 任务中心 / 历史记录")

    with st.sidebar:
        st.subheader("功能导航")
        page = st.radio(
            "标签栏",
            ["单任务生成", "查询任务", "批量处理", "任务中心", "历史记录"],
            key="page_tab",
        )
        st.divider()
        st.subheader("接口配置")
        api_key = st.text_input(
            "ARK API Key",
            type="password",
            value=st.session_state.get("api_key", DEFAULT_API_KEY),
            help="火山方舟 API Key（Bearer Token）",
        )
        base_url = st.text_input(
            "Base URL",
            value=st.session_state.get("base_url", DEFAULT_BASE_URL),
            help="默认使用官方地址，一般无需修改",
        )
        model = st.text_input(
            "模型 ID / 接入点",
            value=st.session_state.get("model", DEFAULT_MODEL),
            help="例如文档中的 <YOUR_MODEL_EP>（请替换成你自己的可用模型）",
        )
        image_url = st.text_input(
            "图生视频图片 URL（可选）",
            value=st.session_state.get("image_url", DEFAULT_IMAGE_URL),
            help="留空时按文生视频调用；有值时按图生视频调用",
        )
        st.session_state["api_key"] = api_key
        st.session_state["base_url"] = base_url
        st.session_state["model"] = model
        st.session_state["image_url"] = image_url

    history_records = load_history()
    if page in {"单任务生成", "批量处理"}:
        col1, col2, col3 = st.columns(3)
        with col1:
            ratio = st.selectbox("比例", ["1:1", "16:9", "9:16", "4:3", "3:4"], index=0)
        with col2:
            fps = st.selectbox("FPS", [16, 24, 30], index=1)
        with col3:
            duration = st.selectbox("时长(秒)", [4, 5, 6, 8], index=1)
    else:
        ratio, fps, duration = "1:1", 24, 5

    if page in {"单任务生成", "查询任务"}:
        poll_interval = st.slider("轮询间隔(秒)", min_value=2, max_value=10, value=4, step=1)
        max_wait_seconds = st.slider(
            "最长等待(秒)", min_value=60, max_value=1800, value=600, step=10
        )
    else:
        poll_interval, max_wait_seconds = 4, 600

    if page == "查询任务":
        st.markdown("### 查询已有任务")
        existing_task_id = st.text_input(
            "输入已有 task_id 继续查询",
            value=st.session_state.get("last_task_id", ""),
            placeholder="例如 cgt-2026xxxx",
        )
        if st.button("继续查询这个任务", use_container_width=True):
            if not api_key.strip():
                st.error("请先填写 ARK API Key。")
                st.stop()
            if not existing_task_id.strip():
                st.error("请先输入 task_id。")
                st.stop()

            client = SeedanceClient(api_key=api_key.strip(), base_url=base_url.strip())
            task_data, stopped = poll_task_until_done(
                client=client,
                task_id=existing_task_id.strip(),
                poll_interval=poll_interval,
                max_wait_seconds=max_wait_seconds,
            )
            st.session_state["last_task_id"] = existing_task_id.strip()
            status = get_status(task_data)
            upsert_record(
                history_records,
                new_record(
                    task_id=existing_task_id.strip(),
                    model=model.strip(),
                    prompt="(继续查询)",
                    image_url=image_url.strip(),
                    status=status,
                    video_url=find_video_url(task_data) or "",
                    error="" if not stopped else "停止轮询",
                ),
            )
            save_history(history_records)
            if not stopped:
                render_video_result(task_data)

    elif page == "批量处理":
        st.markdown("### 批量创建任务")
        batch_prompts_raw = st.text_area(
            "每行一条视频指令（将按当前模型配置逐条创建）",
            height=140,
            placeholder="第一条提示词\n第二条提示词\n第三条提示词",
        )
        if st.button("批量创建任务", type="primary", use_container_width=True):
            if not api_key.strip():
                st.error("请先填写 ARK API Key。")
                st.stop()
            if not model.strip():
                st.error("请先填写模型 ID / 接入点。")
                st.stop()
            prompts = [line.strip() for line in batch_prompts_raw.splitlines() if line.strip()]
            if not prompts:
                st.error("请至少输入一条提示词。")
                st.stop()

            client = SeedanceClient(api_key=api_key.strip(), base_url=base_url.strip())
            created = 0
            for one_prompt in prompts:
                final_prompt = build_prompt(one_prompt, ratio=ratio, fps=fps, duration=duration)
                try:
                    task_id = client.create_video_task(
                        model=model.strip(),
                        prompt_text=final_prompt,
                        image_url=image_url.strip() or None,
                    )
                    upsert_record(
                        history_records,
                        new_record(
                            task_id=task_id,
                            model=model.strip(),
                            prompt=final_prompt,
                            image_url=image_url.strip(),
                            status="created",
                        ),
                    )
                    created += 1
                except Exception as exc:
                    upsert_record(
                        history_records,
                        new_record(
                            task_id="",
                            model=model.strip(),
                            prompt=final_prompt,
                            image_url=image_url.strip(),
                            status="create_failed",
                            error=str(exc),
                        ),
                    )
            save_history(history_records)
            st.success(f"批量创建完成：成功 {created} 条，共 {len(prompts)} 条。")

    elif page == "任务中心":
        st.markdown("### 任务中心")
        terminal_statuses = {
            "succeeded",
            "success",
            "completed",
            "failed",
            "error",
            "cancelled",
            "canceled",
        }
        running_count = sum(
            1
            for item in history_records
            if item.get("task_id") and item.get("status", "") not in terminal_statuses
        )
        st.info(f"当前进行中任务数：{running_count}")
        if st.button("刷新全部进行中任务", type="primary", use_container_width=True):
            if not api_key.strip():
                st.error("请先填写 ARK API Key。")
                st.stop()
            client = SeedanceClient(api_key=api_key.strip(), base_url=base_url.strip())
            refreshed = 0
            for item in list(history_records):
                if item.get("task_id") and item.get("status", "") not in terminal_statuses:
                    refresh_task_record(client, history_records, item)
                    refreshed += 1
            save_history(history_records)
            st.success(f"已刷新 {refreshed} 条进行中任务。")

    elif page == "历史记录":
        render_history(load_history())

    elif page == "单任务生成":
        st.markdown("### 单任务生成")
        prompt = st.text_area(
            "视频提示词",
            height=140,
            placeholder="例：一位戴着帽子的老爷爷面带微笑向前走，电影感，暖色光，4K细节",
            key="single_prompt",
        )
        if st.button("开始生成视频", type="primary", use_container_width=True):
            if not api_key.strip():
                st.error("请先填写 ARK API Key。")
                st.stop()
            if not model.strip():
                st.error("请先填写模型 ID / 接入点。")
                st.stop()
            if not prompt.strip():
                st.error("请输入视频提示词。")
                st.stop()

            client = SeedanceClient(api_key=api_key.strip(), base_url=base_url.strip())
            final_prompt = build_prompt(prompt, ratio=ratio, fps=fps, duration=duration)

            with st.expander("本次实际发送的 prompt", expanded=False):
                st.code(final_prompt)

            try:
                task_id = client.create_video_task(
                    model=model.strip(),
                    prompt_text=final_prompt,
                    image_url=image_url.strip() or None,
                )
                st.success(f"任务已创建: `{task_id}`")
                st.session_state["last_task_id"] = task_id
                upsert_record(
                    history_records,
                    new_record(
                        task_id=task_id,
                        model=model.strip(),
                        prompt=final_prompt,
                        image_url=image_url.strip(),
                        status="created",
                    ),
                )
                save_history(history_records)
            except Exception as exc:
                st.error(str(exc))
                st.stop()

            task_data, stopped = poll_task_until_done(
                client=client,
                task_id=task_id,
                poll_interval=poll_interval,
                max_wait_seconds=max_wait_seconds,
            )
            if not stopped:
                render_video_result(task_data)
            updated_status = get_status(task_data)
            upsert_record(
                history_records,
                new_record(
                    task_id=task_id,
                    model=model.strip(),
                    prompt=final_prompt,
                    image_url=image_url.strip(),
                    status=updated_status,
                    video_url=find_video_url(task_data) or "",
                    error="" if not stopped else "停止轮询",
                ),
            )
            save_history(history_records)
            if (not stopped) and get_status(task_data) not in {"succeeded", "success", "completed"}:
                st.warning("任务可能仍在进行中，可到左侧“查询任务”继续看进度。")
                st.code(task_id)


if __name__ == "__main__":
    main()
