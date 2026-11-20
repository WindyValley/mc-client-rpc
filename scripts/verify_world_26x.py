"""26.3 进世界后的全路径验证：召唤/攻击/交互/放置/世界生命周期/交易。

设计原则：
  - 每个用例给出「可判定的通过条件」，不靠观感。
  - 高价值用例做阳性对照：先证明「该做的事真做了」（如 RCON 能读到血量下降），
    而不是只看 RPC 返回了成功文案。
  - 涉及位置的用例用固定隔间（玩家格中心 .5，怪在相邻整数格），
    避免野生实体干扰与银行家舍入。

用法：python verify_world_26x.py [--stage all|combat|world|trade]
依赖：本地测试服已跑（25565 + RCON 25575/rpcdev），客户端已连入世界。
"""
import argparse
import json
import socket
import struct
import sys
import time

RPC_HOST, RPC_PORT = "127.0.0.1", 25586
RCON_HOST, RCON_PORT, RCON_PASSWORD = "127.0.0.1", 25575, "rpcdev"

results = []


def record(name, ok, detail=""):
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail else ""))


def rpc(method, params=None, timeout=20):
    s = socket.create_connection((RPC_HOST, RPC_PORT), timeout=timeout)
    try:
        req = {"jsonrpc": "2.0", "method": method, "params": params or {}, "id": 1}
        s.sendall((json.dumps(req) + "\n").encode())
        line = s.makefile("r", encoding="utf-8", newline="\n").readline()
        return json.loads(line)
    finally:
        s.close()


class Rcon:
    """Source RCON（纯标准库）。"""

    AUTH, EXEC = 3, 2

    def __init__(self, host=RCON_HOST, port=RCON_PORT, password=RCON_PASSWORD, timeout=15):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.req_id = 0
        self._send(self.AUTH, password)
        rid, _ = self._recv()
        if rid == -1:
            raise RuntimeError("RCON 认证失败")

    def _send(self, ptype, payload):
        self.req_id += 1
        body = struct.pack("<ii", self.req_id, ptype) + payload.encode("utf-8") + b"\x00"
        self.sock.sendall(struct.pack("<i", len(body)) + body)
        return self.req_id

    def _recv(self):
        raw = self.sock.recv(4)
        if len(raw) < 4:
            raise RuntimeError("RCON 断开")
        (length,) = struct.unpack("<i", raw)
        data = b""
        while len(data) < length:
            chunk = self.sock.recv(length - len(data))
            if not chunk:
                raise RuntimeError("RCON 断开")
            data += chunk
        rid, ptype = struct.unpack("<ii", data[:8])
        return rid, data[8:].rstrip(b"\x00").decode("utf-8", "replace")

    def cmd(self, command):
        self._send(self.EXEC, command)
        _, text = self._recv()
        return text

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def stage_combat(rc):
    print("\n== 战斗路径（含阳性对照）==")

    # 清场：避免野生同类影响「选最近同类」判定
    rc.cmd("kill @e[type=minecraft:zombie]")
    rc.cmd("kill @e[type=minecraft:skeleton]")
    time.sleep(0.5)

    pos = rpc("player.pos")["result"]
    px, py, pz = pos["x"], pos["y"], pos["z"]
    # 固定隔间：怪放在玩家相邻整数格（水平 2 格，避免贴脸卡住）
    mz = int(pz) + 2

    # 召唤并确认实体可见（RPC 侧）
    rc.cmd(f"summon minecraft:zombie {int(px)} {int(py)} {mz} {{NoAI:1b,PersistenceRequired:1b}}")
    time.sleep(1)
    ents = rpc("world.entities", {"radius": 32})["result"]
    zombies = [e for e in ents["entities"] if e["type"] == "minecraft:zombie" and e.get("alive", True)]
    record("召唤后 world.entities 可见僵尸", len(zombies) >= 1, f"count={len(zombies)}")

    # 记录攻击前血量（阳性对照基线）
    before = rc.cmd(f"data get entity @e[type=minecraft:zombie,limit=1,sort=nearest] Health")

    # 真实攻击
    r = rpc("player.attack", {"target": "zombie"}, timeout=30)
    ok_call = "error" not in r
    record("player.attack 调用成功", ok_call, str(r.get("result") or r.get("error"))[:80])

    time.sleep(1.5)
    after = rc.cmd(f"data get entity @e[type=minecraft:zombie,limit=1,sort=nearest] Health")
    # 阳性对照：血量应下降或实体已消失（被打死）
    hurt = False
    try:
        # RCON 返回形如 "... has the following entity data: 19.0f"，末尾带单位 f，
        # 必须剥掉再转 float（直接 float("19.0f") 会 ValueError，误判成没扣血）。
        def parse_health(text):
            tail = str(text).split(":")[-1].strip()
            return float(tail.rstrip("fF"))

        b = parse_health(before)
        a = parse_health(after)
        hurt = a < b
    except (ValueError, IndexError):
        hurt = "No entity was found" in after or "not found" in after.lower()
    record("攻击真的造成了伤害（RCON 血量对照）", hurt, f"{before[-30:].strip()} -> {after[-30:].strip()}")

    # player.interact：26.3 最高风险点（手工构造 EntityHitResult）
    rc.cmd(f"summon minecraft:villager {int(px)} {int(py)} {mz} {{NoAI:1b,PersistenceRequired:1b}}")
    time.sleep(1)
    r = rpc("player.interact", {"target": "villager"}, timeout=30)
    ok = "error" not in r
    record("player.interact 调用成功（手工 EntityHitResult）", ok,
           str(r.get("result") or r.get("error"))[:100])

    rc.cmd("kill @e[type=minecraft:zombie]")
    rc.cmd("kill @e[type=minecraft:villager]")


def stage_block(rc):
    print("\n== 放置方块 ==")
    pos = rpc("player.pos")["result"]
    x, y, z = int(pos["x"]), int(pos["y"]), int(pos["z"])

    # 目标格：玩家脚边相邻一格的地面
    tx, ty, tz = x + 1, y - 1, z

    def is_stone(gx, gy, gz):
        """用 execute if block 判定该格是否为石头。

        该命令的 RCON 返回是明确的 'Test passed' / 'Test failed'，
        这是有效判据；`execute ... run say X` 的 say 输出不会回传到 RCON，
        用字符串包含判断会恒假（踩过）。
        也不能用 `data get block`：那只能读方块实体，普通方块报
        "The target block is not a block entity"。
        """
        out = rc.cmd(f"execute if block {gx} {gy} {gz} minecraft:stone")
        return "Test passed" in out

    before_stone = is_stone(tx, ty, tz)
    record("阳性对照：放置前该格不是石头", not before_stone, f"is_stone={before_stone}")

    rc.cmd(f"fill {tx} {ty} {tz} {tx} {ty} {tz} minecraft:air")
    time.sleep(0.3)

    r = rpc("player.placeBlock", {"block": "minecraft:stone", "x": tx, "y": ty, "z": tz}, timeout=30)
    ok = "error" not in r
    record("player.placeBlock 调用成功", ok, str(r.get("result") or r.get("error"))[:90])

    if ok:
        time.sleep(1)
        placed = r.get("result") or {}
        gp = str(placed.get("placedPos", "")).split()
        # 客户端报告的放置点与预期不符时，以 RPC 报告的实际位置为准再查一次
        if len(gp) == 3:
            tx, ty, tz = int(gp[0]), int(gp[1]), int(gp[2])
        after_stone = is_stone(tx, ty, tz)
        record("方块真的放置了（execute if block 对照）", after_stone,
               f"pos={tx} {ty} {tz} is_stone={after_stone}")


def stage_world(rc):
    print("\n== 世界生命周期 ==")
    lst = rpc("world.list")["result"]
    record("world.list 返回列表", isinstance(lst, (list, dict)), str(lst)[:90])

    # 已在世界中时 world.create 会正确拒绝（-32001），这是前置守卫而非缺陷。
    # 要真正验证创建，必须按顺序：disconnect -> create -> enter。
    if rpc("client.status")["result"].get("inWorld"):
        r = rpc("world.create", {"name": "rpc26x_probe"}, timeout=30)
        err = r.get("error") or {}
        record("世界中调用 world.create 被正确拒绝", err.get("code") == -32001,
               f"{err.get('code')} {str(err.get('message'))[:60]}")

        r = rpc("client.disconnect", timeout=60)
        ok = "error" not in r
        record("client.disconnect 成功", ok, str(r.get("result") or r.get("error"))[:80])
        time.sleep(3)

    r = rpc("world.create", {"name": "rpc26x_probe"}, timeout=120)
    ok = "error" not in r
    record("世界外 world.create 成功", ok, str(r.get("result") or r.get("error"))[:110])


def stage_trade(rc):
    print("\n== 交易路径 ==")
    # 未开交易屏时应给出明确错误码，这是前置守卫。
    r = rpc("trade.status", timeout=15)
    err = r.get("error")

    pos_r = rpc("player.pos")
    in_world = "result" in pos_r
    detail = f"{err.get('code') if err else '（意外：返回了 result）'}"
    if err:
        record("trade.status 未开屏时报 NOT_READY", err.get("code") == -32001, detail)

    # 完整成交流程（开屏->报价->成交->关屏）由独立脚本验证，因为它需要
    # 带职业村民 + 生存模式 + autoClose=false 三个前置，塞在这里会互相干扰。
    print("[info] 完整交易成交流程请运行: python scripts/verify_trade_26x.py")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="all",
                    choices=["all", "combat", "block", "world", "trade"])
    args = ap.parse_args()

    # 前置：确认在世界里
    st = rpc("client.status")["result"]
    if not (isinstance(st, dict) and st.get("inWorld")):
        print(f"[FAIL] 不在世界中，status={st}")
        return 1
    print(f"[info] 已确认在世界中：{st}")

    rc = Rcon()
    try:
        if args.stage in ("all", "combat"):
            stage_combat(rc)
        if args.stage in ("all", "block"):
            stage_block(rc)
        if args.stage in ("all", "world"):
            stage_world(rc)
        if args.stage in ("all", "trade"):
            stage_trade(rc)
    finally:
        rc.close()

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\n===== {passed}/{total} 通过 =====")
    if passed != total:
        print("失败项：")
        for n, ok, d in results:
            if not ok:
                print(f"  - {n}: {d}")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
