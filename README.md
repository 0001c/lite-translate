# LiteTranslate 轻译

超轻量级 Windows 后台常驻划词 / 截图翻译工具（基于 Python 3.12 标准库 + 原生 Win32 API），零重型框架依赖，待机 CPU 占用约 **0%**、内存极简。

## 界面预览

### 单词词典模式与独立例句区（支持单句朗读）

| 亮色模式 | 暗色模式 |
| :---: | :---: |
| ![单词模式-亮色](research/assets/liquid-glass-ui/popup_light_word.png) | ![单词模式-暗色](research/assets/liquid-glass-ui/popup_dark_word.png) |

### 句段翻译与缓存命中

| 暗色模式 | 亮色模式 |
| :---: | :---: |
| ![句段翻译-暗色](research/assets/liquid-glass-ui/popup_dark_result.png) | ![句段翻译-亮色](research/assets/liquid-glass-ui/popup_light_result.png) |

### 快速输入与设置面板

| 快速输入栏 (`Alt + I`) | AI 翻译配置与方案管理 |
| :---: | :---: |
| ![快速输入](research/assets/liquid-glass-ui/quick_input_dark.png) | ![AI 翻译配置](research/assets/liquid-glass-ui/settings_dark_ai.png) |

| 常规与快捷键设置 | 朗读 (TTS) 与截图 OCR |
| :---: | :---: |
| ![常规设置](research/assets/liquid-glass-ui/settings_light_general.png) | ![朗读与OCR](research/assets/liquid-glass-ui/settings_light_tts.png) |

## 核心特性

- **极简资源占用**：系统托盘、全局快捷键、双击 `Ctrl+C` 监听均采用纯 `ctypes` Win32 事件驱动（零轮询），截图模块按需懒加载，关闭窗口自动回收工作集内存。
- **多种快捷指令触发**：
  - `Alt + Q`：抓取当前选中文本并浮窗翻译；若未选中任何文本，自动弹出快速输入 / 剪贴板翻译栏。
  - 快速双击 `Ctrl + C`：免记额外快捷键，连续复制两次直接浮窗翻译。
  - `Alt + S`：拖拽框选屏幕任意区域进行 **截图取词 OCR** 并自动翻译（默认调用 Windows 10/11 原生离线 OCR，零常驻内存；也支持切换为 AI 视觉多模态 OCR）。
  - `Alt + I`（或左键点击托盘图标）：呼出快速输入框，支持手动输入或一键翻译剪贴板。
- **免费引擎 + 自定义 AI 翻译**：
  - 默认使用 **微软 Bing 免费翻译**（国内直连），内置 **Google 免费**、**MyMemory 免费** 自动故障回退与手动切换。
  - 支持任意 **OpenAI 兼容 AI 接口**，内置 **16 家服务商预设**（DeepSeek、OpenAI、通义千问、火山方舟/豆包、智谱 GLM、Moonshot/Kimi、MiniMax、百度千帆、腾讯混元、零一万物、硅基流动、Groq、OpenRouter、Gemini、Ollama、LM Studio），选中预设后自动填好接口地址、推荐模型与参考单价，通常只需粘贴 API Key 即可使用；支持 **SSE 流式输出**与自定义系统提示词。
  - 支持将当前 API 配置（服务商、Base URL、API Key、模型、计费单价）**保存为命名方案**，在「AI 翻译配置 → 配置方案」下拉框中一键切换；切换服务商时会自动复用该服务商已保存的 Key。
- **原文直接编辑与即时重译**：
  - 浮窗内的原文区支持直接点击编辑（或点击 `✎ 编辑` 按钮），方便修正 OCR 识别误差或修改查询词；支持 `Enter` / `Ctrl+Enter` 即时重译、`Shift+Enter` 换行、`Ctrl+A` 全选、`Ctrl+Z` 撤销及右键菜单，切换引擎/目标语言或点击朗读/复制均自动同步最新原文。
- **单词词典模式与独立例句区**：
  - 底层自动识别单词/词语查询，结构化解析词性与双语例句，在译文卡片下方展示独立的液态玻璃**例句卡片**（支持长列表滚轮浏览与历史缓存自动升级）。
  - **译文朗读**仅朗读译文词语本身（自动剥离词性与例句），每条例句的原句与译文均配有独立单句朗读按钮。
- **原文 & 译文朗读（TTS）**：
  - 默认使用 **Windows 原生 OneCore 离线语音**（零流量），可随时切换为 **在线自然语音（有道 / Google / 小米 MiMo-V2.5-TTS）**，支持预置中英精品音色与 `voicedesign` 自定义音色提示词。
  - 内置本地音频缓存、单词发音后台预加载（并发去重）、长文本首段短切 + 流水线并行合成、HTTPS Keep-Alive 连接复用与三态反馈（合成中 / 朗读中 / 空闲），大幅降低朗读等待延迟。
- **双层本地缓存 & AI 费用统计**：
  - 内存热 LRU + SQLite WAL 持久化磁盘缓存，相同文本 + 引擎 + 模型 + 提示词毫秒级直接命中（浮窗显示 `⚡ 缓存命中` 徽标），可随时点 `↻` 强制刷新。
  - 完整记录每次 AI 翻译 / AI 视觉 OCR 的精确 Token 消耗（SSE 流式自动开启 `stream_options.include_usage`，不支持的接口自动降级并本地估算），支持自定义各模型输入/输出单价（CNY/USD）。
  - 设置面板内置 **AI 费用统计**（今日/本月/累计费用、缓存累计节省金额、按模型/按日期/调用明细视图与 CSV 导出）与 **缓存管理**。

## 快速启动

1. 双击 [`start.bat`](start.bat) 即可无黑框静默启动到右下角系统托盘。
2. 如需开机自启动，可在**系统托盘右键菜单 → 开机自动启动**或**设置 → 常规与快捷键**中勾选开启，也可双击 [`toggle_startup.bat`](toggle_startup.bat) 快速切换。
3. 右键系统托盘图标 → **设置与缓存管理...** 可配置 AI API Key、自定义快捷键、朗读语音与查看缓存节省统计。

## 默认快捷键一览

| 快捷键 | 功能 |
| :--- | :--- |
| `Alt + Q` | 划词翻译（无选中时弹出快速输入框） |
| 双击 `Ctrl + C` | 复制两次快速浮窗翻译 |
| `Alt + S` | 截图框选 OCR 识别并翻译 |
| `Alt + I` | 快速输入 / 剪贴板翻译 |
| `ESC` | 关闭当前浮窗或取消截图 |

## 目录结构

- `run.pyw` / `start.bat`：静默后台启动入口
- `config.json`：首次启动自动生成的用户配置文件
- `data/cache.db`：SQLite 翻译缓存与节省统计数据库
- `data/tts_cache/`：朗读语音本地缓存目录
- `lite_translate/`：核心源码目录
