# 设计：three.js 像素 3D 项目动画（README + GitHub Pages）

日期：2026-12-15
状态：已获用户批准

## 目标

为 neo4j-kg-mcp 制作一段展示项目核心特点的动画——多格式文档输入、
自定义 Schema、Agent（LLM）驱动抽取、幂等图谱构建——嵌入双语 README，
并提供可交互的 3D 版本部署在 GitHub Pages。

## 已确认的关键决策

| 决策点 | 结论 |
|---|---|
| 落地通道 | 路线 B：GitHub Pages 交互版 + GIF 预览（用户选定）|
| 技术栈 | three.js（vendored r128 单文件，无 npm/CDN 依赖）|
| 视觉风格 | 像素 3D 风：480×240 低分辨率渲染 + `image-rendering: pixelated` 放大 + low-poly 模型（用户选定）|
| 叙事 | 完整流程叙事 5 幕，18 秒循环（用户选定）|
| 画面文案 | 英文，一张 GIF 双语 README 共用（用户选定）|
| GIF 体积上限 | 1.5MB，超出则降帧率（15fps → 12fps）或缩短定格 |
| Pages 依赖 | 用户在仓库 Settings → Pages 手动选择 `main /docs` |

## 架构与交付物

```
├── docs/index.html              ← GitHub Pages 根：three.js 交互场景
│                                   （拖拽旋转 + 自动环绕 + 重播按钮）
├── docs/assets/three.min.js     ← vendored three.js r128
├── scripts/render_frames.py     ← Playwright headless 截帧（GIF 模式）
│                                   URL 参数 ?mode=record 控制：时间轴从头自动播、
│                                   隐藏交互 UI、锁定 480×240 渲染
├── scripts/make_gif.py          ← 帧序列 → GIF（Pillow 合成 + 尺寸校验）
└── assets/demo.gif              ← 产物，README 嵌入（960×480，最近邻放大）
```

- 场景代码只在 `docs/index.html` 一处；GIF 与交互版共用
- GIF 生成纯本地（Playwright + Pillow），不进 CI

## 分镜脚本（18 秒循环）

| 幕 | 时间 | three.js 实现 | 传达特点 |
|---|---|---|---|
| 1. 文档入场 | 0-3s | 4 个 low-poly 平面片（PDF 红/DOCX 蓝/XLSX 绿/TXT 灰角标）从镜头外依次飞入左侧网格地面落位堆叠 | 多格式文档 |
| 2. Schema 展开 | 3-6s | 半透明面板立于场景中央，`SCHEMA.YML` 行以 CanvasTexture 位图文字逐行浮现（entities: Person / Company…），末行 `✓ valid` 绿色亮起 | 自定义 Schema + 校验 |
| 3. Agent 抽取 | 6-11s | 黄色发光 low-poly 球体（Agent）在文档堆上方左右扫描，每扫过一次发射 3 个小方块粒子（三元组）带轨迹残影飞向右侧图谱区；循环 3 次 | LLM 驱动、分块循环 |
| 4. 图谱生长 | 11-15s | 右侧图谱区 8 个彩色 icosahedron 节点依次弹出生长（scale 0→1 弹性），连线线段动画依次画出；镜头开始 45° 环绕 | 幂等图谱构建 |
| 5. 定格收尾 | 15-18s | 镜头拉远定格全景，底部 HUD 浮现 `neo4j-kg-mcp` 与 `MERGE ✓ idempotent`，停 2 秒淡出循环 | 品牌定格 |

镜头时间轴：幕 1-3 正面平视 → 幕 4 环绕 → 幕 5 拉远。交互模式拖拽接管镜头，时间轴照常。

## 视觉规格

- 渲染：WebGLRenderTarget 480×240，antialias: false，DPR 锁 1，canvas `image-rendering: pixelated`
- 调色板（16 色，GitHub 暗色系）：背景 `#0d1117`、网格地面 `#30363d`、Neo4j 蓝 `#4c8dda`、
  节点青 `#58a6ff`/橙 `#f0883e`/粉 `#db61a2`/绿 `#3fb950`、Agent 黄 `#e3b341`、文字 `#e6edf3`
- 模型：全部 low-poly 原语（Box/Icosahedron/Plane），无贴图，MeshLambertMaterial + 平行光 + 环境光
- 字体：HUD 用 CSS monospace；3D 内文字用低分辨率 CanvasTexture 位图化
- 动效纪律：缓动阶梯化（quantize 到 0.5 单位网格），无平滑插值

## 工程与验证

- 生成流程：`python scripts/render_frames.py`（Playwright 载入 `docs/index.html?mode=record`，
  15fps 截 270 帧）→ `python scripts/make_gif.py` 合成
- 验证清单：
  1. GIF：270 帧、960×480、≤1.5MB
  2. 交互页：浏览器手动验证拖拽/环绕/循环重播
  3. README：双语嵌入后 GitHub 渲染检查（相对路径 `assets/demo.gif`）
  4. Pages：部署后链接可达（依赖用户开启 Pages）
- README 嵌入：badge 区下方居中 GIF + 一行 `🖱️ Interactive 3D demo` 链接指向 Pages URL；
  双语共用；不提交到 PyPI 页面渲染场景的问题（PyPI 剥离相对路径图片，可接受）

## 非目标

- 不做 mp4（PyPI 页面不播放，通用性差）
- 不引入 npm 构建链（vendored 单文件 three.js）
- 不让 GIF 生成进 CI（依赖 Playwright 浏览器，纯本地）
- 不做多语言双版本 GIF（英文文案单版本共用）
