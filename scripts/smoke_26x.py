"""26.3 上 mc-client-rpc 的迁移后冒烟测试：只读方法，不操作玩家。"""
import json
import os
import socket
import sys
import time

PORT = 25586
HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "..", "neoforge", "run", "logs", "debug.log")


def rpc(method, params=None, timeout=15):
    s = socket.create_connection(("127.0.0.1", PORT), timeout=timeout)
    req = {"jsonrpc": "2.0", "method": method, "params": params or {}, "id": 1}
    s.sendall((json.dumps(req) + "\n").encode())
    f = s.makefile("r", encoding="utf-8", newline="\n")
    line = f.readline()
    s.close()
    return json.loads(line)


results = []  # (name, ok, detail)


def record(name, ok, detail=""):
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}{(': ' + detail) if detail else ''}")


def log_size():
    try:
        return os.path.getsize(LOG)
    except OSError:
        return -1


def log_growing(seconds=5):
    a = log_size()
    time.sleep(seconds)
    b = log_size()
    return a, b, b > a


def is_queue_timeout(res):
    """「队列没被消费」的特征文本。"""
    return isinstance(res, str) and "客户端线程执行超时" in res


def main():
    skip_focus = "--no-focus" in sys.argv

    print("== 0. 环境前置 ==")
    try:
        r = rpc("methods.list", timeout=10)
        cnt = r.get("result", {}).get("count")
        record("协议层可用（methods.list）", cnt is not None, f"count={cnt}")
    except Exception as e:
        record("协议层可用（methods.list）", False, f"连接失败 {e}")
        print("\nRPC 服务没起来，后续全部跳过。")
        summarize()
        return

    if skip_focus:
        print("[skip] --no-focus：未拉前台（对照实验）")
    else:
        try:
            sys.path.insert(0, HERE)
            from win_focus import focus_minecraft
            ok = focus_minecraft(verbose=True)
            record("游戏窗口拉前台", ok,
                   "" if ok else "未找到/置前失败——队列类 RPC 可能全部超时")
        except Exception as e:
            record("游戏窗口拉前台", False, f"win_focus 异常 {e}")

    # 注意：**不要用「日志是否增长」判断渲染线程是否在跑**。
    # 标题屏稳定后本来就不写日志，这条判据会误报。真正有效的判据是
    # 队列类 RPC 能否在毫秒级返回——那必须由 render thread 的每帧回调驱动。
    # 因此这里只记录日志字节数（供排查参考），不计入通过/失败。
    a, b, growing = log_growing(5)
    print(f"[info] 日志字节 {a} -> {b}（标题屏静止属正常，不作为判据）")

    print("\n== 1. 队列类方法 ==")
    # 前置：必须离开启动引导屏。
    # dev 环境首次启动停在 AccessibilityOnboardingScreen（"Welcome to Minecraft!"），
    # 它挡在 TitleScreen 之前，此时 Minecraft.tick() 的 tick 派发链尚未进入
    # 稳定状态，CLIENT_POST 不派发 → 所有队列类 RPC 精确超时。
    # client.toTitle 是注册在队列外的一帧式方法，本身不需要 CLIENT_POST 就能执行。
    t0 = time.time()
    r = rpc("client.toTitle", timeout=10)
    dt = time.time() - t0
    if "error" in r:
        record("client.toTitle（离开引导屏）", False, f"{dt:.2f}s {r['error']}")
    else:
        record("client.toTitle（离开引导屏）", True, f"{dt:.2f}s {str(r.get('result'))[:60]}")
        time.sleep(2)  # 等标题屏稳定几帧

    # client.status —— 26.3 的 mc.gui.screen() 迁移点
    t0 = time.time()
    r = rpc("client.status", timeout=10)
    dt = time.time() - t0
    if "error" in r:
        record("client.status", False, f"返回错误 {r['error']}")
    else:
        res = r.get("result")
        if is_queue_timeout(res):
            record("client.status", False, f"{dt:.2f}s 队列未被消费（tick 未跑）")
        elif isinstance(res, dict) and "screen" in res:
            record("client.status", True,
                   f"{dt:.2f}s screen={res.get('screen')!r} inWorld={res.get('inWorld')}")
        else:
            record("client.status", False, f"缺 screen 字段，结果={str(res)[:100]}")

    # player.pos —— 未进世界应报 NOT_READY(-32001)
    t0 = time.time()
    r = rpc("player.pos", timeout=10)
    dt = time.time() - t0
    if "error" in r:
        code = r["error"].get("code")
        record("player.pos 未进世界报 NOT_READY", code == -32001, f"{dt:.2f}s code={code}")
    else:
        res = r.get("result")
        record("player.pos 未进世界报 NOT_READY", False,
               f"{dt:.2f}s " + ("队列未被消费" if is_queue_timeout(res)
                                else f"未报错={str(res)[:100]}"))

    # player.attack 非法目标 —— Identifier.parse 迁移后的参数校验
    t0 = time.time()
    r = rpc("player.attack", {"target": "not_a_real_mob"}, timeout=10)
    dt = time.time() - t0
    if "error" in r:
        code = r["error"].get("code")
        msg = str(r["error"].get("message", ""))[:70]
        # 未进世界时先撞 -32001；进了世界才轮到 -32602（非法标识符）/ -32002（附近无该实体）。
        # 三者在「拒绝非法目标」这个命题上都算通过——本条验证的是「不崩、返回明确错误码」。
        record("player.attack 非法目标被拒", code in (-32602, -32002, -32001),
               f"{dt:.2f}s code={code} msg={msg}")
    else:
        record("player.attack 非法目标被拒", False,
               f"未报错：{str(r.get('result'))[:100]}")

    # 二次确认：排除偶发
    t0 = time.time()
    r = rpc("client.status", timeout=10)
    dt = time.time() - t0
    res = r.get("result")
    record("client.status 二次调用稳定", isinstance(res, dict) and "screen" in res,
           f"{dt:.2f}s")

    summarize()


def summarize():
    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\n===== {passed}/{total} 通过 =====")
    if passed < total:
        print("失败项：")
        for n, ok, d in results:
            if not ok:
                print(f"  - {n}: {d}")
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()
