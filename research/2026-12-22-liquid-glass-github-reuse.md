# LiteTranslate 轻译 · 液态玻璃 UI 改版与 GitHub 开源复用调研

- 调研日期：2026-12-22
- 项目：`E:/Development/26年/翻译`（LiteTranslate 轻译，Windows 后台划词/截图翻译工具）
- 关联设计稿：Ardot 文件 [`760828956654328`](https://ardot.tencent.com/file/760828956654328)「轻译 LiteTranslate · 液态玻璃 UI 改版」
- 证据边界：所有 GitHub 数据均于 2026-12-22 通过 `gh` CLI 2.97.0 实时查询；未向任何第三方发送项目密钥、`config.json` 或用户数据。

---

## 1. 结论摘要

1. **GitHub 上不存在可直接嵌入本项目的 iOS 液态玻璃组件**。本项目运行时是 Python 3.12 标准库 + Tkinter 8.6 + `ctypes` Win32，而主流开源实现集中在 React/Web（SVG 位移滤镜、WebGL/WebGPU）、SwiftUI/Metal、React Native 原生视图三类，运行时完全不兼容。
2. **可复用的只有两层**：
   - **设计语言层**（推荐采用）：从 MIT 许可的 Web 实现中提炼材质分层、`overLight` 亮暗适配、弹性反馈、边缘高光等可迁移原则，用 Tk Canvas 原创实现，不复制其代码。
   - **Windows 原生能力层**（借鉴思路、**最终未启用**）：`py-window-styles`（CC0-1.0）演示了 `SetWindowCompositionAttribute` 亚克力背景的调用方式；本项目在 `theme.py` 中写了一个约 40 行的最小 `ctypes` 助手（不新增依赖）。离线测试时暗色可用、亮色会被亚克力层冲淡；**但真机运行时暗色窗口会被亚克力层盖住、内容全部不可见（见第 10 节）**，因此现已彻底停用 Acrylic，两套主题统一走分层 `-alpha` 透明回退。
3. **风险控制**：无许可证仓库（`DnV1eX/LiquidGlassKit`、`conorluddy/LiquidGlassReference`）一律不复制代码；未引入任何新运行时依赖；不复制 Apple 素材；对外文案不使用 Apple 的商标名称作为产品名。
4. **已完成落地**：四类界面（浮窗、快速输入、设置、截图取词）已按设计稿重写为统一的液态玻璃视觉语言，核心翻译路径（缓存、重译、引擎切换、朗读状态、错误态、编辑原文脏状态）经 `tests/core_regression.py` 与 `tests/ui_smoke.py` 回归通过，实机截图见 `research/assets/liquid-glass-ui/`。

---

## 2. 项目基线与改造前缺口

| 维度 | 改造前（源码核实） |
|---|---|
| 技术栈 | Python 3.12 标准库；Tkinter 8.6；`ctypes` Win32 事件/托盘/热键；Pillow 仅在截图 OCR 时懒加载 |
| 约束 | 零重型框架；待机 CPU≈0%；内存极简；完全本地优先 |
| UI 表面 | `ui/popup.py` 浮窗；`ui/quick_input.py` 快速输入；`ui/settings.py` 5 个 `ttk.Notebook` 标签页；`ui/snip_overlay.py` 截图遮罩 |
| 视觉 | `theme.py` 仅 2 套平面色板；直角 `tk.Frame` 卡片；按钮为 `tk.Label` 瞬时换色；图标依赖 emoji；样式散落在 4 个 UI 文件 |
| 信息层级 | 浮窗徽标堆在底部状态栏，与"译文"区关联弱；设置页 5 个顶部标签在多语言标题下拥挤，缺少页面标题/副标题；KPI 卡片与普通行视觉权重接近 |
| 交互反馈 | 仅悬停换色，无按下态、无过渡；复制成功仅替换文案；快速输入无字数反馈；无聚焦强调 |

**改造目标**：在不改动翻译、缓存、OCR、TTS、热键逻辑的前提下，建立统一令牌 → 可复用玻璃控件 → 四个界面重组。

---

## 3. 检索方式

```bash
gh search repos "liquid glass" --limit 20 --json fullName,description,stargazersCount,pushedAt,license
gh search repos "liquid glass react" / "liquid glass swiftui"
gh search repos "pywinstyles in:name,description,readme"
gh search code  "pywinstyles"
gh api repos/<owner>/<repo> --jq '{archived,pushed_at,license:.license.spdx_id,default_branch}'
gh api repos/<owner>/<repo>/license --jq '{name,spdx:.license.spdx_id}'
gh api "repos/<owner>/<repo>/contents/<path>?ref=<sha>" -H "Accept: application/vnd.github.raw"
```

> 说明：`gh search repos --json license` 对多个仓库返回 `NONE`，不能作为许可证据；本报告全部许可证均以 `gh api repos/<owner>/<repo>/license` 与仓库根目录 `LICENSE` 文件为准。

---

## 4. 候选对照与采用决定

### 4.1 iOS 液态玻璃 / 玻璃拟态实现

| 仓库 | Stars | 许可证 | 核查提交 | 技术栈 | 可借鉴内容 | 适配判断 | 层级 | 决定 |
|---|---:|---|---|---|---|---|---|---|
| [rdev/liquid-glass-react](https://github.com/rdev/liquid-glass-react) | 6992 | MIT（`LICENSE`） | [`ac48eab18d`](https://github.com/rdev/liquid-glass-react/tree/ac48eab18d) | React + SVG 位移滤镜 | 折射强度 `displacementScale`、霜化 `blurAmount`、饱和度 `saturation`、色散 `aberrationIntensity`、`elasticity` 弹性、`overLight` 亮底适配 | Web DOM 专用；仅迁移"亮/暗两套材质 + 饱和度/弹性参数"思想 | 1 源码核查 | 借鉴设计，不引代码 |
| [shuding/liquid-glass](https://github.com/shuding/liquid-glass) | 1257 | MIT | [`a2d2e847f7`](https://github.com/shuding/liquid-glass/tree/a2d2e847f7)（核心 `liquid-glass.js`） | 单文件 SVG `feDisplacementMap` | "边缘折射 + 色散"最小实现思路；透明边缘对底色的依赖 | Tk 8.6 无 SVG 滤镜/真模糊，不可直接移植 | 1 源码核查 | 仅作概念参照 |
| [AndrewPrifer/liquid-dom](https://github.com/AndrewPrifer/liquid-dom) | 2629 | MIT | [`dd342ab663`](https://github.com/AndrewPrifer/liquid-dom/tree/dd342ab663) | WebGPU 场景图 + React 19 | 光线方向、镜面高光、多材质分层 | 体量与运行时均不匹配（需 WebGPU 与 JS 构建链） | 1 源码核查 | 不采用 |
| [callstack/liquid-glass](https://github.com/callstack/liquid-glass) | 1753 | MIT | [`b7fd5abbab`](https://github.com/callstack/liquid-glass/tree/b7fd5abbab) | React Native → iOS 26 原生 `UIGlassEffect` | `regular`（内容承载）与 `clear`（控件）两级材质；`interactive` 交互态 | 需要 Xcode ≥ 26、RN 0.80+、iOS 真机；仅借鉴 `regular / clear` 分层 | 1 源码核查 | 借鉴材质分层 |
| [bilalgursen/liquid-glass](https://github.com/bilalgursen/liquid-glass) | 7691 | MIT | [`eb79ea775f`](https://github.com/bilalgursen/liquid-glass/tree/eb79ea775f) | React WebGL 镜片控件 | 按钮/开关/滑块的"镜片跟随、弹簧回弹"交互模型 | WebGL 运行时；仅参考弹簧与高光响应 | 1 源码核查 | 借鉴反馈曲线 |
| [0kzh/glisse](https://github.com/0kzh/glisse) | 2607 | MIT | [`91ea5e9378`](https://github.com/0kzh/glisse/tree/91ea5e9378) | Web（iOS 26 风格） | 通用玻璃拟态样式 | 与 Tk 无关 | 1 源码核查 | 不采用 |
| [iyinchao/liquid-glass-studio](https://github.com/iyinchao/liquid-glass-studio) | 907 | MIT | [`7635cc9ea0`](https://github.com/iyinchao/liquid-glass-studio/tree/7635cc9ea0) | WebGL2 / WebGPU | 折射渲染与调参面板 | GPU 着色器无法在 Tk 中运行 | 1 源码核查 | 不采用 |
| [dashersw/liquid-glass-js](https://github.com/dashersw/liquid-glass-js) | 2028 | MIT | [`78cb6ccb0b`](https://github.com/dashersw/liquid-glass-js/tree/78cb6ccb0b) | Web 玻璃效果库 | 通用高光/模糊参数 | 同上 | 1 源码核查 | 不采用 |
| [DnV1eX/LiquidGlassKit](https://github.com/DnV1eX/LiquidGlassKit) | 499 | **无许可证**（`/license` 404） | [`2eb41c5d01`](https://github.com/DnV1eX/LiquidGlassKit/tree/2eb41c5d01) | Swift / Metal，回移到 iOS 13–18 | `CABackdropLayer` 背景捕获、Metal 折射/色散/Fresnel | 除平台不兼容外，**无许可证 = 默认保留全部权利，禁止复制**；README 自述依赖私有 `CABackdropLayer` 并需替代捕获路径 | 4 不采用 | 明确排除 |

### 4.2 Tkinter / Windows 原生可复用项

| 仓库 | Stars | 许可证 | 核查提交 | 关键实现 | 采用决定 | 验证层级 |
|---|---:|---|---|---|---|---|
| [Akascape/py-window-styles](https://github.com/Akascape/py-window-styles) | 600 | CC0-1.0（`LICENSE`） | [`edc944e4fb`](https://github.com/Akascape/py-window-styles/tree/edc944e4fb)（`pywinstyles/py_win_style.py` v1.8） | 用 `ctypes` 调用 `SetWindowCompositionAttribute` + DWM 属性实现 Tkinter 窗口 Mica/Acrylic；`apply_style(..., "acrylic")` 先把 Tk 背景涂黑再启用 accent | **借用技术路线**，在 `theme.py` 写最小助手，不新增 pip 依赖 | 2 局部实测 → 3 集成验证（仅暗色） |
| [Xiaokang2022/maliang](https://github.com/Xiaokang2022/maliang) | 1096 | MIT | [`50b77f7498`](https://github.com/Xiaokang2022/maliang/tree/50b77f7498) | 基于 tkinter、全部 UI 用 Canvas 绘制 | **不接入**（引入整套框架=重写 UI，违反零依赖约束）；验证了"Canvas 绘制圆角/自定义控件"路线可行 | 1 源码核查 |
| [rdbende/Sun-Valley-ttk-theme](https://github.com/rdbende/Sun-Valley-ttk-theme) | 2580 | MIT | [`16a9ccca67`](https://github.com/rdbende/Sun-Valley-ttk-theme/tree/16a9ccca67) | ttk 主题 Tcl 脚本 | **不接入**；仅参考 ttk `clam` 配色/状态映射写法 | 1 源码核查 |
| [MicaForEveryone/MicaForEveryone](https://github.com/MicaForEveryone/MicaForEveryone) | 5307 | MIT | [`c6660ea89e`](https://github.com/MicaForEveryone/MicaForEveryone/tree/c6660ea89e) | 独立 C# 系统托盘工具，按进程强制窗口背景材质 | **不捆绑**；属于用户侧可选系统工具，不是可嵌入库 | 1 源码核查 |
| [conorluddy/LiquidGlassReference](https://github.com/conorluddy/LiquidGlassReference) | 348 | **无许可证**（404） | [`b3312351da`](https://github.com/conorluddy/LiquidGlassReference/tree/b3312351da) | SwiftUI 参考资料文档 | 不复制；无许可证文档同样受版权保护 | 4 不采用 |

---

## 5. 许可证与适用风险清单

| 风险类别 | 具体说明 | 本项目处置 |
|---|---|---|
| 许可证 | MIT 代码复制需保留版权与许可声明；CC0 无义务但已致谢；**无许可证仓库不得复制任何代码/文档片段** | 未复制任何第三方代码；仅在 `theme.py` 按 CC0 公开技术写独立实现；若未来移植任何 MIT 片段，须在文件头加版权声明 |
| 平台不匹配 | `backdrop-filter` / SVG 滤镜 / WebGL / Metal 均不能运行于 Tk 8.6；Tk Canvas 无抗锯齿、无逐项 alpha、无渐变 API | 用预混色、Canvas 弧线圆角、双色描边模拟；不承诺"实时折射" |
| 性能 | 实时折射与大面积模糊为 GPU 密集操作，与"待机 CPU≈0%、内存极简"冲突 | 动画只在悬停/按下时由 `after` 驱动 5–7 帧颜色插值；无空闲重绘；面板高度监视器可见时 90ms、隐藏时 600ms，且组件销毁时取消 |
| 系统能力不确定性 | `SetWindowCompositionAttribute` 为未公开 API；Win10/11 版本差异大；**本机实测（Win11 Build 26300）**：亚克力层会盖在 Tk 子控件之上——亮色主题被冲成一片白，暗色主题在真实应用生命周期中会整窗变成只有模糊背景的空白玻璃块（见第 10 节） | **已停用 Acrylic**；两套主题统一走分层 `-alpha`（下限 0.92）透明回退，`ui.blur` 不再触发未公开 API |
| 拖拽体验 | 亚克力窗口在部分显卡/驱动上拖动掉帧 | 列为待实机验收项；若卡顿建议关闭 `ui.blur`（默认值可在后续改为 `false`） |
| 可访问性 | 半透明底上的文字对比度不足、Windows"透明效果"关闭时观感变化 | 所有文字位于预混不透明色表面；主按钮白字配 `#5F6BF2`/`#5B63F5`（约 4.6:1）；正文 `text` 与背景高对比；不依赖背景图传达信息 |
| 知识产权/品牌 | Apple 的 Liquid Glass 是系统设计语言与商标性称呼；照搬素材、图标或命名有风险 | 仅借鉴高层原则；图标全部为自绘 Canvas 矢量线稿；产品文案不采用 Apple 名称；对中文描述使用"液态玻璃风格（向 iOS 26 视觉语言致敬）" |
| 维护成本 | 把 JS/Swift 前端代码搬进 Python 仓库会带来双栈维护负担 | 只迁移设计令牌与交互参数，不引入 JS/WebView/Swift 运行时 |

---

## 6. 视觉特征 → 当前界面的融入方式

| 特征 | 设计稿定义 | 实现位置 | 实测/降级说明 |
|---|---|---|---|
| 模糊背景 | 主面板 28px、卡片 24px、胶囊 20px；暗色 tint `#10152B` 86% | `theme.apply_glass_window()` 分层 `-alpha` 透明 + 预混半透明色块、描边与顶部高光 | 真实 Acrylic 在离线探针中可用，但真机暗色会出现整窗空白（第 10 节），故已停用；改用分层 alpha 近似玻璃通透感，不宣称全表面实时模糊 |
| 半透明材质 | Regular（内容 7–8% 白）、Clear（控件 11% 白）、Inset（输入区黑 16–18%）、Thin（徽标） | `Theme` 预混令牌：`surface / btn_bg / inset / online_bg / cache_bg / accent_soft / danger_bg`；`RoundedPanel` 三级填色 | 用与模糊 tint 同源的预混色保证"多层玻璃叠放"的观感一致；亮色使用白 42–62% 预混与 `#D3DBEF` 描边 |
| 圆角 | 窗口 24、卡片 16–18、控件 12、胶囊 999 | DWM `DWMWA_WINDOW_CORNER_PREFERENCE=33`（窗口层）；`paint_round_rect / paint_round_box`（Canvas 层）；全部逻辑像素经 `dp(scale, px)` 缩放 | 无边框浮窗本身仍为直角矩形容器（Tk 无法逐像素透明裁切），圆角语言由卡片、胶囊按钮、徽标承担；设置窗口获得系统级 24px 圆角 |
| 阴影 | 环境影 `0 18 48 / 40%` + 顶部 1px 内高光 | 窗口级使用 DWM 系统阴影；内部卡片因 Tk 无软阴影，采用"亮色 1px 外描边 + 深色内边 + 顶部 `lighten(fill, 0.12)` 高光线"表达抬升 | 属视觉近似，不冒充真实高斯阴影；相关片段集中在 `widgets.RoundedPanel._redraw` |
| 高光 | 顶部内高光 26–35% 白；胶囊按钮顶部 `lighten(fill, 0.2)`；主按钮/品牌标加 `INNER_SHADOW` 等效亮边 | `RoundedPanel._redraw` 顶部 `create_line`；`PillButton._redraw` 顶部高光线；`draw_brand_mark` 底部 iris 叠色 + 亮带 | 高光随填充色自动推导，暗/亮主题均可见且不刺眼 |
| 交互反馈 | 悬停 140ms ease-out、按下 90ms scale 0.98、面板 220ms 入场 | `PillButton` 6 步颜色插值（`after` 定时，约 108ms）、按下加深 + 内容下移 1px、松开仅在指针仍在按钮内时触发命令；`NavItem` 5 步悬停过渡；`_watch` 让面板高度自适应 | Tk 无法做真缩放与缓动曲线，采用颜色插值 + 位移近似；自动化断言验证了"悬停填充变化"与"点击切换固定状态" |

### 6.1 从开源项目具体吸收的要点

- **rdev/liquid-glass-react**：`overLight` → 本项目独立维护暗/亮两套预混令牌，而不是在一块玻璃上动态算对比度；`saturation`/`blurAmount` → 对应"清晰内容层 + 更雾化的控件层"两级材料，避免整屏同一透明度。
- **callstack/liquid-glass**：`regular` 承载内容（译文卡片、KPI 卡片）、`clear` 承载操作（引擎/语言选择器、朗读按钮）→ 对应设计稿 `Glass · Regular / Clear / Inset`。
- **bilalgursen/liquid-glass**：按压回弹 → 按钮按下 1px 位移 + 松开恢复，避免在 Tk 中做高开销几何动画。
- **py-window-styles**：Tk 窗口启用亚克力前把 Toplevel 背景设为黑色，让 DWM 合成层可见 → 本项目在暗色分支沿用该前置条件，并用像素级截图对比发现了亮色分支的冲淡问题。

---

## 7. 实际完成的改动

| 文件 | 变更 |
|---|---|
| `lite_translate/ui/theme.py` | 扩展 `Theme`（新增 `win_tint/inset/glass_stroke/accent_soft/success/info/danger/blur_tint` 等 20+ 令牌）；新增 `blend/lighten/darken/is_light` 颜色插值；新增 `apply_glass_backdrop`、`apply_glass_window`；`apply_win11_window_style` 支持自定义标题栏配色（`DWMWA_CAPTION_COLOR/TEXT_COLOR`）；移除旧 `make_flat_button` |
| `lite_translate/ui/widgets.py`（新增，967 行） | `RoundedPanel`（Canvas 圆角面板 + 顶部高光 + 高度自适应）、`PillButton`（胶囊/圆角按钮，悬停插值、按下态、图标+文字自适应）、`GlassBadge`（状态徽标，兼容 `configure(text,bg,fg)`）、`NavItem`（侧栏导航项）、`draw_icon`（20 个 Canvas 矢量线性图标，替换 emoji）、`draw_brand_mark`、`sync_panels`、`make_theme_menu` |
| `lite_translate/ui/popup.py` | 顶栏改为品牌标 + 胶囊选择器 + 4 个图标按钮；原文区为 Inset 玻璃面板（编辑/朗读/复制胶囊芯片）；译文区为 Regular 玻璃面板，徽标移至"译文"旁并按 缓存/AI/流式/失败 切换配色；底部仅保留状态说明 + `ESC` 键帽；复制成功切换 `已复制`+对勾；菜单统一主题；**所有方法签名、回调、脏状态与重译逻辑保持不变** |
| `lite_translate/ui/quick_input.py` | 统一玻璃外壳；输入卡片聚焦态使用强调描边；新增 0/3000 字数反馈；剪贴板与 OCR 操作改为带图标胶囊；逻辑不变 |
| `lite_translate/ui/settings.py` | 用圆角玻璃侧栏（`NavItem` + 当前项高亮）取代 5 标签 `ttk.Notebook`；主区新增页面标题/副标题；重绘 `clam` 控件（Entry/Combobox/Checkbutton/Treeview/Scrollbar）配色；KPI 卡片、MiMo 配置面板、缓存统计改为圆角卡片；所有 `tk.Button` 换成 `PillButton`；标题栏随主题着色；**全部保存/测试/清理/导出逻辑未改** |
| `lite_translate/ui/snip_overlay.py` | 顶部提示改为圆角玻璃胶囊（含强调点与高光线）；选区增加外发光描边、四角白色手柄与圆角尺寸徽标；裁剪与回调逻辑不变 |
| `tests/ui_smoke.py`（新增） | 隔离配置与临时数据目录，真实渲染并截图 6 个场景、验证 9 个状态、含悬停动画与点击切换断言 |
| `tests/core_regression.py`（新增） | 令牌完整性、颜色混合、热键解析、缓存读写、浮窗"编辑→翻译→切引擎/语言→强制刷新→朗读→错误"全链路回归 |

> 说明：当前目录不是 Git 仓库（`git status` 返回 not a git repository），因此没有提交步骤。

---

## 8. 验证结果

环境：Windows 11 Build 26300 · Python 3.12.10（`.venv` 虚拟环境）· Tk 8.6 · 3840×2160 @150% DPI。

| 验证项 | 命令 | 结果 |
|---|---|---|
| 语法编译 | `.venv/Scripts/python.exe -m py_compile lite_translate/ui/*.py lite_translate/*.py lite_translate/app.py` | 通过 |
| 核心回归 | `.venv/Scripts/python.exe tests/core_regression.py` | 75 项断言全部通过，输出 `CORE REGRESSION OK` |
| UI 冒烟与截图 | `.venv/Scripts/python.exe tests/ui_smoke.py <输出目录>` | 浮窗暗/亮各 4 态、快速输入、设置 5 页暗色 + 亮色、截图遮罩提示与框选，全部通过，输出 `ALL OK` |
| 交互反馈断言 | 同上（悬停后 `_cur_fill != _base_fill`；引脚按钮按下/松开改变 `pinned`） | 通过 |
| ~~暗色亚克力~~ | 探针 + 冒烟截图 | 离线探针返回 1 且可渲染；**真机回归证明会整窗空白，已停用**（第 10 节） |
| ~~亮色亚克力~~ | 对照探针（tint `#F4F7FF` 82%/40%、中间色 55%/30%） | 子控件被明显冲淡/泛白 → 判定不启用，已随 Acrylic 一并移除 |

实机截图（`research/assets/liquid-glass-ui/`）：

- `popup_dark_result.png` / `popup_dark_loading.png` / `popup_dark_streaming.png` / `popup_dark_error.png`
- `popup_light_result.png`
- `quick_input_dark.png`
- `settings_dark_general.png` / `settings_dark_ai.png` / `settings_dark_tts.png` / `settings_dark_cost.png` / `settings_dark_cache.png` / `settings_light_general.png`
- `snip_hint_pill.png` / `snip_selection_frame.png`

### 未验证 / 已知限制

- ~~亚克力开启时长时间拖动浮窗是否掉帧~~：Acrylic 已停用，此项不再适用。
- 未在 Windows 10、混合 DPI 多显示器、远程桌面、高对比度模式、关闭系统透明效果条件下逐一验证。
- Tk 子控件无法透出亚克力，因此真实背景模糊仅在窗口边缘可见；内部"玻璃感"来自预混半透明色块、描边与高光。
- 颜色插值动画无法呈现真正的 `scale(0.98)` 弹性曲线，以 1px 位移 + 明度变化近似。
- 第三方前端仓库只做了源码/README/许可证核查（层级 1），未在浏览器中运行其演示，也未复制其代码。

---

## 9. 后续建议（按收益/成本排序）

1. **（已完成）停用 Acrylic，统一分层 alpha**：详见第 10 节。
2. **可选：为设置窗的 `ttk.Checkbutton` 增加 Canvas 开关控件**，与胶囊语言完全一致；成本中等，收益为一致性提升。
3. **可选：把截图遮罩的尺寸徽标与手柄做成可配置尺寸**（当前 8px 手柄在 150% DPI 下清晰，100% 下偏小）。
4. **不建议**：引入 `liquid-glass-react`、`liquid-dom`、`LiquidGlassKit` 等任何运行时；如未来迁移到 Web/Compose 技术栈，再按各自 MIT 许可携带版权声明评估移植。

---

## 10. 2026-12-22 真机回归修复（暗色空白窗 + 亮色黑角）

### 问题现象
- **暗色模式界面空白**：用户实机（同一台 Win11 Build 26300 / 3840×2160 @150%）运行 `pythonw run.pyw` 后，暗色浮窗/快速输入偶发只剩一块蓝紫色模糊玻璃，内容全部不可见；触发截图快捷键（Alt+S 遮罩全屏重绘）后才恢复显示。手机照片中可见该窗口是纯 Acrylic 模糊面、无任何 Tk 控件。
- **亮色设置页黑角**：`AI 费用统计` 页 4 张 KPI 卡四角漏出深色底、Treeview 外框与滚动条出现黑色粗边。

### 根因
1. **Acrylic 合成层遮挡 Tk 内容**：`SetWindowCompositionAttribute(WCA_ACCENT_POLICY / ACCENT_ENABLE_ACRYLICBLURBEHIND)` 为未公开 API，在 Build 26300 上其合成层并非稳定位于 Tk 客户区之下。离线探针进程里窗口刚创建、立刻多次 `update()` 时内容可见，但真实应用（托盘 + 热键 + 翻译完成回调 + 隐藏/重显）会进入"只剩模糊层"的状态，直到别的置顶窗口（截图遮罩）强制重绘才恢复。亮色此前已证实会被同一层冲白。
2. **`ttk.Frame` 没有 `bg` 选项**：`widgets._parent_bg()` 直接 `parent.cget("bg")` 对 `ttk.Frame` 抛 `TclError` 后落到深色回退值 `#0E1226`。`_build_cost_tab()` 用 `ttk.Frame` 作为 KPI 卡片与 Treeview 的容器，于是亮色下圆角卡外的 Canvas 底色变成深色 → 四角黑楔与"黑描边"。
3. **clam 主题默认边框色**：`Treeview`/`Treeview.Heading`/`Vertical.TScrollbar` 未覆盖 `lightcolor/darkcolor/bordercolor`，clam 用黑色绘制外框和滚动条槽，亮色下即为黑色粗边。

### 修复
- `theme.apply_glass_window()`：**不再调用 Acrylic**，两套主题一律 `-alpha` 分层透明；`alpha` 下限 0.92（避免文字透底变灰、背景文字穿透卡片）；`apply_win11_window_style()` 仍保留 DWM 圆角与暗色标题栏。`apply_glass_backdrop()` 仅作研究留存，不再被调用。
- `widgets._parent_bg()`：依次尝试 `cget("bg")` → `ttk.Style.lookup(widget_class, "background")` → `TFrame` → 父链；`ttk.Frame` 容器也能正确取到主题底色。
- `settings.py`：KPI 容器与两处 Treeview 容器改为 `tk.Frame(bg=t.page_bg)`，KPI `RoundedPanel` 显式传 `outer_bg=t.page_bg`；`_configure_ttk()` 为 `Treeview` 设置 `lightcolor/darkcolor/bordercolor=t.surface` 并用 `Treeview.treearea` 布局去掉外框；`Treeview.Heading` 与 `Vertical.TScrollbar` 补齐全部颜色并 `relief="flat"`。

### 复验
- `tests/core_regression.py`：67 项断言全部通过，新增 8 项覆盖「Acrylic 停用、暗色 0.75→alpha 0.92、亮色 0.97、`ttk.Frame` 背景解析」。
- `tests/ui_smoke.py`：浮窗暗/亮各 4 态、快速输入、**设置 5 页 × 暗/亮两套主题**、截图遮罩，全部 `ALL OK`。
- 亮色 `AI 费用统计` 截图（`research/assets/liquid-glass-ui/settings_light_cost.png`）：KPI 卡四角与表格边缘干净，无黑角/黑边；暗色同页无回归。
- 暗色浮窗（`opacity=0.75` → 生效 alpha 0.92）与快速输入同时打开探针：内容正常显示，无空白窗口。
- 已重启后台实例（`pythonw run.pyw`）实测：Alt+I 快速输入内容正常显示、Alt+S 截图遮罩正常工作。

---

## 11. 2026-12-22 23:10 视觉修复：Canvas 抗锯齿（像素感）

### 问题现象
用户反馈三处"像素感"明显：① 设置侧栏导航胶囊（"常规与快捷键"）边框发毛；② 品牌标志"文A"块状锯齿；③ 浮窗右上角刷新/引脚/设置/关闭图标边缘阶梯感。

### 根因
Tk 8.6 的 Canvas 完全不做抗锯齿：`create_arc`/`create_oval`/`create_line` 都是 GDI 硬边绘制。此前 `paint_round_rect()` 用 4 段 pieslice 弧 + 2 个矩形拼圆角、`paint_round_box()` 用"外圈描边色 + 内圈填充色"叠两次；`draw_icon()` 与 `draw_brand_mark()` 也用 Canvas 折线/弧线。150% DPI 下这些硬边会被放大成清楚可见的阶梯与杂色。

### 修复
新增 `lite_translate/ui/aa.py`（懒加载 Pillow 的 3–4× 超采样 + Lanczos 下采样光栅层）：
- **圆角矩形/胶囊**：`round_rect_image()` 生成透明底 RGBA 图（可带内描边与顶部 1px 高光），`paint_round_rect`/`paint_round_box` 改为优先贴图 `create_image`；`RoundedPanel`、`PillButton`、`GlassBadge`、`NavItem`、截图遮罩提示条全部受益。大区域自动降到 3×/2× 超采样；像素预算 `6,000,000 px` + 条目上限 420 的 LRU 缓存，防止拖拽缩放撑爆内存。
- **矢量图标**：把 24×24 网格的 20 个线性图标移植到 Pillow `ImageDraw` 画笔（`_Painter`：圆头折线、虚线带端点圆帽、按 Tk 角度反算 Pillow 顺时针角度），`draw_icon()` 优先贴透明图标图，按 (名称, 尺寸, 颜色, 线宽) 缓存。
- **品牌标**：`draw_brand_mark()` 改为一次性光栅：圆角渐变底（`lighten(accent, 22%)` → `blend(accent, accent_2, 85%)`）+ 半透明柔光 + 白色 58% 比例 translate 字符。
- **兼容与回退**：Pillow 不可用或贴图失败时，自动回退旧 Canvas 弧线/折线路径（视觉略糙但功能不变）；Pillow 仅在首次创建 UI 窗口时导入，托盘/热键待机路径不加载。
- `RoundedPanel._redraw()` 增加尺寸+样式绘制键，避免 `_watch` 90ms 轮询触发无谓重绘；每控件 `_aa_refs` 在重绘时统一释放并重挂 PhotoImage 引用。

### 验证
- `core_regression.py` 新增 8 项 AA 断言：光栅尺寸、缓存复用、圆角透明、中心不透明、边缘像素含 0<α<255、图标透明/不透明/AA 三态；总计 75 项全过。
- `ui_smoke.py` 全场景重跑 `ALL OK`；截图更新至 `research/assets/liquid-glass-ui/`（含 `settings_light_cost.png`、`settings_dark_general.png` 等）。
- 性能实测：`PillButton` 单次重绘平均 0.33 ms（缓存命中）；6 个面板强制重绘合计 7.0 ms；浮窗构建 113 ms、设置窗构建 284 ms。
- 实机生效需重启后台进程（当前用户进程仍打开着设置窗口，未强行结束）。
