# GitHub 远程打包（macOS arm64）

Intel 开发机**不能**交叉编译原生 Apple Silicon 包。本仓库用 **GitHub Actions Apple Silicon runner（默认 `macos-15`，可用仓库变量 `UAVRC_MACOS_ARM64_RUNNER` 覆盖）** 打 `*_macos_arm64.dmg`，再取回入库到阿里云 `origin/macos`。

macOS 产品范围、helper、公证仍以 [`MAC_CLIENT.md`](MAC_CLIENT.md) 为准。本文只覆盖：**双远端、精简导出、CI、取回 artifact、LFS 入库、踩坑**。

## 1. 角色与远端

| 角色 | 地址 | 日常用途 |
|------|------|----------|
| 主仓库 `origin` | `git@codeup.aliyun.com:64cfe020d25b60178661268f/uavrc/emmc_ufs_tool.git` | 开发提交、三套 DMG 入库（Git LFS） |
| CI 镜像 `github` | `git@github.com:uosunyin/uavrc_emmc_ufs_tool.git` | **仅** Actions 打 arm64；**禁止**整仓 `git push github macos` |
| 分支 | `macos`（两边同名） | 过渡分支；勿 merge `main` |

本机 remote：

```bash
git remote -v
# origin  → Codeup
# github  → git@github.com:uosunyin/uavrc_emmc_ufs_tool.git
```

若缺少 `github`：

```bash
git remote add github git@github.com:uosunyin/uavrc_emmc_ufs_tool.git
```

不要把 `origin` 和 `github` 当成同一份历史：GitHub 镜像是**桌面精简导出**，没有 `backend/`、`dash/`、`landingpage/`，也没有 `dist/`、`venv/`、`extend/MiPiTester Plus/` 等大文件。2026-09-05 已对 GitHub `macos` 做孤儿提交清史；**禁止**把 Codeup 整仓历史推到 GitHub。

## 2. 何时走这条链路

- 本机是 Intel，需要 `*_macos_arm64.dmg`
- 升版本后要更新 Apple Silicon 测试包 / 发版包
- 改了 `app/`、`packaging/`、`build_macos.sh`、`tools/gpt_tool.py`、helper 或 workflow，需要 CI 复打

不走这条链路：只改文档、只打 Intel / Legacy；有 M 系列本机可直接 `./build_macos.sh`（产物仍须 LFS 入库 `origin`）。

## 3. 本机工具（一次性）

| 工具 | 用途 | 安装（用户目录即可，勿改 `git config`） |
|------|------|----------------------------------------|
| `git` SSH 能访问 GitHub | 推送精简镜像 | `ssh -T git@github.com` 应看到 `Hi <user>` |
| `gh` | 下载 Actions artifact（REST **必须登录**；仅 SSH 不够） | 官方 zip 放到 `~/.local/bin/gh` |
| `git-lfs` | Codeup 单文件 >200MB；DMG 走 LFS | 官方 zip 放到 `~/.local/bin/git-lfs` |

```bash
export PATH="$HOME/.local/bin:$PATH"
gh --version
git-lfs version
gh auth status || gh auth login --hostname github.com --git-protocol ssh --skip-ssh-key --web
```

`gh auth login --web` 会打开 <https://github.com/login/device>。一次性验证码常被拷到剪贴板，完成前不要再复制别的内容。SSH 能 `git push github` **不等于**能 `gh run download`：artifact API 返回 401 就必须登录 `gh`。

Git LFS：仓库已有 [`.gitattributes`](../.gitattributes)。本机没有 `git-lfs` 时，`git status` / `git add *.dmg` 会卡在 `filter-process` 或把 134 字节指针当成整包。不要运行 `git lfs install`（会改全局 git config）。单次命令可带：

```bash
LFS=(
  -c filter.lfs.clean="$HOME/.local/bin/git-lfs clean -- %f"
  -c filter.lfs.smudge="$HOME/.local/bin/git-lfs smudge -- %f"
  -c filter.lfs.process="$HOME/.local/bin/git-lfs filter-process"
  -c filter.lfs.required=true
)
git "${LFS[@]}" add dist/UAVRC_EMMC_UFS_Tool_v*_macos_*.dmg
```

## 4. 标准流程

```mermaid
flowchart LR
  intel[Intel 工作树 macos]
  origin[origin/macos Codeup]
  mirror[github macos 精简镜像]
  gha[Actions Apple Silicon]
  art[Artifact macos-arm64-dmg]
  dist[本机 dist/]
  intel -->|git push origin| origin
  intel -->|rsync 精简导出| mirror
  mirror -->|push 触发| gha
  gha --> art
  art -->|gh run download| dist
  dist -->|Git LFS commit| origin
```

### 4.1 源码先入库 Codeup

在干净意图下提交 helper / 版本号等源码（**不要**把 `config/web_*`、图标缓存、误重建的旧版 DMG 带上）：

```bash
git checkout macos
git push origin macos
```

### 4.2 精简导出到 GitHub 镜像

GitHub 只放桌面客户端 + arm64 CI，**不含** `backend/`、`dash/`、`landingpage/`。日常：**clone 已有** `macos`，再 rsync 覆盖（保留那边的 `.git`），**fast-forward 推送**。不要整仓 `git push github`。不要对阿里云 `origin` 做 `--force`。

脚本（推荐）：

```bash
./tools/export_github_macos.sh
# 默认写到 /tmp/uavrc-github-macos，不自动 commit/push
cd /tmp/uavrc-github-macos   # 或脚本打印的目录
git add -A
git status -sb               # 确认没有 backend/ dash/ landingpage/ dist/ venv/ MiPi
git commit -m "Export macos v{ver} for GitHub Actions."
git push origin macos        # 此处 origin 是 GitHub 镜像
```

手工等价：跑 `./tools/export_github_macos.sh`（排除列表以脚本为准）。仅改 [`.github/workflows/macos-arm64.yml`](../.github/workflows/macos-arm64.yml) 时，可只 clone 镜像改 workflow 再 push，不必全量 rsync。

一次性清史（已于 2026-09-05 做过；日常不要再跑）：`UAVRC_GITHUB_REWRITE=1 ./tools/export_github_macos.sh` 在临时目录孤儿 `git init`，验收后对 GitHub `macos` **`git push --force`**，并删除该镜像上 `macos` 以外的 branch/tag。这不会清掉 GitHub Actions 旧 run 记录。不要对 Codeup `origin` 使用 rewrite。

### 4.3 等待 CI

Workflow：[`.github/workflows/macos-arm64.yml`](../.github/workflows/macos-arm64.yml)

- 触发：`push`（`app/**`、`packaging/**`、`build_macos.sh`、`tools/gpt_tool.py`、`tools/check_macos_helper_bundle.py`、workflow 本身）或 **Actions → macos-arm64 → Run workflow**
- Runner：Apple Silicon 镜像（默认 `macos-15`；GitHub 下线某标签时用仓库变量 `UAVRC_MACOS_ARM64_RUNNER` 覆盖，勿改代码），步骤里 `test "$(uname -m)" = "arm64"`
- 构建：`./build_macos.sh`（无 Secrets 时 **ad-hoc**）
- 冒烟：`python3 tools/check_macos_helper_bundle.py --app "dist/UAVRC EMMC UFS Tool.app"`
- 产物：Artifact 名 **`macos-arm64-dmg`**，内容为 `dist/*.dmg`

列表（公开仓库可不登录）：

```bash
curl -sS "https://api.github.com/repos/uosunyin/uavrc_emmc_ufs_tool/actions/runs?per_page=5"
```

下载 zip **必须** `gh` 已登录。锁定本次 run，避免误下到别人刚跑的旧成功记录：

```bash
export UAVRC_GITHUB_RUN_ID=33738167651   # 换成本次数字 ID
./tools/fetch_macos_arm64_dmg.sh
```

未设 `UAVRC_GITHUB_RUN_ID` 时，脚本取该 workflow 在 `macos` 上的**最近一次** run（失败 run 也会被当成「最近一次」，见踩坑）。

验收：

```bash
file dist/UAVRC_EMMC_UFS_Tool_v*_macos_arm64.dmg
hdiutil attach -nobrowse -readonly dist/UAVRC_EMMC_UFS_Tool_v{ver}_macos_arm64.dmg
# 可执行文件应为 Mach-O arm64；Info.plist CFBundleShortVersionString 与 APP_VERSION 一致
hdiutil detach /Volumes/UAVRC
```

### 4.4 LFS 入库 `origin`

```bash
export PATH="$HOME/.local/bin:$PATH"
git add dist/UAVRC_EMMC_UFS_Tool_v{ver}_macos_arm64.dmg
# 同版本 x86_64 / macos11 若本机构建完成，一并 add
git commit -m "Add macOS v{ver} installer DMGs via Git LFS."
git push origin macos
```

`.gitignore` 只例外跟踪 `dist/*_macos_*.dmg` 与 `dist/macos11/v*/*.dmg`，**不入库 `.app`**。

## 5. Workflow 与 Secrets

未配置 Secrets 时，CI 打出的是 **ad-hoc 内部测试包**（Gatekeeper 拦截）。正式包需仓库 Secrets：

| Secret | 含义 |
|--------|------|
| `UAVRC_CODESIGN_IDENTITY` | Developer ID Application 身份字符串 |
| `UAVRC_NOTARY_PROFILE` | notarytool 钥匙串配置名 |
| `UAVRC_NOTARIZE` | 设为 `1` 才公证 |

证书 p12 导入见 workflow 文件末尾注释。没有 Apple Developer 身份时不要假装已公证。

Actions 版本约定：`actions/checkout@v6`、`setup-python@v6`、`upload-artifact@v6`（Node.js 24）。

## 6. 踩坑

| 现象 | 原因 | 处理 |
|------|------|------|
| `git push github macos` 被拒 / 超 100MB | 主仓历史含 MiPi 校准包、`analysis_results/` 等 | **永远精简导出**，不要整仓推 GitHub |
| 空目录 `git init` 后强推镜像 | 会与 GitHub 已有 `macos` 分叉 | 日常 clone + rsync + fast-forward。仅清史时用 `UAVRC_GITHUB_REWRITE=1`，且只对 GitHub |
| GitHub 上出现 backend/dash/landingpage | 旧导出未排除 Web 后台 | 脚本已排除；日常 `git status` 确认这三项不在暂存区 |
| `git status` 卡死 / `git-lfs: command not found` | 本机无 git-lfs，filter-process 失败 | 把官方 `git-lfs` 放到 `PATH`；不要 `git lfs install` |
| Codeup 拒绝单文件 | 限额约 200MB，主线 DMG 更大 | 必须 LFS；确认 `git lfs ls-files` 里新 DMG 为 `*` |
| `gh run download`：请先 `gh auth login` | SSH 只能走 git 协议 | `gh auth login --web`；artifact REST 要 token |
| 下到旧版 / 失败 run 的包 | `fetch_macos_arm64_dmg.sh` 默认最新一次 run | 设 `UAVRC_GITHUB_RUN_ID` |
| Intel `./build_macos.sh` 后 arm64 DMG 消失 | 旧脚本 `rm -rf dist/*` | 现脚本会备份**全部已有主线 DMG**；仍应在构建前确认 `ls dist/*.dmg` |
| 误提交重建的旧版本号 DMG | 升版本后本地又打了 `v1.2.23` 覆盖指针 | `git add` 只加新版本号；`git status` 里旧 DMG 保持不暂存 |
| 精简导出带上商店缓存 | `config/web_*.json`、`web_app_icons/` 是本机运行时 | rsync 排除（脚本已排除） |
| CI 冒烟 `helper socket not created` | 刚 ad-hoc 签名完立刻 exec | `build_macos.sh` 签名后 `sleep 2`，检查脚本等 90s；可在 runner 日志确认是否最终 OK |
| 导出目录 commit 作者变成本机名 | 临时 clone 无 user.name | 仅影响 GitHub 镜像提交；Codeup 仍用本仓库作者 |
| 只改文档却空等 CI | workflow `paths` 不含多数 `docs/**` | 手动 **Run workflow**，或改会触发的路径 |

## 7. 发版检查摘录

- [ ] GitHub 镜像与本机 `APP_VERSION` 一致
- [ ] Actions `macos-arm64` 本 commit **success**，日志含 helper wiring / ping / 拒绝 disk0
- [ ] `dist/*_macos_arm64.dmg` 为 Mach-O **arm64**，版本号正确
- [ ] 三套 DMG（若发 Legacy）均 LFS 推到 `origin/macos`
- [ ] 公开站点 / OSS / 更新 API **另见** [`RELEASE_CHECKLIST.md`](RELEASE_CHECKLIST.md) D2（本链路默认只做到 Git 产物）
