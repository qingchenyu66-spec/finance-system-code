#!/bin/bash
# 把同事提交到 GitHub 的最新代码同步到本地部署，并重启服务。
# 令牌从桌面 docx 文档读取，通过请求头传给 git，无需交互输入密码。
# 前提：同事已把改动 push 到 origin 的 main 分支。
# 用法：在任意空闲终端执行 bash scripts/sync-and-restart.sh
set -euo pipefail
ROOT="/Users/aidiya/WorkBuddy/2026-11-28-20-57-41/financial-system"
TOKEN_DOC="/Users/aidiya/Desktop/工作流/财务AI工具 github 个人经典令牌.docx"
cd "$ROOT"

echo "== 1/3 拉取同事最新代码 =="
/usr/bin/python3 - "$TOKEN_DOC" "$ROOT" <<'PY'
import sys, re, zipfile, base64, subprocess
doc, root = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(doc) as z:
    xml = z.read("word/document.xml").decode("utf-8", "ignore")
tokens = re.findall(r"(?:ghp_|github_pat_)[A-Za-z0-9_]+", re.sub(r"<[^>]+>", "", xml))
if not tokens:
    sys.exit("未找到 GitHub 令牌，请检查文档内容")
cred = base64.b64encode(("x-access-token:" + tokens[0]).encode()).decode()
cmd = ["git", "-C", root,
       "-c", "http.extraheader=Authorization: Basic " + cred,
       "-c", "credential.helper=",
       "pull", "--ff-only", "origin", "main"]
r = subprocess.run(cmd, text=True)
sys.exit(r.returncode)
PY

echo "== 2/3 重启本地服务 =="
bash scripts/finance-restart.sh

echo "== 3/3 完成，本地部署已更新 =="
