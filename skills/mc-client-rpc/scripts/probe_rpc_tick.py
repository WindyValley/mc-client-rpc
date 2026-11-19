#!/usr/bin/env python3
"""RPC 任务队列二分探针：区分「render thread 没在 tick」与「操控代码坏了」。

用法：客户端已启动并监听 25586 时运行。
    python probe_rpc_tick.py [--port 25586] [--log <debug.log 路径>] [--pid <客户端 PID>]

三步判据：
  1. methods.list 秒回  → 协议层/socket/分发器/注册都正常，故障在 render thread 侧
  2. debug.log 8s 不增长 → 渲染循环没产出
  3. 队列方法恰好卡满 timeout（两次完全一致）→ 队列从没被消费（不是「慢」）

CPU 在涨而日志不涨 = 进程活着但没 tick（不是死锁）→ 先查窗口是否在后台
（options.txt 的 pauseOnLostFocus:true 会让 ticksToDo 恒为 0）。
"""
import argparse
import glob
import json
import os
import socket
import subprocess
import sys
import time


def rpc(method, params=None, timeout=30, port=25586):
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    req = {"jsonrpc": "2.0", "method": method, "params": params or {}, "id": 1}
    s.sendall((json.dumps(req) + "\n").encode())
    f = s.makefile("r", encoding="utf-8", newline="\n")
    line = f.readline()
    s.close()
    return json.loads(line) if line else {"error": "empty response"}


def find_log(explicit=None):
    if explicit:
        return explicit if os.path.exists(explicit) else None
    pats = ["**/run/logs/debug.log", "**/logs/debug.log"]
    for pat in pats:
        hits = glob.glob(pat, recursive=True)
        if hits:
            return max(hits, key=os.path.getmtime)
    return None


def listen_pid(port):
    try:
        out = subprocess.run(["netstat", "-ano"], capture_output=True,
                             encoding="gbk", errors="replace").stdout
    except Exception:
        return None
    for line in out.splitlines():
        if f":{port}" in line and "LISTENING" in line.upper():
            parts = line.split()
            if parts and parts[-1].isdigit():
                return parts[-1]
    return None


def cpu(pid):
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", f"(Get-Process -Id {pid}).CPU"],
            capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip()
        return float(out)
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=25586)
    ap.add_argument("--log", default=None)
    ap.add_argument("--pid", default=None)
    ap.add_argument("--queue-method", default="client.status")
    args = ap.parse_args()

    verdict = []

    print("== 1. \u534f\u8bae\u5c42\uff08\u4e0d\u8d70\u961f\u5217\uff09==")
    t0 = time.time()
    try:
        r = rpc("methods.list", timeout=10, port=args.port)
        dt = time.time() - t0
        cnt = (r.get("result") or {}).get("count")
        print(f"   methods.list {dt:.2f}s, count={cnt}, error={'error' in r}")
        if cnt and dt < 1.0:
            verdict.append("协议层 OK \u2192 \u6545\u969c\u5728 render thread \u4fa7")
        else:
            verdict.append("\u534f\u8bae\u5c42\u4e5f\u4e0d\u6b63\u5e38 \u2192 \u5148\u67e5\u670d\u52a1\u662f\u5426\u771f\u542f\u52a8")
    except Exception as e:
        print(f"   \u8fde\u63a5\u5931\u8d25: {e}")
        print("[\u7ed3\u8bba] RPC \u670d\u52a1\u4e0d\u53ef\u8fbe\uff0c\u5148\u67e5\u5ba2\u6237\u7aef\u662f\u5426\u5728\u8fd0\u884c/\u7aef\u53e3")
        return 1

    print("\n== 2. render thread \u662f\u5426\u5728 tick ==")
    log = find_log(args.log)
    if log:
        s1 = os.path.getsize(log)
        time.sleep(8)
        s2 = os.path.getsize(log)
        print(f"   {os.path.basename(log)} {s1} -> {s2} ({'\u589e\u957f\u4e2d' if s2 > s1 else '\u505c\u6b62'})")
        if s2 <= s1:
            verdict.append("debug.log \u4e0d\u589e\u957f = \u6e32\u67d3\u5faa\u73af\u6ca1\u4ea7\u51fa")
    else:
        print("   \u672a\u627e\u5230 debug.log\uff0c\u7528 --log \u6307\u5b9a")

    pid = args.pid or listen_pid(args.port)
    if pid:
        c1 = cpu(pid)
        time.sleep(6)
        c2 = cpu(pid)
        if c1 is not None and c2 is not None:
            print(f"   PID {pid} CPU {c1:.1f} -> {c2:.1f} (delta {c2 - c1:+.1f}s)")
            if c2 > c1 and (s2 <= s1 if log else False):
                verdict.append("CPU \u5728\u6da8\u800c\u65e5\u5fd7\u4e0d\u6da8 = \u8fdb\u7a0b\u6d3b\u7740\u4f46\u6ca1 tick\uff08\u975e\u6b7b\u9501\uff09")

    print(f"\n== 3. \u961f\u5217\u65b9\u6cd5 {args.queue_method} ==")
    t0 = time.time()
    r = rpc(args.queue_method, timeout=30, port=args.port)
    dt = time.time() - t0
    print(f"   \u8017\u65f6 {dt:.2f}s, \u8fd4\u56de: {json.dumps(r, ensure_ascii=False)[:220]}")
    res = r.get("result")
    if isinstance(res, str) and "\u8d85\u65f6" in res:
        verdict.append("\u961f\u5217\u65b9\u6cd5\u62a5\u8d85\u65f6 \u2192 \u961f\u5217\u4ece\u6ca1\u88ab\u6d88\u8d39\uff08\u4e0d\u662f\u300c\u6162\u300d\uff09")
    elif isinstance(res, dict):
        verdict.append("\u961f\u5217\u6b63\u5e38\u6d88\u8d39 \u2192 \u63a7\u5236\u5668\u94fe\u8def\u53ef\u7528")
    else:
        verdict.append(f"\u961f\u5217\u65b9\u6cd5\u8fd4\u56de\u5f02\u5e38: {str(res)[:80]}")

    print("\n== \u5224\u65ad ==")
    for v in verdict:
        print("  -", v)
    print("\n[\u4e0b\u4e00\u6b65] \u82e5\u5224\u4e3a\u300c\u6ca1 tick\u300d\uff1a\u5148\u628a\u7a97\u53e3\u5207\u56de\u524d\u53f0\u91cd\u6d4b"
          "\uff08options.txt \u7684 pauseOnLostFocus:true \u4f1a\u8ba9 ticksToDo \u6052\u4e3a 0\uff09\uff0c"
          "\u4e0d\u8981\u6539\u4e8b\u4ef6\u67b6\u6784\u3002")
    return 0


if __name__ == "__main__":
    sys.exit(main())
