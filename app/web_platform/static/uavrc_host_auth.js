/**
 * UAVRC Host Bridge — linked-login auto reconnect assist.
 *
 * Contract: docs/WEB_HOST_BRIDGE_SDK.md §5, docs/WEB_SSO_TASKS.md stage A.
 *
 * Why this exists:
 *   Many pages call getLinkedLogin on DOMContentLoaded, but QWebChannel is often
 *   not ready yet inside Qt WebEngine. The page then shows the login modal while
 *   the bridge later reports “credentials saved”. This script retries after the
 *   host is ready and offers a one-click “use host credentials” action.
 *
 * Page hooks (optional, preferred when present):
 *   window.tryRestoreLinkedLoginFromHost() -> Promise<boolean>
 *   window.hostBridgeAppId -> string
 *   window.currentUser -> truthy when already logged in
 *
 * CameraSN staging/pro fallback: POST ./api/auth.php?action=bind_phone then reload.
 */
(function (root) {
  "use strict";

  var ASSIST_FLAG = "__uavrcHostAuthAssistRunning";
  var DONE_FLAG = "__uavrcHostAuthAssistDone";
  var BTN_ID = "uavrcHostAuthLoginBtn";
  var DEFAULT_APP_IDS = ["camerasn_pro_v2", "camerasn_web_v1"];

  function sleep(ms) {
    return new Promise(function (resolve) {
      setTimeout(resolve, ms);
    });
  }

  function isCamerasnPath() {
    try {
      return /camerasn/i.test(String(root.location && root.location.pathname || ""));
    } catch (e) {
      return false;
    }
  }

  function resolveAppId() {
    var fromPage = root.hostBridgeAppId;
    if (typeof fromPage === "string" && fromPage.trim()) {
      return fromPage.trim();
    }
    return isCamerasnPath() ? "camerasn_pro_v2" : "";
  }

  function alreadyLoggedIn() {
    return !!(root.currentUser);
  }

  async function waitHostReady(timeoutMs) {
    var deadline = Date.now() + (timeoutMs || 10000);
    while (Date.now() < deadline) {
      if (root.UavrcHost && typeof root.UavrcHost.ready === "function") {
        try {
          await Promise.race([
            root.UavrcHost.ready(),
            sleep(400).then(function () {
              throw new Error("host_ready_slice_timeout");
            }),
          ]);
          if (root.uavrcHost) {
            return true;
          }
        } catch (e) {
          /* keep polling */
        }
      }
      await sleep(200);
    }
    return !!(root.UavrcHost && root.uavrcHost);
  }

  function payloadCreds(payload) {
    var p = payload && typeof payload === "object" ? payload : {};
    var phone = String(p.phone || "").trim();
    var cardKey = String(p.card_key || p.card_code || "").trim();
    return { phone: phone, cardKey: cardKey };
  }

  async function getLinked(appId) {
    if (!root.UavrcHost || typeof root.UavrcHost.getLinkedLogin !== "function") {
      return null;
    }
    try {
      return await root.UavrcHost.getLinkedLogin(appId);
    } catch (e) {
      return null;
    }
  }

  function collectDeviceInfo() {
    var tz = "";
    try {
      tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "";
    } catch (e) {
      tz = "";
    }
    return {
      userAgent: navigator.userAgent || "",
      platform: navigator.platform || "",
      language: navigator.language || "",
      screenWidth: screen.width || 0,
      screenHeight: screen.height || 0,
      timezone: tz,
      cookieEnabled: !!navigator.cookieEnabled,
    };
  }

  async function camerasnBindPhone(cardKey, phone) {
    var res = await fetch("./api/auth.php?action=bind_phone", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "include",
      body: JSON.stringify({
        card_key: cardKey,
        phone: phone,
        confirm: true,
        device_info: collectDeviceInfo(),
      }),
    });
    var data = await res.json();
    return data;
  }

  function ensureClickToLoginButton(handler) {
    var modal = document.getElementById("loginModal");
    if (!modal) {
      return;
    }
    if (document.getElementById(BTN_ID)) {
      return;
    }
    var btn = document.createElement("button");
    btn.id = BTN_ID;
    btn.type = "button";
    btn.textContent = "使用本机宿主凭证登录（桥接）";
    btn.setAttribute("data-uavrc-host-auth", "1");
    btn.style.cssText =
      "display:block;width:100%;margin:0 0 12px 0;padding:10px 12px;" +
      "border:1px solid #2563EB;border-radius:8px;background:#EFF6FF;color:#1E3A8A;" +
      "font-size:14px;font-weight:600;cursor:pointer;";
    btn.addEventListener("click", function (ev) {
      ev.preventDefault();
      btn.disabled = true;
      Promise.resolve(handler())
        .catch(function () { /* ignore */ })
        .then(function () {
          btn.disabled = false;
        });
    });
    var mount =
      modal.querySelector(".login-modal-body") ||
      modal.querySelector(".modal-body") ||
      modal.querySelector(".login-modal-content") ||
      modal;
    if (mount.firstChild) {
      mount.insertBefore(btn, mount.firstChild);
    } else {
      mount.appendChild(btn);
    }
  }

  async function tryPageRestore() {
    if (typeof root.tryRestoreLinkedLoginFromHost === "function") {
      try {
        return !!(await root.tryRestoreLinkedLoginFromHost());
      } catch (e) {
        return false;
      }
    }
    return false;
  }

  async function tryCamerasnFallback(appId) {
    if (!isCamerasnPath()) {
      return false;
    }
    var r = await getLinked(appId);
    if (!r || r.error === "host_user_not_authorized") {
      return false;
    }
    if (!(r.found === true || r.found === "true")) {
      return false;
    }
    var creds = payloadCreds(r.payload || r.data);
    if (!creds.phone || !creds.cardKey || !/^1[3-9]\d{9}$/.test(creds.phone)) {
      return false;
    }
    try {
      var result = await camerasnBindPhone(creds.cardKey, creds.phone);
      if (result && Number(result.code) === 200) {
        root.location.reload();
        return true;
      }
      console.warn("[uavrc_host_auth] bind_phone failed", result);
    } catch (e) {
      console.warn("[uavrc_host_auth] bind_phone error", e);
    }
    return false;
  }

  async function runAutoLogin(opts) {
    opts = opts || {};
    if (alreadyLoggedIn()) {
      root[DONE_FLAG] = true;
      return true;
    }
    if (root[ASSIST_FLAG]) {
      return false;
    }
    root[ASSIST_FLAG] = true;
    try {
      var ready = await waitHostReady(opts.timeoutMs || 12000);
      if (!ready) {
        return false;
      }
      try {
        root.dispatchEvent(new CustomEvent("uavrc-host-auth-ready"));
      } catch (e) {
        /* ignore */
      }

      var appId = resolveAppId();
      if (!appId) {
        return false;
      }

      if (await tryPageRestore()) {
        root[DONE_FLAG] = true;
        if (!alreadyLoggedIn()) {
          // Page restore may have set the session cookie without refreshing UI.
          root.location.reload();
        }
        return true;
      }

      if (await tryCamerasnFallback(appId)) {
        root[DONE_FLAG] = true;
        return true;
      }

      // Offer manual one-click when credentials exist but auto path failed / deferred.
      var linked = await getLinked(appId);
      if (linked && (linked.found === true || linked.found === "true")) {
        ensureClickToLoginButton(function () {
          return runAutoLogin({ timeoutMs: 8000, force: true });
        });
      }
      return false;
    } finally {
      root[ASSIST_FLAG] = false;
    }
  }

  /**
   * Public helper for web apps (also usable outside CameraSN).
   * @param {string} appId
   * @param {{loginWithPayload:(payload:object)=>Promise<boolean>}} hooks
   */
  async function connectLinkedLogin(appId, hooks) {
    hooks = hooks || {};
    if (!appId) {
      throw new Error("empty_app_id");
    }
    if (!root.UavrcHost) {
      throw new Error("not_in_uavrc_host");
    }
    await root.UavrcHost.ready();
    var r = await root.UavrcHost.getLinkedLogin(appId);
    if (r && r.error === "host_user_not_authorized") {
      return { ok: false, error: "host_user_not_authorized", found: false };
    }
    if (r && (r.found === true || r.found === "true") && typeof hooks.loginWithPayload === "function") {
      var ok = await hooks.loginWithPayload(r.payload || {});
      return { ok: !!ok, found: true, active: !!r.active, payload: r.payload || {} };
    }
    return {
      ok: true,
      found: !!(r && (r.found === true || r.found === "true")),
      active: !!(r && r.active),
      payload: (r && r.payload) || null,
    };
  }

  root.UavrcHostAuth = {
    connectLinkedLogin: connectLinkedLogin,
    tryAutoLogin: function (opts) {
      return runAutoLogin(opts || {});
    },
    defaultAppIds: DEFAULT_APP_IDS.slice(),
  };

  function boot() {
    if (root[DONE_FLAG] || alreadyLoggedIn()) {
      return;
    }
    // Let the page's own early restore attempt finish first, then retry after host is up.
    setTimeout(function () {
      runAutoLogin({ timeoutMs: 12000 }).catch(function (e) {
        console.warn("[uavrc_host_auth] auto login assist failed", e);
      });
    }, 2800);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }

  root.addEventListener("uavrchostready", function () {
    if (root[DONE_FLAG] || alreadyLoggedIn()) {
      return;
    }
    setTimeout(function () {
      runAutoLogin({ timeoutMs: 6000 }).catch(function () { /* ignore */ });
    }, 400);
  });
})(typeof window !== "undefined" ? window : globalThis);
