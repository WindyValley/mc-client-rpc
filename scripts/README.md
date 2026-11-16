# scripts/ — 真机验证与部署脚本

本目录是 mc-client-rpc 的**测试/验证脚本集合**，全部用于在真实 Minecraft 客户端上跑端到端验证。
它们不是工具本身的运行时依赖——`mc-client-rpc` 的 RPC 服务与被测 mod 无关，脚本只是驱动它的客户端。

**没有写死的私有主机**：所有服务端地址、RCON 密码都走环境变量，默认值一律回环（`127.0.0.1`）或无默认值。
外部依赖只有两处：**被测工程路径**（`MCRPC_CLIENT_PROJECT`，必填）和 **RCON 密码**（`RCON_PASSWORD`，缺了还有"经 ssh 读服务器配置"的兜底），见下。

---

## 快速开始

大多数脚本需要三样东西：一个已运行的测试客户端、一个测试服务端（可选）、以及 RCON 密码（用到服务端指令时）。

```bash
# 1) 清掉残留的 MC java 进程（保留 Gradle daemon）
python scripts/kill_mc_java.py

# 2) 启动客户端并连接服务器（需要先指定被测工程）
export MCRPC_CLIENT_PROJECT=/path/to/your/mod/project
python scripts/launch_and_connect.py --loader neoforge

# 3) 跑世界生命周期验证（创建/进入/存档）
python scripts/verify_world_lifecycle.py
```

---

## 脚本清单

### 核心驱动

| 脚本 | 用途 | 需要环境变量 | 需要外部工程 |
|---|---|---|---|
| `launch_and_connect.py` | 分阶段启动 `runClient` 并连接测试服务器：起客户端 → 等 RPC(25586) 粗就绪 → 跳过无障碍引导屏 → 等待标题屏连续稳定 → 发连接指令 → 轮询真正进入世界。解决了"用 `--quickPlayMultiplayer` 抢连导致进服后跳回开始屏幕"的老问题。 | `MCRPC_CLIENT_PROJECT`（**必填**）<br>`MCRPC_SERVER_HOST` / `MCRPC_SERVER_PORT`<br>`MCRPC_LOADER` | ✅ 被测 mod 工程（含 `gradlew`） |
| `verify_world_lifecycle.py` | `world.list` / `world.create` / `world.enter` 的完整生命周期验证：起 `:{loader}:runClient` → 方法注册 → 初始存档 → 创建 flat 创造世界（核对出生 y=-60）→ 存档字段 → 用 id 重进 → 创建 normal 生存世界（核对出生高度）→ 旧档未被覆盖。一条命令跑完（实测 15 处 `check()` 断言，全部失败即非零退出）。 | 无（加载器用 `--loader` 参数，**不读环境变量**） | 本工程自身（含 `neoforge/`、`fabric/` 子工程） |
| `rcon.py` | **不是可执行脚本，是被其它脚本 import 的库**。实现 Source RCON 协议（纯标准库），让测试脚本从本机直连服务端发管理指令，不绕 ssh。密码只驻留内存、不落盘。 | `MCRPC_RCON_HOST` / `MCRPC_RCON_PORT`<br>`RCON_PASSWORD`（或 `MCRPC_SSH_TARGET`）<br>`MCRPC_SERVER_DIR` | ❌ 无 |

### 真机验证（需已连上服务器）

| 脚本 | 用途 | 需要环境变量 | 需要外部工程 |
|---|---|---|---|
| `real_device_test.py` | 分三阶段驱动真实客户端并核对返回。`stage 1`：进世界前（`methods.list` / `client.status` / `connect` 必传校验）；`stage 2`：发起连接并等待进入世界（可传 `<host> <port>`，默认 `127.0.0.1:25565`）；`stage 3`：进世界后结构化查询（`player.pos` / `player.state` / `world.entities` 的字段完整性）。每步打印原始 JSON，失败即非零退出。 | 无（客户端 RPC 固定连 `127.0.0.1:25586`） | ❌ |
| `real_device_extra.py` | 第一轮未覆盖的路径补测，按 `<stage>` 执行：`attack`（近身召唤僵尸→真实命中→清理）、`command`（op→give→RCON clear 验证入包）、`chat`（发带标记聊天→查服务器日志）、`look`（设视角→RCON 读 Rotation）、`jump`（按键→采样 y）、`toward`（6 格外召唤→moveToward）、`net`（1MB 行上限/16 连接上限）、`respawn`（kill→死屏→respawn）。 | **`RCON_PASSWORD`（所有 stage 必填）**<br>`MCRPC_SERVER_HOST` / `MCRPC_SERVER_RCON_PORT`<br>`MCRPC_SSH_TARGET`（`chat` 查日志需要）<br>`MCRPC_SERVER_LOG` | ❌ |
| `combat_loop_test.py` | 战斗闭环回归：启动客户端（**写死 `:neoforge:runClient`，仅支持 NeoForge**）→ 跳过引导屏 → 连接 → 若死亡则 respawn → 确认非 OP → RCON 召唤僵尸 → `world.entities` 确认可见 → `moveToward` 进入触及范围 → `attack` 真实命中 → 验证反击。把手工路径固化成可重复跑的回归。 | `MCRPC_SERVER_HOST`<br>`RCON_PASSWORD`（经 `rcon.py`） | 本工程自身（自己起 `runClient`） |

### 组合测试（兼容性矩阵）

| 脚本 | 用途 | 需要环境变量 | 需要外部工程 |
|---|---|---|---|
| `compat_mods_setup.py` | 从 **Modrinth API** 下载 1.21.1 + Fabric 的 UI/优化 mod（modern-ui、sodium、iris、modmenu）到一个 mods 目录，递归解析 `required` 依赖。子命令：`plan`（只列将下载什么）/ `download`（实际下载）/ `clear`（清空）。网络请求**直连优先、本机代理兜底**。 | 无（网络走直连→代理自动降级） | ❌ |
| `compat_fixture_run.py` | 第三层组合测试编排：把 `fabric/run/mods` 的真实 mod 临时移到 staging → 放入夹具 jar → 冷启动跑 `verify_world_lifecycle.py`（同一套断言）→ 检查客户端日志确含夹具插入标记（防"夹具没生效却假绿"）→ 恢复 mods 目录。 | 无（可选 `--with-real-mods` 保留真实 mod） | 本工程自身 |

### 辅助

| 脚本 | 用途 | 需要环境变量 | 需要外部工程 |
|---|---|---|---|
| `kill_mc_java.py` | 清理残留的 MC 客户端 `java.exe` 进程，**默认保留 Gradle daemon**。按进程**命令行**判定：命中 Gradle daemon 类名 → 跳过；命中 MC 客户端特征（原版 `net.minecraft.client.main.Main`、NeoForge devlaunch、Fabric `KnotClient`、`--quickPlayMultiplayer` 等）→ 杀掉；两者都不命中 → 跳过不误杀。支持 `--dry-run`（只列不动手）与 `--all`（退回旧的"全杀"行为，慎用）。 | 无 | ❌ |
| `test_kill_mc_java.py` | `kill_mc_java.classify()` 的**确定性测试**：10 个真实命令行样本（daemon / NeoForge / 原版 / Fabric / 双侧命中 / 无关 java / 空命令行），不起进程、不碰系统。改判定规则后先跑它。 | 无 | ❌ |
| `test_launch_and_connect.py` | `launch_and_connect.py` 的**纯逻辑确定性测试**：不起 MC，用内嵌假 RPC server 验证就绪判据与"进世界瞬间连接重置"容错。跑真机前的快速回归。**注意会占用 25586 端口，跑前请先退出真实测试客户端。** | 无 | ❌ |
| `fill-neoforge-libs.sh` | NeoForge 安装器的库文件**串行下载**脚本。安装器的并发下载器在住宅宽带上常被 Maven 仓库拒连，改成 curl 一个一个下就稳。用法见脚本头部注释（5 步）。 | 无 | NeoForge 安装器 |

---

## 需要特别配置的脚本

### 1. `launch_and_connect.py` — 必须指定被测工程

这是**脚本里唯一需要你主动提供、且没有兜底路径的必填项**（其它脚本缺 `RCON_PASSWORD` 会报错，但那有"经 ssh 读密码"的兜底）。脚本刻意不内置任何具体项目路径：

```bash
export MCRPC_CLIENT_PROJECT="D:/Coding/projects/peace-and-love"
```

未设置时会直接报错退出：

```
未设置被测客户端工程：请用环境变量 MCRPC_CLIENT_PROJECT 指向 ...
```

设置后还需保证该目录下有 **`gradlew.bat`**——脚本硬编码查这个文件名（`os.path.join(PROJECT_DIR, "gradlew.bat")`），且启动时走 `cmd /c gradlew.bat`。**因此 `launch_and_connect.py` 只支持 Windows**，Linux/macOS 上会报"找不到 gradlew.bat"。该目录下没有 `gradlew.bat` 时报：

```
找不到 <PROJECT_DIR>\gradlew.bat，检查环境变量 MCRPC_CLIENT_PROJECT
```

其它可选项：

```bash
export MCRPC_SERVER_HOST=127.0.0.1     # 测试服务器地址（默认回环）
export MCRPC_SERVER_PORT=25565         # 测试服务器端口
```

`--loader` 参数或 `MCRPC_LOADER` 选择 `neoforge`（默认）/ `fabric`。

### 2. `real_device_extra.py` — `RCON_PASSWORD` 全部 stage 必填

**注意：不是只有攻击/命令类 stage 需要，所有 stage 都要**。`main` 里是 `with rcon() as rc:` 包住整个调用，进入任何 stage 之前就先建 RCON 连接：

```python
with rcon() as rc:
    STAGES[sys.argv[1]](rc)
```

所以攻击、召唤、清理、查日志、设视角、跳跃、`net`、`respawn` 全部依赖它：

```bash
export RCON_PASSWORD="your-rcon-password"
```

缺了会直接退出并提示 `缺少环境变量 RCON_PASSWORD`。

`chat` stage 还要能 ssh 到服务器查日志：

```bash
export MCRPC_SSH_TARGET="user@host"                          # ssh 目标
export MCRPC_SERVER_LOG="~/minecraft/logs/latest.log"        # 服务器日志路径
```

### 3. `rcon.py` — 密码三种来源，一个都不给就报错

这是被 import 的库，不单独运行。密码优先级：

1. 显式传参 `get_password(password=...)`
2. 环境变量 `RCON_PASSWORD` ← **CI/本机首选**
3. 配置 `MCRPC_SSH_TARGET` 后经 ssh 到服务器读 `rcon.password`（**只存内存，不落盘**）

三者都没有时抛出明确错误，而不是静默连回环：

```
RconError: 未提供 RCON 密码：请设置环境变量 RCON_PASSWORD，
或配置 MCRPC_SSH_TARGET 以经 ssh 读取服务器 rcon.password
```

连接参数：

```bash
export MCRPC_RCON_HOST=127.0.0.1        # 默认回环
export MCRPC_RCON_PORT=25575            # 默认 25575
export MCRPC_SERVER_DIR="~/minecraft"   # ssh 读密码时的工作目录
```

### 4. `compat_mods_setup.py` — 走 Modrinth API，直连与代理双通道自动降级

这个脚本从 `api.modrinth.com` 拉 mod 数据。`http_json()` 会**先试直连，失败再试本机代理**（`127.0.0.1:10808`）：

```python
for opener in (opener_direct, opener_proxy):   # 直连优先，代理兜底
```

所以**不需要改代码**：你本机没开那个端口的代理也不影响，直连即可（实测本机直连 `api.modrinth.com` 返回 200）。
只有当直连被网络环境阻断时才会用到代理，而那时若你本机没有 10808 端口的代理，才需要改这两行：

```python
PROXY = urllib.request.ProxyHandler(
    {"http": "http://127.0.0.1:10808", "https": "http://127.0.0.1:10808"})
```

**这是本目录唯一可以按需改代码而非设环境变量的地方。**

### 5. `verify_world_lifecycle.py` — 只跑本工程，加载器靠命令行参数，仅 Windows

它启动的是 `:neoforge:runClient` / `:fabric:runClient`（本工程自己的子工程 classpath，不含任何被测 mod 的类）。所以不需要 `MCRPC_CLIENT_PROJECT`，但要保证本工程 Gradle 子工程可用、`25586` 端口空闲。

**平台限制：只支持 Windows**——启动时硬编码走 `cmd /c gradlew.bat`（`verify_world_lifecycle.py:246`），Linux/macOS 上跑不起来。

**注意：它只认命令行 `--loader`，不读任何环境变量**（`_parse_loader()` 直接扫 `sys.argv`）：

```bash
python scripts/verify_world_lifecycle.py --loader fabric   # 或 --loader=neoforge（默认）
```

### 6. `combat_loop_test.py` — 写死 NeoForge（但跨平台）

它内部固定执行 `:neoforge:runClient`，**没有加载器开关**。跑 Fabric 版本请改用 `verify_world_lifecycle.py --loader fabric` 或 `launch_and_connect.py --loader fabric`。

与另外两个脚本不同，它**有平台感知**：`("gradlew.bat" if os.name == "nt" else "gradlew")`，Linux 下能找到 `gradlew`。

### 7. `fill-neoforge-libs.sh` — 两个位置参数

```bash
bash scripts/fill-neoforge-libs.sh <url-file> [work-dir]
```

- `url-file`：每行一个下载 URL（默认 `/tmp/urls.txt`）
- `work-dir`：MC 服务端目录（默认当前目录）

完整流程见脚本头部注释：先跑一次安装器并 `tee` 出日志 → `grep -oE 'https://[^ ]+\.jar' inst.log | sort -u > /tmp/urls.txt` → 跑本脚本 → 检查非 `.jar` 的失败项 → 重跑安装器。

---

### 8. `kill_mc_java.py` — 按命令行判定，默认不碰 Gradle daemon

清理残留 MC 客户端时**只杀真正的 MC 客户端**，不会误伤构建守护：

```bash
python scripts/kill_mc_java.py --dry-run   # 先看会杀谁、跳过谁
python scripts/kill_mc_java.py             # 实际清理
python scripts/kill_mc_java.py --all       # 旧的全杀行为（含 Gradle daemon），慎用
```

判定依据是进程命令行（`tasklist` 只给进程名，看不到命令行，这正是以前会误杀 daemon 的原因）：

| 命令行命中 | 处理 |
|---|---|
| Gradle daemon 类名（`org.gradle.launcher.daemon...`） | 跳过 |
| MC 客户端特征（`net.minecraft.client.main.Main` / NeoForge devlaunch / Fabric `KnotClient` / `--quickPlayMultiplayer`） | 杀掉 |
| 都不命中，或读不到命令行（权限不足） | 跳过并报告，不盲杀 |

**Gradle daemon 判定优先**：万一一条命令行同时带两侧特征，以 daemon 为准，宁可漏杀也不误杀构建守护。

进程枚举走两条通道：先 `wmic`，不可用则回退 PowerShell CIM（新版 Windows 已移除 wmic，实测本机走的正是回退通道）。

改判定规则后先跑确定性测试：

```bash
python scripts/test_kill_mc_java.py    # 10 个命令行样本，退出码 0 全绿
```

---

## 本目录之外的依赖

`peace-and-love` 仓库的 `scripts/deploy_pal_jar.py` 会 `sys.path` 挂到本目录以复用 `rcon.py`，路径默认为：

```
D:\Coding\projects\mc-client-rpc\scripts
```

可以用 `MCRPC_SCRIPTS` 覆盖。如果你的本目录在别的位置，务必设置：

```bash
export MCRPC_SCRIPTS="/path/to/mc-client-rpc/scripts"
```

否则那个脚本会在 `import rcon` 处报 `ModuleNotFoundError: No module named 'rcon'`。

---

## 端口约定

| 端口 | 用途 |
|---|---|
| `25586` | **本测试客户端自身的 RPC 端口**（脚本连这个） |
| `25575` | Minecraft 服务端 RCON 端口（`rcon.py` 默认） |
| `25565` | Minecraft 服务端游戏端口（`MCRPC_SERVER_PORT` 默认） |
| `25585` / `25587` | **不是本工具的端口**，属 peace-and-love 的服务端探针 |

---

## 未入库的调试脚本

`scripts/_temp/`（105 个文件，其中 102 个 `.py`，均为一次性诊断脚本）已被 `.gitignore` 排除，不进版本库。
它们多为排查过程中的临时探针，不建议依赖。需要时参考其内容，但不要当成稳定接口。
