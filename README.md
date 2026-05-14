# 🎬 VideoAgent

> 基于 Streamlit 的 AI 视频工作台：支持文生视频任务管理、小说分批提炼、故事分镜与视频拼接。

[![Python](https://img.shields.io/badge/Python-3.10%2B-blue)](#)
[![Streamlit](https://img.shields.io/badge/Streamlit-App-ff4b4b)](#)
[![Status](https://img.shields.io/badge/Status-Active-success)](#)

## 项目定位

`VideoAgent` 是一个面向内容创作者和 AI 工作流玩家的轻量工具集，核心目标是：

- 降低 AI 视频生产门槛（从提示词到视频结果可视化追踪）；
- 提升长文本处理效率（小说分批提炼，支持失败重试）；
- 标准化分镜到成片流程（分镜 JSON -> 文生图 -> 图生视频 -> 自动拼接）。

## 功能亮点

- 🎯 **单任务视频生成**：创建任务、轮询状态、展示成片链接；
- 📦 **批量视频任务创建**：按行提交提示词，统一参数批量生成；
- 🧭 **任务中心与历史记录**：筛选、导出、复查失败任务；
- 📚 **小说分批提炼**：超长文本自动切批，逐批调用模型并可重试；
- 🎞️ **故事分镜工作流**：从故事文本输出结构化分镜并自动合成视频。

## 为什么选择 VideoAgent

| 维度 | VideoAgent | 普通脚本式调用 |
| --- | --- | --- |
| 上手成本 | Web UI 操作，开箱即用 | 需要手写调用代码与调试 |
| 可视化过程 | 分镜、首帧、镜头视频全链路可见 | 多数只有最终结果 |
| 可控性 | 支持逐镜头编辑与重生成 | 粒度粗，返工成本高 |
| 结果管理 | 内置历史记录、筛选和导出 | 需要自行维护日志和文件 |
| 生产效率 | 单任务 + 批量任务 + 合并导出 | 多步骤手动串联 |

## 项目目录（已整理）

```text
videoAgent/
├── app.py                      # Seedance 文生视频主应用（任务管理）
├── novel_refine_page.py        # 小说分批提炼页面
├── storyboard_page.py          # 分镜生成与视频合成页面
├── requirements.txt            # 依赖列表
├── docs/
│   └── images/
│       ├── storyboard-*.png    # README 展示截图
│       └── video/
│           └── 07ff70a159427a30513fd72969f888a7_raw.mp4
├── data/
│   ├── history/
│   │   └── video_history.json  # 任务历史（运行后生成）
│   └── outputs/
│       └── storyboard_video_outputs/
│           └── <timestamp>/    # 每次分镜视频合成产物
└── README.md
```

> 兼容说明：历史产物目录 `storyboard_video_outputs/` 仍保留在根目录；新生成的视频将写入 `data/outputs/storyboard_video_outputs/`。

## 快速开始

### 1) 安装依赖

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2) 启动应用

```bash
# 文生视频主应用
streamlit run app.py

# 小说分批提炼
streamlit run novel_refine_page.py

# 分镜生成与视频合成
streamlit run storyboard_page.py
```

### 3) 基础配置

在页面侧边栏填写：

- `ARK API Key`
- `Base URL`（默认火山方舟地址）
- `模型 ID`

> 建议先用默认参数跑通 1 个小任务，再做批量和长文本场景。

## 页面说明

### `app.py`（视频任务中心）

适合日常生产，包含：

- 单任务生成
- 查询已有任务
- 批量处理
- 任务中心
- 历史记录（支持 CSV 导出）

### `novel_refine_page.py`（长文本提炼）

适合小说/长文处理：

- 按字数切批（默认 20 万字）
- 批次流式输出
- 失败批次重试
- 汇总结果下载

### `storyboard_page.py`（分镜到成片）

适合剧情型视频：

- 故事理解与分镜 JSON 生成
- 文生图与图生视频串联
- 自动拼接分段视频
- 输出到 `data/outputs/storyboard_video_outputs/`

## `storyboard_page.py` 页面效果展示

### 演示视频

<video src="docs/images/video/07ff70a159427a30513fd72969f888a7_raw.mp4" controls muted preload="metadata" width="100%"></video>

[无法直接播放时，点击查看视频文件](docs/images/video/07ff70a159427a30513fd72969f888a7_raw.mp4)

### 1) 分镜 JSON 生成页（从故事到可编辑分镜）

![分镜JSON生成页](docs/images/storyboard-01-json-page.png)

**功能点说明：**

- 输入故事内容、目标时长、风格、视频视角，一键生成分镜 JSON；
- 侧边栏可配置文本模型、文生图模型、图生视频模型和超时参数；
- 生成后支持在页面中逐镜头编辑场景描述、文生图提示词、图生视频提示词。

### 2) 参考人物画像配置（角色一致性）

![参考人物图配置](docs/images/storyboard-02-reference-image.png)

**功能点说明：**

- 支持上传人物参考图（或填写 URL）；
- 开启“参考图生图”后，会将人物参考信息注入到镜头生成链路；
- 适合连续剧情视频，减少角色外观漂移。

### 3) 分镜时长自动分配（总时长控制）

![分镜时长自动分配](docs/images/storyboard-03-duration-plan.png)

**功能点说明：**

- 设置目标总时长后，可按“均匀分配”或“剧情节奏分配”自动分配每个镜头时长；
- 提供分镜时长表，便于预览节奏与手动复核；
- 每个镜头会自动带出推荐参数（比例/FPS/时长/分辨率）。

### 4) 单镜头首帧生成（文生图）

![镜头首帧生成](docs/images/storyboard-04-shot-image.png)

**功能点说明：**

- 每个镜头可单独点击生成首张图片，便于逐镜头校验视觉风格；
- 支持失败重试与报错提示，便于快速定位问题；
- 生成结果实时展示在镜头卡片中，方便继续下一步视频生成。

### 5) 单镜头视频生成与预览（图生视频）

![镜头视频生成](docs/images/storyboard-05-shot-video.png)

**功能点说明：**

- 基于镜头首图与视频提示词，逐镜头生成短视频；
- 支持在生成前直接修改镜头视频提示词，再次提交；
- 单镜头生成成功后可直接预览，为最终整片合并做质量把关。

### 6) 最后一步：整片合并导出

**功能点说明：**

- 检查所有镜头视频状态后，一键合并可用分镜视频；
- 合并成功后支持页面内播放与 MP4 下载；
- 输出路径统一到 `data/outputs/storyboard_video_outputs/`，方便管理和复用。

## 对外运营建议（可直接执行）

- 🧲 **仓库首页优化**：在 README 顶部加 1 段 15 秒价值陈述 + GIF 演示；
- 📢 **内容发布节奏**：每周固定更新「本周新增能力 + 示例视频」；
- 🧪 **可信度建设**：公开 3 组可复现案例（输入文本、配置、输出链接）；
- 🧰 **开发者友好**：补充 `.env.example` 与 FAQ，降低首次接入成本；
- ⭐ **增长动作**：README 增加「如果有帮助请 Star」与 issue 模板引导。

## 典型使用场景

### 场景 1：剧情短视频快速出片

- 输入故事文本，先生成分镜 JSON；
- 逐镜头生成首帧并修正提示词；
- 逐镜头生成视频后，一键合并导出整片。

### 场景 2：小说拆批提炼与内容二创

- 导入长篇文本（粘贴或上传）；
- 按批次自动提炼剧情，失败批次重试；
- 下载汇总结果，用于后续口播稿、分镜或脚本改写。

### 场景 3：批量提示词测款

- 在任务中心按行提交多条提示词；
- 用统一参数批量跑任务；
- 通过历史记录筛选成功率高的模板做复用。

## 演示命令（可直接复制）

```bash
# 1) 创建环境并安装依赖
python -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
```

```bash
# 2) 启动分镜工作流页面（推荐演示入口）
streamlit run storyboard_page.py
```

```bash
# 3) 启动任务中心页面（适合展示批量与历史管理）
streamlit run app.py
```

## 近期可演进方向（Roadmap）

- [ ] 将三个入口合并为一个多页面 Streamlit 应用；
- [ ] 增加配置文件（YAML/ENV）统一管理模型与接口；
- [ ] 增加 `examples/` 存放最小可复现实验；
- [ ] 增加自动化测试与基础 CI。

## 免责声明

本项目依赖第三方模型/API 服务，调用费用、可用性和返回质量以服务方为准。请勿用于违反法律法规或平台政策的用途。

## 支持项目

如果这个项目对你有帮助，欢迎：

- 点一个 ⭐ Star
- 提交 Issue 反馈问题或需求
- 分享你的使用场景和生成案例
