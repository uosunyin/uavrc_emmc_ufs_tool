# 法律协议文本（真源）

本目录是 UAVRC EMMC/UFS Tool 对外协议文本的**唯一真源**。官网 HTML 页面与桌面端展示内容均由此处的 Markdown 转换而来，**修改协议必须先改本目录，再同步下游**。

## 文件

| 文件 | 说明 |
| --- | --- |
| [USER_AGREEMENT.md](USER_AGREEMENT.md) | 用户协议（服务条款、软件许可、会员与退款、责任限制） |
| [PRIVACY_POLICY.md](PRIVACY_POLICY.md) | 隐私政策（个人信息收集清单、共享、存储、用户权利） |

## 版本台账

协议版本采用**日期版本标识**（`YYYY-MM-DD`），两份文档共用同一标识，便于客户端一次性判断是否需要重新征得同意。

| 版本标识 | 语义版本 | 生效日期 | 变更摘要 | 是否需重新征得同意 |
| --- | --- | --- | --- | --- |
| `2026-08-10` | v1.0 | 2026-08-10 | 首次发布 | 是（首次） |

## 下游同步点

修改协议文本后，需同步下列位置：

| 位置 | 文件 | 说明 |
| --- | --- | --- |
| 官网协议页 | `landingpage/pages/user-agreement.html`、`landingpage/pages/privacy-policy.html` | 正文 HTML 与页内版本号；部署见 [`landingpage/DEPLOY.md`](../../landingpage/DEPLOY.md)，同步记录 [`landingpage/MAINTENANCE.md`](../../landingpage/MAINTENANCE.md) |
| 后端下发 | `backend/api/app/main.py` 的 `LEGAL_VERSION` / `GET /config/client` | 客户端据此判断是否重新征询 |
| 部署环境变量 | `backend/deploy/.env.example`、`.env.staging.example` | `LEGAL_VERSION`、`LEGAL_USER_AGREEMENT_URL`、`LEGAL_PRIVACY_POLICY_URL` |
| 桌面端兜底常量 | `app/main.py` 的 `LEGAL_VERSION_FALLBACK` 及协议 URL 常量 | 服务端不可达时的兜底值 |
| 本台账 | 本文件的版本表 | 追加一行 |

## 变更与重新征得同意的流程

1. **判定变更性质。**涉及处理目的、处理方式、个人信息种类、共享第三方、责任划分、退款规则等的变更属于**实质性变更**；错别字修正、排版调整、联系方式补充属于**非实质性变更**。
2. **实质性变更**：更新版本标识为新的发布日期，同步全部下游位置。客户端下次启动拉取 `/config/client` 时，发现服务端 `legal.version` 与本地 `legal/agreed_version` 不一致，会重新弹出同意勾选，用户须再次勾选后方可登录。同时应在 `docs/CHANGELOG.md` 中记录。
3. **非实质性变更**：可保持版本标识不变，仅更新正文与官网页面，不触发重新征询。
4. 无论何种变更，均应在本文件的版本台账中追加记录（非实质性变更可在「变更摘要」中注明「文本勘误，不触发重新征询」）。
5. 实质性变更应在生效前通过官网公告与软件内提示提前告知。

## 同意留痕

用户的同意行为在两处留痕：

- **客户端**：QSettings 键 `legal/agreed_version`、`legal/agreed_at`（本地时间 ISO 字符串）。
- **服务端**：登录时随 `POST /auth/verify-code` 提交 `agreement_version`，写入用户档案的 `agreement_version` / `agreement_agreed_at` 字段，并记录 `security_events` 事件 `agreement_accepted`。

官网商务表单的同意随 `POST /public/landing-inquiry` 的 `consent_version` 字段提交，记录在 `landing_inquiry_*` 事件的 detail 中。

## 免责

本目录文本按中国大陆现行法规的通行实践撰写，不构成法律意见。**重大版本对外发布前建议由执业律师就退款条款、责任限制、争议管辖等条款做一次终审。**
