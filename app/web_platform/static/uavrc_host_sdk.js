/**
 * UAVRC Host Bridge SDK — for pages opened inside the UAVRC Qt WebEngine host.
 *
 * Contract / examples: docs/WEB_HOST_BRIDGE_SDK.md
 * Host API version (string from hostApiVersion): 1.0.1
 *
 * Native object: window.uavrcHost (QWebChannel)
 * Ready event: "uavrchostready"
 * SDK global: window.UavrcHost
 *
 * Most methods resolve to a parsed JSON object { ok: boolean, ... }.
 * Exceptions (raw string, not JSON): hostApiVersion(), getWorkspaceRoot().
 *
 * Usage:
 *   UavrcHost.ready().then(function () { return UavrcHost.ping(); }).then(console.log);
 */
(function (root) {
  "use strict";

  function parseJson(s) {
    if (s && typeof s === "object") {
      return s;
    }
    try {
      return JSON.parse(s);
    } catch (e) {
      return { ok: false, error: "invalid_json", raw: s == null ? "" : String(s) };
    }
  }

  /**
   * Wait until window.uavrcHost is available.
   * @param {(h: object) => void} [cb]
   * @returns {Promise<object>}
   */
  function ready(cb) {
    if (root.uavrcHost) {
      if (cb) cb(root.uavrcHost);
      return Promise.resolve(root.uavrcHost);
    }
    return new Promise(function (resolve) {
      function onReady() {
        root.removeEventListener("uavrchostready", onReady);
        resolve(root.uavrcHost);
        if (cb) cb(root.uavrcHost);
      }
      root.addEventListener("uavrchostready", onReady);
    });
  }

  /**
   * QWebChannel 槽位返回值是异步的：必须用末尾 callback，或兼容 Promise/同步返回。
   * @param {object} host
   * @param {string} name
   * @param {any[]} args
   * @returns {Promise<any>}
   */
  function invokeHost(host, name, args) {
    var fn = host[name];
    if (typeof fn !== "function") {
      return Promise.reject(new Error("missing_slot:" + name));
    }
    return new Promise(function (resolve, reject) {
      var settled = false;
      function finish(value) {
        if (settled) return;
        settled = true;
        resolve(value);
      }
      function fail(err) {
        if (settled) return;
        settled = true;
        reject(err instanceof Error ? err : new Error(String(err)));
      }
      try {
        var ret = fn.apply(host, args.concat([finish]));
        if (ret != null && typeof ret.then === "function") {
          ret.then(finish, fail);
        } else if (typeof ret !== "undefined") {
          // 少数环境若同步返回则直接采用
          finish(ret);
        }
        // 否则等待 QWebChannel 回调 finish
      } catch (e) {
        fail(e);
      }
    });
  }

  /**
   * Call a host slot that returns a JSON string; parse to object.
   * @param {string} name
   * @returns {Promise<object>}
   */
  function callSlot(name) {
    var args = Array.prototype.slice.call(arguments, 1);
    return ready().then(function (h) {
      return invokeHost(h, name, args).then(parseJson);
    });
  }

  /**
   * Call a host slot that returns a plain string (not JSON).
   * @param {string} name
   * @returns {Promise<string>}
   */
  function callStringSlot(name) {
    var args = Array.prototype.slice.call(arguments, 1);
    return ready().then(function (h) {
      return invokeHost(h, name, args).then(function (v) {
        return v == null ? "" : String(v);
      });
    });
  }

  /**
   * @namespace UavrcHost
   */
  root.UavrcHost = {
    ready: ready,

    /**
     * @returns {Promise<{ok:boolean,pong?:boolean,error?:string}>}
     */
    ping: function () {
      return callSlot("ping");
    },

    /**
     * @returns {Promise<string>} e.g. "1.0.0" (not JSON)
     */
    hostApiVersion: function () {
      return callStringSlot("hostApiVersion");
    },

    /**
     * @returns {Promise<string>} absolute workspace path (not JSON)
     */
    getWorkspaceRoot: function () {
      return callStringSlot("getWorkspaceRoot");
    },

    /**
     * @returns {Promise<{ok:boolean,data?:object,error?:string}>}
     */
    getHostContext: function () {
      return callSlot("getHostContext");
    },

    /**
     * Non-recursive file list under workspace / subdir.
     * @param {string} [subdir]
     * @returns {Promise<{ok:boolean,files?:string[],error?:string}>}
     */
    listFiles: function (subdir) {
      return callSlot("listFiles", subdir || "");
    },

    /**
     * Non-recursive child directories.
     * @param {string} [subdir]
     * @returns {Promise<{ok:boolean,dirs?:string[],error?:string}>}
     */
    listDirectories: function (subdir) {
      return callSlot("listDirectories", subdir || "");
    },

    /**
     * Recursive *.bin under subdir (no filter / no max).
     * @param {string} [subdir]
     * @returns {Promise<{ok:boolean,files?:string[],error?:string}>}
     */
    listBinFilesRecursive: function (subdir) {
      return callSlot("listBinFilesRecursive", subdir || "");
    },

    /**
     * Recursive *.bin with optional path keyword and max count.
     * @param {string} [subdir]
     * @param {string} [containsKw]
     * @param {number} [maxFiles] default 1000, host clamps to 20000
     * @returns {Promise<{ok:boolean,files?:string[],truncated?:boolean,error?:string}>}
     */
    listBinFiles: function (subdir, containsKw, maxFiles) {
      var n = Number(maxFiles);
      if (!Number.isFinite(n) || n <= 0) n = 1000;
      return callSlot("listBinFiles", subdir || "", String(containsKw || ""), n | 0);
    },

    /**
     * Read a file chunk; body as Base64 in `b64`. length in 1..524288.
     * @param {string} relPath
     * @param {number} offset
     * @param {number} length
     * @returns {Promise<{ok:boolean,path?:string,offset?:number,length?:number,file_size?:number,b64?:string,error?:string}>}
     */
    readFileChunk: function (relPath, offset, length) {
      return callSlot("readFileChunk", relPath, offset | 0, length | 0);
    },

    /**
     * Persist web-app login payload for current host authorized user.
     * Errors: empty_app_id, host_user_not_authorized, payload_not_object
     * @param {string} appId
     * @param {object} [payloadObj]
     * @returns {Promise<{ok:boolean,error?:string}>}
     */
    saveLinkedLogin: function (appId, payloadObj) {
      var payload = payloadObj && typeof payloadObj === "object" ? payloadObj : {};
      return callSlot("saveLinkedLogin", String(appId || ""), JSON.stringify(payload));
    },

    /**
     * @param {string} appId
     * @returns {Promise<{ok:boolean,found?:boolean,payload?:object,error?:string}>}
     */
    getLinkedLogin: function (appId) {
      return callSlot("getLinkedLogin", String(appId || ""));
    },

    /**
     * Soft logout: keep latest credentials for reconnect (`retained: true`).
     * @param {string} appId
     * @returns {Promise<{ok:boolean,cleared?:boolean,retained?:boolean,deleted?:boolean,active?:boolean,error?:string}>}
     */
    clearLinkedLogin: function (appId) {
      return callSlot("clearLinkedLogin", String(appId || ""));
    },

    /**
     * Hard delete saved credentials (explicit forget). Prefer this for “wipe binding”.
     * @param {string} appId
     * @returns {Promise<{ok:boolean,deleted?:boolean,error?:string}>}
     */
    forgetLinkedLogin: function (appId) {
      return callSlot("forgetLinkedLogin", String(appId || ""));
    },

    /**
     * Remember last relative directory for this app + host user.
     * @param {string} appId
     * @param {string} [relDir]
     * @returns {Promise<{ok:boolean,error?:string}>}
     */
    saveRecentDir: function (appId, relDir) {
      return callSlot("saveRecentDir", String(appId || ""), String(relDir || ""));
    },

    /**
     * @param {string} appId
     * @returns {Promise<{ok:boolean,found?:boolean,dir?:string,error?:string}>}
     */
    getRecentDir: function (appId) {
      return callSlot("getRecentDir", String(appId || ""));
    },
  };
})(typeof window !== "undefined" ? window : globalThis);
