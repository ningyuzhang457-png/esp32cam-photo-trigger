# -*- coding: utf-8 -*-
"""用 GitHub API 强制 IPv4 同步本地 commit 到私有仓库（绕开本机 git/schannel 卡死）。"""
import base64, json, os, socket, subprocess, sys, time, urllib.request, urllib.error

_orig_gai = socket.getaddrinfo
def _ipv4_only(host, port, family=0, type=0, proto=0, flags=0):
    return _orig_gai(host, port, socket.AF_INET, type, proto, flags)
socket.getaddrinfo = _ipv4_only

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
REPO = "ningyuzhang457-png/esp32cam-photo-trigger"
API = "https://api.github.com/repos/" + REPO

def get_cred():
    p = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n",
                       text=True, capture_output=True)
    d = dict(line.split("=", 1) for line in p.stdout.splitlines() if "=" in line)
    return d["username"], d["password"]

def req(method, path, body=None, token=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/vnd.github+json",
               "User-Agent": "esp32cam-sync",
               "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if data is not None:
        headers["Content-Type"] = "application/json"
    r = urllib.request.Request(API + path, data=data, headers=headers, method=method)
    for attempt in range(6):
        try:
            with OPENER.open(r, timeout=30) as f:
                raw = f.read()
                return json.loads(raw.decode("utf-8")) if raw else {}
        except urllib.error.HTTPError as e:
            txt = e.read().decode("utf-8", "replace")
            if e.code in (403, 429) and attempt < 5:
                wait = 15 * (attempt + 1)
                print("  rate-limited, wait %ds" % wait, flush=True)
                time.sleep(wait)
                continue
            raise RuntimeError("HTTP %d %s: %s" % (e.code, path, txt[:400]))
        except Exception as e:
            if attempt < 5:
                print("  retry %d: %s" % (attempt, e), flush=True)
                time.sleep(2)
                continue
            raise
    raise RuntimeError("failed: " + path)

def git(*args):
    return subprocess.check_output(["git"] + list(args), text=True, encoding="utf-8")

def main():
    user, token = get_cred()
    local_sha = git("rev-parse", "HEAD").strip()
    base_sha = git("rev-parse", "HEAD~1").strip()
    remote = req("GET", "/git/refs/heads/main", token=token)
    remote_sha = remote["object"]["sha"]
    print("local=%s base=%s remote=%s" % (local_sha[:8], base_sha[:8], remote_sha[:8]), flush=True)
    if remote_sha == local_sha:
        print("ALREADY_UP_TO_DATE", flush=True)
        return

    commit = req("GET", "/git/commits/" + remote_sha, token=token)
    base_tree = commit["tree"]["sha"]

    # 变更集相对本地 HEAD~1；base_tree 用远端最新 tree，保证不丢远端已有提交
    # ★ core.quotepath=false 必须有，否则中文路径被转义成八进制导致 isfile 失败
    diff = git("-c", "core.quotepath=false", "diff", "--name-status", "--no-renames",
               base_sha, local_sha).splitlines()
    rtree = req("GET", "/git/trees/" + commit["tree"]["sha"] + "?recursive=1", token=token)
    rmap = {e["path"]: e["sha"] for e in rtree["tree"] if e["type"] == "blob"}
    print("changed files:", len(diff), "remote blobs:", len(rmap), flush=True)
    entries = []
    for line in diff:
        parts = line.split("\t")
        status, path = parts[0], parts[-1]
        if status.startswith("D"):
            if path in rmap:
                entries.append({"path": path, "mode": "100644", "type": "blob", "sha": None})
            continue
        if not os.path.isfile(path):
            print("  skip missing", path, flush=True)
            continue
        local_blob = git("rev-parse", "HEAD:" + path).strip()
        if rmap.get(path) == local_blob:
            print("  same      %s" % path, flush=True)
            continue
        raw = open(path, "rb").read()
        b = req("POST", "/git/blobs", {"content": base64.b64encode(raw).decode("ascii"),
                                       "encoding": "base64"}, token=token)
        entries.append({"path": path, "mode": "100644", "type": "blob", "sha": b["sha"]})
        print("  blob %7d  %s" % (len(raw), path), flush=True)
        time.sleep(0.15)
    if not entries:
        print("NOTHING_TO_SYNC", flush=True)
        return

    tree = req("POST", "/git/trees", {"base_tree": base_tree, "tree": entries}, token=token)
    msg = git("log", "-1", "--pretty=%B").strip()
    new_commit = req("POST", "/git/commits",
                     {"message": msg, "tree": tree["sha"], "parents": [remote_sha]}, token=token)
    req("PATCH", "/git/refs/heads/main", {"sha": new_commit["sha"], "force": False}, token=token)
    print("PUSH_OK", new_commit["sha"][:8], flush=True)

if __name__ == "__main__":
    main()
