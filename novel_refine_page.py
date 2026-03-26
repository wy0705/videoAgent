import json
from typing import Any

import requests
import streamlit as st

DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
DEFAULT_API_KEY = "YOUR_VOLCENGINE_ACCESS_KEY"
DEFAULT_MODEL = "deepseek-v3-2-251201"
DEFAULT_BATCH_SIZE = 200000
DEFAULT_INSTRUCTION = "帮我用一万字描述剧情，以第三视角，只描述剧情，不用输出人物台词"


def read_uploaded_text(uploaded_file: Any) -> str:
    raw = uploaded_file.getvalue()
    for enc in ("utf-8", "utf-8-sig", "gb18030", "gbk"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", errors="ignore")


def split_by_chars(text: str, batch_size: int) -> list[str]:
    clean = (text or "").strip()
    if not clean:
        return []
    if batch_size <= 0:
        return [clean]

    chunks: list[str] = []
    start = 0
    n = len(clean)
    while start < n:
        end = min(start + batch_size, n)
        chunks.append(clean[start:end])
        start = end
    return chunks


def build_batch_prompt(instruction: str, chunk: str, batch_index: int, batch_total: int) -> str:
    return (
        f"{instruction.strip()}\n\n"
        f"以下是原文第{batch_index}/{batch_total}批内容，请仅基于本批内容输出结果。\n\n"
        f"[第{batch_index}批原文]\n{chunk.strip()}"
    )


def extract_stream_fragment(event: dict[str, Any]) -> str:
    event_type = str(event.get("type", ""))
    if "delta" in event_type:
        delta = event.get("delta")
        if isinstance(delta, str):
            return delta
        if isinstance(delta, dict):
            text_value = delta.get("text")
            if isinstance(text_value, str):
                return text_value

    output = event.get("output")
    if isinstance(output, list):
        chunks: list[str] = []
        for item in output:
            content = item.get("content", [])
            if not isinstance(content, list):
                continue
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("delta"), str):
                    chunks.append(part["delta"])
        if chunks:
            return "".join(chunks)
    return ""


def call_batch_stream(
    api_key: str,
    base_url: str,
    model: str,
    prompt_text: str,
    timeout_seconds: int,
    max_keyword: int,
    output_placeholder: st.delta_generator.DeltaGenerator,
) -> tuple[str, list[dict[str, Any]]]:
    url = f"{base_url.rstrip('/')}/responses"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload: dict[str, Any] = {
        "model": model,
        "stream": True,
        "tools": [{"type": "web_search", "max_keyword": max_keyword}],
        "input": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "input_text",
                        "text": prompt_text,
                    }
                ],
            }
        ],
    }

    response = requests.post(
        url,
        headers=headers,
        json=payload,
        timeout=timeout_seconds,
        stream=True,
    )
    if response.status_code >= 400:
        raise RuntimeError(f"调用失败 HTTP {response.status_code}: {response.text}")

    parts: list[str] = []
    events: list[dict[str, Any]] = []
    # 某些网关不会返回 charset，requests 可能按 latin-1 解码导致中文乱码。
    # 这里统一按 UTF-8 解码流数据，避免出现 Ã¥ 这类乱码。
    for raw_line in response.iter_lines(decode_unicode=False):
        if not raw_line:
            continue
        if isinstance(raw_line, bytes):
            line = raw_line.decode("utf-8", errors="ignore")
        else:
            line = str(raw_line)
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data or data == "[DONE]":
            break

        try:
            event = json.loads(data)
        except json.JSONDecodeError:
            continue

        events.append(event)
        fragment = extract_stream_fragment(event)
        if fragment:
            parts.append(fragment)
            output_placeholder.markdown("".join(parts))

    return "".join(parts).strip(), events


def run_batches(
    indices: list[int],
    chunks: list[str],
    instruction: str,
    api_key: str,
    base_url: str,
    model: str,
    timeout_seconds: int,
    max_keyword: int,
    existing_results: list[str] | None = None,
    existing_errors: list[str] | None = None,
) -> tuple[list[str], list[str]]:
    total = len(chunks)
    results = list(existing_results) if existing_results is not None else [""] * total
    errors = list(existing_errors) if existing_errors is not None else [""] * total

    st.info(f"开始执行 {len(indices)} 个批次。")
    progress = st.progress(0)
    done = 0

    for idx in indices:
        batch_no = idx + 1
        chunk = chunks[idx]
        st.markdown(f"### 第 {batch_no}/{total} 批")
        batch_prompt = build_batch_prompt(instruction, chunk, batch_no, total)
        with st.expander(f"查看第{batch_no}批请求提示词", expanded=False):
            st.code(batch_prompt)

        output_placeholder = st.empty()
        try:
            result_text, _ = call_batch_stream(
                api_key=api_key.strip(),
                base_url=base_url.strip(),
                model=model.strip(),
                prompt_text=batch_prompt,
                timeout_seconds=timeout_seconds,
                max_keyword=max_keyword,
                output_placeholder=output_placeholder,
            )
            results[idx] = result_text
            errors[idx] = ""
        except Exception as exc:
            err = str(exc)
            errors[idx] = err
            st.error(f"第{batch_no}批调用失败：{err}")

        done += 1
        progress.progress(int(done / max(1, len(indices)) * 100))

    return results, errors


def main() -> None:
    st.set_page_config(page_title="小说分批剧情提炼", page_icon="📚", layout="wide")
    st.title("📚 小说分批剧情提炼")
    st.caption("将长文本按每20万字拆分，逐批调用模型并展示每一批结果。")

    with st.sidebar:
        st.subheader("接口配置")
        api_key = st.text_input("ARK API Key", type="password", value=DEFAULT_API_KEY)
        model = st.text_input("模型ID", value=DEFAULT_MODEL)
        base_url = st.text_input("Base URL", value=DEFAULT_BASE_URL)
        timeout_seconds = st.slider("超时(秒)", min_value=30, max_value=600, value=180)
        max_keyword = st.slider("web_search max_keyword", min_value=1, max_value=10, value=3)

        st.markdown("---")
        batch_size = st.number_input(
            "每批字数",
            min_value=10000,
            max_value=500000,
            value=DEFAULT_BATCH_SIZE,
            step=10000,
            help="默认20万字一批。",
        )

    instruction = st.text_area(
        "提炼指令",
        value=DEFAULT_INSTRUCTION,
        height=100,
    )

    col1, col2 = st.columns([3, 2])
    with col1:
        novel_text = st.text_area("小说原文", height=360, placeholder="请粘贴整篇小说文本...")
    with col2:
        uploaded_file = st.file_uploader("或上传文本文件（txt/md）", type=["txt", "md"])
        if uploaded_file is not None:
            file_text = read_uploaded_text(uploaded_file)
            if file_text.strip():
                novel_text = file_text
                st.success(f"已读取文件：{uploaded_file.name}")
                st.caption(f"文本长度：{len(file_text)} 字")

    if "batch_chunks" not in st.session_state:
        st.session_state["batch_chunks"] = []
    if "batch_results" not in st.session_state:
        st.session_state["batch_results"] = []
    if "batch_errors" not in st.session_state:
        st.session_state["batch_errors"] = []
    if "batch_meta" not in st.session_state:
        st.session_state["batch_meta"] = {}

    if st.button("按20万字分批提炼", type="primary", use_container_width=True):
        if not api_key.strip():
            st.error("请先填写 ARK API Key。")
            st.stop()
        if not model.strip():
            st.error("请先填写模型ID。")
            st.stop()
        if not instruction.strip():
            st.error("请先填写提炼指令。")
            st.stop()
        if not novel_text.strip():
            st.error("请先输入或上传小说文本。")
            st.stop()

        chunks = split_by_chars(novel_text, int(batch_size))
        if not chunks:
            st.error("未检测到可用文本。")
            st.stop()

        st.session_state["batch_chunks"] = chunks
        st.session_state["batch_results"] = [""] * len(chunks)
        st.session_state["batch_errors"] = [""] * len(chunks)
        st.session_state["batch_meta"] = {
            "instruction": instruction,
            "batch_size": int(batch_size),
            "model": model.strip(),
            "base_url": base_url.strip(),
            "max_keyword": int(max_keyword),
        }

        st.info(f"已拆分为 {len(chunks)} 批，每批最多 {int(batch_size)} 字。")
        indices = list(range(len(chunks)))
        results, errors = run_batches(
            indices=indices,
            chunks=chunks,
            instruction=instruction,
            api_key=api_key.strip(),
            base_url=base_url.strip(),
            model=model.strip(),
            timeout_seconds=timeout_seconds,
            max_keyword=int(max_keyword),
            existing_results=st.session_state["batch_results"],
            existing_errors=st.session_state["batch_errors"],
        )
        st.session_state["batch_results"] = results
        st.session_state["batch_errors"] = errors

    chunks_state: list[str] = st.session_state.get("batch_chunks", [])
    results_state: list[str] = st.session_state.get("batch_results", [])
    errors_state: list[str] = st.session_state.get("batch_errors", [])
    if chunks_state:
        meta = st.session_state.get("batch_meta", {})
        retry_instruction = str(meta.get("instruction", instruction))
        failed_indices = [i for i, err in enumerate(errors_state) if str(err).strip()]
        success_count = sum(1 for x in results_state if str(x).strip())
        st.markdown("---")
        st.subheader("批次执行概览")
        st.write(f"总批次：{len(chunks_state)}，成功：{success_count}，失败：{len(failed_indices)}")

        if failed_indices:
            if st.button("重试失败批次", use_container_width=True):
                retry_results, retry_errors = run_batches(
                    indices=failed_indices,
                    chunks=chunks_state,
                    instruction=retry_instruction,
                    api_key=api_key.strip(),
                    base_url=base_url.strip(),
                    model=model.strip(),
                    timeout_seconds=timeout_seconds,
                    max_keyword=int(max_keyword),
                    existing_results=results_state,
                    existing_errors=errors_state,
                )
                st.session_state["batch_results"] = retry_results
                st.session_state["batch_errors"] = retry_errors
                st.success("失败批次重试完成。")

        merged_text = "\n\n".join(
            [f"【第{i+1}批结果】\n{results_state[i] or ''}" for i in range(len(chunks_state))]
        )
        st.download_button(
            label="下载全部批次结果 .txt",
            data=merged_text,
            file_name="novel_batch_results.txt",
            mime="text/plain",
            use_container_width=True,
        )


if __name__ == "__main__":
    main()
