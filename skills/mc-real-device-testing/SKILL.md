---
name: "mc-real-device-testing"
description: "用 mc-client-rpc 做 MC mod 真机验证：时间/NBT/几何/命令模拟陷阱与真机配方。"
---

# MC mod 真机自动化测试方法论

用真实客户端输入驱动玩家，在**真实服务器 + 真实机制**上验证 mod 行为，而不是在单测里模拟。配套工具是 `mc-client-rpc`（姊妹技能，讲连接协议与客户端操控）；本技能讲「怎么设计真机验证才不被假证据骗」。

## 第一原则：命令模拟和真机制有差距，单测全绿≠真机对

这是全部坑的总根源。`/damage`、`/summon`、`/setblock`、服务端直调方法都在**绕过**真实玩家链路，会跳过服务端事件总线、结构图案匹配、物品回调等环节。典型后果：

- `/damage` 造的 `DamageSource.getEntity()` 不是 `Player`，且可能绕过 `LivingHurtEvent`——挂在「玩家攻击」上的 mixin/判定根本不执行（详见 `references/command-vs-real-input.md`）。
- `/setblock` 不触发方块放置回调；`/summon` 直接实体化，跳过结构图案 `checkSpawn` 和出生阶段。
- 这些命题纯 JUnit 测不出，**必须真机打一次**。能用 runClient + 脚本真机验证，就不要说「无法真机测试」。

判断标准：要验证的是「玩家真实操作 X 时系统如何响应」，就必须走真实输入路径（客户端 RPC 的 attack/interact/useItemOn/键映射），服务端命令只用于布置场景和读状态。

### 失败先分类：前置不满足 / 判据写错 / 真缺陷

自动化脚本报 FAIL 时，先拿返回码与现场证据三分，别直接当成被测代码缺陷：

- **前置不满足**：RPC 返回的是**守卫错误码**，那就是正确行为。典型：已在世界时 `world.create` 返回 -32001（「先 disconnect 再创建」）、未进世界时 `player.pos` 返回 -32001、非法参数 -32602。把守卫码归成 FAIL 是判据写错，不是缺陷。
- **判据写错**：用了不存在的字段（如假定 `player.state` 带背包）、拿客户端预测值当服务端权威、拿「日志是否增长」当「渲染是否在跑」（标题屏本来就不写日志）。
- **真缺陷**：只有排除了前两类、且有服务端权威对照证据时才归因代码。

本次迁移中真实出现的假失败清单（模式可复用）：世界中 create 被正确拒绝、无职业村民不开交易屏、创造模式不开交易屏、先 select 后 give 导致 `uses` 恒 0、用不存在的背包字段判成交、拿日志不增长当渲染卡顿。

## 判据以服务端权威为准，客户端回读只当信息项

- 攻击是否命中：客户端 RPC 返回的 `hit` 是延迟若干 tick 后回读的**客户端预测血量**，同帧几乎恒 false，Fabric 上还有血量同步时序假阴性。以服务端 `data get entity <e> Health`（`limit=1`）+ 玩家实际掉血 + 被测 mod 的服务端状态为准。
- 玩家本地血量发包后不立即更新；「玩家没掉血」要区分真被拦截 vs 怪还没进入攻击条件，必要时用「打一拳触发反击」做阳性对照。
- 客户端同帧读不到跨 tick 才到的状态：开屏包、血量同步都晚一帧。右键后登记 pending，等约 5 tick（~250ms）再读 `mc.screen`/血量组装结果。
- 服务端探针与客户端现象矛盾时**信服务端**（如实体被 tp 没了客户端留虚影，攻击照报距离却打空）。
- **「玩家被打死」是最强反击证据，不是失败**：玩家死亡后怪丢目标、anger 类探针读 NONE 是死亡的正常后果，别把死后 NONE 记成「归因缺失」而误报 FAIL。归因在**受击 tick** 即写入：命中后立刻读一次，再看观察窗内是否**出现过**目标归因 + 玩家首次掉血（含被打死）即判反击成立，别只靠窗口尾的终值读数。

## 时间机制：先分清判据用哪个时钟

- `getGameTime()` 单调，睡觉和任何 `/time` 都不改它；`getDayTime()` 才被睡觉与 `/time` 快进（同走 `ServerLevel#setDayTime`）。
- 以 gameTime 为准的判定（冷却、固定间隔）：把配置周期临时调小（如 1 天→约 6 秒），实机等过周期验在线路径。
- 以自然日/dayTime 为准的判定：用 `/time add 24000` 定向驱动，增量可靠保证 day+1 而 gameTime 几乎不动。探针**同时回显两个时钟即成双判据**（day+1 且 gameTime 推进≪24000 ⇒ 走的是自然日腿）。
- **不要用 `/time set` 验跨天**：它是绝对值跳跃，天数可能倒退。整数天/边界的纯逻辑交单测。
- 真人睡觉过夜见 `references/real-sleep-overday.md`（SleepTimer 判据、daytime 回卷、锚点时序）。

## 验持久化/NBT 往返要真卸载区块

只在原地等，区块不卸载，验不到存档路径。把玩家 tp 到远处（如 512 格，落点先铺地板），轮询服务端探针直到 loaded 实体里找不到目标（=区块已存盘卸载），再回来读状态。「tp 后探针找不到」本身就是卸载完成的判据，不是错误。重置离线玩家存档时，`playerdata/<uuid>.dat` 和回滚留下的 `.dat_old` 要一起移走，否则服务端仍读到旧档。

## 几何与定点：NoAI、距离窗口、定身纪律

- **定点首选 `NoAI:1b` 召唤**：怪不漂移、不扑腾、不窒息，几何锁在整数格。小碰撞箱用 1 格高封闭隔间，大碰撞箱用 NoAI 开放平台。但**要测 AI 反击/寻路时绝不能 NoAI**——连攻击 goal 一起停了。**不动被观察的怪，动玩家**：定位/接近阶段可把怪 `tp` 回锚点，但拳头命中进入反击观察窗后绝不能再 tp 怪——会把正在寻路反击的怪从玩家身边拽走，掉血窗口全空却误判「没反击」；改为每 ~1s 把**玩家** tp 到怪身边（女巫等喝迅捷拉开距离的怪也贴得住，不扭曲怪 AI，近战/喷溅反击都能真实落到玩家）。
- **距离类断言卡在「自身阈值 < 距离 < 原版属性」窗口**：任何「拉远触发某距离判定」先查目标生物的 `FOLLOW_RANGE` 等属性，把测试距离夹在 mod 阈值与原版值之间。例如要触发 >32 的脱战，而僵尸 follow_range=35，tp 到 45/36 会让原版 `NearestAttackableTargetGoal` 当 tick 清空 target，正确距离是 34。
- **边界值不要贴线**：球形/方形距离判定有实体碰撞箱中心 ±0.5 浮动，硬断言距离离配置阈值至少留明显差值（经验上 ≥2 格）。阈值 4 格就用 2 格（必中）和 8 格（必不中），不要用 4。
- **减速定身只冻观察者，不冻要出手的攻击者**：给所有怪上高倍 slowness（如 255）会把攻击者移速压残，击退后冲不回近战范围，造成「反击掉血」假阴性。同族示警在受击瞬间按出生位置判定、距离脱战在 tp 当 tick 判定，都不需要冻怪。真要固定多怪位置，只冻纯观察用的怪，被打者保留全速（或召贴脸 dx=0 让击退后仍在近战范围）。
- 攻击/交互目标放玩家约 1.5 格外：distance 0 时射线选不中实体。多个同类时，要打的目标必须比其他个体更近，否则 attackNearest 会选错。大碰撞箱怪（Size≥2 的史莱姆/岩浆怪）贴 1.5 格会碰撞挤压把玩家压掉血——「中立不掉血」断言的对峙距离给 ≥3.5 格，否则贴身挤压掉血伪装成中立化失败。
- **反作弊**：`allow-flight=false` 下不要 tp 玩家到高空（y=300 判浮空）或基岩层下（y=-60 判 Flying is not enabled）。短距离、同高度、落点有地板的 tp 可靠；配合关自然刷怪 + 清场隔离，不存在「传送到隔离盒」的方案。清平台别在 finally 拆玩家脚下地板（会摔出世界断连），只清上方残块或先把玩家 tp 到落脚点。

## 召唤特殊生物：/summon 不是万能的

- **监守者（Warden）不能 /summon**：summon 出的约 5s 后钻地自灭（生成原因非 TRIGGERED，跳过 emerging 状态机），NoAI 也挡不住。自然召唤：直道放 `sculk_shrieker[can_summon=true]`（blockstate，用 `execute if block` 判定），玩家在直道上**直线来回走动**攒 STEP 振动（贴墙画圈无位移不触发；周期性 tp 不产生 STEP 会打断；瞬时 180° 掉头触发移动去同步会被橡皮筋拉停）。warning 1→4 约 40s，首个有效尖叫前常有 15–20s 静默（方块 warning 显示 0 别误判）。钻出期间只 tp 玩家保位，绝不 tp 怪。前置 `gamerule doWardenSpawning true` + 非和平难度。平台铺**三层厚**石板，否则它会钻到薄板下面。自然召唤的没有 CustomName，钻出结束后再 `data merge` 命名并**回读** `execute if entity` 确认（merge 回显成功≠落地），写重试循环。
- **凋灵（Wither）等结构图案生物**：`/summon` 跳过 BlockPattern，没有 Invul≈220t 无敌倒计时、没有出生爆炸和侧头索敌阶段。要验真实出生路径用 `player.placeBlock` 放最后一个骷髅头（走真实 `useItemOn`，触发 `setPlacedBy`/`checkSpawn`）。出生爆炸炸死附近玩家是「爆炸保留」的判据而非事故，但后续用例前要复活满血。
- **小史莱姆 Size:1 只有 1 血**，命中即死并分裂、命名实体消失；依赖「死亡时已广播的状态」而非目标存活，或换大个体/NoAI。

## 原版报复链会掩盖/冒充被测行为

Goal 系生物受击后的同族通知半径 = 其 `FOLLOW_RANGE`（僵尸 35、烈焰人 48 等，远大于大多数 mod 自定义半径）。验「mod 的小范围示警」时，8 格外的怪被惊动**不一定是 mod 的问题**，可能是原版大范围链。完整 A/B/C 分类（哪些生物原生有 HurtBy/setAlertOthers、半径多少）见 `references/vanilla-retaliation-chains.md`。设计用例时：

- 用「同几何阳性对照 + 阴性对照」闭环：同站位下，未改造个体应触发（target=player），改造个体按预期 NONE，单边证据两头解释都通。
- **「刚召唤就挨打」会把反击链永久判成失效**：`setLastHurtByMob` 写的是 `this.tickCount`（`LivingEntity.java:647`），刚 `addFreshEntity` 的实体 `tickCount==0`；而 `HurtByTargetGoal.timestamp` 字段初值**也是 0**（`HurtByTargetGoal.java:30`），`canUse()` 首行 `if (timestamp == this.timestamp || lastHurtByMob == null) return false` 于是 `0==0` 恒成立，目标永不设置、之后也不会重试（只有下一次新伤害才会改 timestamp）。凡「召唤 → 同 tick 施加伤害 → 等 N tick → 读 `getTarget()`」的探针都必然假报「反击失效」，`lastHurtByMob` 却显示正常，极具误导性。修法（三个前置缺一不可，任缺一项都还是假 FAIL）：
  - **服务端必须真在推进 tick**：无玩家在线时服务端约 60s 自动暂停（日志 `Server empty for 60 seconds, pausing`），且出生点区块只做 block tick 不做 entity tick —— 此时 `addFreshEntity` 的实体实际没进世界、`tickCount` 恒 0，`execute if entity` 直接查不到。配 `pause-when-empty-seconds=0` + RCON `forceload add <x> <z>` 覆盖测试点。
  - **落点按真实地表高度**：`level.getHeight(Heightmap.Types.MOTION_BLOCKING, x, z)`，不要用世界出生点 `getY()+1`。出生点常在水面/悬崖上，实体会持续摔落或浸水受伤（health 一路 20→17→14），`hurtTime` 永不归零，`hurtServer` 每次都撞在受伤硬直窗口里返回 false（原版 `/damage` 同窗口也报 `Target is invulnerable to the given damage type`）。
  - **等状态稳定而不是等固定时长**：轮询 `hurtTime == 0 && onGround()` 后再造成伤害（每次 100ms，最多约 40 次），固定 sleep 猜不准落地时机；注意 `server.execute` 从非服务端线程是入队，读结果要再等一 tick。
  探针输出同时打印 `tickCount` / `health` / `hurtTime` / `lastHurtByMobTimestamp` 四项——一起看能直接定位卡在上面哪一层。
- **判定「mod 削弱/弄坏了某原版行为」前，先跑一个 mod 不介入的同场对照**（关白名单外的开关、换未改造个体，或 PAL 直接 whitelist add）：被测怪不出手可能就是它在当前场景的原版特性（如幻术师只在袭击中积极施法，/summon 场纯原版也只锁敌不射箭），两边同样不出手 ⇒ 不是回归；只有关 mod 后行为恢复才归因 mod。
- 半径类判据一次摆两组（≤r 有警、>r 无警）同时坐实边界。
- 非玩家攻击对照（验「只有玩家触发」）可用铁傀儡当攻击者，挨打的怪给抗性 V；`/damage` 不走上玩家链路不能用于此。
- **非玩家伤害源验到的「反击正常」只等于原版链未断，不能当 mod 核心行为已验证**：mod 的玩家归因入口基本都是 `resolveAttackingPlayer(source)` 一类判定，只有 `DamageSource` 的归因者是 `Player` 才进仇恨/示警/交易门控。拿骷髅、铁傀儡或摔落去打怪，得到的是原版 `HurtByTargetGoal` 的结果——它可作为「迁移没打断原版链」的回归守卫，但**不能写成「核心行为验证通过」**。核心行为（仇恨归因、同族示警、冷却后恢复可交易）必须有真实玩家出手。汇报时把「回归守卫通过」与「核心行为已验证」分成两句，别合并成一句。

## 命令与参数陷阱（真机才暴露）

- **Brigadier 收命名空间 id 用 `ResourceLocationArgument.id()`，不能用 `StringArgumentType.word()`**：word() 的无引号合法字符是 `[0-9A-Za-z_.+-]`，不含冒号，读到 `minecraft:zombie` 的冒号就断词，整条命令解析失败、静默不执行。注册成功但真机才暴露。
- **跨 loader 脚本玩家一律用 `@s`**：NeoForge dev 玩家名可能是 `Dev`，Fabric loom 是 `Player###`。写死用户名在另一平台全部静默失败（命令报错被吞），连锁导致站位漂移、没吃到效果死亡、后续阶段全污染。用客户端 RPC 以玩家身份发命令时 `@s` 就是自己，跨 loader 通用。
- **清空手必须 `item replace entity @s weapon.mainhand with air`**：写空列表 `[]` 回显成功但实际不清空，空手门控类用例假失败。offhand 同理，清完用 `data get entity … SelectedItem` 旁证。
- **判方块是否为某方块用 `execute if block <x> <y> <z> <block>`**：RCON 回显就是明确的 `Test passed` / `Test failed`，是有效判据。两个错误做法：`data get block` 只能读方块实体，普通方块报 "The target block is not a block entity"；`execute if block ... run say X` 的 say 输出**不会回传到 RCON**（客户端聊天才有），用字符串包含必然恒假。
- **`data get entity ... Health` 的返回值带单位后缀 `19.0f`**：脚本解析要 `float(tail.rstrip("fF"))`，直接 `float("19.0f")` 抛 ValueError，会被兜底分支误判成「没掉血」。
- **`data get` 报错语义**：`@e[…]` 无 limit 匹配多个报 "Only one entity is allowed"（是多不是零）；"Found no elements matching Pose" 是该实体 NBT 无此字段（监守者无 Pose）不是没实体。一律 `limit=1`，实体在不在用 `execute if entity` 判。监守者等的状态读 Brain memories（is_emerging 等）不读 Pose。block 实体字段读完整 NBT 后本地正则，子路径读法不稳。
- **效果给实体用 `effect give` 命令**，不要内联 ActiveEffects NBT。
- **moveToward 的参数是实体选择器不是坐标串**，传 "x y z" 报无此实体；玩家定位/撤退用 RCON tp（铺好地板），接近攻击用 attackNearest。
- **yaw 朝向**：90=朝西(-x)、-90=朝东(+x)、0=朝南(+z)、180=朝北(-z)。站位在目标东侧要 yaw=90 才面向它；attackNearest 不依赖朝向可绕开。look 是瞬时设视角，大幅急转触发移动去同步会被拉停，要转向持续步行用小步平滑转。
- **Brain.getMemory 读未注册的记忆会抛 IllegalStateException**（不是空 Optional；Goal 系如僵尸没注册 ATTACK_TARGET）。读前先 `brain.hasMemoryValue(T)`，跨主线程查询体 try/catch 兜底。

## 环境与状态卫生（防污染）

- **超平坦/白天召唤的亡灵会晒阳烧死**：建世界后 `time set midnight` + `gamerule doDaylightCycle false` 锁住；轮询对「实体暂时找不到」容错。
- **开场先查玩家死亡**：上轮可能已把玩家打死，HP 0 时移动/攻击全失败且报错误导。多用例套件每个用例开头强制复活 + 读 HP 满才开测；「未掉血」断言先记录基线 HP>0（尸体 heal 无效，HP 0→0 的「未掉血」会空洞判 PASS）。同批怪 kill 后重召，不复用上一例残血个体。**分裂体怪会继承名字与 tag，清场必须杀到零**：史莱姆/岩浆怪受击分裂的小个体带同样的 CustomName/Tags，按名字或唯一标识查实体的探针会撞上残留个体、恒读初始态，把同批后续用例**连锁假 FAIL**（且 FAIL 从分裂怪之后才开始，这是定位线索）。规矩：每怪用唯一名、别整批共用一个；收尾 `kill @e[tag=X]` 不带 limit（把分裂体一起杀）；要免分裂就召 `Size:0` 岩浆怪；下一只开测前 `execute if entity` 确认清零。
- **药水效果跨阶段残留**：上一阶段的抗性等效果进下一阶段会免伤，让「HP 未掉」成空洞断言。效果只存在于需要它的阶段，判定前 `effect clear` 并读回确认；保命抗性下命中判据以状态探针为准、掉血只作旁证。
- **`screen=LoadingErrorScreen` 是 mod 加载问题屏，不是世界损坏**：vanilla 反编译里**根本没有这个类**，它来自 `net.neoforged.neoforge.client.gui.LoadingErrorScreen`（构造参数是 `List<ModLoadingIssue>`，即 mod 元数据/依赖/加载警告）。症状极具欺骗性：集成服已被 `world.create` 正常拉起（探针端口在听、服务端日志一路正常、定价扫描全跑完），但客户端永远停在问题屏、`inWorld` 恒 false、队列类调用按 timeout 超时。此时生成的存档只到「准备生成区域中：16%」就落盘，**是残缺档**，下次加载直接失败或卡住。处理顺序：① 查启动日志 `Mods loaded with N warning(s)` 及具体警告（26.x 常见是已废弃的 `logoFile`），改元数据后重启；② 把这轮生成的存档整目录挪出 `saves/`（同名的 `xxx (1)` 也要清，否则 `OverlappingFileLockException`）；③ 世界/区块和 mixin 都不是嫌疑对象，别往那儿查。
- **临时改服务器配置**：数值/布尔项改配置文件（读回确认）+ 热重载，开始前备份、finally 恢复。注意很多入世界时的中立化/标记**只对之后新召唤的实体生效**，改完要重召。setup 里每改一处（gamerule/time/方块/配置/名单）当场在 finally 登记还原，别靠事后回忆。
- 任务卡/文档骨架可能停在上个迭代节点：开工先 `git log --oneline` 对照现状，过期的重写而不是照做。

## 测试身份与权限：OP 生命周期是「恢复」不是「移除」

需要变更玩家 OP 状态时：

- **进入前记原态、finally 恢复**：先 `is_op(player)` 记录，退出时还原成原样（原本是 OP 就恢复 OP，原本不是就 deop），脚本退出后不应改动服务器配置。恢复操作自身报错只打印警告、不掩盖用例主结果。OP 变更走 RCON，不依赖玩家在线。
- **OP 是身份变量，不是发令手段**：授 OP 只用于测「OP 玩家的行为差异」；召唤 / kill / gamemode 等服务管理指令一律走 RCON，与玩家是否 OP 无关。`player.command` 保留为发指令的通用能力（可测 OP/非 OP 指令范围），但自动化的控制通道用 RCON。
- **RCON 的 `op/deop` 要玩家名、不是 `@s`**：RCON 在控制台执行、`@s` 无实体上下文。跨 loader 玩家名不同（NeoForge dev 常见 `Dev`、Fabric loom 是 `Player###`），从 `player.state` 取实际名字，别写死。

```python
original_op = is_op(name)          # 进入前记原态
try:
    set_op(name, False)            # 需要非 OP 就 deop，需要 OP 就 True
    ... 用例体 ...
finally:
    if original_op:
        set_op(name, True)         # 恢复原状，不是无条件 deop
```

## 探针纪律（使用方自带的调试通道）

- **先把判据字段在探针里写全再部署**：真机判定依赖哪些时钟/状态（如双时钟要同时读 gameTime 与 dayTime），先加字段再跑。跑到一半发现缺字段意味着重构建+重部署+重跑一整轮。
- **Gson 输出可空字段必须归一成非 null**：Gson 默认不序列化 null，map 里 put("x",null) 的 key 会从 JSON 消失，脚本下标 KeyError。用空串/哨兵保证有/无状态下 key 集合恒定。
- 探针遍历实体必须切服务端主线程（`server.execute`）+ 用 CompletableFuture 同步等（超时兜底）。
- **服务端探针只在服务端起来后才监听——标题屏阶段端口空着是正常的**：挂在 `SERVER_STARTING` / 服务端事件上的调试端口，客户端停在标题屏或引导屏时根本不会 bind。看到「探针端口没在监听」先确认是否已进世界，别当成探针没编译进去、也别急着重构建——进一处世界（`world.create` 带 `allowCheats:true`，或 `client.connect`）端口随后才出现。同理退回标题屏后该端口又会消失，收尾判据要按「已退出世界」而不是「探针挂了」。
- 没有真实交互入口时可用探针直接改内部状态模拟（如把报价标记为售罄），但必须标注「真实链路待端到端复验」，别把模拟态当真实验证。
- **探针只用于读状态和二分定位，不替代真实输入**：右键等交互必须走 `player.interact`，不能探针直调 openMenu 代替。

## 交易 GUI 测试（村民/自定义商人）

**开屏前的三个前置条件**（缺任一条，`player.interact` 会返回 `Success` 但交易屏永不开，看起来像 RPC 坏了）：

- **村民必须有职业**：无职业村民 `getOffers()` 为空，`Villager.mobInteract` 直接 `return InteractionResult.CONSUME`（源码 `Villager.java:254-263`），不 `startTrading`。`/summon` 召唤的村民默认无职业，必须带 `VillagerData:{profession:"minecraft:farmer",level:2,type:"minecraft:plains"}` 之类。
- **玩家必须生存模式**：创造模式下原版不走开交易屏路径。测试前 `gamemode survival`。
- **`player.interact` 的 `autoClose` 默认 true**：交互成功后立即关屏，紧接着读 `trade.status` 只会拿到 `containerMenu=InventoryMenu`（-32001）。要读交易菜单必须显式传 `autoClose=false`。

**成交判据看 `uses` 增长，不看返回文案**：`trade.take` 回显成功不代表成交；读 `trade.status` 对比同一 offer 的 `uses` 前后值（服务端权威），或看 `outOfStock` 翻转。背包数量变化也能作旁证，但受货币槽残量影响（见下条）。

- **货币必须在 `trade.select` **之前**放进背包**：`trade.select` 内部会调 `tryMoveItems(index)`——货币是在**那次调用当时**被挪进货币槽的。先 select 后 give 的话，select 时背包空、货币槽位空，之后 `take` 点击结果槽是空操作，`uses` 恒为 0（返回文案却是成功的）。完整顺序：interact 开窗 → 按报价 give 足量货币 → select → take；重开前双手 `… with air` 清空（offhand 也会被退到）。
- **成交判据不要依赖背包字段**：`player.state` 不返回背包（没有 inventory 键，硬写会拿到空表→误判「没成交」）。只认 `trade.status` 的 `uses` 增长与 `outOfStock` 翻转。
- **单机存档里 `player.command` 可能被当成聊天**：`world.create` 的 `allowCheats` 默认由 gameType 推导（CREATIVE 才 true），生存档默认关作弊。此时 `summon`/`give`/`op` 全部不走服务端执行，客户端却回「已发送指令」——日志里能看到 `[CHAT] op Dev`（被当聊天发送）。判据：召唤后 `world.entities` 看不到实体。要用单机档做「要作弊才能布场」的验证，建世界时显式传 `allowCheats:true`（或直接连专用服走 RCON）。
- 关交易窗必须发包：`trade.close`/`player.interact(autoClose=true)` 内部走 `player.closeContainer()`（发 ServerboundContainerClosePacket）。裸 `mc.setScreen(null)` 只做本地清理不发包，服务端菜单不 removed、`tradingPlayer` 一直非空，下一次右键被「已在交易」门控挡下（第一次能开、关后再也开不了、无异常日志即此坑）。
- **成交价读报价的 cost 字段，别读被填满 64 的货币槽**：客户端选报价时会把货币槽尽量填满一整组 64，服务端只按真实报价 shrink，多放的关窗退回。
- **交互门控改动会让旧真机脚本整体漂移**：改开窗/触发类门控（如「空手才开」改「右键即开」）时，先 grep 全部 verify_*/smoke 脚本对旧门控的隐含假设——清手类布置步骤可留，但「手持不开窗」类断言会假红，脚本与新门控对齐后再下结论。
- **`trade.take` 是 shift-click（QUICK_MOVE）结果槽**，会循环成交到材料耗尽或达 maxUses。要确定性单买就把测试报价 NBT 设 `maxUses:1`。扣款口径 = 成交前货币 −（成交后背包 + 两个 cost 槽三处合计），留在槽里的残量不算扣。
- 报价成本通常是扁平字段（costA 物品 id + costACount/costBCount），当嵌套对象 `.get()` 会 AttributeError；三槽才是嵌套 `{item,count}`，以 `trade.status` 实际返回为准。

## 双端（NeoForge + Fabric）都要真机

业务逻辑与 mixin 常在 common 同源，但「能构建」≠「跑通」，Fabric 真机独立验证。手法（两台服互不干扰）：

- 独立目录 + 错开游戏/RCON/调试端口；`online-mode=false`、`enforce-secure-profile=false`、超平坦。
- Fabric 服用官方 installer 装；mods 放 fabric-api、架构层 mod、被测 remap jar。需要调试探针的包要显式开构建开关，并通过 JVM 属性错开探针端口。
- 客户端从 **mc-client-rpc 工程**跑对应 loader 的 runClient（首次冷启动要下客户端依赖）。启动/连接参数走环境变量（如 `MCRPC_SERVER_HOST`、`MCRPC_CLIENT_PROJECT`；工具脚本已不内置默认服地址，缺必需变量会显式报错而不是静默导向某个环境）；若用外包等待脚本，沿用 RPC 就绪 → 标题屏稳定 → connect 的时序。**就绪判据是「连续稳定可服务」，不是「端口能连上」**：冷启动 mod-init 阶段就打印「RPC 监听」，但客户端初始化未完成时连接能建立、请求不被处理（线程超时/空响应）。等 `client.status` 连续多次（间隔数秒）返回正常 dict 且 screen 稳定在标题屏（错误串/超时都算未就绪），再用一次真实只读调用（`world.list`）确认，然后才发进世界类指令。
- **进世界瞬间的 RPC 重置要容错，别当致命错**：`world.create`/`world.enter` 在 Fabric 端可能重置当前连接（10054）或返回空响应，客户端却仍在正常进世界——吞掉异常后长轮询 `inWorld`（窗口给足），进了再继续。**变更类调用（world.create/world.enter）只发一次、绝不自动重试**：create 首次若其实成功、仅响应被重置，重试会建出「名字 (1)」重名档，污染后续对存档 id 的断言；正确做法是发一次后用 `inWorld` 终态裁决，真没进由超时明确报错，而不是猜着重发。这套容错已固化在脚本：`scripts/launch_and_connect.py`（RpcError 业务异常 / RpcConnError 传输异常分离、就绪=标题屏连续稳定 5s、settle 期被初始引导屏盖回则节流重发 toTitle、connect 传输异常不判死）与 `scripts/verify_world_lifecycle.py`（status_or_none 轮询吞瞬时重置 + mutate_tolerant 包住全部 create/enter）；不依赖 MC 的纯逻辑先跑 `python scripts/test_launch_and_connect.py`（内嵌假 RPC server）确定性回归。`world.create` 还可能只建出集成服、不把玩家带进世界（探针玩家数 0、客户端调用全线程超时）；此时改用 `world.enter` 进已建存档绕过，别反复重试 create。
- **create 与 enter 双双进不去时，用「无被测 mod 的客户端」做 A/B 归因，不要继续怀疑 RPC 或存档**：同一 RPC 客户端、同一调用（`world.create` 超平坦最快），先在**不含被测 mod** 的工程里跑一遍——能 `inWorld=true` 就说明工具与世界文件都没问题，缺陷在被测 mod（先二分 mixin 配置）；两边都失败才是环境/工具问题。症状会分叉：`create` 直接落回标题屏（集成服刚起就 `Saving chunks`、存档只长到「准备生成区域中：16%」），`enter` 则停在 `LevelLoadingScreen` 到超时，且**日志里没有任何异常**——静默卡死不等于没问题，别因为「没报错」就判 PASS 或判环境。取证顺序：① 读 `run/logs/debug.log`（异常常只写在那里，`latest.log` 可以一条 ERROR 都没有，例如 mixin 拒收类字节码版本的报错）；② 看是否缺 `Local game hosted`——缺就是集成服从未 publish，不是客户端没发连接，别去查网络/防火墙；③ 仍无线索就 `jstack` 爬 java 进程抓服务端线程现场，看它阻塞在哪一步，而不是继续加日志猜。
- **进世界类判据优先用「连 dev 服」而不是「单机 create」**：`:neoforge:runServer` 起服 → `client.connect {host, port}` → 轮询 `client.status.inWorld`。先用 mod-free 客户端跑通一次，把这条判据自身立住（能进 = 判据没问题），再用它测带 mod 的客户端。这条判据还自带分侧归因：**mod-free 客户端连 mod 服能进、带 mod 客户端连同一服进不去 ⇒ 缺陷在 mod 的客户端侧**；两侧都进不去 ⇒ 服务端侧。再看服务端日志细分：出现 `joined the game` 之后再断 = 客户端在配置阶段主动断开；连 `joined` 都没有 = 卡在登录/配置之前。
- **二分 mixin 前先确认「这轮实验有效」再解读**：①`debug.log` 里 `Preparing <cfg>.json (N)` 的 N 必须等于禁用后的条数——否则「禁了还是失败」其实是根本没禁；②禁用被启动链路依赖的 accessor（战利品表访问器一类）会让 mod 启动即抛 `Illegal classload request for accessor mixin ... is missing from ...`，客户端这时的表现只是 `Connection refused`，很容易把「服务端崩了」误读成「客户端还是进不去」；③因此每轮禁用范围要圈在「与启动无关」的那批上，并把「服务端存活」当作本轮结论成立的前提。
- **Windows 图形 runClient 在「断开」的 RDP 会话里起不来**：编译、mod 加载全部正常，死在起窗第一步 `glfwGetPrimaryMonitor failed`（EARLYDISPLAY）——断开的会话没有活动桌面/显示器，GLFW 无从起窗，与代码无关。`query user` 见会话状态「断开」即根因：让用户本地登录或重连 RDP 恢复活动会话再跑，并清掉残留 runClient（可能还弹着早期显示错误框等人点）。
- **复用现有用例脚本不改仓库代码**：写 runner 用 importlib 逐个加载各用例的 main()，注入通道（RCON 端口、配置路径、探针地址都改成模块级变量注入），业务脚本零改动；runner 支持命令行只跑指定用例便于失败补跑。
- 验完 RCON `stop` 优雅停副服（目录保留）、`client.quit` 关客户端、轮询副服端口全关并确认主服仍在。

## 真机脚本写法

1. 写成独立 `.py`（write_file），终端只跑 `python xxx.py`；不内联复杂管道或 `python -c`。一次性脚本放 `_temp/`（git 忽略）。
2. 每步带断言，失败即停并指明卡在哪步；退出码 0=PASS、非 0=失败。
3. **自闭环时序**：等待/轮询/状态监测全在脚本内，只读最终结果，不在两个工具调用之间靠外部循环。先从字节码/配置算出机制总时长，观察窗覆盖完整行为周期并留 30%+ 余量（反扑类要算上怪重新接近的时间，不能只按「打完到掉血」的直感设窗）。
4. try/finally 清理：关客户端（client.quit）、杀召唤实体、还原每一处 gamerule/时间/方块/配置/名单。只杀客户端、保留测试服和 Gradle daemon；异常中断后按「测试端口能否 bind + java 进程命令行含工程目录」精确清残留，别按进程名盲杀。
5. 支持 `--attach` 复用已启动客户端调试；默认全自动起停（可进 CI）。
6. **重试必须自愈，超距就贴脸**：attack/interact 报 OUT_OF_REACH(-32003) 后原地 sleep 重试永远失败——中立化的怪被击退后不会自己走回来，距离不变。命中超距就 `world.entities` 查最近目标坐标、把玩家 tp 到目标身位再试（该驱动按类型取最近实体、不依赖准星射线，同格可命中；走射线选取的路径才需留 1.5 格）。顺带盖掉「首次站位即超距」的偶发，封装成 attack_retry/interact_retry 一处复用。
7. **失败样本必须带 RPC error.data；失败阶段漂移先做定点复现**：只打 message 分不清「选错目标/真超距/站位漂移」，data 里的 distance/reach 一眼定位。连续套件里每轮红的阶段不同、而各阶段单独复现全过 ⇒ 先怀疑跨阶段状态与时序而非该阶段代码：写最小定点复现（一次客户端内多轮该布局、多节奏对比命中率）再动代码。
8. **长套件分批跑、结果增量合并**：结果按用例 key 合并落 JSON（每批结束即写盘），命令行传子集只补跑失败/未跑项；判据脚本改版后只重跑失败项——几十个用例的全表重跑既慢，又把已 PASS 项重新暴露在时序噪声下。

## 参考

- `references/command-vs-real-input.md` —— `/damage` 等命令为何绕过玩家攻击链路，attack/attackNearest 的真实路径
- `references/geometry-and-isolation.md` —— NoAI 定点、距离窗口、清场隔离、attackNearest 状态机与门槛缓冲
- `references/vanilla-retaliation-chains.md` —— 原版 Goal 系生物报复链 A/B/C 分类与 FOLLOW_RANGE（源码核实）
- `references/real-sleep-overday.md` —— 真人上床过夜验跨自然日机制
- `references/verification-ladder-fakeplayer.md` —— RCON/FakePlayer/服务端探针/真实客户端升级梯，FakePlayer 字节码事实，RCON 与玩家命令边界
