#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""清理 mc-client-rpc 相关残留 java 进程（默认保留 Gradle daemon）。

判定依据是进程**命令行**，不是进程名：

- 命中 Gradle daemon 标记 → 跳过（构建守护不杀）
- 命中 Minecraft 客户端特征 → 杀掉（这就是要清的残留 runClient）
- 两者都不命中（其它无关 java 进程）→ 默认跳过
- 拿不到命令行（权限不足等）→ 跳过并报告，不盲杀

用法：
  python scripts/kill_mc_java.py --dry-run   # 只列出会杀/会跳过哪些，不动手
  python scripts/kill_mc_java.py             # 实际清理 MC 客户端
  python scripts/kill_mc_java.py --all       # 杀掉所有 java.exe（旧行为，慎用）

为什么不用 tasklist：tasklist 只给进程名，看不到命令行，无法区分
Gradle daemon 与 MC 客户端——这正是一次误杀构建守护的成因。
"""
import json
import subprocess
import sys

# Gradle 构建守护进程的启动类，出现即跳过
GRADLE_DAEMON_MARKS = (
    "org.gradle.launcher.daemon.bootstrap.GradleDaemon",
    "org.gradle.launcher.daemon",
)

# Minecraft 客户端特征：原版 / NeoForge / Fabric 各自的入口类与典型参数
MC_MARKS = (
    "net.minecraft.client.main.Main",
    "net.neoforged.devlaunch.Main",
    "net.neoforged.fml.startup.Client",
    "cpw.mods.bootstraplauncher.BootstrapLauncher",
    "net.fabricmc.devlaunchinjector.Main",
    "net.fabricmc.loader.impl.launch.knot.KnotClient",
    "--quickPlayMultiplayer",
)


def classify(cmdline: str) -> str:
    """判定一条命令行该怎么处理。

    返回 'gradle_daemon'（跳过）/ 'minecraft'（杀）/ 'unknown'（跳过）。
    Gradle daemon 判定优先——防止同时命中两侧标记时误杀构建守护。
    """
    if not cmdline:
        return "unknown"
    low = cmdline.lower()
    for m in GRADLE_DAEMON_MARKS:
        if m.lower() in low:
            return "gradle_daemon"
    for m in MC_MARKS:
        if m.lower() in low:
            return "minecraft"
    return "unknown"


def _via_wmic() -> list:
    """返回 [(pid, cmdline)]；wmic 不可用（新版 Windows 已弃用）时返回 None 交给回退。"""
    try:
        r = subprocess.run(
            ["wmic", "process", "where", "name='java.exe'", "get",
             "ProcessId,CommandLine", "/format:csv"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    except (FileNotFoundError, subprocess.SubprocessError):
        return None
    if r.returncode != 0 or not r.stdout:
        return None
    rows = []
    for line in r.stdout.splitlines():
        line = line.strip()
        if not line or line.lower().startswith("node,"):
            continue
        # CSV: Node,CommandLine,ProcessId —— 命令行可能自带逗号，故从右侧切 PID
        if line.count(",") < 2:
            continue
        head, _, pid = line.rpartition(",")
        _, _, cmdline = head.partition(",")
        if pid.strip().isdigit():
            rows.append((pid.strip(), cmdline.strip().strip('"')))
    return rows


def _via_powershell() -> list:
    """回退通道：PowerShell CIM 输出 JSON，避开本地化文本解析。"""
    ps = (
        "Get-CimInstance Win32_Process -Filter \"name='java.exe'\" | "
        "Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"
    )
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=90)
    except (FileNotFoundError, subprocess.SubprocessError):
        return []
    txt = (r.stdout or "").strip()
    if not txt:
        return []
    try:
        data = json.loads(txt)
    except json.JSONDecodeError:
        return []
    if isinstance(data, dict):
        data = [data]
    return [(str(d.get("ProcessId")), str(d.get("CommandLine") or "")) for d in data]


def list_java():
    rows = _via_wmic()
    if rows is None:
        rows = _via_powershell()
    return rows


def kill(pid: str) -> bool:
    """taskkill 比 os.kill 可靠：后者在 Windows 上对 java 进程常无效。"""
    r = subprocess.run(["taskkill", "/PID", pid, "/F"],
                       capture_output=True, text=True, encoding="gbk", errors="replace", timeout=30)
    return r.returncode == 0


def main() -> int:
    dry = "--dry-run" in sys.argv
    kill_all = "--all" in sys.argv
    if kill_all:
        print("警告：--all 会杀掉所有 java.exe，包括 Gradle daemon。")

    rows = list_java()
    if not rows:
        print("没有找到 java.exe 进程。")
        return 0

    killed, skipped, unknown = [], [], []
    for pid, cmdline in rows:
        kind = "minecraft" if kill_all else classify(cmdline)
        if kind == "gradle_daemon":
            skipped.append(pid)
            continue
        if kind == "unknown":
            unknown.append(pid)
            continue
        if dry:
            killed.append(pid)
            continue
        if kill(pid):
            killed.append(pid)

    tag = "[dry-run] " if dry else ""
    print(f"{tag}java.exe 共 {len(rows)} 个")
    print(f"{tag}killed={killed}")
    if skipped:
        print(f"跳过 Gradle daemon: {skipped}")
    if unknown:
        print(f"跳过无关/不可判定的 java: {unknown}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
