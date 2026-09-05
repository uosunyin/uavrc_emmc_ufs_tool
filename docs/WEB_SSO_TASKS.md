# 网页自动登录与账号关联任务清单

本文用于跟踪「桌面宿主 + 内嵌网页」登录联动方案的后续工作。  
当前状态：基础桥接接口已具备（`saveLinkedLogin/getLinkedLogin/clearLinkedLogin`）；阶段 A 的自动重连由网页约定 + 宿主注入 `uavrc_host_auth.js` 晚重试共同保障。

**SDK 文档已落地**：完整 Host Bridge 契约与 JSON 示例见 [`WEB_HOST_BRIDGE_SDK.md`](WEB_HOST_BRIDGE_SDK.md)（阶段 A 联调可直接按该文档对接）。

---

## 阶段 A：现有本地绑定方案联调（短期）

- [x] 网页端接入自动登录流程（`camerasn_pro_v2` / CameraSN staging）
  - 页面启动后调用 `UavrcHost.getLinkedLogin("camerasn_pro_v2")`
  - 若 `found=true`，使用返回 `payload`（`phone` + `card_key`）自动请求网页登录接口
  - 若 `found=false`，展示手动登录
  - **竞态修复**：宿主注入 [`app/web_platform/static/uavrc_host_auth.js`](../app/web_platform/static/uavrc_host_auth.js)，在 QWebChannel 就绪后再次尝试；登录弹窗可点「使用本机宿主凭证登录（桥接）」

- [x] 登录成功后写回绑定信息
  - 成功登录时调用 `UavrcHost.saveLinkedLogin("camerasn_pro_v2", payload)`
  - 约定 `payload` 字段：`phone`、`card_key`/`card_code`、`expire_at`（优先 token；当前站点仍用卡密+手机号）

- [x] 退出登录保留最新凭证以便重连（宿主 1.0.1+）
  - 网页退出调用 `clearLinkedLogin`：**软退出**（`active=false`，保留 `payload`）
  - 需要彻底忘记时用 `forgetLinkedLogin`（桌面「忘记登录凭证」）
  - 下次 `getLinkedLogin` 仍 `found=true`，可用最新凭证自动重连

- [x] 降级与异常提示
  - 非宿主环境：页面自带模式切换；桥接 API 不可用时不打断普通模式
  - `host_user_not_authorized`：桥接面板提示「需宿主授权」
  - 宿主注入助手对 `bind_phone` 失败打 `console.warn`，不静默死循环

- [ ] 联调验收
  - A 账号登录后可自动进入网页
  - 切换宿主到 B 账号后，A 账号网页绑定不可复用
  - 清理绑定后再次打开必须重新登录
  - 关闭再开（cookie 丢失）时，宿主就绪后应自动登录或可通过「使用本机宿主凭证登录」一点进入

---

## 阶段 B：安全加固（中短期）

- [ ] 最小化落盘数据
  - 避免持久化非必要敏感字段（优先 token/refresh，慎存卡密）

- [ ] 本地加密存储
  - 将 `config/web_login_bindings.json` 升级为系统安全存储（Windows DPAPI）或加密文件

- [ ] 过期与轮换
  - 增加本地过期检查、过期自动失效、刷新失败回退手动登录

- [ ] 审计日志
  - 记录绑定读写结果（不写敏感内容），便于问题排查

---

## 阶段 C：推荐替代方案（中期）—— SSO Ticket

- [ ] 后端新增换票接口
  - 桌面宿主用自身授权态换取短时一次性 `sso_ticket`

- [ ] 网页新增票据登录入口
  - 网页使用 ticket 完成登录，成功后 ticket 立即失效

- [ ] 宿主桥接新增接口
  - 增加 `requestWebSsoTicket(app_id)` 等接口，减少网页登录明文凭据落盘

- [ ] 灰度迁移策略
  - 先保留本地绑定方案兜底
  - 按应用开关逐步切换到 Ticket 方案

- [ ] 安全验收
  - 重放攻击、过期票据、跨账号隔离、并发登录等场景验证

---

## 发布前检查清单

- [x] 导航白名单以后台配置为主（`/store/manifest.allowlist`）；内置 JSON 仅作兜底
- [ ] 「应用管理」页面在中英文与收起/展开导航模式下行为一致
- [ ] 大文件分块读取性能可接受（不卡 UI，不爆内存）
- [ ] 打包产物包含 WebEngine 与 `app/web_platform/data`、`app/web_platform/static`（含 `uavrc_host_auth.js`）
- [ ] 文档与接口说明与实现一致（`app/web_platform/README.md`）
