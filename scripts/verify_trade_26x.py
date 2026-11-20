"""在本地创造世界（单机存档）里验证交易 GUI 全流程。

前置：
  - 客户端已连入/创建了带作弊的单机世界（world.create 需 allowCheats=true，
    否则 summon/give 会被当成聊天，服务端不执行）。
  - 玩家需处于生存模式：创造模式下原版对村民的交互不走开交易屏路径。

三个原版机制（都不是 RPC 缺陷，脚本必须按此准备前置条件）：
  1. 无职业村民 getOffers() 为空，Villager.mobInteract 直接 return CONSUME，
     永远不开交易屏（源码 Villager.java:254-263）。summon 时必须带
     VillagerData 指定 profession。
  2. player.interact 的 autoClose 默认 true，成功后立刻关屏；
     要接着读 trade.status 必须显式传 autoClose=false。
  3. 成交判据不能看返回文案，要看报价的 uses 增长（服务端权威状态）。

用法：python verify_trade_26x.py
"""
import json
import socket
import sys
import time

RPC_HOST, RPC_PORT = "127.0.0.1", 25586
results = []


def record(name, ok, detail=""):
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail else ""))


def rpc(method, params=None, timeout=40):
    s = socket.create_connection((RPC_HOST, RPC_PORT), timeout=timeout)
    try:
        req = {"jsonrpc": "2.0", "method": method, "params": params or {}, "id": 1}
        s.sendall((json.dumps(req) + "\n").encode())
        line = s.makefile("r", encoding="utf-8", newline="\n").readline()
        return json.loads(line)
    finally:
        s.close()


def call(method, params=None, timeout=40):
    """返回 (ok, value)；error 时 value 是错误对象。"""
    r = rpc(method, params, timeout)
    if "error" in r:
        return False, r["error"]
    return True, r.get("result")


def offer_uses(offers, index):
    for o in offers or []:
        if o.get("index") == index:
            return o.get("uses")
    return None


def main():
    ok, st = call("client.status")
    if not ok or not st.get("inWorld"):
        print(f"[FAIL] 不在世界中：{st}")
        return 1
    print(f"[info] inWorld={st.get('inWorld')}")

    # 创造模式不开交易屏，先切生存
    call("player.command", {"cmd": "gamemode survival"})
    time.sleep(1)

    # 清旧村民，召唤带职业的村民
    call("player.command", {"cmd": "kill @e[type=minecraft:villager]"})
    time.sleep(1)
    pos = rpc("player.pos")["result"]
    px, py, pz = int(pos["x"]), int(pos["y"]), int(pos["z"])
    summon = (f'summon minecraft:villager {px} {py} {pz + 2} '
              f'{{NoAI:1b,PersistenceRequired:1b,VillagerData:'
              f'{{profession:"minecraft:farmer",level:2,type:"minecraft:plains"}}}}')
    call("player.command", {"cmd": summon})
    time.sleep(2)

    ents = rpc("world.entities", {"radius": 32})["result"]
    villagers = [e for e in ents["entities"] if e["type"] == "minecraft:villager"]
    record("带职业村民已生成且 RPC 可见", len(villagers) >= 1, f"count={len(villagers)}")
    if not villagers:
        print("[FAIL] 村民没生成，交易用例无法继续")
        return 1

    # 开交易屏（autoClose=false，否则成功后立刻被关掉）
    ok, v = call("player.interact", {"target": "villager", "autoClose": False}, timeout=40)
    record("player.interact 打开交易屏", ok, str(v)[:120])
    time.sleep(2)

    screen = (rpc("client.status")["result"] or {}).get("screen")
    record("界面确实是 MerchantScreen", screen == "MerchantScreen", f"screen={screen}")

    ok, v = call("trade.status", timeout=20)
    offers = (v or {}).get("offers") if ok else None
    record("trade.status 返回报价", ok and bool(offers),
           f"offerCount={(v or {}).get('offerCount')}" if ok else str(v)[:100])
    if not offers:
        print("[FAIL] 没有报价，无法验证成交")
        return 1

    # 关键前置：必须先补足货币物品，**再**调 trade.select。
    # trade.select 内部的 tryMoveItems(index) 会在调用那一刻把货币挪进货币槽；
    # 若那时背包里没有货币，货币槽就是空的，之后 take 点击结果槽是空操作、
    # uses 不会增长（实测表现为 take 正常返回但 uses 恒为 0）。
    first = next((o for o in offers if o.get("index") == 0), None) or {}
    cost_a = str(first.get("costA") or "")
    cost_a_count = int(first.get("costACount") or 0)
    cost_b = str(first.get("costB") or "")
    cost_b_count = int(first.get("costBCount") or 0)
    if cost_a and cost_a_count:
        call("player.command", {"cmd": f"give Dev {cost_a} {cost_a_count * 4}"})
    if cost_b and cost_b_count:
        call("player.command", {"cmd": f"give Dev {cost_b} {cost_b_count * 4}"})
    time.sleep(1.5)
    print(f"[info] 已补足货币: {cost_a}×{cost_a_count * 4}"
          + (f", {cost_b}×{cost_b_count * 4}" if cost_b else ""))

    ok, v = call("trade.select", {"index": 0}, timeout=20)
    record("trade.select 选择第 0 项", ok, str(v)[:80])
    uses_before = offer_uses(offers, 0)
    print(f"[info] 成交前 uses={uses_before}")

    ok, v = call("trade.take", timeout=30)
    record("trade.take 执行", ok, str(v)[:100])
    time.sleep(1.5)

    ok, vs = call("trade.status", timeout=20)
    uses_after = offer_uses((vs or {}).get("offers"), 0) if ok else None
    record("成交后 uses 增加（服务端权威对照）",
           uses_after is not None and uses_before is not None and uses_after > uses_before,
           f"{uses_before} -> {uses_after}")

    ok, v = call("trade.close", timeout=15)
    record("trade.close 关闭交易屏", ok, str(v)[:60])

    passed = sum(1 for _, o, _ in results if o)
    total = len(results)
    print(f"\n===== {passed}/{total} 通过 =====")
    if passed != total:
        print("失败项：")
        for n, o, d in results:
            if not o:
                print(f"  - {n}: {d}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
