import argparse
import os
import re
from datetime import datetime


ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP_MAIN = os.path.join(ROOT_DIR, "app", "main.py")
RELEASE_DIR = os.path.join(ROOT_DIR, "docs", "releases")


def detect_version(default: str = "v0.0.0") -> str:
    if not os.path.exists(APP_MAIN):
        return default
    with open(APP_MAIN, "r", encoding="utf-8", errors="ignore") as f:
        txt = f.read()
    m = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', txt)
    if not m:
        return default
    ver = m.group(1).strip()
    if not ver.startswith("v"):
        ver = "v" + ver
    return ver


def build_template(version: str, date_str: str) -> str:
    return f"""# 发布记录 - {date_str} {version}

## 基本信息
- 版本号：{version}
- 发布日期：{date_str}
- 发布人：

## 主要变更
- 

## 修复问题
- 

## 回归结果
- [ ] 扫描磁盘
- [ ] 分析分区（GPT）
- [ ] 分区导出（只读）
- [ ] 备份并写入（dry-run）
- [ ] 从备份恢复（dry-run）
- [ ] 全盘读取
- [ ] 全盘写入（dry-run）
- [ ] 进度/速度/ETA/阶段显示
- [ ] 中止任务确认与中止行为

## 打包产物
- [ ] 执行 `build_windows.ps1`
- [ ] 产物路径：
- [ ] SHA256（可选）：

## 已知问题
- 

## 备注
- 
"""


def main():
    parser = argparse.ArgumentParser(description="生成发布记录模板")
    parser.add_argument("--version", default="", help="版本号，例如 v1.1.0（不填则自动从 app/main.py 读取）")
    parser.add_argument("--date", default="", help="日期，例如 2026-03-27（不填则使用今天）")
    args = parser.parse_args()

    date_str = args.date.strip() or datetime.now().strftime("%Y-%m-%d")
    version = args.version.strip() or detect_version()
    if not version.startswith("v"):
        version = "v" + version

    os.makedirs(RELEASE_DIR, exist_ok=True)
    out_name = f"{date_str}_{version}.md"
    out_path = os.path.join(RELEASE_DIR, out_name)
    if os.path.exists(out_path):
        print(f"已存在：{out_path}")
        return

    content = build_template(version, date_str)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(content)
    print(f"已生成：{out_path}")


if __name__ == "__main__":
    main()
