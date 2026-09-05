# WebView 内自定义下拉（替代原生 `<select>`）

## 背景

Qt WebEngine 对 HTML `<select>` 使用**原生 OS 弹出层**（不是页面内浮层）。在 Windows 非整数 DPI、独立窗口等场景下，弹出层可能异常变宽/变高并越过窗口边界。  
CameraSN staging 的「当前目录下的 .bin」即 `#hostBridgeBinSelect`（另有 `#hostBridgeFileSelect`）。

## 方案

仓库提供页内自定义下拉 polyfill：

**[`app/web_platform/static/uavrc_webview_select.js`](../app/web_platform/static/uavrc_webview_select.js)**

特点：

- **保留原 `<select>` 节点**，兼容现有 `core.js`：
  - `select.innerHTML = '<option…>'`
  - `select.value` / `select.value = ''`
  - `select.addEventListener('change', …)`
- 视觉层为页内 `position:absolute` 列表（`max-height` + 滚动），不走 Qt 原生 popup
- 自动增强：`#hostBridgeBinSelect`、`#hostBridgeFileSelect`、`.host-bridge-card select.text-input`、`select.uavrc-webview-select`

## 网页侧接入（推荐同步到 nuodot）

在 `uavrc_host_sdk.js` 之后增加：

```html
<script src="web_platform/static/uavrc_webview_select.js?v=…"></script>
```

HTML 可继续使用：

```html
<select id="hostBridgeBinSelect" class="text-input">
  <option value="">请先刷新当前目录…</option>
</select>
```

无需改 `core.js` 写 option 的逻辑。

手动触发扫描（动态插入 select 后）：

```js
if (window.UavrcWebviewSelect) UavrcWebviewSelect.scan();
```

## 桌面宿主

`AppManagementWidget` 会在页面 `Deferred` 注入，并在 `loadFinished` 再注入一次本文件（与 SDK 覆盖同一路径），因此即便站点尚未上传，内嵌 WebView 也可先缓解该问题。

## 验收

1. 打开桥接模式 → 刷新目录 → 打开「当前目录下的 .bin」  
2. 下拉应出现在选择框正下方（或上方），宽度与输入框一致，高度可滚动，**不冲出独立窗口**  
3. 选中后路径提示与「加载所选 .bin」仍正常  

## 相关

- 桥接契约：[`WEB_HOST_BRIDGE_SDK.md`](WEB_HOST_BRIDGE_SDK.md)  
- 应用管理说明：[`app/web_platform/README.md`](../app/web_platform/README.md)
