"""把 Minecraft 客户端窗口拉到前台（Win32 API）。

用于真机自动化：26.x 的 tick 派发链是
    runTick → ticksToDo = deltaTracker.advanceGameTime(now)
            → for (i < min(10, ticksToDo)) → Minecraft.tick()
            → if (gameLoadFinished) ClientHooks.fireClientTickPost()
            → Architectury CLIENT_POST → RPC 任务队列
`ticksToDo` 依赖真实帧间隔；窗口在后台时（options.txt 的 pauseOnLostFocus:true）
渲染循环被节流，ticksToDo 常为 0 → tick() 一次都不执行 → CLIENT_POST 不派发
→ RPC 任务队列永不消费 → client.status 之类走队列的方法精确超时。
所以跑任务队列类 RPC 之前，必须先把窗口拉到前台。

用法（模块或 CLI）：
    from win_focus import focus_minecraft
    focus_minecraft()                    # 找到即拉到前台，返回 True
    python win_focus.py                  # 命令行自检
"""
import ctypes
import sys
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

SW_RESTORE = 9
SW_SHOW = 5


def _enum_windows():
    """枚举所有顶层窗口，产出 (hwwnd, title, pid)。"""
    results = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _cb(hwnd, _lparam):
        n = user32.GetWindowTextLengthW(hwnd)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            results.append((hwnd, buf.value, pid.value))
        return True

    user32.EnumWindows(_cb, 0)
    return results


def _pid_command_line(pid):
    """取进程命令行（用于确认是 MC 客户端而不是 Gradle daemon）。"""
    try:
        import subprocess
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-CimInstance Win32_Process -Filter \"ProcessId={pid}\").CommandLine"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
        return (out.stdout or "").strip()
    except Exception:
        return ""


# 26.x 同一进程里会有一个 OpenGL 隐藏工具窗口
# （标题形如 "Minecraft - RenderPearl OpenGL Hidden Utility Window"），
# 必须排除它，只挑真正的游戏主窗口。
EXCLUDE_TITLE_MARKERS = ("Hidden Utility Window", "Hidden Window")


def find_minecraft_window(title_substr="Minecraft"):
    """按标题子串找 MC 主窗口；返回 (hwnd, title, pid) 或 None。

    优先挑「不含隐藏窗口标记」的候选；同时尽量选标题里带版本号的那个
    （如 "Minecraft NeoForge* 26.3"）。
    """
    candidates = [(h, t, p) for h, t, p in _enum_windows()
                  if title_substr.lower() in t.lower()]
    if not candidates:
        return None

    visible = [c for c in candidates
               if not any(m.lower() in c[1].lower() for m in EXCLUDE_TITLE_MARKERS)]
    pool = visible or candidates

    # 主窗口标题通常最长（带版本号/加载状态），隐藏窗口的标题反而更长但已被排除；
    # 这里选「不含隐藏标记」里标题最长的一个，作为主窗口。
    return max(pool, key=lambda c: len(c[1]))


def focus_window(hwnd):
    """把指定窗口拉到前台（含最小化恢复 + 前台锁绕过）。

    SetForegroundWindow 在 Windows 上受前台锁限制：非前台进程调用常被忽略。
    业界通用绕法是先 AttachThreadInput 到当前前台线程，再设置前台窗口。
    """
    # 1) 最小化则先恢复
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    else:
        user32.ShowWindow(hwnd, SW_SHOW)

    # 2) 绕过前台锁
    fg = user32.GetForegroundWindow()
    fg_thread = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    my_thread = kernel32.GetCurrentThreadId()
    attached = False
    if fg_thread and fg_thread != my_thread:
        attached = bool(user32.AttachThreadInput(my_thread, fg_thread, True))

    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        user32.SetFocus(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(my_thread, fg_thread, False)

    return user32.GetForegroundWindow() == hwnd


def focus_minecraft(title_substr="Minecraft", settle_ms=800, verbose=False):
    """找 MC 窗口并拉到前台。找到并成功置前返回 True。

    settle_ms：置前后等待的毫秒数——窗口获得焦点后渲染循环才会恢复正常节流，
    多给一点时间让 ticksToDo 重新开始累加。
    """
    w = find_minecraft_window(title_substr)
    if not w:
        if verbose:
            print(f"[win_focus] 未找到标题含 '{title_substr}' 的窗口")
        return False
    hwnd, title, pid = w
    ok = focus_window(hwnd)
    if verbose:
        print(f"[win_focus] hwnd={hwnd} pid={pid} title={title!r} 置前={'成功' if ok else '失败'}")
    if settle_ms:
        time.sleep(settle_ms / 1000.0)
    return ok


if __name__ == "__main__":
    w = find_minecraft_window()
    if not w:
        print("[FAIL] 没找到 Minecraft 窗口。当前可见窗口标题：")
        for _, t, p in _enum_windows():
            if t.strip():
                print(f"   pid={p}  {t}")
        sys.exit(1)
    ok = focus_minecraft(verbose=True)
    cmd = _pid_command_line(w[2])
    print(f"[INFO] 该进程命令行片段: {cmd[:120]}")
    print("[PASS]" if ok else "[FAIL]")
    sys.exit(0 if ok else 1)
