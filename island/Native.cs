using System.Runtime.InteropServices;

namespace Cuse.Island;

/// <summary>The Windows calls the island makes.</summary>
internal static class Native
{
    public const int WM_MOUSEACTIVATE = 0x21, WM_SYSCOMMAND = 0x112, WM_HOTKEY = 0x312, WM_SETTINGCHANGE = 0x1A, WM_SYSCOLORCHANGE = 0x15;
    public const int SC_KEYMENU = 0xF100, MA_NOACTIVATE = 3, VK_MENU = 0x12;
    public const uint MOD_ALT = 0x1, MOD_ALL = 0xF, MOD_NOREPEAT = 0x4000, VK_X = 0x58, WDA_EXCLUDEFROMCAPTURE = 0x11;
    public const long WS_EX_TRANSPARENT = 0x20, WS_EX_TOOLWINDOW = 0x80, WS_EX_NOACTIVATE = 0x08000000;
    private const int GWL_EXSTYLE = -20;
    private const uint SWP_NOSIZE = 0x1, SWP_NOMOVE = 0x2, SWP_NOACTIVATE = 0x10, KEYEVENTF_KEYUP = 0x2;
    private const uint GW_HWNDPREV = 3, DWMWA_CLOAKED = 14;
    private const byte UnusedKey = 0xE8;

    [DllImport("user32.dll")] public static extern bool RegisterHotKey(IntPtr window, int id, uint modifiers, uint key);
    [DllImport("user32.dll")] public static extern bool UnregisterHotKey(IntPtr window, int id);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern IntPtr GetShellWindow();
    [DllImport("user32.dll")] public static extern bool IsWindow(IntPtr window);
    [DllImport("user32.dll")] public static extern bool SetWindowDisplayAffinity(IntPtr window, uint affinity);
    [DllImport("user32.dll")] public static extern bool GetCursorPos(out Point at);
    [DllImport("user32.dll")] private static extern short GetAsyncKeyState(int key);
    [DllImport("user32.dll")] private static extern IntPtr SetWinEventHook(uint first, uint last, IntPtr module, WinEvent call, uint process, uint thread, uint flags);
    [DllImport("user32.dll")] private static extern bool SetForegroundWindow(IntPtr window);
    [DllImport("user32.dll")] private static extern bool SetWindowPos(IntPtr window, IntPtr after, int x, int y, int w, int h, uint flags);
    [DllImport("user32.dll")] private static extern void keybd_event(byte key, byte scan, uint flags, nuint extra);
    [DllImport("user32.dll")] private static extern nint GetWindowLongPtrW(IntPtr window, int index);
    [DllImport("user32.dll")] private static extern nint SetWindowLongPtrW(IntPtr window, int index, nint value);
    [DllImport("user32.dll")] private static extern IntPtr GetWindow(IntPtr window, uint which);
    [DllImport("user32.dll")] private static extern bool GetWindowRect(IntPtr window, out Rect at);
    [DllImport("user32.dll")] private static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr window, out int process);
    [DllImport("dwmapi.dll")] private static extern int DwmGetWindowAttribute(IntPtr window, uint what, out int value, int size);
    [DllImport("user32.dll")] private static extern IntPtr MonitorFromWindow(IntPtr window, uint flags);
    [DllImport("user32.dll")] private static extern bool GetMonitorInfoW(IntPtr monitor, ref MonitorInfo info);

    public delegate void WinEvent(IntPtr hook, uint what, IntPtr window, int o, int child, uint thread, uint time);

    /// <summary>`call` each time another window comes in front, on this thread. The caller keeps `call` alive.</summary>
    public static void OnFrontChange(WinEvent call) => SetWinEventHook(3, 3, IntPtr.Zero, call, 0, 0, 0);   // EVENT_SYSTEM_FOREGROUND

    /// <summary>Is the key down now, whatever this window has heard of it?</summary>
    public static bool IsDown(int key) => (GetAsyncKeyState(key) & 0x8000) != 0;

    public static bool SameMonitor(IntPtr one, IntPtr other) => MonitorFromWindow(one, 2) == MonitorFromWindow(other, 2);

    [StructLayout(LayoutKind.Sequential)]
    public struct Point { public int X, Y; }

    [StructLayout(LayoutKind.Sequential)]
    public struct Rect { public int Left, Top, Right, Bottom; }

    [StructLayout(LayoutKind.Sequential)]
    private struct MonitorInfo { public int Size; public Rect Monitor, Work; public uint Flags; }

    /// <summary>The work area, in pixels, of the monitor that holds `window`.</summary>
    public static Rect WorkArea(IntPtr window)
    {
        var info = new MonitorInfo { Size = Marshal.SizeOf<MonitorInfo>() };
        GetMonitorInfoW(MonitorFromWindow(window, 1), ref info);        // MONITOR_DEFAULTTOPRIMARY
        return info.Work;
    }

    /// <summary>There, and above every other window, without taking the keyboard.</summary>
    public static void Place(IntPtr window, int x, int y) => SetWindowPos(window, -1, x, y, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE);

    public static void KeepOnTop(IntPtr window) => SetWindowPos(window, -1, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE);

    /// <summary>Does another program's window that can be seen lie over `window`? A topmost window can go over another
    /// without coming in front, which OnFrontChange does not hear of.</summary>
    public static bool IsCovered(IntPtr window)
    {
        if (!GetWindowRect(window, out var mine)) return false;
        var most = 1000;                // the order may change on the way, and the walk never end
        for (var above = GetWindow(window, GW_HWNDPREV); above != IntPtr.Zero && most-- > 0; above = GetWindow(above, GW_HWNDPREV))
        {
            if (!IsWindowVisible(above) || !GetWindowRect(above, out var its)) continue;
            if (its.Left >= mine.Right || its.Right <= mine.Left || its.Top >= mine.Bottom || its.Bottom <= mine.Top) continue;
            GetWindowThreadProcessId(above, out var owner);
            if (owner == Environment.ProcessId) continue;           // the box's own menus and tips
            if (DwmGetWindowAttribute(above, DWMWA_CLOAKED, out var cloaked, sizeof(int)) == 0 && cloaked != 0) continue;     // hidden by Windows
            return true;
        }
        return false;
    }

    public static void Style(IntPtr window, long on, long off) =>
        SetWindowLongPtrW(window, GWL_EXSTYLE, (nint)((GetWindowLongPtrW(window, GWL_EXSTYLE) | on) & ~off));

    /// <summary>`window` in front. A hotkey or a click gives this right; without it Windows refuses until this
    /// program has sent the last input, so a key that no program uses is tapped.</summary>
    public static void BringForward(IntPtr window)
    {
        SetForegroundWindow(window);
        if (GetForegroundWindow() == window) return;
        keybd_event(UnusedKey, 0, 0, 0);
        keybd_event(UnusedKey, 0, KEYEVENTF_KEYUP, 0);
        SetForegroundWindow(window);
    }
}
