# 桌面客户端 UI 设计规范（DESKTOP_UI_SPEC）

> 真源：本文件。实现以 [`app/ui/theme.py`](../app/ui/theme.py) 常量与 [`app/ui/app.qss`](../app/ui/app.qss) 为准。  
> 适用：桌面 PySide6 客户端后续改版（含应用商店广场）。Web / dash 另循各自体系。  
> 主色保持 **`#2563EB`**；禁止紫渐变、多层重阴影、默认 Inter 以外的营销风字体堆叠。

## 1. 设计原则

- **轻色极简**：浅灰画布 + 白卡片 + 细边框；信息靠字重与灰度分层，不靠装饰。
- **一屏一主操作**：详情区底部或卡片右上放主 CTA；次要操作用描边/Ghost。
- **选中可读**：列表/分段卡用浅灰铺底或细深边，不用高饱和色块铺满。
- **与历史参考一致**：侧栏图标导航、pill/圆角搜索、主副标题叠放、描边 pill 按钮、分区大留白。

## 2. 色彩（`Colors`）

| Token | 值 | 用途 |
|-------|-----|------|
| `canvas` | `#F5F6F8` | 主窗口 / 对话框底 |
| `card` | `#FFFFFF` | 卡片、面板 |
| `sidebar` | `#ECEEF2` | 侧栏轨 |
| `text` | `#111827` | 主文案、页标题 |
| `text_muted` | `#6B7280` | 次文案、placeholder、说明 |
| `border` | `#E5E7EB` | 默认边框、分隔 |
| `border_strong` | `#111827` | 选中分段卡描边、强调 |
| `primary` / `primary_hover` | `#2563EB` / `#1D4ED8` | 主按钮、链接强调 |
| `success` / `success_bg` | `#16A34A` / `#EAF8F1` | 成功状态、绿点 |
| `danger` / `danger_bg` | `#DC2626` / `#FDEEEE` | 危险描边按钮、错误 |
| `nav_hover` / `nav_selected` | `#E4E7EC` / `#FFFFFF` | 导航悬停 / 选中 |

禁止：紫色系主色、霓虹 glow、深色模式作为默认。

## 3. 圆角与间距

| Token | 值 |
|-------|-----|
| `Radii.sm` | 8px（小控件、Tab） |
| `Radii.md` | 10px（输入框、按钮默认） |
| `Radii.lg` | 12px（卡片） |
| `Radii.pill` | 14–16px（Ghost pill 按钮） |
| `Spaces.xs/sm/md/lg` | 4 / 8 / 16 / 24 |

## 4. 字体层次

| 层级 | 约定 |
|------|------|
| 页标题 | 18–20px，`font-weight: 700`，`#111827` |
| 区块标题 | 14–15px，`600–700` |
| 正文 | 13px，`400`，行高 relaxed |
| 次文案 | 12px，`#6B7280` |
| 价格 / 指标数字 | 13–14px，可 `600`；划线价 muted + line-through |

跨平台字体栈由 `platform_paths.ui_font_stack()` / `mono_font_stack()` 注入（macOS：`-apple-system` / PingFang / Menlo）。Mac 上「仅 Windows」禁用态菜单与管理员授权（裸盘）文案见 [`MAC_CLIENT.md`](MAC_CLIENT.md)。

## 5. 按钮

| 类型 | 样式 | 场景 |
|------|------|------|
| Primary | `primaryBtn` 实心 `#2563EB`，白字，圆角 10，hover `#1D4ED8` | 购买、安装、续费、保存 |
| Ghost / Outline | `ghostBtn` 白底 + `#E5E7EB` 边，深字；hover 浅灰底 | 退出外次要、详情、关闭 |
| Danger | `dangerBtn` 白底 + 浅红边 + 红字 | 退出登录、卸载 |
| Disabled | 灰底/灰字 | — |

高度建议约 **28–32px**（`padding: 6–8px` 垂直，**不要**再叠 `min-height: 32`，否则会明显高于登录框）。侧栏工具条用更紧凑的 `#appsRailPrimary` / `#appsRailGhost`（`padding: 6px 10–12px`）。
带文字的操作行必须用 `QPushButton`（`primaryBtn` / `ghostBtn`），字号固定 **13px**。`QToolButton` 仅用于图标导航；macOS Aqua 会按 size-hint 切 small 字号，两字按钮会比四字/六字明显更小。
主区 `QFormLayout`（如全盘读写）须显式 `AllNonFixedFieldsGrow` + `AlignLeft|AlignTop`：macOS Aqua 默认居中且字段不拉伸，表单会缩成右上角一小块。

## 6. 搜索框

- 圆角 10–16（近 pill 可接受）、白底、`1px #E5E7EB`。
- 左侧放大镜图标（muted）；placeholder `#6B7280`。
- 高度约 36px，与列表行视觉对齐。
- 商店：`QLineEdit#storePlazaSearch`。

## 7. 列表与卡片

**列表行**：左图标/旗标 → 主标题粗 + 副标题 muted 竖叠；选中行背景 `#F3F4F6` 或 `#ECEEF2` 铺满；右侧可放徽章/操作。

**广场卡片**（`QFrame#storeAppCard`）：

- 广场页壳 `#storePlazaPage` 画布 `#F5F6F8`（整体列表背景），卡片本身白底。
- 白底、`1px #E5E7EB`、圆角 12；hover 仅微调边框，不改卡片内按钮风格（`primaryBtn` / `ghostBtn` 常规色）。
- 结构：图标 + 标题；简介；「免费|收费」· 类型 · 安装次数（收费可加付费人数）。
- 已安装：点卡片空白或「打开」→ **仅当目标不是侧栏当前选中应用时** 切回浏览器；点当前已选中应用则留在商店。
- 分类 Tab 选中：黑字 + `#111827` 描边；未选中灰字 + 浅边。

**热门行**（`QFrame#appsHotRow`）：

- 侧栏白底上：行背景 `#F3F4F6`（灰底卡片），圆角 12；hover `#ECEEF2`。
- 结构与原先一致：图标 + 标题/安装次数 + 「安装」主按钮。

**分段 / 模式卡**：选中 = 细 `#111827` 边 + 浅灰填；未选中 = 无边或极浅边。

## 8. 启动页（Splash）

冷启动先于主窗口展示（`app/ui/splash.py` + `boot.py`），约 **420×280** 无边框居中卡：

| 要素 | 约定 |
|------|------|
| 卡片 | 白底 `#FFFFFF`、`1px #E5E7EB`、圆角 12；画布感对齐 `Colors.canvas` |
| 品牌 | 左上 logo + 「UAVRC」主色字 + 产品名 + `v{APP_VERSION}` |
| 动画 | 主色描边旋转环（勿紫渐变 / glow） |
| 进度 | `QProgressBar` 主色 chunk + 一行 muted 状态文案（中文默认） |

准备完成且最短约 0.9s 后再 `show` 主窗口并关闭 Splash。禁止启动页用紫渐变或营销风大图盖住品牌区。

## 9. 任务区操作日志（`#taskLogView`）

主窗口底部 `#taskFooter` 内的只读操作日志为**深色控制台**风格（与浅色画布其它输入框区分）：

| 项 | 约定 |
|----|------|
| 控件 | `QTextEdit#taskLogView`；标签 `QLabel#taskLogLabel` |
| 背景 / 边框 | `#111827` / `#374151`，圆角 10px |
| 默认字色 | `#E5E7EB`；时间戳 `#9CA3AF` |
| 语义色 | 错误 `#F87171`；成功 `#4ADE80`；警告 `#FBBF24`；进行中 `#60A5FA` |
| 字体 | Consolas / Cascadia Mono 等宽，约 12px |
| 滚动 | `append_log` 后**强制滚到底**，视口始终显示最新一行 |

样式落点：`app/ui/app.qss`；着色与滚底：`MainWindow.append_log`。

## 10. 交互逻辑

- 侧栏图标切换主内容区；当前项浅灰胶囊底高亮（`#F3F4F6`），勿用高饱和铺满。
- **应用管理**：左侧栏「切换应用」点选 → 主区显示浏览器；主区为 `QStackedWidget`（浏览器 | 商店广场）。
- 商店详情：广场内模态对话框（描述 + 套餐 + 安装/购买），不嵌第三列。
- 状态：绿点 + 短文案；主 CTA 位置固定。
- **工具对话框**（如 EMMC U3 PLUS）：耗时探测/预检须后台执行；UI 仅更新进度与状态，保持可拖动关闭。主 CTA「开始升级（厂商工具）」在拓展包就绪后即可用，勿用检测/预检结果禁用该按钮（自研路径可另设门控）。

## 11. 商店与侧栏映射

| UI | 规范落点 |
|----|----------|
| 侧栏整体 | `#appsSideRail`：上「切换应用」`#appsNavList`，下「热门」`#appsHotList` / `#appsHotRow` |
| 热门 | Top6 排除已装；`#appsHotRow` **灰底** `#F3F4F6`；行内「安装」；「更多」进广场 |
| 商店入口 | 侧栏「应用商店」/「更多」→ 主区 stack 广场页 |
| 分类 | 广场顶栏 Tab；选中黑边黑字 `#111827` |
| 搜索 | `#storePlazaSearch` + `addAction(LeadingPosition)` SVG（垂直居中） |
| 应用卡 | 白卡；已装「打开」仅切换**其他**应用时回浏览器 |
| 详情 | 模态：描述 + 套餐（收费）+ 安装/打开/购买 |
| 返回 | 广场「返回浏览器」→ stack 浏览器页 |

## 12. 实现约束

1. 新界面优先 `objectName` + `app.qss`，少写散落内联 stylesheet。
2. 与参考图冲突时，以本规范 + `theme.py` 为准（主色蓝）。
3. 后续页面改版先对照本表再开工；变更规范时同步改 `theme.py` / `app.qss` 与本文件。
