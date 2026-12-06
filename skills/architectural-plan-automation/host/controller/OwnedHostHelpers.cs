using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;

public static class CodexStage1AtomicFile {
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    public static extern bool MoveFileExW(string existingFileName, string newFileName, uint flags);
}

public static class OwnStartupDetail111 {
    public delegate bool EnumProc(IntPtr w, IntPtr p);
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern IntPtr OpenDesktop(string name, int flags, bool inherit, int access);
    [DllImport("user32")] static extern bool CloseDesktop(IntPtr h);
    [DllImport("user32")] static extern bool EnumDesktopWindows(IntPtr d, EnumProc f, IntPtr p);
    [DllImport("user32")] static extern bool EnumChildWindows(IntPtr d, EnumProc f, IntPtr p);
    [DllImport("user32")] static extern uint GetWindowThreadProcessId(IntPtr w, out uint pid);
    [DllImport("user32")] static extern IntPtr GetWindow(IntPtr w, uint cmd);
    [DllImport("user32")] static extern bool IsWindowVisible(IntPtr w);
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr w, StringBuilder b, int n);
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern IntPtr SendMessageTimeout(IntPtr w, uint m, IntPtr a, StringBuilder b, int flags, int ms, out UIntPtr v);
    [DllImport("user32")] static extern int GetDlgCtrlID(IntPtr w);
    [DllImport("user32", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool PostMessage(IntPtr w, uint m, IntPtr a, IntPtr b);
    static string Class(IntPtr w) { var b = new StringBuilder(128); GetClassName(w, b, b.Capacity); return b.ToString(); }
    static string Text(IntPtr w) { var b = new StringBuilder(256); UIntPtr v; return SendMessageTimeout(w, 13, (IntPtr)b.Capacity, b, 2, 1000, out v) == IntPtr.Zero ? "" : b.ToString(); }
    static bool Owned(IntPtr w, uint pid, uint thread) { uint owner; return GetWindowThreadProcessId(w, out owner) == thread && owner == pid && IsWindowVisible(w); }
    public static string Handle(string desktop, uint pid, uint thread) {
        IntPtr d = OpenDesktop(desktop, 0, false, 0x41);
        if (d == IntPtr.Zero) throw new Exception("desktop");
        try {
            var actions = new List<Tuple<IntPtr, IntPtr, int>>();
            EnumDesktopWindows(d, (w, p) => {
                if (!Owned(w, pid, thread)) return true;
                var cls = Class(w);
                if (cls == "#32770") Console.WriteLine("DIALOG title=[" + Text(w) + "] owner=" + GetWindow(w, 4));
                if (cls == "#32770") EnumChildWindows(w, (c, x) => {
                    if (!Class(c).Contains("EDIT"))
                        Console.WriteLine("{0} {1} visible={2} {3}", Class(c), GetDlgCtrlID(c), IsWindowVisible(c), Text(c));
                    return true;
                }, IntPtr.Zero);
                if (cls == "#32770" && Text(w) == "AutoCAD 消息") {
                    int prompt = 0, buttons = 0, other = 0; IntPtr confirm = IntPtr.Zero;
                    EnumChildWindows(w, (c, x) => {
                        if (!Owned(c, pid, thread)) return true;
                        if (Class(c) == "Static" && Text(c) == "获取自动更新出错：网络连接失败") ++prompt;
                        else if (Class(c) == "Button" && GetDlgCtrlID(c) == 2 && Text(c) == "确定") { ++buttons; confirm = c; }
                        else ++other;
                        return true;
                    }, IntPtr.Zero);
                    if (prompt == 1 && buttons == 1 && other == 0) actions.Add(Tuple.Create(w, confirm, 1));
                }
                return true;
            }, IntPtr.Zero);
            if (actions.Count != 1) return "";
            var a = actions[0];
            if (!Owned(a.Item1, pid, thread) || !Owned(a.Item2, pid, thread)) return "";
            if (a.Item3 == 1 && Class(a.Item1) == "#32770" && Class(a.Item2) == "Button" && Text(a.Item2) == "确定")
                return PostMessage(a.Item1, 0x0111, (IntPtr)2, a.Item2) ? "acknowledged exact update network failure" : "";
            return "";
        } finally { CloseDesktop(d); }
    }
}

public static class OwnSourceFontPrompt112 {
    static long previousPrompt;
    public static bool SelectResponse(long window) {
        if (window == 0) { previousPrompt = 0; return false; }
        if (previousPrompt == window) return false;
        previousPrompt = window; return true;
    }
    public delegate bool EnumProc(IntPtr w, IntPtr p);
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern IntPtr OpenDesktop(string name, int flags, bool inherit, int access);
    [DllImport("user32")] static extern bool CloseDesktop(IntPtr h);
    [DllImport("user32")] static extern bool EnumDesktopWindows(IntPtr d, EnumProc f, IntPtr p);
    [DllImport("user32")] static extern bool EnumChildWindows(IntPtr d, EnumProc f, IntPtr p);
    [DllImport("user32")] static extern uint GetWindowThreadProcessId(IntPtr w, out uint pid);
    [DllImport("user32")] static extern bool IsWindowVisible(IntPtr w);
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr w, StringBuilder b, int n);
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern IntPtr SendMessageTimeout(IntPtr w, uint m, IntPtr a, StringBuilder b, int flags, int ms, out UIntPtr v);
    [DllImport("user32", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool PostMessage(IntPtr w, uint m, IntPtr a, IntPtr b);
    static string Class(IntPtr w) { var b = new StringBuilder(128); GetClassName(w, b, b.Capacity); return b.ToString(); }
    static string Text(IntPtr w) { var b = new StringBuilder(256); UIntPtr v; return SendMessageTimeout(w, 13, (IntPtr)b.Capacity, b, 2, 1000, out v) == IntPtr.Zero ? "" : b.ToString(); }
    static bool Owned(IntPtr w, uint pid, uint thread) { uint owner; return GetWindowThreadProcessId(w, out owner) == thread && owner == pid && IsWindowVisible(w); }
    public static string Handle(string desktop, uint pid, uint thread) {
        IntPtr d = OpenDesktop(desktop, 0, false, 0x41);
        if (d == IntPtr.Zero) throw new Exception("desktop");
        try {
            var actions = new List<Tuple<IntPtr, IntPtr, int>>();
            EnumDesktopWindows(d, (w, p) => {
                if (!Owned(w, pid, thread)) return true;
                var cls = Class(w);
                if (cls == "#32770" && Text(w) == "缺少 SHX 文件") {
                    int prompt = 0, buttons = 0, other = 0; IntPtr confirm = IntPtr.Zero;
                    EnumChildWindows(w, (c, x) => {
                        if (!Owned(c, pid, thread)) return true;
                        if (Class(c) == "Button" && Text(c) == "为每个 SHX 文件指定替换文件") ++prompt;
                        else if (Class(c) == "Button" && Text(c) == "忽略缺少的 SHX 文件并继续") { ++buttons; confirm = c; }
                        else ++other;
                        return true;
                    }, IntPtr.Zero);
                    if (prompt == 1 && buttons == 1) actions.Add(Tuple.Create(w, confirm, 1));
                }
                return true;
            }, IntPtr.Zero);
            if (actions.Count == 0) { SelectResponse(0); return ""; }
            if (actions.Count != 1) return "ambiguous owned SHX prompts";
            var a = actions[0];
            if (!Owned(a.Item1, pid, thread) || !Owned(a.Item2, pid, thread)) return "";
            if (a.Item3 == 1 && Class(a.Item1) == "#32770" && Class(a.Item2) == "Button" && Text(a.Item1) == "缺少 SHX 文件" && Text(a.Item2) == "忽略缺少的 SHX 文件并继续") {
                if (!SelectResponse(a.Item1.ToInt64())) return "waiting for owned SHX prompt to close";
                return PostMessage(a.Item2, 0x00F5, IntPtr.Zero, IntPtr.Zero) ? "continued exact source SHX prompt" : "owned SHX response failed";
            }
            return "";
        } finally { CloseDesktop(d); }
    }
}
