---
name: "mc-client-rpc"
description: "mc-client-rpc 操作：RPC 连接、生命周期、RCON 部署；转公开脱敏门禁。"
---

# mc-client-rpc 操作手册

在 Minecraft **客户端进程内**开 JSON-RPC 服务，外部脚本用它驱动一个真实连入服务器/存档的玩家：走位、攻击、跳跃、转头、右键、发命令、开交易。走的是**原版真实输入管线（发包）**，不是服务端伪造状态——这是它与服务端命令/探针的根本区别。

> 本手册讲「怎么用好这个工具」。用它做 mod 真机验证的领域方法论（时序判据、命令模拟陷阱、生物机制坑）在姊妹技能 **`mc-real-device-testing`**。

## 权威文档（先看这些，勿在技能里复制）

仓库根的工程文档是单一真相，技能只放引用和实操要点：

- `README.md` —— 定位、能力总览、错误码表、构建/运行、安全约束
- `docs/rpc-api.md` —— **RPC 方法契约的唯一权威**（548 行，每方法参数、返回字段、状态机、超时）。方法签名以它为准，技能不复制逐方法细节
- `docs/thread-model.md` —— render thread 任务队列模型
- `docs/input-injection.md` —— 为什么驱动按键映射而非直接改 impulse
- `docs/testing.md` —— 真机脚本组织约定
- 运行时也可发 `methods.list` 自描述获取参数 schema

## 快速上手

```bash
# 构建双端 jar；runClient 启动后停在标题屏（离线名 Dev，854×480），等脚本 connect
./gradlew :neoforge:runClient      # 或 :fabric:runClient
```

协议是**换行分隔的裸 JSON-RPC 2.0**（不是 HTTP！自写 POST 会在 recv 永久阻塞）：

```python
import socket, json
def rpc(method, params=None, timeout=30):
    s = socket.create_connection(("127.0.0.1", 25586), timeout=timeout)
    req = {"jsonrpc": "2.0", "method": method, "params": params or {}, "id": 1}
    s.sendall((json.dumps(req) + "\n").encode())
    f = s.makefile("r", encoding="utf-8", newline="\n")
    line = f.readline()          # 读一行响应后即可关
    s.close()
    return json.loads(line)

rpc("client.status")
rpc("client.connect", {"host": "127.0.0.1", "port": 25565})
rpc("player.pos")
```

完整可复用封装直接 `sys.path.insert` 引仓库脚本：`from combat_loop_test import rpc, server_rcon`（在 `scripts/` 下）。**连接参数（host/port/密码）一律显式传或走环境变量，不要依赖脚本里的任何默认主机**——通用工具不得把某个测试环境写死成默认值，忘传时会被静默导向无关环境。

## 三条通道，分工不要混

| 通道 | 默认端口 | 干什么 |
|---|---|---|
| 客户端 RPC（本工具） | 25586 | **真实玩家输入**：走/打/跳/视角/右键/命令/交易 GUI |
| 服务器 RCON | 25575（MC 默认） | OP 管理：召唤、清场、改 gamerule/配置。用 `scripts/rcon.py`（纯标准库 Source RCON） |
| 上层被测系统的调试探针（**非本工具**，使用方自带） | 自定义 | 读被测 mod 内部状态。本工具不提供也不假设它存在 |

右键/攻击/放块等交互必须走客户端 RPC 的真实路径（`gameMode.interact/attack/useItemOn`），不能用服务端探针直调 `openMenu` 之类代替——那只用于二分定位，不代表真玩家链路。

## RPC target 用裸 id

`player.interact/attack/attackNearest` 的 `target` 用**不带命名空间的裸 id**（`"zombie"`，不是 `"minecraft:zombie"`），内部在 32 格选最近同类。开场要 `kill @e[type=...]` 清野生同类，并用固定隔间（玩家在格中心 .5、怪在相邻整数格、定点），别用 `round(pos)` 现算（银行家舍入 + 野生实体干扰会超距/选错）。RCON 命令里的选择器仍用带命名空间的 `minecraft:xxx`。

## 客户端生命周期（重连/换 jar 必读）

详见 `references/client-lifecycle.md`。要点：

- **runClient 加 `--quickPlayMultiplayer` 会抢连跳屏**：资源/mod 没加载完就进服又被弹回标题。build.gradle 不配 quickPlay，启动停标题屏，用 `scripts/launch_and_connect.py`：等 RPC 就绪 → `toTitle` → 标题屏连续稳定 5s → connect。
- **状态判定读结构化字段，别匹配中文文案**：`client.status` 返回 dict（`screen`/`inWorld`/`connected` 等）。库脚本若按旧版中文字符串判「标题屏稳定」，status 结构一变就恒 False、误报 RPC 坏了。直接轮询 `screen=='TitleScreen'` 自判。
- **换本工具的 jar 顺序**：运行中的客户端锁住已加载 jar（Windows 文件锁），直接覆盖失败。顺序 = 构建 → `client.quit` 正常退出 → 覆盖 jar → 重拉。common 改动要 `:neoforge:build` 和 `:fabric:build` 各一次。
  - NeoForge 客户端：jar 复制到客户端 `mods/` 目录；
  - Fabric `:fabric:runClient`：从 loom classpath 加载，**不复制 jar**，跑的永远是最后一次构建——先重建再下结论，别把「忘重建」误判成平台差异。
- **停客户端优先 `client.quit`**（干净退出、进程自行结束、不动存档）。仅 RPC 不可达才兜底：`netstat -ano` 找 25586 LISTENING 的 PID（subprocess 读输出用 `encoding="gbk"`），然后 `subprocess.run(["taskkill", "/PID", pid, "/T", "/F"])`——list 形式从 python 调能稳定拿到 returncode。
  - **别用 `os.kill(pid, SIGTERM)` 当兜底**：Windows 上对 java 进程安静失败（进程不死），外层 `except: pass` 会把失败吞成「已杀」。判「真死了」看 `poll()` / 端口是否释放，不看有没有抛异常。
  - 也别在交互式 shell 手敲 taskkill：MSYS 会改写 `//PID` 这类参数，时灵时不灵还触发审批弹窗。
- 每轮真机测完立即关客户端，别空放吃资源；即使紧接下一轮也先关、用 launch_and_connect 重拉（约 1 分钟）。

## 缺原语就加，别绕路

客户端 RPC 缺操作（如 placeBlock）时直接给本工具加原语：写 Java（common 侧注册）→ 构建 → `javap` 确认类进 jar → quit/覆盖/重启。重启是分钟级成本，但为省重启把测试绕成 `/setblock`、`/summon`、`/damage` 等命令模拟，等于放弃真机路径——这些命令绕过服务端监听（`setPlacedBy`、结构图案 `checkSpawn`、攻击事件总线/mixin），验的是另一个命题。

## ⚠ 26.x 两个致命构建/事件坑（实测踩过，症状极具误导性）

### 坑 1：common 模块绝不能 `implementation` 依赖

**症状**：渲染循环明明在跑（帧事件连续派发 6000+ 帧），但 `Minecraft.getInstance()` **每帧都返回 null**，所有队列类 RPC 精确按 timeout 秒超时。

**根因**：`implementation project(":common")` 把 common 的 jar 放进了**普通 classpath**（`AppClassLoader`），而游戏本体跑在 NeoForge 的 `TransformingClassLoader` 里。JVM 里因此存在**两份 `net.minecraft.client.Minecraft`**，静态字段 `instance` 互不相通——游戏那份有值，mod 那份永远 null。

**判据**（一行就能定案）：

```java
McClientRpc.LOGGER.info("class={} loader={}",
    System.identityHashCode(Minecraft.class), Minecraft.class.getClassLoader());
```

两处 loader 不同 / hash 不同即中招。

**正解**：把 common 的**源码目录**并入平台模块 sourceSet，让 class 成为本模块自己的输出：

```gradle
// 平台模块（neoforge/fabric）的 build.gradle
compileOnly project(":common")
sourceSets { main { java { srcDir project(":common").file("src/main/java") } } }
```

同时**删掉** `tasks.named("jar", Jar) { from(project(":common").sourceSets.main.output) }`——源码已并入，再 from 会重复条目。

### 坑 2：不要依赖 `ClientTickEvent.CLIENT_POST` 做每帧驱动

**症状**：tick 探针日志从不出现，队列永不消费。

**根因**：26.3 的派发链是 `runTick → ticksToDo = advanceGameTime(...) → for (i < min(10, ticksToDo)) → Minecraft.tick() → 派发 CLIENT_POST`。渲染被节流、窗口失焦、加载屏阶段 `ticksToDo` 为 0 时，`Minecraft.tick()` **一次都不执行**，CLIENT_POST 自然永不触发。（注意 `advanceGameTime` 本身每 6 帧必返回 ≥1，所以这不是「永远为 0」；问题在于整条链被外层门控。）

**正解**：挂渲染帧事件，只要在出帧就一定跑，且帧率高于 20 tps，任务响应延迟更小：

```java
// NeoForge
@EventBusSubscriber(modid = MOD_ID, value = Dist.CLIENT)
public final class NeoForgeFrameTick {
    @SubscribeEvent
    public static void onRenderFrame(RenderFrameEvent.Post event) {
        ClientRpcService svc = McClientRpc.rpc();
        if (svc != null) svc.tick();
    }
}

// Fabric（26.3 的 Fabric API 已无 HudRenderCallback，用 HudElementRegistry）
HudElementRegistry.addLast(Identifier.parse(MOD_ID + ":frame_tick"),
    (graphics, delta) -> { /* 不画东西，只借每帧回调 */ });
```

`RenderFrameEvent` 会在 `Minecraft` **构造函数内**（加载屏首帧）就开始派发，此时 `instance` 尚未赋值，所以每帧入口必须判空：

```java
public void tick() {
    if (Minecraft.getInstance() == null) return;   // 构造期首帧
    ...
}
```

### 附带坑：mod 构造期不得取实例

`private final Minecraft mc = Minecraft.getInstance()` 在字段初始化时执行，那时必定是 null，会永久锁死并让后续所有 `mc.xxx` 抛 NPE。一律用访问器 `private static Minecraft mc() { return Minecraft.getInstance(); }`。

### 附带坑：本机 OpenGL 后端卡死

26.3 的 `GlStateManager.clearGlErrors()` 是 `while (GL33C.glGetError() != 0) {}`。本机 GPU 驱动持续报 GL 错误时，Render thread 会永久卡在该循环，`Minecraft.tick()` 与渲染帧事件全停（jstack 可见 `RUNNABLE` 且 cpu 时间暴涨）。绕法：`--graphicsBackend=vulkan`（原版启动参数，双端通用）。**两端 build.gradle 都要加 `-PgfxBackend` 开关**：读 `project.findProperty("gfxBackend")`，非空就 `programArgs "--graphicsBackend", gfx`；只给 neoforge 加会让 Fabric 端继续卡在 GL 循环、误判为平台差异。

## 加原语的实现纪律（详见 `docs/thread-model.md`）：

- MC 客户端状态只能在 render thread 访问；网络线程的请求经任务队列切到**渲染帧回调**执行（26.x 用 `RenderFrameEvent.Post` / Fabric `HudElementRegistry`，不用 `CLIENT_POST`，见上方坑 2）。
- **绝不在 render thread 上 `future.get()` 阻塞等死锁**。跨多帧高级指令（attackNearest）：render thread 上只做「瞬间设目标」立即返回，后续 tick 驱动寻路/攻击，RPC 线程在外侧等 future。
- moveTarget 到达门槛要比 attackTarget 触发门槛留缓冲（如 reach-0.5 vs reach-0.2），否则刚到就停、永远触发不了攻击。

## `trade.select` 的隐含动作（决定调用顺序）

`trade.select(index)` 内部是 `setSelectionHint(index)` + **`tryMoveItems(index)`** + 发 `ServerboundSelectTradePacket`——**货币是在 select 那一刻从背包搬进货币槽的**。所以货币必须先到背包再 select；反过来做，`trade.take` 点的是空产物槽，`uses` 恒 0 却全程无报错。

交易 GUI 的三条前置（有职业、生存模式、`autoClose`）与成交判据（`uses` 增长、`player.state` 无背包字段）属验证方法论，见 `mc-real-device-testing` 的「交易 GUI 测试」一节，不在此重复。

## 任务队列没被消费时的诊断顺序（精确超时 = 没 tick）

RPC 方法分两类，先做这个二分，一次就能定位故障域：

- **协议层**（`methods.list`，在 RPC 线程直接算，不进队列）
- **任务队列**（`client.status`/`player.*`/`trade.*`/`world.*`，投进队列等 render thread 消费）

步骤：

1. 调 `methods.list`。**秒回（0.0x s）说明协议层、socket、分发器、方法注册都正常**，故障在 render thread 侧。
2. 调任一队列方法。**恰好卡在它声明的 timeout 值**（如 `client.status` 恒为 3.00s、两次完全一致）→ 这不是「慢」，是**队列从没被消费**。真正卡顿会是不规则耗时，不会是整齐的 timeout 值。
3. 判 render thread 状态**用 `jstack <pid>` 看 Render thread 的栈**：停在 `FramerateLimiter.limitDisplayFPS` = 健康（正常限帧等待，不是卡死）；卡在 `GlStateManager.clearGlErrors` 的 `glGetError` 循环 = GL 后端死循环。
   - **不要用「日志字节数不增长」判断渲染是否在跑**：标题屏稳定后本来就不写日志，这条判据会假红（曾据此误判渲染停摆，白绕一圈）。
4. render thread 健康但队列仍不消费 → **按顺序查下面两个 26.x 坑**：类副本（坑 1）→ 事件通道（坑 2）。两者的症状都是「渲染正常 + 所有队列方法精确超时」，先查这两条再怀疑别的。

**机制（26.3 字节码实证；1.21.1 同构，不是 26.x 引入的）**：

```java
// Minecraft.runTick
ticksToDo = advanceGameTime ? deltaTracker.advanceGameTime(now) : 0;
for (i = 0; i < Math.min(10, ticksToDo); i++) this.tick();
// Minecraft.tick() 末尾：
if (gameLoadFinished) ClientHooks.fireClientTickPost();   // → ClientTickEvent.CLIENT_POST
```

**`ticksToDo <= 0` 时 `tick()` 一次都不跑，`CLIENT_POST` 不派发，任务队列永远不消费。**

**`ticksToDo` 只是最外层门控，26.x 上常见根因是下面两个坑**（都表现为「渲染正常 + 队列精确超时」，别停在窗口/失焦这类浅层解释上）：

- **坑 1（common 用 `implementation`）** → `Minecraft.getInstance()` 每帧返 null。判据：打印 `System.identityHashCode(Minecraft.class)` 及其 classloader，与游戏侧不一致即中招。
- **坑 2（驱动挂在 `CLIENT_POST`）** → 事件根本不派发。判据：在每帧入口打一次日志，从不出现即中招；改挂渲染帧事件。

窗口失焦（`pauseOnLostFocus:true`）确实也能让 `ticksToDo` 为 0，但它只是**次要**嫌疑。事件订阅日志里出现 `Subscribing ... ClientTickEvent$Post to the game event bus` 只证明**订阅注册成功**，不证明事件被派发——别拿它排除坑 2。

诊断脚本：`scripts/probe_rpc_tick.py`（一次跑完上面三步：协议层耗时 / 日志增长 / 队列方法耗时）。

## 错误码（速查，完整以 README/rpc-api 为准）

-32700 解析失败（含批量数组）｜-32600 无效请求（缺 method/params 非对象）｜-32601 未知方法｜-32602 参数非法｜-32000 超时｜-32001 未就绪（未进世界/被界面拦/没开交易屏）｜-32002 目标或存档不存在｜-32003 超出触及范围（`data` 含 distance/reach，先 moveToward）｜-32004 操作忙（同类高级会话进行中）｜-32603 其他内部异常。业务错误区间 -32000~-32099。

## 作为附加 mod 接到任意客户端

构建双端 jar 时注意：`common` 源码已并入平台模块，**必须**重建平台 jar（`./gradlew :neoforge:build`、`:fabric:build`），不能只跑 `:common:jar`——后者已不是运行时加载产物。

本工具是独立 mod：把构建出的 `mc-client-rpc-<v>.jar` 放进被测客户端 `mods/`，从**那个客户端**的入口启动即监听 25586。不要从本工程的 runClient 去验业务（本工程 runClient 的 classpath 只有驱动 mod + architectury，是纯净客户端）。

- 「装了被测 mod 但客户端分支零干预」与「纯原版客户端」是两个命题。后者可用本工程自己的 runClient（runtime classpath 无被测 mod）连对方服务器复验。
- 服务**默认只绑 127.0.0.1、无鉴权**，是测试设施：任何本机能连 25586 的进程都能操控角色。勿暴露公网；远程连需显式改绑并自带网络防护。

## 参考

- `references/client-lifecycle.md` —— 启动/标题屏状态机、quickPlay、jar 替换、停客户端、纯净客户端模式
- `references/rcon-direct.md` —— Source RCON 直连脚本用法、密码处理
- `references/deploy-and-verify.md` —— 构建 jar 部署到测试服的一键流程与防假通过核对
- `references/public-release-scrub.md` —— 转公开仓库前的脱敏验收门禁（含扫描脚本 `scripts/scrub_scan.py`：通用模式内置，项目私值走 `--patterns-file`、清单勿入仓库）
- `scripts/probe_rpc_tick.py` —— 协议层 vs 任务队列二分探针（判断「没 tick」还是「代码坏了」）
