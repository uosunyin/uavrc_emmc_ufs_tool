/**
 * UAVRC WebView Select — replace native <select> popups inside Qt WebEngine.
 *
 * Why: Qt WebEngine renders HTML <select> as a native OS popup; on Windows
 * (esp. non-integer DPI / detached windows) the popup can grow/misalign.
 * This builds an in-page dropdown while keeping the original <select> for API:
 *   select.innerHTML = "<option...>"
 *   select.value / select.value = "..."
 *   select.addEventListener("change", ...)
 *
 * Auto-enhances:
 *   #hostBridgeBinSelect, #hostBridgeFileSelect,
 *   .host-bridge-card select.text-input, select.uavrc-webview-select
 *
 * Usage (page):
 *   <script src=".../uavrc_webview_select.js"></script>
 * Host may also inject this file after load (same as host SDK override).
 */
(function (root) {
  "use strict";

  if (root.__uavrcWebviewSelectPatched) {
    if (root.UavrcWebviewSelect && typeof root.UavrcWebviewSelect.scan === "function") {
      root.UavrcWebviewSelect.scan();
    }
    return;
  }
  root.__uavrcWebviewSelectPatched = 1;

  var SELECTOR =
    "select#hostBridgeBinSelect, select#hostBridgeFileSelect, " +
    ".host-bridge-card select.text-input, select.uavrc-webview-select";

  var STYLE_ID = "uavrc-webview-select-style";
  var OPEN_CLASS = "is-open";

  function ensureStyle() {
    if (document.getElementById(STYLE_ID)) return;
    var css =
      "select.uavrc-native-select-hidden{" +
      "position:absolute!important;width:1px!important;height:1px!important;" +
      "padding:0!important;margin:0!important;opacity:0!important;" +
      "pointer-events:none!important;border:0!important;overflow:hidden!important;" +
      "clip:rect(0 0 0 0)!important;}" +
      ".uavrc-combo{position:relative;width:100%;max-width:100%;min-width:0;box-sizing:border-box;}" +
      ".uavrc-combo-btn{display:flex;align-items:center;justify-content:space-between;gap:8px;" +
      "width:100%;max-width:100%;min-width:0;box-sizing:border-box;text-align:left;" +
      "padding:8px 12px;border:1px solid #e5e7eb;border-radius:8px;background:#fff;" +
      "color:#111827;font:inherit;line-height:1.4;cursor:pointer;}" +
      ".uavrc-combo-btn:hover{border-color:#cbd5e1;background:#f9fafb;}" +
      ".uavrc-combo-btn:focus{outline:2px solid rgba(37,99,235,.35);outline-offset:1px;}" +
      ".uavrc-combo-btn[disabled]{opacity:.55;cursor:not-allowed;}" +
      ".uavrc-combo-label{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;}" +
      ".uavrc-combo-caret{flex:0 0 auto;color:#6b7280;font-size:12px;}" +
      ".uavrc-combo-list{display:none;position:absolute;left:0;right:0;z-index:10050;" +
      "max-height:min(280px,45vh);overflow:auto;margin:0;padding:6px;" +
      "list-style:none;background:#fff;border:1px solid #e5e7eb;border-radius:10px;" +
      "box-shadow:0 10px 28px rgba(15,23,42,.14);}" +
      ".uavrc-combo.is-open .uavrc-combo-list{display:block;}" +
      ".uavrc-combo-list[data-placement='above']{top:auto;bottom:calc(100% + 4px);}" +
      ".uavrc-combo-list[data-placement='below']{top:calc(100% + 4px);bottom:auto;}" +
      ".uavrc-combo-option{display:block;width:100%;box-sizing:border-box;border:0;" +
      "background:transparent;text-align:left;padding:8px 10px;border-radius:8px;" +
      "color:#111827;font:inherit;line-height:1.35;cursor:pointer;word-break:break-all;}" +
      ".uavrc-combo-option:hover,.uavrc-combo-option:focus{background:#eff6ff;color:#1d4ed8;outline:none;}" +
      ".uavrc-combo-option.is-selected{background:#dbeafe;color:#1e40af;font-weight:600;}";
    var style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = css;
    (document.head || document.documentElement).appendChild(style);
  }

  function optionLabel(opt) {
    if (!opt) return "";
    var t = (opt.textContent || opt.label || opt.value || "").replace(/\s+/g, " ").trim();
    return t || String(opt.value || "");
  }

  function closeAll(exceptWrap) {
    var nodes = document.querySelectorAll(".uavrc-combo." + OPEN_CLASS);
    for (var i = 0; i < nodes.length; i++) {
      if (exceptWrap && nodes[i] === exceptWrap) continue;
      nodes[i].classList.remove(OPEN_CLASS);
    }
  }

  function enhance(select) {
    if (!select || select.nodeName !== "SELECT" || select.__uavrcEnhanced) return;
    select.__uavrcEnhanced = true;
    ensureStyle();

    select.classList.add("uavrc-native-select-hidden");
    select.setAttribute("aria-hidden", "true");
    select.tabIndex = -1;

    var wrap = document.createElement("div");
    wrap.className = "uavrc-combo";
    wrap.setAttribute("data-uavrc-combo-for", select.id || "");

    var btn = document.createElement("button");
    btn.type = "button";
    btn.className = "uavrc-combo-btn";
    btn.setAttribute("aria-haspopup", "listbox");
    btn.setAttribute("aria-expanded", "false");

    var label = document.createElement("span");
    label.className = "uavrc-combo-label";
    var caret = document.createElement("span");
    caret.className = "uavrc-combo-caret";
    caret.textContent = "▾";
    btn.appendChild(label);
    btn.appendChild(caret);

    var list = document.createElement("div");
    list.className = "uavrc-combo-list";
    list.setAttribute("role", "listbox");
    list.setAttribute("data-placement", "below");

    wrap.appendChild(btn);
    wrap.appendChild(list);

    var parent = select.parentNode;
    if (!parent) return;
    parent.insertBefore(wrap, select.nextSibling);

    var valueDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value");

    function selectedOption() {
      var i = select.selectedIndex;
      if (i < 0 || i >= select.options.length) return null;
      return select.options[i];
    }

    function syncLabel() {
      var opt = selectedOption();
      var text = optionLabel(opt);
      if (!text) {
        text = select.options.length ? "请选择…" : "（无选项）";
      }
      label.textContent = text;
      label.title = text;
      btn.disabled = !!select.disabled;
    }

    function rebuildList() {
      list.innerHTML = "";
      for (var i = 0; i < select.options.length; i++) {
        (function (idx) {
          var opt = select.options[idx];
          var item = document.createElement("button");
          item.type = "button";
          item.className = "uavrc-combo-option";
          if (idx === select.selectedIndex) item.classList.add("is-selected");
          item.setAttribute("role", "option");
          item.dataset.value = opt.value;
          item.textContent = optionLabel(opt);
          item.title = item.textContent;
          item.addEventListener("click", function (ev) {
            ev.preventDefault();
            ev.stopPropagation();
            if (valueDesc && valueDesc.set) {
              valueDesc.set.call(select, opt.value);
            } else {
              select.value = opt.value;
            }
            syncLabel();
            rebuildList();
            closeCombo();
            try {
              select.dispatchEvent(new Event("change", { bubbles: true }));
            } catch (e) {
              var evt = document.createEvent("HTMLEvents");
              evt.initEvent("change", true, false);
              select.dispatchEvent(evt);
            }
          });
          list.appendChild(item);
        })(i);
      }
      syncLabel();
    }

    function placeList() {
      var rect = wrap.getBoundingClientRect();
      var spaceBelow = window.innerHeight - rect.bottom;
      var spaceAbove = rect.top;
      var need = Math.min(280, Math.floor(window.innerHeight * 0.45));
      if (spaceBelow < need && spaceAbove > spaceBelow) {
        list.setAttribute("data-placement", "above");
      } else {
        list.setAttribute("data-placement", "below");
      }
    }

    function openCombo() {
      if (select.disabled) return;
      closeAll(wrap);
      placeList();
      wrap.classList.add(OPEN_CLASS);
      btn.setAttribute("aria-expanded", "true");
    }

    function closeCombo() {
      wrap.classList.remove(OPEN_CLASS);
      btn.setAttribute("aria-expanded", "false");
    }

    function toggleCombo(ev) {
      if (ev) {
        ev.preventDefault();
        ev.stopPropagation();
      }
      if (wrap.classList.contains(OPEN_CLASS)) closeCombo();
      else openCombo();
    }

    btn.addEventListener("click", toggleCombo);

    if (valueDesc && valueDesc.get && valueDesc.set) {
      Object.defineProperty(select, "value", {
        configurable: true,
        enumerable: true,
        get: function () {
          return valueDesc.get.call(this);
        },
        set: function (v) {
          valueDesc.set.call(this, v);
          syncLabel();
          rebuildList();
        },
      });
    }

    var mo = new MutationObserver(function () {
      rebuildList();
    });
    mo.observe(select, { childList: true, subtree: true, characterData: true, attributes: true });

    select.addEventListener("change", function () {
      syncLabel();
      rebuildList();
    });

    rebuildList();
    select.__uavrcCombo = { wrap: wrap, rebuild: rebuildList, sync: syncLabel, close: closeCombo };
  }

  function scan(rootEl) {
    ensureStyle();
    var scope = rootEl && rootEl.querySelectorAll ? rootEl : document;
    var nodes = scope.querySelectorAll(SELECTOR);
    for (var i = 0; i < nodes.length; i++) enhance(nodes[i]);
  }

  function onDocClick(ev) {
    var t = ev.target;
    if (t && t.closest && t.closest(".uavrc-combo")) return;
    closeAll(null);
  }

  function onKey(ev) {
    if (ev.key === "Escape") closeAll(null);
  }

  document.addEventListener("click", onDocClick, true);
  document.addEventListener("keydown", onKey, true);

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () {
      scan();
    });
  } else {
    scan();
  }

  var bodyMo = null;
  function watchBody() {
    if (bodyMo || !document.body) return;
    bodyMo = new MutationObserver(function () {
      scan();
    });
    bodyMo.observe(document.body, { childList: true, subtree: true });
  }
  if (document.body) watchBody();
  else document.addEventListener("DOMContentLoaded", watchBody);

  // core.js 常在登录后动态插入，延迟再扫几次
  var retries = 0;
  var timer = root.setInterval(function () {
    scan();
    retries += 1;
    if (retries >= 40) root.clearInterval(timer);
  }, 500);

  root.UavrcWebviewSelect = {
    scan: scan,
    enhance: enhance,
    selector: SELECTOR,
  };
})(typeof window !== "undefined" ? window : globalThis);
