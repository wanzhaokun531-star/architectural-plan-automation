using System;
using System.Collections.Generic;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Text;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.EditorInput;
using Autodesk.AutoCAD.Geometry;

// T20 V8 x64. Call on the current document's main command thread.
public static class T20DoubleFlight
{
    static readonly CultureInfo Numbers = CultureInfo.InvariantCulture;
    delegate bool Visit(IntPtr window, IntPtr context);
    [DllImport("kernel32")] static extern uint GetCurrentThreadId();
    [DllImport("user32")] static extern bool EnumThreadWindows(uint threadId, Visit visit, IntPtr context);
    [DllImport("user32")] static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32")] static extern bool IsWindowEnabled(IntPtr window);
    [DllImport("user32")] static extern IntPtr GetActiveWindow();
    [DllImport("user32")] static extern IntPtr GetWindow(IntPtr window, uint command);
    [DllImport("user32")] static extern bool PostMessage(IntPtr window, uint message, IntPtr wp, IntPtr lp);
    [DllImport("user32")] static extern IntPtr GetDlgItem(IntPtr dialog, int id);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr window, StringBuilder text, int size);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr window, StringBuilder text, int size);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern IntPtr SendMessage(IntPtr window, uint message, IntPtr wp, IntPtr lp);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern IntPtr SendMessage(IntPtr window, uint message, IntPtr wp, string value);

    static string Caption(IntPtr window)
    {
        var result = new StringBuilder(220);
        GetWindowText(window, result, result.Capacity);
        return result.ToString();
    }
    static string Class(IntPtr window)
    {
        var result = new StringBuilder(120);
        GetClassName(window, result, result.Capacity);
        return result.ToString();
    }
    static bool OwnedBy(IntPtr window, IntPtr main)
    {
        for (var owner = GetWindow(window, 4); owner != IntPtr.Zero; owner = GetWindow(owner, 4))
            if (owner == main) return true;
        return false;
    }
    static IntPtr Panel(IntPtr main, HashSet<IntPtr> existing)
    {
        IntPtr panel = IntPtr.Zero;
        EnumThreadWindows(GetCurrentThreadId(), delegate(IntPtr window, IntPtr context) {
            if (existing.Contains(window) || !IsWindowVisible(window) || !OwnedBy(window, main)
                || Class(window) != "#32770" || Caption(window) != "矩形双跑梯段")
                return true;
            panel = window;
            return false;
        }, IntPtr.Zero);
        return panel;
    }
    static IntPtr Field(IntPtr panel, int id, string type)
    {
        IntPtr field = GetDlgItem(panel, id);
        if (field == IntPtr.Zero || !IsWindowVisible(field) || !IsWindowEnabled(field) || Class(field) != type)
            throw new InvalidOperationException("T20 双跑楼梯字段不可用 " + id);
        return field;
    }
    static void SetNumber(IntPtr panel, int id, double value)
    {
        bool combo = id == 5113;
        IntPtr field = Field(panel, id, combo ? "ComboBox" : "Edit");
        if (SendMessage(field, 12, IntPtr.Zero, value.ToString("0.########", Numbers)) == IntPtr.Zero)
            throw new InvalidOperationException("T20 拒绝数值 " + id);
        SendMessage(panel, 0x111, new IntPtr(id | ((combo ? 5 : 0x300) << 16)), field);
        SendMessage(panel, 0x111, new IntPtr(id | ((combo ? 4 : 0x200) << 16)), field);
    }
    static void CheckNumber(IntPtr panel, int id, double value, double tolerance)
    {
        double read;
        string text = Caption(Field(panel, id, id == 5113 ? "ComboBox" : "Edit"));
        if (!double.TryParse(text, NumberStyles.Float, Numbers, out read) || Math.Abs(value - read) > tolerance)
            throw new InvalidOperationException("T20 参数读回不符 " + id + " 期望 " + value + " 实得 " + text);
    }
    static void Select(IntPtr panel, int id, string title)
    {
        IntPtr button = Field(panel, id, "Button");
        if (Caption(button) != title) throw new InvalidOperationException("T20 楼层控件名称变化");
        if (SendMessage(button, 0xF0, IntPtr.Zero, IntPtr.Zero).ToInt32() != 1)
            SendMessage(button, 0xF5, IntPtr.Zero, IntPtr.Zero);
        if (SendMessage(button, 0xF0, IntPtr.Zero, IntPtr.Zero).ToInt32() != 1)
            throw new InvalidOperationException("T20 楼层参数读回不符");
    }
    public static ObjectId Create(Document drawing, Point3d insertion, double rise, int first, int second,
        double going, double stairwell, double flightWidth, double landing, string floor, string side)
    {
        if (!(rise > 0 && going > 0 && flightWidth > 0 && stairwell >= 2 * flightWidth &&
              landing > 0 && first > 0 && second > 0))
            throw new ArgumentException("楼梯计算参数无效");
        var added = new List<ObjectId>();
        ObjectEventHandler appended = delegate(object sender, ObjectEventArgs e) {
            if (e.DBObject.GetRXClass().Name == "TDbRectStair") added.Add(e.DBObject.ObjectId);
        };
        drawing.Database.ObjectAppended += appended;
        try {
            drawing.Editor.Command("TRStair", insertion, "");
            added.RemoveAll(delegate(ObjectId id) { return id.IsNull || id.IsErased; });
            if (added.Count != 1)
                throw new InvalidOperationException("TRStair 未生成唯一的天正双跑楼梯");
            EditNative(drawing, added[0], delegate(IntPtr panel) {
                Apply(panel, rise, first, second, going, stairwell, flightWidth, landing, floor, side);
            });
            return added[0];
        } catch {
            using (var tr = drawing.Database.TransactionManager.StartTransaction()) {
                foreach (ObjectId id in added)
                    if (!id.IsNull && !id.IsErased) tr.GetObject(id, OpenMode.ForWrite).Erase();
                tr.Commit();
            }
            throw;
        } finally {
            drawing.Database.ObjectAppended -= appended;
        }
    }
    static void EditNative(Document drawing, ObjectId target, Action<IntPtr> edit)
    {
        RunEditor(delegate { drawing.Editor.Command("TObjEdit",target); },edit,
                  Autodesk.AutoCAD.ApplicationServices.Application.MainWindow.Handle,TimeSpan.FromSeconds(15));
    }
    static void RunEditor(Action command, Action<IntPtr> edit, IntPtr main, TimeSpan timeout)
    {
        bool done = false;
        System.Exception failure = null;
        var existing = new HashSet<IntPtr>();
        EnumThreadWindows(GetCurrentThreadId(), delegate(IntPtr w, IntPtr _) { if (IsWindowVisible(w)) existing.Add(w); return true; }, IntPtr.Zero);
        var clock = System.Diagnostics.Stopwatch.StartNew();
        using (var timer = new System.Windows.Forms.Timer()) {
            timer.Interval = 80;
            timer.Tick += delegate {
                if (clock.Elapsed >= timeout || failure != null) {
                    IntPtr active = GetActiveWindow();
                    if (failure == null) failure = new TimeoutException("TObjEdit 超时，活动窗口：" + Caption(active));
                    bool cancelled = false;
                    EnumThreadWindows(GetCurrentThreadId(), delegate(IntPtr w,IntPtr _) {
                        if (!IsWindowVisible(w) || !IsWindowEnabled(w) || existing.Contains(w)) return true;
                        var parent = GetWindow(w,4);
                        if (parent==IntPtr.Zero || IsWindowEnabled(parent) || !OwnedBy(w,main)) return true;
                        cancelled=PostMessage(w,0x10,IntPtr.Zero,IntPtr.Zero);
                        return !cancelled;
                    },IntPtr.Zero);
                    if (!cancelled && IsWindowEnabled(main)) {
                        PostMessage(main, 0x100, new IntPtr(27), IntPtr.Zero);
                        PostMessage(main, 0x101, new IntPtr(27), IntPtr.Zero);
                    }
                    return;
                }
                if (done) return;
                IntPtr panel = Panel(main,existing);
                if (panel == IntPtr.Zero) return;
                try {
                    var ok = Field(panel, 1, "Button");
                    if (Caption(ok) != "确定") return;
                    edit(panel);
                    done = true;
                    SendMessage(ok,0xF5,IntPtr.Zero,IntPtr.Zero);
                } catch(System.Exception error) {
                    failure=error;
                    var cancel=GetDlgItem(panel,2);
                    if(cancel!=IntPtr.Zero) SendMessage(cancel,0xF5,IntPtr.Zero,IntPtr.Zero);
                }
            };
            timer.Start();
            try {command();}
            finally {timer.Stop();}
        }
        if (!done || failure!=null) throw new InvalidOperationException("天正原生楼梯编辑未完成",failure);
    }
    public static void SetGoing(Document drawing, ObjectId target, double going)
    {
        EditNative(drawing,target,delegate(IntPtr panel) {
            SetNumber(panel,5028,going);
            CheckNumber(panel,5028,going,.001);
        });
    }
    static void Apply(IntPtr panel, double rise, int first, int second, double going, double stairwell,
        double flightWidth, double landing, string floor, string side)
    {
        var floorControls = new Dictionary<string,int> {{"首层",5066},{"中层",5067},{"顶层",5068}};
        var sides = new Dictionary<string,int> {{"左边",5076},{"右边",5077}};
        Select(panel, floorControls[floor], floor);
        Select(panel, sides[side], side);
        Select(panel, 6092, "矩形");
        SetNumber(panel, 5113, rise);
        SetNumber(panel, 5030, first + second);
        SetNumber(panel, 5107, first);
        SetNumber(panel, 6034, second);
        SetNumber(panel, 5028, going);
        SetNumber(panel, 6033, stairwell);
        SetNumber(panel, 5027, flightWidth);
        SetNumber(panel, 5051, landing);
        CheckNumber(panel, 5113, rise, .001);
        CheckNumber(panel, 5030, first + second, 0);
        CheckNumber(panel, 5107, first, 0);
        CheckNumber(panel, 6034, second, 0);
        CheckNumber(panel, 5029, rise / (first + second), .011);
        CheckNumber(panel, 5028, going, .001);
        CheckNumber(panel, 6033, stairwell, .001);
        CheckNumber(panel, 5027, flightWidth, .001);
        CheckNumber(panel, 5051, landing, .001);
    }
}
