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
public static partial class T20DoubleFlight
{
    static readonly CultureInfo Numbers = CultureInfo.InvariantCulture;
    delegate bool Visit(IntPtr window, IntPtr context);
    [DllImport("kernel32")] static extern uint GetCurrentThreadId();
    [DllImport("user32")] static extern bool EnumThreadWindows(uint threadId, Visit visit, IntPtr context);
    [DllImport("user32")] static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32")] static extern bool IsWindowEnabled(IntPtr window);
    [DllImport("user32")] static extern IntPtr GetDlgItem(IntPtr dialog, int id);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr window, StringBuilder text, int size);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr window, StringBuilder text, int size);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern IntPtr SendMessage(IntPtr window, uint message, IntPtr wp, IntPtr lp);
    [DllImport("user32", CharSet=CharSet.Unicode)] static extern IntPtr SendMessage(IntPtr window, uint message, IntPtr wp, string value);

    [DllImport("user32",CharSet=CharSet.Unicode)] static extern bool PostMessage(IntPtr window,uint message,IntPtr wp,IntPtr lp);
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
    static IntPtr Panel(string expected="矩形双跑梯段")
    {
        IntPtr panel = IntPtr.Zero;
        EnumThreadWindows(GetCurrentThreadId(), delegate(IntPtr window, IntPtr context) {
            if (Class(window) != "#32770" || !IsWindowVisible(window) || Caption(window) != expected)
                return true;
            panel = window;
            return false;
        }, IntPtr.Zero);
        if (panel == IntPtr.Zero) throw new InvalidOperationException("T20 双跑楼梯面板未打开");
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
            // Repeated TRStair can keep the dockless insertion palette alive.
            // Never close the property editor or a window on another CAD thread.
            using(var endPlacement=new System.Windows.Forms.Timer()){
                endPlacement.Interval=300;
                endPlacement.Tick+=delegate {
                    IntPtr panel;
                    try { panel=Panel(); } catch(InvalidOperationException) {return;}
                    if(IsWindowVisible(GetDlgItem(panel,1)) || !IsWindowVisible(GetDlgItem(panel,5113))
                       || !IsWindowVisible(GetDlgItem(panel,6033)))return;
                    endPlacement.Stop();
                    PostMessage(panel,0x10,IntPtr.Zero,IntPtr.Zero);
                };
                endPlacement.Start();
                try {drawing.Editor.Command("TRStair", insertion, "");}
                finally {endPlacement.Stop();}
            }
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
    static void EditNative(Document drawing, ObjectId target, Action<IntPtr> edit, bool accept=true,string expected="矩形双跑梯段")
    {
        bool done = false;
        System.Exception failure = null;
        using (var timer = new System.Windows.Forms.Timer()) {
            timer.Interval = 80;
            timer.Tick += delegate {
                if (done || failure != null) return;
                IntPtr panel;
                try { panel=Panel(expected); } catch(InvalidOperationException) { return; }
                try {
                    var ok = Field(panel, 1, "Button");
                    if (Caption(ok) != "确定") return;
                    edit(panel);
                    done = true;
                    SendMessage(accept?ok:Field(panel,2,"Button"),0xF5,IntPtr.Zero,IntPtr.Zero);
                } catch(System.Exception error) {
                    failure=error;
                    var cancel=GetDlgItem(panel,2);
                    if(cancel!=IntPtr.Zero) SendMessage(cancel,0xF5,IntPtr.Zero,IntPtr.Zero);
                }
            };
            timer.Start();
            try {drawing.Editor.Command("TObjEdit",target);}
            finally {timer.Stop();}
        }
        if (!done || failure!=null) throw new InvalidOperationException("天正原生楼梯编辑未完成",failure);
    }
    public static void ReadOrApply(Document drawing, ObjectId id, bool apply, double rise, int first, int second,
        double going, double stairwell, double flightWidth, double landing, string floor, string side,
        out Dictionary<string,string> readback, Action<IntPtr> inspect = null)
    {
        var fields = new Dictionary<string,string>();
        EditNative(drawing,id,delegate(IntPtr panel) {
            if(apply) Apply(panel,rise,first,second,going,stairwell,flightWidth,landing,floor,side);
            if (inspect != null) inspect(panel);
            foreach(int i in new[]{5113,5030,5107,6034,5029,5028,6033,5027,5051}) {
                var w=Field(panel,i,i==5113?"ComboBox":"Edit"); fields[i.ToString()]=Caption(w);
            }
            foreach(int i in new[]{5066,5067,5068,5076,5077}) {
                var w=GetDlgItem(panel,i);fields[i.ToString()]=SendMessage(w,0xf0,IntPtr.Zero,IntPtr.Zero).ToInt32().ToString();
            }
        },apply);
        readback=fields;
    }
    public static void RestoreRise(Document drawing,ObjectId id,double rise,int first,int second,bool byRiser,
            double going,double well,double flight,double landing) {
        EditNative(drawing,id,delegate(IntPtr panel){
            // Height retries cannot adopt a different well, pitch or landing.
            CheckNumber(panel,5028,going,.001);
            CheckNumber(panel,6033,well,.001);
            CheckNumber(panel,5027,flight,.001);
            CheckNumber(panel,5051,landing,.001);
            CheckNumber(panel,5030,first+second,0);
            if(byRiser) SetNumber(panel,5029,rise/(first+second));
            else SetNumber(panel,5113,rise);
            // T20 redistributes odd totals when the storey height changes.
            if(Caption(Field(panel,5107,"Edit"))!=first.ToString(Numbers) ||
               Caption(Field(panel,6034,"Edit"))!=second.ToString(Numbers)){
                SetNumber(panel,5107,first);
                SetNumber(panel,6034,second);
            }
            CheckNumber(panel,5030,first+second,0);
            CheckNumber(panel,5107,first,0);
            CheckNumber(panel,6034,second,0);
            CheckNumber(panel,5029,rise/(first+second),.011);
            CheckNumber(panel,5028,going,.001);
            CheckNumber(panel,6033,well,.001);
            CheckNumber(panel,5027,flight,.001);
            CheckNumber(panel,5051,landing,.001);
        });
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
        // The panel rounds its computed riser to two decimals. Preserve the
        // calculated height in the edit control through acceptance.
        double exact=rise/(first+second);
        if(Math.Abs(Math.Round(exact,2)*(first+second)-rise)>.01){
            var edit=Field(panel,5029,"Edit");
            string value=exact.ToString("0.########",Numbers);
            if(SendMessage(edit,12,IntPtr.Zero,value)==IntPtr.Zero)
                throw new InvalidOperationException("天正拒绝写入计算踏高");
            CheckNumber(panel,5029,exact,.000001);
            CheckNumber(panel,5113,rise,.001);
        }
    }
}
