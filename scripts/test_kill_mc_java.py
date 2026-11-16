"""kill_mc_java.classify() 的确定性测试（不碰真实进程）。

用真实命令行样本验证：Gradle daemon 必须跳过、MC 客户端必须被杀、
无关 java 与空命令行必须跳过。直接运行：python scripts/test_kill_mc_java.py
"""
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load():
    spec = importlib.util.spec_from_file_location("kill_mc_java", HERE / "kill_mc_java.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CASES = [
    # (样本命令行, 期望类别, 说明)
    ("C:\\jdk\\bin\\java.exe -cp ... org.gradle.launcher.daemon.bootstrap.GradleDaemon 8.7",
     "gradle_daemon", "Gradle 构建守护"),
    ("java -Xmx3G -Dorg.gradle.appname=gradlew org.gradle.launcher.daemon.bootstrap.GradleDaemon",
     "gradle_daemon", "无盘符的 daemon 写法"),
    # NeoForge dev runClient 的典型形态
    ("java -Djava.awt.headless=true net.neoforged.devlaunch.Main --assetIndex 17 --quickPlayMultiplayer 127.0.0.1:25565",
     "minecraft", "NeoForge dev 客户端"),
    # 原版启动器形态
    ("java -cp minecraft.jar net.minecraft.client.main.Main --version 1.21.1 --username Dev",
     "minecraft", "原版客户端"),
    # Fabric knot 形态
    ("java -cp ... net.fabricmc.loader.impl.launch.knot.KnotClient --gameDir .",
     "minecraft", "Fabric KnotClient"),
    # 同时命中两侧（daemon 标记应优先，防误杀）
    ("java -cp ... org.gradle.launcher.daemon.bootstrap.GradleDaemon --quickPlayMultiplayer",
     "gradle_daemon", "双侧命中时 daemon 优先"),
    # 无关 java
    ("java -jar jenkins.war", "unknown", "无关 java（应跳过）"),
    ("java -version", "unknown", "仅版本查询"),
    ("", "unknown", "空命令行（权限不足时）"),
    (None, "unknown", "None 命令行"),
]


def main():
    mod = load()
    fails = 0
    for cmdline, want, why in CASES:
        got = mod.classify(cmdline or "")
        ok = got == want
        if not ok:
            fails += 1
        print(f"[{'PASS' if ok else 'FAIL'}] {why}: 期望 {want} 实得 {got}")
        if not ok:
            print(f"         cmdline={str(cmdline)[:110]}")
    print()
    if fails:
        print(f"{fails} 个用例失败")
        return 1
    print(f"全部 {len(CASES)} 个用例通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
