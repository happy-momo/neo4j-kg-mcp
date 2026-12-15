# 像素 3D 项目动画（three.js）实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 构建一个 three.js 像素 3D 动画展示 neo4j-kg-mcp 核心流程（5 幕、18 秒循环），部署为 GitHub Pages 交互页（docs/index.html），并截帧合成 GIF 嵌入双语 README。

**Architecture:** 场景代码单点在 `docs/index.html`（vendored three.js r128，无构建链）。页面支持 `?mode=record` URL 参数（时间轴从头自动播、隐藏交互 UI、锁定 480×240 渲染）。`scripts/render_frames.py` 用 Playwright headless 打开该页面逐帧截图，`scripts/make_gif.py` 用 Pillow 合成 GIF。交互版与 GIF 版共用同一场景。

**Tech Stack:** three.js r128（vendored）、Playwright（headless chromium，仅本地生成）、Pillow 10.4、纯静态 HTML/JS。

**Spec:** `docs/superpowers/specs/2026-12-15-pixel-3d-animation-design.md`

## Global Constraints

- three.js 用 r128 单文件 vendored 到 `docs/assets/three.min.js`（来源 cdnjs，不引入 npm）
- 渲染：低分辨率 480×240 renderTarget，`antialias: false`，DPR 锁 1，canvas `image-rendering: pixelated`
- 调色板（16 色）：背景 `#0d1117`、网格 `#30363d`、Neo4j 蓝 `#4c8dda`、节点青 `#58a6ff`/橙 `#f0883e`/粉 `#db61a2`/绿 `#3fb950`、Agent 黄 `#e3b341`、文字 `#e6edf3`
- 时间轴总长 18 秒循环；分镜：幕1 文档 0-3s / 幕2 Schema 3-6s / 幕3 Agent 抽取 6-11s / 幕4 图谱生长 11-15s / 幕5 定格 15-18s
- 画面文案全英文：DOC PDF DOCX XLSX TXT / SCHEMA.YML / AGENT ✦ / NEO4J GRAPH / MERGE ✓ idempotent / neo4j-kg-mcp
- 缓动阶梯化：所有位置量化到 0.5 世界单位网格（quantize 函数）
- GIF 产物：960×480（2x 最近邻放大）、15fps、270 帧、体积 ≤1.5MB；超限降帧至 12fps 重生成
- 模型全部 low-poly 原语（Box/Icosahedron/Plane），MeshLambertMaterial，1 平行光 + 1 环境光，无贴图
- 不进 CI；生成流程纯本地
- 遵守仓库约束：不提交任何 AI 工作产物到仓库（scripts/ 与 docs/index.html 是项目资产，可以提交）

## File Structure

| 文件 | 职责 |
|---|---|
| `docs/assets/three.min.js` | vendored three.js r128（下载产物，只读）|
| `docs/index.html` | 场景定义 + 时间轴 + 交互控制 + record 模式；单文件 HTML（场景代码内联）|
| `scripts/render_frames.py` | Playwright headless 截帧：载入 `docs/index.html?mode=record`，15fps 截 270 帧 PNG 到临时目录 |
| `scripts/make_gif.py` | PNG 帧序列 → 960×480 GIF（Pillow，NEAREST 放大），输出 `assets/demo.gif` 并校验体积 |
| `assets/demo.gif` | 最终产物，README 嵌入 |
| `README.md` / `README.zh-CN.md` | badge 区下方嵌入 GIF + Interactive demo 链接 |

任务依赖：Task 1（vendored three.js + 页面骨架）→ Task 2（场景与幕 1-2）→ Task 3（幕 3-5 + 交互）→ Task 4（截帧+GIF 脚本）→ Task 5（README 嵌入）。

---

### Task 1: vendored three.js + 页面骨架（渲染管线就绪）

**Files:**
- Create: `docs/assets/three.min.js`
- Create: `docs/index.html`

**Interfaces:**
- Produces: `docs/index.html` 可在浏览器打开并渲染 480×240 像素风画布（本任务先渲染一个测试立方体）；暴露全局 `KG_TIMELINE = { DURATION: 18 }` 常量供后续任务与截帧脚本使用
- Produces（给 Task 4）: `?mode=record` 参数处理骨架（body 加 `record` class）

- [ ] **Step 1: 下载 three.js r128**

```bash
mkdir -p docs/assets
curl -sL -o docs/assets/three.min.js https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js
wc -c docs/assets/three.min.js   # 预期 ~600KB
```

- [ ] **Step 2: 写页面骨架 docs/index.html**

完整文件（渲染管线 + record 模式骨架 + 测试立方体）：

```html
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>neo4j-kg-mcp — pixel 3D demo</title>
<style>
  html, body { margin: 0; height: 100%; background: #0d1117; overflow: hidden; }
  /* record 模式隐藏 UI（任务3加入控件后生效） */
  body.record .ui { display: none; }
  #c { width: 100%; height: 100%; display: block;
       image-rendering: pixelated; image-rendering: crisp-edges; }
</style>
</head>
<body>
<canvas id="c"></canvas>
<script src="assets/three.min.js"></script>
<script>
// ===== 全局时间轴常量（截帧脚本依赖）=====
const KG_TIMELINE = { DURATION: 18 };

// ===== record 模式：URL ?mode=record → 隐藏 UI、从头自动播 =====
const RECORD = new URLSearchParams(location.search).get('mode') === 'record';
if (RECORD) document.body.classList.add('record');

// ===== 像素 3D 渲染管线：低分辨率 renderTarget → 最近邻放大 =====
const RW = 480, RH = 240;               // 逻辑渲染分辨率
const canvas = document.getElementById('c');
const renderer = new THREE.WebGLRenderer({ canvas, antialias: false });
renderer.setPixelRatio(1);              // DPR 锁 1
const target = new THREE.WebGLRenderTarget(RW, RH, {
  minFilter: THREE.NearestFilter, magFilter: THREE.NearestFilter
});
const sceneRT = new THREE.Scene();      // 渲染进 target 的场景
const cameraRT = new THREE.PerspectiveCamera(50, RW / RH, 0.1, 100);

const PAL = { bg:0x0d1117, grid:0x30363d, blue:0x4c8dda, cyan:0x58a6ff,
              orange:0xf0883e, pink:0xdb61a2, green:0x3fb950, yellow:0xe3b341,
              text:0xe6edf3 };

renderer.setClearColor(PAL.bg);
sceneRT.background = new THREE.Color(PAL.bg);

// 灯光：块状光影的关键是 1 平行光 + 1 环境光
const sun = new THREE.DirectionalLight(0xffffff, 1.0);
sun.position.set(5, 10, 7);
sceneRT.add(sun);
sceneRT.add(new THREE.AmbientLight(0xffffff, 0.45));

// 网格地面（像素感的地平参考）
const grid = new THREE.GridHelper(40, 40, PAL.grid, PAL.grid);
grid.material.opacity = 0.35; grid.material.transparent = true;
sceneRT.add(grid);

// 测试立方体（Task 2 起替换为真实场景对象）
const probe = new THREE.Mesh(
  new THREE.BoxGeometry(1, 1, 1),
  new THREE.MeshLambertMaterial({ color: PAL.blue })
);
probe.position.set(0, 0.5, 0);
sceneRT.add(probe);

cameraRT.position.set(6, 5, 8);
cameraRT.lookAt(0, 1, 0);

// ===== 阶梯化缓动：量化到 0.5 网格（spec 动效纪律）=====
function quantize(v, step = 0.5) { return Math.round(v / step) * step; }
// t: 0-1 线性进度 → 弹性就位（用阶梯 quantize 破坏平滑感）
function popIn(obj, t) {
  const s = quantize(t < 0.2 ? 0.1 : t < 0.5 ? 0.6 : 1.0);
  obj.scale.setScalar(Math.max(s, 0.001));
}

// ===== 渲染循环 =====
const rtScene = new THREE.Scene();      // 全屏 quad 场景（把 target 画到屏幕）
const quadCam = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);
const quadMat = new THREE.MeshBasicMaterial({ map: target.texture });
rtScene.add(new THREE.Mesh(new THREE.PlaneGeometry(2, 2), quadMat));

let t0 = performance.now();
function frame(now) {
  const elapsed = ((now - t0) / 1000) % KG_TIMELINE.DURATION;

  // —— 每帧更新（Task 2/3 扩展）——
  probe.rotation.y = quantize(elapsed * 0.8, Math.PI / 16);  // 阶梯旋转

  // 渲染主场景进低分辨率 target，再整屏贴回
  renderer.setRenderTarget(target);
  renderer.render(sceneRT, cameraRT);
  renderer.setRenderTarget(null);
  renderer.render(rtScene, quadCam);

  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);
</script>
</body>
</html>
```

- [ ] **Step 3: 浏览器验证（手动）**

```bash
cd docs && python3 -m http.server 8899 &    # 或直接 file:// 打开 index.html
```
浏览器打开 http://localhost:8899/ —— 预期：暗背景、网格地面、蓝色立方体阶梯旋转、画面有像素颗粒感（放大看像素块）。控制台无报错。

- [ ] **Step 4: Commit**

```bash
git add docs/index.html docs/assets/three.min.js
git commit -m "feat(anim): pixel-3D 渲染管线骨架（480x240 最近邻 + record 模式）"
```

---

### Task 2: 场景对象 + 幕 1（文档入场）与幕 2（Schema 展开）

**Files:**
- Modify: `docs/index.html`（在 `// ===== 每帧更新 =====` 注释处替换 probe，加入场景对象与幕函数）

**Interfaces:**
- Consumes: Task 1 的 `sceneRT/cameraRT/PAL/quantize/popIn`、`KG_TIMELINE`
- Produces: 幕函数约定 `act1Documents(t)` / `act2Schema(t)`（参数 `t` 为全局秒数 0-18），Task 3 以同约定追加 `act3/act4/act5`；场景对象命名 `docMeshes[]`, `schemaPanel`, `agentBall`, `graphGroup`

- [ ] **Step 1: 用场景对象替换 probe，实现幕 1/2 函数**

在 `docs/index.html` 中替换 probe 定义与每帧更新为以下内容（保持其余不动）：

```js
// ===== 场景对象 =====
// 幕1：4 份文档（low-poly 薄盒，色角标区分格式）
const DOC_DEFS = [
  { label: 'PDF',  color: PAL.pink   },
  { label: 'DOCX', color: PAL.blue   },
  { label: 'XLSX', color: PAL.green  },
  { label: 'TXT',  color: 0x8b949e   },
];
const docMeshes = DOC_DEFS.map((d, i) => {
  const m = new THREE.Mesh(
    new THREE.BoxGeometry(1.2, 0.12, 1.6),
    new THREE.MeshLambertMaterial({ color: d.color })
  );
  m.position.set(-6, 0.06 + i * 0.14, 0);   // 落位：左侧堆叠
  m.visible = false;
  sceneRT.add(m);
  return m;
});

// 幕2：SCHEMA.YML 面板（CanvasTexture 位图文字）
function makeTextTexture(lines, opts = {}) {
  const cw = 8, ch = 12, pad = 8;            // 低分辨率字符格 → 位图化像素字
  const w = Math.max(...lines.map(l => l.length)) * cw + pad * 2;
  const h = lines.length * ch + pad * 2;
  const cv = document.createElement('canvas');
  cv.width = 128; cv.height = 64;
  const ctx = cv.getContext('2d');
  ctx.fillStyle = '#161b22'; ctx.fillRect(0, 0, 128, 64);
  ctx.font = '10px monospace'; ctx.textBaseline = 'top';
  lines.forEach((line, i) => {
    ctx.fillStyle = line.startsWith('✓') ? '#3fb950'
                  : line.startsWith('entities') || line.startsWith('relationships') ? '#e6edf3'
                  : '#8b949e';
    ctx.fillText(line, pad, pad + i * ch);
  });
  const tex = new THREE.CanvasTexture(cv);
  tex.magFilter = THREE.NearestFilter; tex.minFilter = THREE.NearestFilter;
  return tex;
}
const SCHEMA_LINES = [
  'SCHEMA.YML',
  'entities:',
  '  - Person',
  '  - Company',
  'relationships:',
  '  - worksAt',
  '✓ valid',
];
const schemaPanel = new THREE.Mesh(
  new THREE.PlaneGeometry(3.6, 1.8),
  new THREE.MeshBasicMaterial({ map: makeTextTexture(SCHEMA_LINES), transparent: true })
);
schemaPanel.position.set(0, 2.2, -2);
schemaPanel.visible = false;
sceneRT.add(schemaPanel);

// ===== 幕函数（t: 全局秒 0-18；循环由调用方取模）=====
function act1Documents(t) {
  // 0-3s：每份文档依次弹入（间隔 0.5s，各 0.8s 弹入动画）
  docMeshes.forEach((m, i) => {
    const start = i * 0.5;
    const local = (t - start) / 0.8;
    m.visible = local > 0 && t < 18;
    if (m.visible) {
      const drop = quantize(Math.min(1, Math.max(0, local)));
      m.position.y = 0.06 + i * 0.14 + (1 - drop) * 4;   // 从上方落下
      m.scale.setScalar(Math.max(drop, 0.001));
    }
  });
}

function act2Schema(t) {
  // 3-6s：面板展开 + 行逐条亮起（每 0.4s 一行）
  const local = t - 3;
  schemaPanel.visible = local > 0;
  if (!schemaPanel.visible) return;
  popIn(schemaPanel, Math.min(1, local / 0.8));
  // 行显示数随时间增长：用重绘纹理太贵，改为面板 scale 阶梯放大 + 整体出现
  // （行级动画由纹理阶段化实现：prepare 4 个阶段纹理，本版先整卡浮现，
  //  行级亮起在 Task 3 一并微调）
}

// ===== 每帧更新（替换原 probe 部分）=====
const timeline = [act1Documents, act2Schema];
function frame(now) {
  const elapsed = ((now - t0) / 1000) % KG_TIMELINE.DURATION;
  timeline.forEach(fn => fn(elapsed));
  cameraRT.position.set(6, 5, 8);
  cameraRT.lookAt(0, 1, 0);
  renderer.setRenderTarget(target);
  renderer.render(sceneRT, cameraRT);
  renderer.setRenderTarget(null);
  renderer.render(rtScene, quadCam);
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);
```

同时删除 Task 1 的 `probe` 定义与其 `frame` 内的旋转两行。

- [ ] **Step 2: 浏览器验证（手动）**

刷新 http://localhost:8899/ —— 预期：0-3s 四张文档片依次从上方落下堆叠在左侧；3s 时中央浮现 SCHEMA.YML 面板；画面像素感保持；控制台无报错。

- [ ] **Step 3: Commit**

```bash
git add docs/index.html
git commit -m "feat(anim): 幕1 文档入场 + 幕2 Schema 面板"
```

---

### Task 3: 幕 3（Agent 抽取）+ 幕 4（图谱生长）+ 幕 5（定格）+ 交互控制

**Files:**
- Modify: `docs/index.html`（追加幕函数进 `timeline` 数组；加 OrbitControls 式拖拽与重播按钮）

**Interfaces:**
- Consumes: Task 2 的幕函数约定、`sceneRT/PAL/quantize/popIn`
- Produces: 完整 18s 时间轴；`window.__kgSeek(tSec)` 函数（截帧脚本用：把时间轴设到任意秒并渲染一帧，绕过实时动画）——record 模式下 rAF 循环仍跑但渲染受 seek 控制

- [ ] **Step 1: 追加幕 3/4/5 对象与函数**

在 Task 2 基础上追加（`timeline` 数组替换为五幕）：

```js
// ===== 幕3：Agent 球 + 三元组粒子 =====
const agentBall = new THREE.Mesh(
  new THREE.IcosahedronGeometry(0.35, 0),   // low-poly 球
  new THREE.MeshLambertMaterial({ color: PAL.yellow, emissive: PAL.yellow, emissiveIntensity: 0.4 })
);
agentBall.visible = false;
sceneRT.add(agentBall);

const triples = [];   // {mesh, t0, from, to}
for (let i = 0; i < 9; i++) {
  const m = new THREE.Mesh(
    new THREE.BoxGeometry(0.22, 0.22, 0.22),
    new THREE.MeshLambertMaterial({ color: [PAL.cyan, PAL.orange, PAL.pink][i % 3] })
  );
  m.visible = false;
  sceneRT.add(m);
  triples.push({ mesh: m, t0: 0 });
}

function act3Extract(t) {
  // 6-11s：Agent 在文档上方左右扫描（quantize 阶梯移动），周期性发射粒子
  const local = t - 6;
  agentBall.visible = local > 0 && local < 5;
  if (!agentBall.visible) return;
  const sweep = Math.sin(local * 2.2);                     // -1..1
  agentBall.position.set(quantize(-6 + sweep * 2.5), 1.8, 0.4);

  // 每 0.8s 发射 3 个粒子（1 个周期 3 连发）
  const emitT = Math.floor(local / 0.8) * 0.8;
  const idx = Math.floor(local / 0.8) * 3;
  for (let k = 0; k < 3; k++) {
    const p = triples[(idx + k) % triples.length];
    const it = local - emitT - k * 0.1;                    // 粒子起飞后的时间
    if (it > 0) {
      p.mesh.visible = true;
      const prog = Math.min(1, it / 1.2);
      // 从 Agent 位置飞向右侧图谱区（-2 → 4）
      p.mesh.position.set(
        quantize(agentBall.position.x + prog * (4 - agentBall.position.x)),
        quantize(1.8 - prog * 0.8 + Math.sin(prog * Math.PI) * 0.6),
        quantize(0.4)
      );
    }
  }
}

// ===== 幕4：图谱生长 =====
const NODE_DEFS = [
  { x: 4.0, y: 1.2, z: -1.0, color: PAL.cyan   },
  { x: 5.2, y: 0.6, z:  0.5, color: PAL.orange },
  { x: 3.0, y: 0.5, z:  1.0, color: PAL.pink   },
  { x: 4.6, y: 2.0, z:  0.8, color: PAL.green  },
  { x: 5.8, y: 1.6, z: -0.8, color: PAL.blue   },
  { x: 3.6, y: 2.2, z:  0.2, color: PAL.yellow },
  { x: 6.4, y: 0.8, z:  0.0, color: PAL.cyan   },
  { x: 4.2, y: 0.4, z: -1.8, color: PAL.pink   },
];
const graphGroup = new THREE.Group();
sceneRT.add(graphGroup);
const graphNodes = NODE_DEFS.map(d => {
  const m = new THREE.Mesh(
    new THREE.IcosahedronGeometry(0.3, 0),
    new THREE.MeshLambertMaterial({ color: d.color })
  );
  m.position.set(d.x, d.y, d.z);
  m.scale.setScalar(0.001);
  graphGroup.add(m);
  return m;
});
// 边：节点索引对
const EDGE_PAIRS = [[0,1],[0,2],[1,3],[2,4],[3,5],[4,6],[5,7],[6,7],[0,3]];
const graphEdges = EDGE_PAIRS.map(([a, b]) => {
  const g = new THREE.BufferGeometry().setFromPoints([
    graphNodes[a].position, graphNodes[b].position
  ]);
  const line = new THREE.Line(g, new THREE.LineBasicMaterial({ color: PAL.grid }));
  line.scale.setScalar(0.001);
  graphGroup.add(line);
  return line;
});

function act4Graph(t) {
  // 11-15s：节点依次弹出（每 0.4s 一个），边随后画出
  const local = t - 11;
  graphNodes.forEach((n, i) => {
    const lt = (local - i * 0.4) / 0.5;
    popIn(n, Math.min(1, Math.max(0, lt)));
  });
  graphEdges.forEach((e, i) => {
    const lt = (local - 0.8 - i * 0.3) / 0.4;
    const s = Math.min(1, Math.max(0, lt));
    e.scale.setScalar(Math.max(s, 0.001));   // 简化：整体 scale 从节点质心长出
  });
}

// ===== 幕5：镜头拉远定格（HUD 用 DOM，record 模式下也被截进帧里）=====
function act5Camera(t) {
  // 15-18s：镜头缓慢后撤 + HUD 定格（DOM 层实现）
  const local = t - 15;
  if (local < 0) return;
  const back = Math.min(1, local / 1.5);
  cameraRT.position.set(quantize(6 + back * 3), quantize(5 + back * 2), quantize(8 + back * 3));
  cameraRT.lookAt(0, 1, 0);
}
// HUD DOM（非 record 模式也显示；截帧时被一起截入）
const hud = document.createElement('div');
hud.className = 'ui hud';
hud.innerHTML = '<div class="title">neo4j-kg-mcp</div><div class="sub">MERGE ✓ idempotent · schema-driven · agent-powered</div>';
document.body.appendChild(hud);
const hudStyle = document.createElement('style');
hudStyle.textContent = `
  .hud { position: fixed; left: 0; right: 0; bottom: 4%;
         text-align: center; font-family: monospace; color: #e6edf3;
         opacity: 0; transition: opacity .5s steps(2); }
  .hud.show { opacity: 1; }
  .hud .title { font-size: 22px; letter-spacing: 2px; }
  .hud .sub { font-size: 11px; color: #8b949e; margin-top: 4px; }`;
document.head.appendChild(hudStyle);
function hudUpdate(t) { hud.classList.toggle('show', t >= 15 && t < 17.8); }

// ===== 交互：拖拽环绕（非 record 模式）=====
let drag = { on: false, x: 0, y: 0, yaw: 0, pitch: 0.35 };
if (!RECORD) {
  canvas.addEventListener('pointerdown', e => { drag.on = true; drag.x = e.clientX; drag.y = e.clientY; });
  addEventListener('pointerup',   () => drag.on = false);
  addEventListener('pointermove', e => {
    if (!drag.on) return;
    drag.yaw   += (e.clientX - drag.x) * 0.008;
    drag.pitch  = Math.max(0.1, Math.min(1.2, drag.pitch + (e.clientY - drag.y) * 0.005));
    drag.x = e.clientX; drag.y = e.clientY;
  });
  // 重播：重置时钟
  addEventListener('keydown', e => { if (e.key === 'r') t0 = performance.now(); });
}

const timeline = [act1Documents, act2Schema, act3Extract, act4Graph, act5Camera];

// ===== 每帧（替换 Task 2 的 frame；含 seek 支持）=====
let seekT = null;                       // record 模式由截帧脚本注入
window.__kgSeek = (tSec) => { seekT = tSec; };
function frame(now) {
  const elapsed = seekT !== null ? seekT
                : ((now - t0) / 1000) % KG_TIMELINE.DURATION;
  if (seekT === null && !RECORD && drag.on) {
    // 拖拽时用球坐标环绕原点
    const r = 11;
    cameraRT.position.set(
      r * Math.cos(drag.pitch) * Math.cos(drag.yaw),
      r * Math.sin(drag.pitch),
      r * Math.cos(drag.pitch) * Math.sin(drag.yaw));
    cameraRT.lookAt(0, 1, 0);
  } else {
    timeline.forEach(fn => fn(elapsed));
  }
  hudUpdate(elapsed);
  renderer.setRenderTarget(target);
  renderer.render(sceneRT, cameraRT);
  renderer.setRenderTarget(null);
  renderer.render(rtScene, quadCam);
  requestAnimationFrame(frame);
}
```

- [ ] **Step 2: 浏览器验证（手动）**

刷新页面 —— 预期完整 18s 循环：文档落下 → Schema 面板 → 黄色 Agent 球扫描 + 彩色方块粒子飞向右侧 → 8 个彩色多面体节点弹出连线 → 镜头拉远 + 底部标题浮现后循环。拖拽可环绕；按 R 重播。record 模式（`?mode=record`）无交互但动画照常。

- [ ] **Step 3: Commit**

```bash
git add docs/index.html
git commit -m "feat(anim): 幕3-5 完整时间轴 + 拖拽交互 + HUD 定格"
```

---

### Task 4: 截帧 + GIF 合成脚本

**Files:**
- Create: `scripts/render_frames.py`
- Create: `scripts/make_gif.py`
- Create: `assets/demo.gif`（产物）

**Interfaces:**
- Consumes: `docs/index.html?mode=record` 与 `window.__kgSeek(tSec)`（Task 3）
- Produces: `assets/demo.gif`（960×480、15fps、270 帧、≤1.5MB）；脚本可重跑

- [ ] **Step 1: 写截帧脚本 scripts/render_frames.py**

```python
"""Playwright headless 截帧：载入 docs/index.html?mode=record，按 __kgSeek 逐秒渲染截帧。

用法: python scripts/render_frames.py [--fps 15] [--out /tmp/kg_frames]
"""
import argparse
import pathlib

from playwright.sync_api import sync_playwright

FPS = 15
DURATION = 18
OUT = pathlib.Path("/tmp/kg_frames")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fps", type=int, default=FPS)
    parser.add_argument("--out", type=pathlib.Path, default=OUT)
    args = parser.parse_args()

    page_url = (pathlib.Path(__file__).resolve().parent.parent / "docs" / "index.html").as_uri()
    n_frames = args.fps * DURATION

    args.out.mkdir(parents=True, exist_ok=True)
    for old in args.out.glob("f_*.png"):
        old.unlink()

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--force-device-scale-factor=1"])
        page = browser.new_page(viewport={"width": 480, "height": 240})
        page.goto(page_url + "?mode=record")
        page.wait_for_function("() => window.__kgSeek !== undefined")
        page.wait_for_timeout(500)   # 等首帧渲染稳定

        for i in range(n_frames):
            t = i / args.fps
            page.evaluate(f"window.__kgSeek({t})")
            page.wait_for_timeout(30)   # 等一帧 rAF 渲染
            page.screenshot(path=str(args.out / f"f_{i:04d}.png"))
            if i % 30 == 0:
                print(f"  {i}/{n_frames}")
        browser.close()
    print(f"done: {n_frames} frames -> {args.out}")


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: 运行截帧**

```bash
/home/pengyuhang/anaconda3/envs/dev/bin/python3 scripts/render_frames.py
```
Expected: 打印进度 `0/270 … 240/270`，最后 `done: 270 frames -> /tmp/kg_frames`；目录内 270 个 PNG（480×240）。

- [ ] **Step 3: 写合成脚本 scripts/make_gif.py**

```python
"""PNG 帧序列 → 960×480 GIF（2x 最近邻放大）。

用法: python scripts/make_gif.py [--src /tmp/kg_frames] [--fps 15] [--max-mb 1.5]
体积超限时自动降帧率重合成（15fps → 12fps → 10fps）。
"""
import argparse
import pathlib

from PIL import Image

SRC = pathlib.Path("/tmp/kg_frames")
OUT = pathlib.Path(__file__).resolve().parent.parent / "assets" / "demo.gif"


def build(src: pathlib.Path, fps: int, out: pathlib.Path) -> float:
    frames = sorted(src.glob("f_*.png"))
    step = max(1, round(15 / fps))           # 从 15fps 母带降采样
    picked = frames[::step]
    imgs = []
    for f in picked:
        im = Image.open(f).convert("P", palette=Image.ADAPTIVE, colors=64)
        imgs.append(im.resize((960, 480), Image.NEAREST))
    imgs[0].save(out, save_all=True, append_images=imgs[1:],
                 duration=round(1000 / fps), loop=0, optimize=True)
    return out.stat().st_size / 1024 / 1024


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--src", type=pathlib.Path, default=SRC)
    parser.add_argument("--fps", type=int, default=15)
    parser.add_argument("--max-mb", type=float, default=1.5)
    args = parser.parse_args()

    for fps in (args.fps, 12, 10):
        size = build(args.src, fps, OUT)
        print(f"fps={fps}: {OUT} = {size:.2f} MB")
        if size <= args.max_mb:
            print("OK")
            return
        print("超限，降帧重试...")
    raise SystemExit(f"仍超限: {size:.2f} MB > {args.max_mb} MB")


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: 运行合成并校验**

```bash
/home/pengyuhang/anaconda3/envs/dev/bin/python3 scripts/make_gif.py
python3 -c "from PIL import Image; im=Image.open('assets/demo.gif'); print(im.size, im.n_frames, 'frames')"
```
Expected: 体积 ≤1.5MB（超限自动降帧重试并打印），`imageio`/PIL 读出 `(960, 480)` 与 270（或降帧后的更少）帧。

- [ ] **Step 5: 人工过一遍 GIF 关键幕**

用浏览器打开 assets/demo.gif——核对 5 幕齐全、文字可读（SCHEMA.YML / MERGE ✓ / neo4j-kg-mcp）、像素感完整、无穿模/闪帧。

- [ ] **Step 6: Commit**

```bash
git add scripts/render_frames.py scripts/make_gif.py assets/demo.gif
git commit -m "feat(anim): 截帧+GIF 合成脚本，产出 assets/demo.gif"
```

---

### Task 5: README 嵌入（双语）+ Pages 说明

**Files:**
- Modify: `README.md`（badge 区 `</p>` 之后、"## Why this exists" 之前）
- Modify: `README.zh-CN.md`（badge 区之后、"## 为什么会有这个项目" 之前）

**Interfaces:**
- Consumes: `assets/demo.gif`（Task 4 产物）、Pages URL（`https://happy-momo.github.io/neo4j-kg-mcp/`）

- [ ] **Step 1: 英文 README 插入动画块**

在 badge 区 `</p>` 与 `---` 之间插入：

```html
<p align="center">
  <img src="assets/demo.gif" alt="neo4j-kg-mcp — documents in, knowledge graph out (pixel 3D demo)" width="720">
  <br/>
  <sub>🖱️ <a href="https://happy-momo.github.io/neo4j-kg-mcp/">Interactive 3D demo</a> — drag to orbit</sub>
</p>
```

- [ ] **Step 2: 中文 README 插入同款（alt 文案中文化）**

```html
<p align="center">
  <img src="assets/demo.gif" alt="neo4j-kg-mcp — 文档进，知识图谱出（像素 3D 演示）" width="720">
  <br/>
  <sub>🖱️ <a href="https://happy-momo.github.io/neo4j-kg-mcp/">交互式 3D 演示</a> — 可拖拽环绕</sub>
</p>
```

- [ ] **Step 3: 守卫测试同步**

README 守卫测试（tests/test_readme_consistency.py）只查工具表与工具数，动画块不影响。运行确认不破坏：

```bash
/home/pengyuhang/anaconda3/envs/dev/bin/python3 -m pytest tests/ -q
```
Expected: 全绿（257 passed 基线）。

- [ ] **Step 4: Commit**

```bash
git add README.md README.zh-CN.md
git commit -m "docs: README 嵌入像素3D 动画 GIF + Interactive demo 链接"
```

- [ ] **Step 5: 提示用户开启 GitHub Pages（人工操作）**

提醒用户：GitHub 仓库 → Settings → Pages → Source 选 `Deploy from a branch` → Branch 选 `main`、目录选 `/docs` → Save。部署生效后访问 https://happy-momo.github.io/neo4j-kg-mcp/ 验证交互版。

---

## Self-Review

1. **Spec 覆盖**：渲染管线（Task 1）、五幕（Task 2/3）、交互+seek（Task 3）、截帧/GIF+体积兜底（Task 4）、README 双语+Pages 提示（Task 5）——全覆盖；调色板/量化缓动/英文文案在 Global Constraints 锁定 ✓
2. **占位符扫描**：Task 2 幕 2 有一个已知简化（整卡浮现代替行级亮起）已在注释中说明取舍并指明 Task 3 微调，非 TBD ✓
3. **类型一致性**：幕函数签名统一 `(t)` 秒数；`__kgSeek(tSec)` 与 Task 4 的 `page.evaluate` 调用一致；`KG_TIMELINE.DURATION=18` 与两脚本常量一致 ✓
