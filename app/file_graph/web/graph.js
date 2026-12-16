/* global vis, QWebChannel */
(function () {
  "use strict";

  var bridge = null;
  var network = null;
  var nodesDS = null;
  var edgesDS = null;
  var state = {
    entities: [],
    allEntities: [],
    files: [],
    links: [],
    orphanFiles: [],
    centerId: null,
    selected: null,
    showOrphans: false,
    pendingLinkFileId: null,
    cloudByFp: {},
    cloudByPath: {},
    cloudLoggedIn: false,
    cloudQuota: null,
  };

  var TYPE_LABELS = {
    drone: "无人机",
    phone_board: "手机主板",
    robot_board: "机器人主板",
    pc: "电脑设备",
    storage: "存储盘",
    other: "其他",
  };

  var REL_LABELS = {
    belongs_to: "属于",
    copy_of: "副本",
    backup_of: "备份自",
    extracted_from: "提取自",
    modified_from: "修改自",
  };

  var REL_COLORS = {
    belongs_to: "#2563EB",
    copy_of: "#6B7280",
    backup_of: "#D97706",
    extracted_from: "#16A34A",
    modified_from: "#7C3AED",
  };

  // File-file edges keep the same palette but fan off the belongs_to curve so
  // copy/backup/extract remain readable when two files share an entity.
  var REL_EDGE_SMOOTH = {
    copy_of: { enabled: true, type: "curvedCW", roundness: 0.4 },
    backup_of: { enabled: true, type: "curvedCCW", roundness: 0.45 },
    extracted_from: { enabled: true, type: "curvedCW", roundness: 0.28 },
    modified_from: { enabled: true, type: "curvedCCW", roundness: 0.32 },
  };

  function $(id) {
    return document.getElementById(id);
  }

  function setStatus(text) {
    $("statusText").textContent = text || "";
  }

  function call(method) {
    var args = Array.prototype.slice.call(arguments, 1);
    return new Promise(function (resolve, reject) {
      if (!bridge || typeof bridge[method] !== "function") {
        reject(new Error("bridge_unavailable"));
        return;
      }
      try {
        var ret = bridge[method].apply(bridge, args.concat([function (result) {
          resolve(result);
        }]));
        // Some bindings return sync string
        if (typeof ret === "string") {
          resolve(ret);
        }
      } catch (e) {
        reject(e);
      }
    });
  }

  function parse(jsonStr) {
    try {
      return typeof jsonStr === "string" ? JSON.parse(jsonStr) : jsonStr;
    } catch (e) {
      return { ok: false, error: "bad_json" };
    }
  }

  function cloudAction(action, payload) {
    return call("cloudAction", action, JSON.stringify(payload || {})).then(function (raw) {
      var r = parse(raw);
      if (!r.ok) {
        setStatus(r.error || "云同步失败");
        return r;
      }
      var data = r.data || {};
      if (data.cancelled) {
        setStatus("已取消");
        return r;
      }
      if (data.error) {
        setStatus((data.error || "") + ": " + (data.message || "云同步失败"));
        return r;
      }
      return r;
    });
  }

  function cloudUploadEntity(entityId) {
    setStatus("正在同步到云端…");
    return cloudAction("upload_entity", { entity_id: entityId }).then(function (r) {
      if (!r || !r.ok) return;
      var d = r.data || {};
      if (d.cancelled || d.error) return;
      var errN = (d.errors && d.errors.length) || 0;
      setStatus(
        "上传完成：" +
          (d.uploaded || 0) +
          "/" +
          (d.total || 0) +
          (d.instant ? "（秒传 " + d.instant + "）" : "") +
          (errN ? "，失败 " + errN : "")
      );
      reloadAll();
    });
  }

  function cloudUploadFiles(fileIds, entityId) {
    setStatus("正在上传文件…");
    return cloudAction("upload_files", {
      file_ids: fileIds || [],
      entity_id: entityId || "",
    }).then(function (r) {
      if (!r || !r.ok) return;
      var d = r.data || {};
      if (d.cancelled || d.error) return;
      setStatus("上传完成：" + (d.uploaded || 0) + "/" + (d.total || 0));
      reloadAll();
    });
  }

  // ------------------------------------------------------------------
  // 分享：给好友 / 生成公开链接
  // ------------------------------------------------------------------

  function shareAction(action, payload) {
    return call("shareAction", action, JSON.stringify(payload || {})).then(function (raw) {
      var r = parse(raw);
      if (!r || !r.ok) {
        return { error: (r && r.error) || "share_unavailable" };
      }
      return r.data || {};
    });
  }

  var shareCtx = { kind: "", id: "", title: "" };
  // 最近一次分享成功的好友：「查看分享记录」要跳到他的会话。
  var lastSharedPeerId = "";

  function openShareFriend(kind, id, title) {
    shareCtx = { kind: kind, id: id, title: title };
    lastSharedPeerId = "";
    $("shareFriendMsg").value = "";
    $("shareFriendErr").style.display = "none";
    // 每次打开都回到「可发送」状态，别把上次的完成态带过来。
    $("shareFriendMsg").closest(".field").style.display = "";
    $("shareFriendList").style.display = "";
    $("shareFriendDone").style.display = "none";
    $("btnShareFriendOk").closest(".actions").style.display = "";
    $("btnShareFriendOk").disabled = false;
    $("shareFriendSub").textContent = "对象：" + (title || id);
    var list = $("shareFriendList");
    list.innerHTML = '<div class="hint">正在加载好友…</div>';
    $("shareFriendModal").classList.add("show");
    shareAction("friends").then(function (d) {
      var friends = (d && d.friends) || [];
      if (!friends.length) {
        list.innerHTML =
          '<div class="hint">还没有可分享的好友，请先在「好友」页添加。</div>';
        return;
      }
      list.innerHTML = "";
      friends.forEach(function (f) {
        var row = document.createElement("label");
        row.className = "share-target";
        var name = f.remark || f.display_name || f.peer_email || f.peer_id || "?";
        // 第二行只在邮箱与主名不同时才画：以前 name 已经取了邮箱，
        // 又把邮箱渲染一遍，就成了 alliance@uavrc.cnalliance@uavrc.cn。
        var emailLine =
          f.peer_email && f.peer_email !== name
            ? '<span class="em">' + escapeHtml(f.peer_email) + "</span>"
            : "";
        row.innerHTML =
          '<input type="radio" name="sharePeer" value="' +
          escapeHtml(f.peer_id || "") +
          '"/>' +
          '<span class="av">' +
          escapeHtml((name || "?").slice(0, 1).toUpperCase()) +
          "</span>" +
          '<span class="info"><span class="nm">' +
          escapeHtml(name) +
          "</span>" +
          emailLine +
          "</span>";
        list.appendChild(row);
      });
    });
  }

  function openShareLink(kind, id, title) {
    shareCtx = { kind: kind, id: id, title: title };
    $("shareLinkSub").textContent = "对象：" + (title || id);
    $("shareLinkPassword").value = "";
    $("shareLinkMax").value = "";
    $("shareLinkResult").style.display = "none";
    $("shareLinkErr").style.display = "none";
    $("btnShareLinkCopy").style.display = "none";
    $("btnShareLinkOpen").style.display = "none";
    $("btnShareLinkOk").style.display = "";
    setShareExpire("24");
    $("shareLinkModal").classList.add("show");
  }

  function setShareExpire(hours) {
    var box = $("shareLinkExpire");
    box.setAttribute("data-value", String(hours));
    var btns = box.querySelectorAll("button");
    for (var i = 0; i < btns.length; i += 1) {
      btns[i].className =
        String(btns[i].getAttribute("data-value")) === String(hours) ? "active" : "";
    }
  }

  function lastShareUrl() {
    return $("shareLinkUrl").textContent || "";
  }

  function bindShareModals() {
    var expire = $("shareLinkExpire");
    if (expire) {
      var ebtns = expire.querySelectorAll("button");
      for (var i = 0; i < ebtns.length; i += 1) {
        ebtns[i].onclick = function () {
          setShareExpire(this.getAttribute("data-value"));
        };
      }
    }

    var cancelF = $("btnShareFriendCancel");
    if (cancelF) {
      cancelF.onclick = function () {
        $("shareFriendModal").classList.remove("show");
      };
    }
    // 分享成功后：留在弹窗里，给「关闭」与「查看分享记录」两个方向。
    // 直接关掉的话，用户想回看这次发给谁了还得自己翻会话，很容易找不到。
    var doneClose = $("btnShareFriendDoneClose");
    if (doneClose) {
      doneClose.onclick = function () {
        $("shareFriendModal").classList.remove("show");
      };
    }
    var doneChat = $("btnShareFriendDoneChat");
    if (doneChat) {
      doneChat.onclick = function () {
        if (!lastSharedPeerId) {
          return;
        }
        // 先发跳转再关弹窗：桥接返回非空字符串表示失败（未登录 / 好友页没就绪），
        // 此时把原因留在弹窗里，而不是关掉窗口让用户以为跳过去了。
        call("openChatWithPeer", lastSharedPeerId)
          .then(function (err) {
            if (err) {
              var errBox = $("shareFriendErr");
              errBox.textContent = String(err);
              errBox.style.display = "";
              return;
            }
            $("shareFriendModal").classList.remove("show");
          })
          .catch(function () {
            $("shareFriendModal").classList.remove("show");
          });
      };
    }
    var okF = $("btnShareFriendOk");
    if (okF) {
      okF.onclick = function () {
        var picked = document.querySelector('input[name="sharePeer"]:checked');
        var errBox = $("shareFriendErr");
        if (!picked) {
          errBox.textContent = "请选择一位好友";
          errBox.style.display = "";
          return;
        }
        errBox.style.display = "none";
        okF.disabled = true;
        setStatus("正在分享…");
        shareAction("send", {
          kind: shareCtx.kind,
          id: shareCtx.id,
          peer_id: picked.value,
          message: $("shareFriendMsg").value || "",
        }).then(function (d) {
          okF.disabled = false;
          if (d && d.error) {
            errBox.textContent = d.error;
            errBox.style.display = "";
            return;
          }
          lastSharedPeerId = picked.value;
          setStatus("已分享给好友");
          // 发送区收起，换成「关闭 / 查看分享记录」
          var form = $("btnShareFriendOk");
          if (form) {
            form.closest(".actions").style.display = "none";
          }
          $("shareFriendMsg").closest(".field").style.display = "none";
          $("shareFriendList").style.display = "none";
          $("shareFriendSub").textContent = "已分享，可以关闭或查看分享记录";
          var doneRow = $("shareFriendDone");
          if (doneRow) {
            doneRow.style.display = "";
          }
        });
      };
    }

    var cancelL = $("btnShareLinkCancel");
    if (cancelL) {
      cancelL.onclick = function () {
        $("shareLinkModal").classList.remove("show");
      };
    }
    var okL = $("btnShareLinkOk");
    if (okL) {
      okL.onclick = function () {
        var errBox = $("shareLinkErr");
        errBox.style.display = "none";
        // 次数上限：空 / 非数字按 0（不限）处理，负数或小数直接拒绝，不静默改名次。
        var maxErr = $("shareLinkMaxErr");
        if (maxErr) { maxErr.style.display = "none"; }
        var maxRaw = String($("shareLinkMax").value || "").trim();
        var maxDownloads = 0;
        if (maxRaw) {
          var parsed = Number(maxRaw);
          if (!isFinite(parsed) || parsed < 0 || Math.floor(parsed) !== parsed) {
            if (maxErr) {
              maxErr.textContent = "请输入 0 或正整数（0 表示不限）";
              maxErr.style.display = "";
            }
            return;
          }
          maxDownloads = Math.floor(parsed);
        }
        okL.disabled = true;
        setStatus("正在生成分享链接…");
        shareAction("create_link", {
          kind: shareCtx.kind,
          id: shareCtx.id,
          title: shareCtx.title,
          expire_hours: parseInt($("shareLinkExpire").getAttribute("data-value") || "0", 10),
          password: $("shareLinkPassword").value || "",
          max_downloads: maxDownloads,
        }).then(function (d) {
          okL.disabled = false;
          if (d && d.error) {
            errBox.textContent = d.error;
            errBox.style.display = "";
            return;
          }
          var s = (d && d.share) || {};
          $("shareLinkUrl").textContent = s.url || "";
          var bits = [];
          bits.push(s.expire_at ? "有效期至 " + String(s.expire_at).slice(0, 16) : "长期有效");
          if (s.has_password) bits.push("需要密码");
          if (s.max_downloads) bits.push("限 " + s.max_downloads + " 次");
          $("shareLinkMeta").textContent = bits.join(" · ");
          $("shareLinkResult").style.display = "";
          $("btnShareLinkCopy").style.display = "";
          $("btnShareLinkOpen").style.display = "";
          $("btnShareLinkOk").style.display = "none";
          setStatus("分享链接已生成");
        });
      };
    }
    var copyL = $("btnShareLinkCopy");
    if (copyL) {
      copyL.onclick = function () {
        var url = lastShareUrl();
        if (!url) return;
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(url);
        } else {
          var ta = document.createElement("textarea");
          ta.value = url;
          document.body.appendChild(ta);
          ta.select();
          try {
            document.execCommand("copy");
          } catch (e) {}
          document.body.removeChild(ta);
        }
        setStatus("链接已复制");
      };
    }
    var openL = $("btnShareLinkOpen");
    if (openL) {
      openL.onclick = function () {
        var url = lastShareUrl();
        if (!url) return;
        call("openExternalUrl", url).then(function () {});
      };
    }
  }

  function cloudRestoreEntity(entityId) {
    setStatus("正在从云端恢复…");
    return cloudAction("restore_entity", { entity_id: entityId }).then(function (r) {
      if (!r || !r.ok) return;
      var d = r.data || {};
      if (d.cancelled || d.error) return;
      if (d.message && !(d.restored > 0)) {
        setStatus(d.message);
        return;
      }
      setStatus("恢复完成：" + (d.restored || 0) + "/" + (d.total || 0));
      reloadAll();
    });
  }

  function renderQuotaBar() {
    var chip = $("quotaChip");
    var fill = $("quotaBarFill");
    var text = $("quotaText");
    if (!chip || !text) return;
    var q = state.cloudQuota;
    if (!state.cloudLoggedIn || !q) {
      chip.classList.add("muted");
      text.textContent = "登录后查看容量";
      if (fill) fill.style.width = "0%";
      chip.title = "点击登录后查看云空间";
      return;
    }
    var used = Number(q.used_bytes) || 0;
    var limit = Number(q.limit_bytes) || 0;
    var rem = Number(q.remaining_bytes);
    if (isNaN(rem)) rem = Math.max(0, limit - used);
    var trash = Number(q.trash_bytes) || 0;
    chip.classList.remove("muted");
    if (limit <= 0) {
      text.textContent = "无云空间配额";
      if (fill) fill.style.width = "0%";
      chip.title = "需有效会员或卡密";
      return;
    }
    var pct = Math.min(100, Math.round((used * 100) / limit));
    if (fill) fill.style.width = pct + "%";
    text.textContent =
      fmtSize(used) + " / " + fmtSize(limit) + " · 剩余 " + fmtSize(rem);
    chip.title =
      "已用 " +
      fmtSize(used) +
      " / " +
      fmtSize(limit) +
      (trash > 0 ? "（含回收站 " + fmtSize(trash) + "）" : "") +
      " · 点击管理或扩充";
  }

  function openVaultManager() {
    return cloudAction("open_vault_manager", {
      entity_id: state.centerId || "",
    }).then(function (r) {
      if (!r || !r.ok) return;
      var d = r.data || {};
      if (d.cancelled || d.error) return;
      reloadAll();
    });
  }

  function openExpandQuota() {
    return cloudAction("open_expand_quota", {});
  }

  function loadCloudStatus() {
    // Full vault index so badges work across devices / orphans
    return cloudAction("vault_status", { entity_id: "" }).then(function (r) {
      if (!r || !r.ok) {
        state.cloudByFp = {};
        state.cloudByPath = {};
        state.cloudLoggedIn = false;
        state.cloudQuota = null;
        renderQuotaBar();
        return;
      }
      var d = r.data || {};
      state.cloudByFp = d.by_fingerprint || {};
      state.cloudByPath = d.by_path || {};
      state.cloudLoggedIn = !!d.logged_in;
      state.cloudQuota = d.quota || null;
      renderQuotaBar();
    }).catch(function () {
      state.cloudByFp = {};
      state.cloudByPath = {};
      state.cloudLoggedIn = false;
      state.cloudQuota = null;
      renderQuotaBar();
    });
  }

  function loadCloudQuotaOnly() {
    state.cloudByFp = {};
    state.cloudByPath = {};
    return cloudAction("quota", {}).then(function (r) {
      if (!r || !r.ok) {
        state.cloudLoggedIn = false;
        state.cloudQuota = null;
      } else {
        var d = r.data || {};
        state.cloudLoggedIn = !!d.logged_in;
        state.cloudQuota = d;
      }
      renderQuotaBar();
    }).catch(function () {
      state.cloudLoggedIn = false;
      state.cloudQuota = null;
      renderQuotaBar();
    });
  }

  function cloudMetaForFile(f) {
    if (!f) return null;
    var fp = String(f.fingerprint || "").trim().toLowerCase();
    if (fp && state.cloudByFp[fp]) return state.cloudByFp[fp];
    var path = String(f.path || "").replace(/\\/g, "/").trim().toLowerCase();
    if (path && state.cloudByPath[path]) return state.cloudByPath[path];
    return null;
  }

  function fmtCloudTime(iso) {
    if (!iso) return "";
    var d = new Date(String(iso));
    if (isNaN(d.getTime())) {
      return String(iso).replace("T", " ").slice(0, 19);
    }
    try {
      return new Intl.DateTimeFormat("zh-CN", {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      })
        .format(d)
        .replace(/\//g, "-");
    } catch (e) {
      return String(iso).replace("T", " ").slice(0, 16);
    }
  }

  function fmtSize(n) {
    n = Number(n) || 0;
    if (n < 1024) return n + " B";
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
    if (n < 1024 * 1024 * 1024) return (n / (1024 * 1024)).toFixed(1) + " MB";
    return (n / (1024 * 1024 * 1024)).toFixed(2) + " GB";
  }

  function resetViewportLayout() {
    try {
      document.documentElement.style.width = "100%";
      document.documentElement.style.height = "100%";
      document.body.style.width = "100%";
      document.body.style.height = "100%";
      var app = $("app");
      if (app) {
        app.style.width = "100%";
        app.style.height = "100%";
      }
      if (network) {
        var el = $("network");
        if (el) {
          var w = el.clientWidth;
          var h = el.clientHeight;
          if (w > 0 && h > 0) {
            network.setSize(w + "px", h + "px");
            network.redraw();
          }
        }
      }
    } catch (e) {}
  }

  function closeCustomSelects(except) {
    var list = document.querySelectorAll(".custom-select.open");
    for (var i = 0; i < list.length; i++) {
      if (list[i] === except) continue;
      list[i].classList.remove("open");
      var trigger = list[i].querySelector(".custom-select-trigger");
      if (trigger) trigger.setAttribute("aria-expanded", "false");
    }
  }

  function getCustomSelectValue(idOrNode) {
    var node = typeof idOrNode === "string" ? $(idOrNode) : idOrNode;
    return node ? String(node.getAttribute("data-value") || "") : "";
  }

  function setCustomSelectValue(node, value) {
    if (!node) return;
    value = String(value || "");
    var options = node.querySelectorAll(".custom-select-option");
    var label = "";
    for (var i = 0; i < options.length; i++) {
      var active = String(options[i].getAttribute("data-value") || "") === value;
      options[i].classList.toggle("active", active);
      options[i].setAttribute("aria-selected", active ? "true" : "false");
      if (active) label = options[i].textContent || "";
    }
    node.setAttribute("data-value", value);
    var trigger = node.querySelector(".custom-select-trigger");
    if (trigger && label) trigger.textContent = label;
  }

  function armCustomSelect(node) {
    if (!node || node.getAttribute("data-custom-armed") === "1") return node;
    node.setAttribute("data-custom-armed", "1");
    var trigger = node.querySelector(".custom-select-trigger");
    if (trigger) {
      trigger.addEventListener("click", function (ev) {
        ev.preventDefault();
        ev.stopPropagation();
        var opening = !node.classList.contains("open");
        closeCustomSelects(node);
        node.classList.toggle("open", opening);
        trigger.setAttribute("aria-expanded", opening ? "true" : "false");
      });
    }
    var options = node.querySelectorAll(".custom-select-option");
    for (var i = 0; i < options.length; i++) {
      options[i].addEventListener("click", function (ev) {
        ev.preventDefault();
        ev.stopPropagation();
        setCustomSelectValue(node, this.getAttribute("data-value") || "");
        node.classList.remove("open");
        if (trigger) trigger.setAttribute("aria-expanded", "false");
        node.dispatchEvent(new CustomEvent("change", { bubbles: true }));
      });
    }
    return node;
  }

  function buildCustomSelect(id, options, selectedValue, placeholder) {
    var root = document.createElement("div");
    root.className = "custom-select";
    root.id = id;
    root.setAttribute("data-value", "");
    var trigger = document.createElement("button");
    trigger.type = "button";
    trigger.className = "custom-select-trigger";
    trigger.setAttribute("aria-haspopup", "listbox");
    trigger.setAttribute("aria-expanded", "false");
    trigger.textContent = placeholder || "请选择";
    var menu = document.createElement("div");
    menu.className = "custom-select-menu";
    menu.setAttribute("role", "listbox");
    (options || []).forEach(function (item) {
      var option = document.createElement("button");
      option.type = "button";
      option.className = "custom-select-option";
      option.setAttribute("data-value", String(item.value || ""));
      option.textContent = item.label || String(item.value || "");
      menu.appendChild(option);
    });
    root.appendChild(trigger);
    root.appendChild(menu);
    armCustomSelect(root);
    setCustomSelectValue(root, selectedValue || "");
    return root;
  }

  function armAllCustomSelects(root) {
    var scope = root || document;
    var list = scope.querySelectorAll ? scope.querySelectorAll(".custom-select") : [];
    for (var i = 0; i < list.length; i++) {
      armCustomSelect(list[i]);
    }
  }

  // vis stops the solver itself once it settles, but forceAtlas2Based can keep
  // oscillating below the stabilization threshold; on Qt WebEngine that means an
  // endless repaint loop. Pausing keeps physics.enabled true, so dragging a node
  // still restarts the solver and reflows neighbours exactly as before.
  var PHYSICS_BUDGET_MS = 8000;
  var physicsGuardTimer = null;

  function clearPhysicsGuard() {
    if (physicsGuardTimer) {
      clearTimeout(physicsGuardTimer);
      physicsGuardTimer = null;
    }
  }

  function pauseSimulation() {
    try {
      network.stopSimulation();
    } catch (e) {
      void e;
    }
  }

  function armPhysicsGuard() {
    clearPhysicsGuard();
    physicsGuardTimer = setTimeout(function () {
      physicsGuardTimer = null;
      pauseSimulation();
    }, PHYSICS_BUDGET_MS);
  }

  function initNetwork() {
    nodesDS = new vis.DataSet([]);
    edgesDS = new vis.DataSet([]);
    var container = $("network");
    network = new vis.Network(
      container,
      { nodes: nodesDS, edges: edgesDS },
      {
        // Avoid resize feedback loop when WebEngine inflates document size
        autoResize: false,
        interaction: {
          hover: true,
          multiselect: false,
          navigationButtons: false,
          keyboard: false,
        },
        physics: {
          enabled: true,
          solver: "forceAtlas2Based",
          forceAtlas2Based: {
            gravitationalConstant: -40,
            centralGravity: 0.01,
            springLength: 120,
            springConstant: 0.08,
          },
          stabilization: { iterations: 80 },
        },
        nodes: {
          font: { face: "Inter, Segoe UI, Microsoft YaHei, sans-serif", size: 13, color: "#111827" },
          borderWidth: 1.5,
          shadow: false,
        },
        edges: {
          font: { size: 11, color: "#6B7280", strokeWidth: 0, align: "middle" },
          smooth: { type: "continuous" },
          arrows: { to: { enabled: true, scaleFactor: 0.6 } },
        },
      }
    );

    network.on("stabilized", function () {
      clearPhysicsGuard();
      pauseSimulation();
    });
    network.on("startStabilizing", function () {
      armPhysicsGuard();
    });
    network.on("dragStart", function () {
      armPhysicsGuard();
    });

    network.on("click", function (params) {
      if (params.nodes && params.nodes.length) {
        selectNode(params.nodes[0]);
      } else {
        state.selected = null;
        renderDetail(null);
      }
    });

    network.on("dragEnd", function (params) {
      // Manual link: drag file onto entity — vis doesn't give drop target easily;
      // provide explicit "关联到" in detail instead.
      void params;
    });

    window.addEventListener("resize", function () {
      resetViewportLayout();
    });
    setTimeout(resetViewportLayout, 0);
  }

  function entityNode(e, isCenter) {
    var label = e.name || "未命名";
    var type = TYPE_LABELS[e.type] || e.type || "";
    return {
      id: "entity:" + e.id,
      label: label + (type ? "\n" + type : ""),
      group: "entity",
      shape: "dot",
      size: isCenter ? 28 : 20,
      color: {
        background: isCenter ? "#2563EB" : "#93C5FD",
        border: "#2563EB",
        highlight: { background: "#1D4ED8", border: "#1E40AF" },
      },
      font: { color: isCenter ? "#111827" : "#111827", multi: true },
      data: { kind: "entity", id: e.id },
    };
  }

  function fileNode(f) {
    var miss = !!f.missing;
    var cloud = cloudMetaForFile(f);
    var onCloud = !!cloud;
    var label = f.display_name || f.path || "file";
    if (label.length > 28) label = label.slice(0, 26) + "…";
    if (onCloud) label = "☁ " + label;
    var tip = label;
    if (onCloud) {
      tip =
        (f.display_name || f.path || "file") +
        "\n已上云" +
        (cloud.created_at ? " · 同步于 " + fmtCloudTime(cloud.created_at) : "");
    } else if (miss) {
      tip = (f.display_name || f.path || "file") + "\n本地缺失";
    }
    var border = miss ? "#DC2626" : onCloud ? "#16A34A" : "#E5E7EB";
    var bg = miss ? "#FEE2E2" : onCloud ? "#F0FDF4" : "#FFFFFF";
    return {
      id: "file:" + f.id,
      label: label,
      title: tip,
      group: "file",
      shape: "box",
      margin: 8,
      borderWidth: onCloud ? 2.5 : 1.5,
      color: {
        background: bg,
        border: border,
        highlight: {
          background: onCloud ? "#DCFCE7" : "#EFF6FF",
          border: onCloud ? "#15803D" : "#2563EB",
        },
      },
      font: { color: miss ? "#991B1B" : "#111827" },
      data: { kind: "file", id: f.id, onCloud: onCloud },
    };
  }

  function edgeFromLink(lk) {
    var from =
      lk.src_kind === "entity" ? "entity:" + lk.src_id : "file:" + lk.src_id;
    var to =
      lk.dst_kind === "entity" ? "entity:" + lk.dst_id : "file:" + lk.dst_id;
    var pending = lk.confidence === "pending";
    var color = REL_COLORS[lk.relation] || "#9CA3AF";
    var isFileRel = !!REL_EDGE_SMOOTH[lk.relation];
    var edge = {
      id: "link:" + lk.id,
      from: from,
      to: to,
      label: (REL_LABELS[lk.relation] || lk.relation) + (pending ? " ?" : ""),
      dashes: pending,
      color: { color: color, highlight: color },
      width: pending ? 1 : isFileRel ? 2 : 1.5,
      data: { kind: "link", id: lk.id },
    };
    if (REL_EDGE_SMOOTH[lk.relation]) {
      edge.smooth = REL_EDGE_SMOOTH[lk.relation];
    }
    return edge;
  }

  function renderGraph() {
    var entMap = {};
    (state.entities || []).forEach(function (e) {
      entMap[e.id] = e;
    });
    var fileMap = {};
    (state.files || []).forEach(function (f) {
      fileMap[f.id] = f;
    });

    var n = [];
    var e = [];
    var center = state.centerId;

    (state.entities || []).forEach(function (ent) {
      n.push(entityNode(ent, ent.id === center));
    });
    (state.files || []).forEach(function (f) {
      n.push(fileNode(f));
    });

    if (state.showOrphans) {
      (state.orphanFiles || []).forEach(function (f) {
        if (!fileMap[f.id]) {
          var node = fileNode(f);
          if (!cloudMetaForFile(f)) {
            node.color.border = "#9CA3AF";
            node.color.background = "#F9FAFB";
          }
          n.push(node);
          fileMap[f.id] = f;
        }
      });
    }

    var nodeIds = {};
    n.forEach(function (x) {
      nodeIds[x.id] = true;
    });

    (state.links || []).forEach(function (lk) {
      var edge = edgeFromLink(lk);
      if (nodeIds[edge.from] && nodeIds[edge.to]) {
        e.push(edge);
      }
    });

    nodesDS.clear();
    edgesDS.clear();
    nodesDS.add(n);
    edgesDS.add(e);

    $("emptyHint").style.display = n.length ? "none" : "flex";
    if (n.length) {
      armPhysicsGuard();
      network.fit({ animation: { duration: 300, easingFunction: "easeInOutQuad" } });
    }
  }

  function renderEntityList() {
    var q = ($("entitySearch").value || "").trim().toLowerCase();
    var list = $("entityList");
    list.innerHTML = "";
    var items = state.allEntities || [];
    items.forEach(function (ent) {
      var hay =
        (ent.name || "") +
        " " +
        (ent.note || "") +
        " " +
        (ent.type || "") +
        " " +
        JSON.stringify(ent.match_keys || {});
      if (q && hay.toLowerCase().indexOf(q) < 0) return;
      var el = document.createElement("div");
      el.className = "item" + (ent.id === state.centerId ? " active" : "");
      el.innerHTML =
        '<div class="name">' +
        escapeHtml(ent.name || "未命名") +
        '<span class="badge">' +
        escapeHtml(TYPE_LABELS[ent.type] || ent.type || "") +
        "</span></div>" +
        '<div class="meta">' +
        (ent.file_count || 0) +
        " 个关联文件</div>";
      el.onclick = function () {
        selectEntity(ent.id);
      };
      list.appendChild(el);
    });
    if (!list.children.length) {
      var empty = document.createElement("div");
      empty.className = "hint";
      empty.style.margin = "8px";
      empty.textContent = "暂无设备档案。导出分区或点击「新建设备」开始。";
      list.appendChild(empty);
    }
  }

  function escapeHtml(s) {
    return String(s || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function findEntity(id) {
    return (state.allEntities || []).find(function (e) {
      return e.id === id;
    });
  }

  function findFile(id) {
    var all = (state.files || []).concat(state.orphanFiles || []);
    return all.find(function (f) {
      return f.id === id;
    });
  }

  function findLink(id) {
    return (state.links || []).find(function (l) {
      return l.id === id;
    });
  }

  function selectEntity(id) {
    state.centerId = id;
    state.selected = { kind: "entity", id: id };
    reloadGraph().then(function () {
      renderDetail(state.selected);
    });
  }

  function selectNode(nodeId) {
    var parts = String(nodeId).split(":");
    if (parts.length < 2) return;
    var kind = parts[0];
    var id = parts.slice(1).join(":");
    state.selected = { kind: kind, id: id };
    if (kind === "entity" && id !== state.centerId) {
      selectEntity(id);
      return;
    }
    renderDetail(state.selected);
  }

  function renderDetail(sel) {
    var pane = $("detailPane");
    if (!sel) {
      pane.innerHTML =
        '<div class="hint">点击图谱中的节点以查看与编辑备注、关联。</div>';
      return;
    }
    if (sel.kind === "entity") {
      var e = findEntity(sel.id);
      if (!e) {
        pane.innerHTML = '<div class="hint">节点不存在</div>';
        return;
      }
      var keys = e.match_keys || {};
      var keyLines = Object.keys(keys)
        .map(function (k) {
          return escapeHtml(k) + ": " + escapeHtml(keys[k]);
        })
        .join("<br/>");
      pane.innerHTML =
        '<div class="title">' +
        escapeHtml(e.name) +
        "</div>" +
        '<div class="sub">' +
        escapeHtml(TYPE_LABELS[e.type] || e.type) +
        ' · <span class="pill ok">设备中心</span>' +
        (function () {
          var linked = state.files || [];
          var cloudN = 0;
          linked.forEach(function (f) {
            if (cloudMetaForFile(f)) cloudN += 1;
          });
          if (!linked.length) return "";
          return (
            ' · <span class="pill cloud">已上云 ' +
            cloudN +
            "/" +
            linked.length +
            "</span>"
          );
        })() +
        "</div>" +
        '<label class="field">名称<input type="text" id="dName" value="' +
        escapeHtml(e.name) +
        '"/></label>' +
        '<label class="field">类型<div id="dTypeMount"></div></label>' +
        '<label class="field">备注<textarea id="dNote">' +
        escapeHtml(e.note || "") +
        "</textarea></label>" +
        (keyLines
          ? '<div class="hint"><b>匹配键</b><br/>' + keyLines + "</div>"
          : "") +
        '<div class="row">' +
        '<button class="btn primary" id="dSave">保存</button>' +
        '<button class="btn" id="dCloudUp">同步到云端</button>' +
        '<button class="btn" id="dCloudDown">从云端恢复</button>' +
        (function () {
          var miss = 0;
          (state.files || []).forEach(function (f) {
            if (f.missing) miss += 1;
          });
          if (!state.cloudLoggedIn || !miss) return "";
          return (
            '<button class="btn" id="dCloudMiss" title="下载缺失文件">' +
            "恢复缺失文件 (" +
            miss +
            ")</button>"
          );
        })() +
        '<button class="btn" id="dDelete">删除设备</button>' +
        "</div>" +
        '<div class="btn-row divided">' +
        '<button class="btn" id="dShareEntityFriend" title="把整个项目档案通过好友消息分享（未上云会先上传）">分享项目给好友</button>' +
        '<button class="btn" id="dShareEntityLink" title="生成带有效期与密码的项目分享链接">生成项目分享链接</button>' +
        "</div>";
      var typeOptions = Object.keys(TYPE_LABELS).map(function (k) {
        return { value: k, label: TYPE_LABELS[k] };
      });
      $("dTypeMount").replaceWith(buildCustomSelect("dType", typeOptions, e.type, "请选择类型"));
      $("dSave").onclick = function () {
        saveEntity(e.id, $("dName").value, getCustomSelectValue("dType"), $("dNote").value);
      };
      $("dCloudUp").onclick = function () {
        cloudUploadEntity(e.id);
      };
      $("dCloudDown").onclick = function () {
        cloudRestoreEntity(e.id);
      };
      var missBtn = $("dCloudMiss");
      if (missBtn) {
        missBtn.onclick = function () {
          cloudRestoreEntity(e.id);
        };
      }
      var esf = $("dShareEntityFriend");
      if (esf) {
        esf.onclick = function () {
          openShareFriend("entity", e.id, e.name || "");
        };
      }
      var esl = $("dShareEntityLink");
      if (esl) {
        esl.onclick = function () {
          openShareLink("entity", e.id, e.name || "");
        };
      }
      $("dDelete").onclick = function () {
        setStatus("处理删除…");
        cloudAction("delete_entity", { entity_id: e.id }).then(function (r) {
          if (!r || !r.ok) return;
          var d = r.data || {};
          if (d.cancelled || d.error) return;
          state.centerId = null;
          state.selected = null;
          setStatus(d.trash_cloud ? "已删除本地与云端设备档案" : "已删除本地设备档案");
          reloadAll();
        });
      };
      return;
    }

    if (sel.kind === "file") {
      var f = findFile(sel.id);
      if (!f) {
        pane.innerHTML = '<div class="hint">文件节点不存在</div>';
        return;
      }
      var cloud = cloudMetaForFile(f);
      var pills = "";
      if (f.missing) pills += '<span class="pill miss">缺失</span> ';
      else pills += '<span class="pill ok">本地存在</span> ';
      if (cloud) pills += '<span class="pill cloud">已上云</span> ';
      else pills += '<span class="pill local">未上云</span> ';
      var relatedLinks = (state.links || []).filter(function (lk) {
        return (
          (lk.src_kind === "file" && lk.src_id === f.id) ||
          (lk.dst_kind === "file" && lk.dst_id === f.id)
        );
      });
      var pending = relatedLinks.some(function (lk) {
        return lk.confidence === "pending";
      });
      if (pending) pills += '<span class="pill warn">待确认</span>';

      var cloudBlock = "";
      if (cloud) {
        cloudBlock =
          '<div class="cloud-meta"><b>云端同步</b><br/>时间：' +
          escapeHtml(fmtCloudTime(cloud.created_at) || "—") +
          (cloud.logical_path
            ? "<br/>路径：" + escapeHtml(cloud.logical_path)
            : "") +
          (cloud.ref_count > 1
            ? "<br/>共享引用：" + String(cloud.ref_count) + "（多路径/设备共用同一内容）"
            : "") +
          "</div>";
      } else if (state.cloudLoggedIn) {
        cloudBlock =
          '<div class="hint">尚未上传到云端。可点「上传到云端」或设备级「同步到云端」。</div>';
      } else {
        cloudBlock =
          '<div class="hint">登录后可查看与同步云端状态（设置中心 → 云同步）。</div>';
      }

      pane.innerHTML =
        '<div class="title">' +
        escapeHtml(f.display_name) +
        "</div>" +
        '<div class="sub">' +
        pills +
        " " +
        fmtSize(f.size) +
        "</div>" +
        '<div class="hint">' +
        escapeHtml(f.path) +
        "</div>" +
        cloudBlock +
        '<label class="field">显示名<input type="text" id="dName" value="' +
        escapeHtml(f.display_name || "") +
        '"/></label>' +
        '<label class="field">备注<textarea id="dNote">' +
        escapeHtml(f.note || "") +
        "</textarea></label>" +
        '<div class="btn-row">' +
        '<button class="btn primary" id="dSave">保存</button>' +
        '<button class="btn" id="dCloudUp">' +
        (cloud ? "重新上传" : "上传到云端") +
        "</button>" +
        (cloud
          ? '<button class="btn" id="dCloudTrash" title="移入云端回收站（可恢复）">移入云端回收站</button>'
          : "") +
        '<button class="btn" id="dOpen">打开所在文件夹</button>' +
        "</div>" +
        '<div class="btn-row divided">' +
        '<button class="btn" id="dShareFriend" title="通过好友消息发送这个文件（未上云会先上传）">分享给好友</button>' +
        '<button class="btn" id="dShareLink" title="生成带有效期与密码的公开链接">生成分享链接</button>' +
        '<button class="btn" id="dLink">关联到…</button>' +
        '<button class="btn" id="dUnlink">解除设备关联</button>' +
        '<button class="btn" id="dConfirm">确认待关联</button>' +
        '<button class="btn" id="dDelete">删除节点</button>' +
        "</div>";

      $("dSave").onclick = function () {
        saveFile(f.id, $("dName").value, $("dNote").value);
      };
      $("dCloudUp").onclick = function () {
        cloudUploadFiles([f.id], state.centerId || "");
      };
      var trashBtn = $("dCloudTrash");
      if (trashBtn && cloud && cloud.ref_id) {
        trashBtn.onclick = function () {
          setStatus("正在移入云端回收站…");
          cloudAction("delete_cloud_for_file", { ref_id: cloud.ref_id }).then(function (r) {
            if (!r || !r.ok) return;
            var d = r.data || {};
            if (d.cancelled || d.error) return;
            setStatus("已移入云端回收站");
            reloadAll();
          });
        };
      }
      $("dOpen").onclick = function () {
        call("openInExplorer", f.id).then(function (raw) {
          var r = parse(raw);
          if (!r.ok) setStatus(r.error || "打开失败");
        });
      };
      $("dLink").onclick = function () {
        openLinkModal(f.id);
      };
      $("dShareFriend").onclick = function () {
        openShareFriend("file", f.id, f.display_name || f.path || "");
      };
      $("dShareLink").onclick = function () {
        openShareLink("file", f.id, f.display_name || f.path || "");
      };
      $("dUnlink").onclick = function () {
        call("unlinkFileEntity", f.id).then(function () {
          reloadGraph();
        });
      };
      $("dConfirm").onclick = function () {
        call("confirmFileLinks", f.id).then(function () {
          reloadGraph().then(function () {
            renderDetail(state.selected);
          });
        });
      };
      $("dDelete").onclick = function () {
        var tip = "从图谱删除该文件节点？（不删除磁盘文件）";
        if (cloud) {
          tip +=
            "\n\n注意：不会自动移入云端回收站。如需删除云端副本，请先点「移入云端回收站」。";
        }
        if (!confirm(tip)) return;
        call("deleteFile", f.id).then(function () {
          state.selected = null;
          reloadGraph();
          renderDetail(null);
        });
      };
    }
  }

  function saveEntity(id, name, type, note) {
    call("updateEntity", id, name, type, note).then(function (raw) {
      var r = parse(raw);
      if (!r.ok) {
        setStatus(r.error || "保存失败");
        return;
      }
      setStatus("已保存");
      reloadAll();
    });
  }

  function saveFile(id, name, note) {
    call("updateFile", id, name, note).then(function (raw) {
      var r = parse(raw);
      if (!r.ok) {
        setStatus(r.error || "保存失败");
        return;
      }
      setStatus("已保存");
      reloadGraph().then(function () {
        renderDetail(state.selected);
      });
    });
  }

  function openLinkModal(fileId) {
    state.pendingLinkFileId = fileId;
    var current = $("linkEntitySelect");
    var entityOptions = (state.allEntities || []).map(function (e) {
      return {
        value: e.id,
        label: e.name + " (" + (TYPE_LABELS[e.type] || e.type) + ")",
      };
    });
    if (!entityOptions.length) {
      alert("请先创建设备档案");
      return;
    }
    var fresh = buildCustomSelect(
      "linkEntitySelect",
      entityOptions,
      entityOptions[0].value,
      "请选择设备"
    );
    if (current && current.parentNode) {
      current.parentNode.replaceChild(fresh, current);
    }
    $("linkModal").classList.add("show");
  }

  function reloadAll() {
    return call("listEntities", $("entitySearch").value || "")
      .then(function (raw) {
        var r = parse(raw);
        if (r.ok) {
          state.allEntities = r.data || [];
        }
        renderEntityList();
        return reloadGraph();
      })
      .catch(function (e) {
        setStatus(String(e));
      });
  }

  function reloadGraph() {
    var eid = state.centerId || "";
    return call("getGraph", eid, !!state.showOrphans)
      .then(function (raw) {
        var r = parse(raw);
        if (!r.ok) {
          setStatus(r.error || "加载失败");
          return null;
        }
        var d = r.data || {};
        state.entities = d.entities || [];
        state.files = d.files || [];
        state.links = d.links || [];
        state.orphanFiles = d.orphan_files || [];
        if (d.all_entities) state.allEntities = d.all_entities;
        // The initial overview only needs device nodes and quota. Avoid pulling
        // the full cloud vault index until a device (or orphan view) is opened.
        return d.overview_only ? loadCloudQuotaOnly() : loadCloudStatus();
      })
      .then(function () {
        renderEntityList();
        renderGraph();
        if (state.selected) renderDetail(state.selected);
      });
  }

  function wireUi() {
    armAllCustomSelects(document);
    document.addEventListener("click", function () {
      closeCustomSelects(null);
      var more = $("toolbarMore");
      if (more) more.classList.remove("open");
      var btnMore = $("btnMore");
      if (btnMore) btnMore.setAttribute("aria-expanded", "false");
      var qw = $("quotaWrap");
      if (qw) qw.classList.remove("open");
    });
    var btnMore = $("btnMore");
    if (btnMore) {
      btnMore.onclick = function (ev) {
        if (ev) ev.stopPropagation();
        var wrap = $("toolbarMore");
        if (!wrap) return;
        var open = !wrap.classList.contains("open");
        wrap.classList.toggle("open", open);
        btnMore.setAttribute("aria-expanded", open ? "true" : "false");
        var qw = $("quotaWrap");
        if (qw) qw.classList.remove("open");
      };
    }
    var moreMenu = document.querySelector("#toolbarMore .toolbar-more-menu");
    if (moreMenu) {
      moreMenu.addEventListener("click", function (ev) {
        if (ev) ev.stopPropagation();
      });
    }
    var quotaChip = $("quotaChip");
    if (quotaChip) {
      quotaChip.onclick = function (ev) {
        if (ev) ev.stopPropagation();
        var more = $("toolbarMore");
        if (more) more.classList.remove("open");
        if (!state.cloudLoggedIn) {
          cloudAction("open_auth_center", {});
          return;
        }
        var wrap = $("quotaWrap");
        if (!wrap) return;
        wrap.classList.toggle("open");
      };
    }
    var quotaMenu = document.querySelector("#quotaWrap .quota-menu");
    if (quotaMenu) {
      quotaMenu.addEventListener("click", function (ev) {
        if (ev) ev.stopPropagation();
      });
    }
    function _closeQuotaMenu() {
      var wrap = $("quotaWrap");
      if (wrap) wrap.classList.remove("open");
      var more = $("toolbarMore");
      if (more) more.classList.remove("open");
    }
    var btnQuotaVault = $("btnQuotaVault");
    if (btnQuotaVault) {
      btnQuotaVault.onclick = function () {
        _closeQuotaMenu();
        openVaultManager();
      };
    }
    var btnQuotaExpand = $("btnQuotaExpand");
    if (btnQuotaExpand) {
      btnQuotaExpand.onclick = function () {
        _closeQuotaMenu();
        openExpandQuota();
      };
    }
    var btnVaultManager = $("btnVaultManager");
    if (btnVaultManager) {
      btnVaultManager.onclick = function () {
        _closeQuotaMenu();
        openVaultManager();
      };
    }
    var btnPullProfile = $("btnPullProfile");
    if (btnPullProfile) {
      btnPullProfile.onclick = function () {
        _closeQuotaMenu();
        setStatus("拉取档案…");
        cloudAction("pull_profile", {}).then(function (r) {
          if (!r || !r.ok) return;
          var d = r.data || {};
          if (d.cancelled || d.error) {
            setStatus("已取消拉取");
            return;
          }
          if (d.empty) {
            setStatus("云端尚无档案");
            return;
          }
          var st = d.stats || {};
          setStatus(
            "档案已拉取：设备 " +
              (st.entities || 0) +
              "，文件 " +
              (st.files || 0)
          );
          reloadAll();
        });
      };
    }
    var btnRestoreWizard = $("btnRestoreWizard");
    if (btnRestoreWizard) {
      btnRestoreWizard.onclick = function () {
        _closeQuotaMenu();
        setStatus("打开一键恢复…");
        cloudAction("restore_wizard", {}).then(function (r) {
          if (!r || !r.ok) return;
          var d = r.data || {};
          if (d.cancelled || d.error) return;
          setStatus(
            "一键恢复完成：下载 " +
              (d.restored || 0) +
              (d.skipped ? "，跳过 " + d.skipped : "")
          );
          reloadAll();
        });
      };
    }
    var btnExpandQuota = $("btnExpandQuota");
    if (btnExpandQuota) {
      btnExpandQuota.onclick = function () {
        _closeQuotaMenu();
        openExpandQuota();
      };
    }
    $("btnNewEntity").onclick = function () {
      $("newEntityName").value = "";
      $("newEntityNote").value = "";
      setCustomSelectValue($("newEntityType"), "drone");
      $("entityModal").classList.add("show");
      $("newEntityName").focus();
    };
    $("btnEntityCancel").onclick = function () {
      $("entityModal").classList.remove("show");
      resetViewportLayout();
    };
    $("btnEntityOk").onclick = function () {
      var name = $("newEntityName").value.trim();
      var type = getCustomSelectValue("newEntityType");
      var note = $("newEntityNote").value;
      if (!name) {
        alert("请填写名称");
        return;
      }
      call("createEntity", name, type, note).then(function (raw) {
        var r = parse(raw);
        $("entityModal").classList.remove("show");
        resetViewportLayout();
        if (!r.ok) {
          setStatus(r.error || "创建失败");
          return;
        }
        var ent = r.data;
        state.centerId = ent.id;
        state.selected = { kind: "entity", id: ent.id };
        reloadAll();
      });
    };
    $("btnAddFile").onclick = function () {
      call("addExternalFile", state.centerId || "").then(function (raw) {
        var r = parse(raw);
        if (!r.ok) {
          if (r.error !== "cancelled") setStatus(r.error || "添加失败");
          return;
        }
        setStatus("已添加文件");
        reloadAll();
      });
    };
    $("btnScan").onclick = function () {
      setStatus("扫描中…");
      $("btnScan").disabled = true;
      call("scanNow").then(function (raw) {
        $("btnScan").disabled = false;
        var r = parse(raw);
        if (!r.ok) {
          setStatus(r.error || "扫描失败");
          return;
        }
        var s = r.data || {};
        setStatus(
          "扫描完成：文件 " +
            (s.upserted || 0) +
            "，关联 " +
            (s.links_created || 0) +
            "，副本 " +
            (s.copies || 0)
        );
        reloadAll();
      });
    };
    $("btnOrphans").onclick = function () {
      state.showOrphans = !state.showOrphans;
      $("btnOrphans").textContent = state.showOrphans
        ? "隐藏未关联"
        : "未关联文件";
      var more = $("toolbarMore");
      if (more) more.classList.remove("open");
      reloadGraph();
    };
    var btnCloudUp = $("btnCloudUpload");
    if (btnCloudUp) {
      btnCloudUp.onclick = function () {
        if (!state.centerId) {
          alert("请先选择左侧设备");
          return;
        }
        cloudUploadEntity(state.centerId);
      };
    }
    var btnCloudDown = $("btnCloudRestore");
    if (btnCloudDown) {
      btnCloudDown.onclick = function () {
        if (!state.centerId) {
          alert("请先选择左侧设备");
          return;
        }
        cloudRestoreEntity(state.centerId);
      };
    }
    var btnReload = $("btnReloadUi");
    if (btnReload) {
      btnReload.onclick = function () {
        setStatus("正在刷新界面…");
        hardReloadUi();
      };
    }
    $("entitySearch").oninput = function () {
      renderEntityList();
    };
    $("btnLinkCancel").onclick = function () {
      $("linkModal").classList.remove("show");
      state.pendingLinkFileId = null;
      resetViewportLayout();
    };
    $("btnLinkOk").onclick = function () {
      var fid = state.pendingLinkFileId;
      var eid = getCustomSelectValue("linkEntitySelect");
      $("linkModal").classList.remove("show");
      resetViewportLayout();
      if (!fid || !eid) return;
      call("linkFile", fid, eid).then(function (raw) {
        var r = parse(raw);
        if (!r.ok) {
          setStatus(r.error || "关联失败");
          return;
        }
        state.centerId = eid;
        reloadAll();
      });
    };
  }

  function showAssetMeta(meta) {
    var el = $("assetVerText");
    if (!el) return;
    meta = meta || window.__FG_ASSET_META__ || {};
    var ver = meta.version || "";
    var date = meta.date || "";
    el.textContent = ver ? "v" + ver + (date ? " · " + date : "") : "";
    el.title =
      "资源戳 " +
      (window.__FG_ASSET_STAMP__ || meta.stamp || "") +
      (meta.note ? " · " + meta.note : "");
  }

  function hardReloadUi() {
    // Ask host to rebuild HTML with a fresh stamp (clears WebEngine script cache)
    call("reloadWebUi")
      .then(function (raw) {
        var r = parse(raw);
        if (!r.ok) {
          setStatus(r.error || "刷新失败");
          location.reload();
        }
      })
      .catch(function () {
        location.reload();
      });
  }

  function startAssetVersionWatch() {
    var last = window.__FG_ASSET_STAMP__ || "";
    showAssetMeta(window.__FG_ASSET_META__);
    function tick() {
      if (!bridge) return;
      call("getWebAssetVersion").then(function (raw) {
        var r = parse(raw);
        if (!r.ok || !r.data) return;
        var stamp = r.data.stamp || "";
        showAssetMeta(r.data);
        if (last && stamp && stamp !== last) {
          setStatus("检测到界面更新，正在刷新…");
          hardReloadUi();
          return;
        }
        if (!last && stamp) last = stamp;
      });
    }
    var intervalMs = window.__FG_FROZEN__ ? 30000 : 8000;
    setInterval(tick, intervalMs);
    setTimeout(tick, window.__FG_FROZEN__ ? 4000 : 800);
  }

  function boot() {
    initNetwork();
    wireUi();
    bindShareModals();
    window.__fgReloadData = function () {
      return reloadAll();
    };
    window.__fgHardReloadUi = hardReloadUi;
    function onReady() {
      bridge = window.fileGraphHost;
      setStatus("已连接");
      showAssetMeta(window.__FG_ASSET_META__);
      startAssetVersionWatch();
      reloadAll();
    }
    if (window.fileGraphHost) {
      onReady();
      return;
    }
    if (typeof qt !== "undefined" && qt.webChannelTransport) {
      new QWebChannel(qt.webChannelTransport, function (channel) {
        window.fileGraphHost = channel.objects.fileGraphHost;
        onReady();
      });
    } else {
      document.addEventListener("filegraphhostready", onReady);
      setStatus("等待宿主…");
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
