using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.EditorInput;
using Autodesk.AutoCAD.Geometry;
using CoreApp = Autodesk.AutoCAD.ApplicationServices.Core.Application;

public class NativeStairInput
{
    public string key { get; set; }
    public int floorMode { get; set; }
    public string baselineSide { get; set; }
    public int count { get; set; }
    public double height { get; set; }
    public double width { get; set; }
    public double pitch { get; set; }
    public double[][] path { get; set; }
    public string[] originalLines { get; set; }
    public double[] limits { get; set; }
    public double minWidth { get; set; }
    public double minHeight { get; set; }
    public double tolerance { get; set; }
}

public partial class SourcePlan
{
    delegate bool VisitControl(IntPtr window, IntPtr argument);
    [DllImport("kernel32")] static extern uint GetCurrentThreadId();
    [DllImport("user32")] static extern bool EnumThreadWindows(uint id, VisitControl callback, IntPtr arg);
    [DllImport("user32")] static extern bool EnumChildWindows(IntPtr parent, VisitControl callback, IntPtr arg);
    [DllImport("user32")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32")] static extern bool IsWindowEnabled(IntPtr h);
    [DllImport("user32")] static extern IntPtr GetDlgItem(IntPtr parent, int id);
    [DllImport("user32")] static extern int GetDlgCtrlID(IntPtr h);
    [DllImport("user32")] static extern IntPtr GetParent(IntPtr h);
    [DllImport("user32")] static extern IntPtr GetFocus();
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder text, int length);
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder text, int length);
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern bool SetWindowText(IntPtr h, string text);
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern IntPtr SendMessage(IntPtr h, uint m, IntPtr wp, IntPtr lp);
    [DllImport("user32", EntryPoint = "SendMessageW", CharSet = CharSet.Unicode)] static extern IntPtr SendTextMessage(IntPtr h, uint m, IntPtr wp, string text);
    [DllImport("user32", CharSet = CharSet.Unicode)] static extern bool PostMessage(IntPtr h, uint m, IntPtr wp, IntPtr lp);
    [StructLayout(LayoutKind.Sequential)] struct Rct { public int left, top, right, bottom; }
    [DllImport("user32")] static extern bool GetWindowRect(IntPtr h, out Rct rect);

    static string WText(IntPtr h)
    {
        var t = new StringBuilder(600);
        GetWindowText(h, t, t.Capacity);
        return t.ToString();
    }

    static string WClass(IntPtr h)
    {
        var t = new StringBuilder(130);
        GetClassName(h, t, t.Capacity);
        return t.ToString();
    }

    static Rct WR(IntPtr h)
    {
        Rct r;
        GetWindowRect(h, out r);
        return r;
    }

    static List<IntPtr> Children(IntPtr h)
    {
        var result = new List<IntPtr>();
        EnumChildWindows(h, (w, a) => { result.Add(w); return true; }, IntPtr.Zero);
        return result;
    }

    static IntPtr OwnDialog(Func<string, bool> predicate)
    {
        IntPtr panel = IntPtr.Zero;
        EnumThreadWindows(GetCurrentThreadId(), (w, a) =>
        {
            if (IsWindowVisible(w) && WClass(w) == "#32770" && predicate(WText(w))) panel = w;
            return true;
        }, IntPtr.Zero);
        return panel;
    }

    static object[] ControlReport(IntPtr panel)
    {
        return Children(panel).Select(x => (object)new
        {
            id = GetDlgCtrlID(x),
            cn = WClass(x),
            txt = WText(x),
            vis = IsWindowVisible(x),
            enable = IsWindowEnabled(x)
        }).ToArray();
    }

    static IntPtr NearbyEdit(IntPtr panel, string pattern)
    {
        var all = Children(panel).Where(IsWindowVisible).ToArray();
        var lab = all.FirstOrDefault(t => Regex.IsMatch(WText(t).Trim(), pattern) && WClass(t) != "Edit" && WClass(t) != "ComboBox");
        if (lab == IntPtr.Zero) return IntPtr.Zero;
        var lr = WR(lab);
        return all.Where(t => WClass(t) == "Edit" && IsWindowEnabled(t))
            .Where(t => Math.Abs((WR(t).top + WR(t).bottom - lr.top - lr.bottom) / 2.0) < Math.Max(15, lr.bottom - lr.top) && WR(t).left > lr.left)
            .OrderBy(t => Math.Abs(WR(t).left - lr.right) + 4 * Math.Abs(WR(t).top - lr.top))
            .FirstOrDefault();
    }

    static void WriteControl(IntPtr edit, string value)
    {
        if (edit == IntPtr.Zero || !IsWindowEnabled(edit) || !IsWindowVisible(edit))
            throw new InvalidDataException("Public editable control unavailable");
        if (!SetWindowText(edit, value))
            throw new InvalidDataException("Public control write failed");
        IntPtr parent = GetParent(edit);
        int id = GetDlgCtrlID(edit);
        SendMessage(parent, 0x111, (IntPtr)((0x0300 << 16) | (id & 65535)), edit);
        SendMessage(parent, 0x111, (IntPtr)((0x0200 << 16) | (id & 65535)), edit);
        if (WClass(parent) == "ComboBox")
        {
            IntPtr grand = GetParent(parent);
            int cid = GetDlgCtrlID(parent);
            SendMessage(grand, 0x111, (IntPtr)((5 << 16) | (cid & 65535)), parent);
            SendMessage(grand, 0x111, (IntPtr)((4 << 16) | (cid & 65535)), parent);
        }
    }

    static string stairPanelFailure;
    static NativeStairInput currentStair;
    static bool fieldsSet;

    static void StairHeight(IntPtr panel, double target)
    {
        var combo = GetDlgItem(panel, 5423);
        if (WClass(combo) != "ComboBox") throw new InvalidDataException("No storey height selector");
        string value = target.ToString("0.##", CultureInfo.InvariantCulture);
        var found = SendTextMessage(combo, 0x158, (IntPtr)(-1), value);
        if (found.ToInt32() >= 0)
        {
            SendMessage(combo, 0x14E, found, IntPtr.Zero);
            SendMessage(panel, 0x111, (IntPtr)(5423 | (1 << 16)), combo);
        }
        SendTextMessage(combo, 12, IntPtr.Zero, value);
        SendMessage(panel, 0x111, (IntPtr)(5423 | (5 << 16)), combo);
        SendMessage(panel, 0x111, (IntPtr)(5423 | (4 << 16)), combo);
        if (WText(combo) != value) throw new InvalidDataException("Storey height selector differs");
    }

    static void ConfirmNativeStair(Document doc, ObjectId id, NativeStairInput s)
    {
        bool done = false;
        string failure = null;
        using (var timer = new System.Windows.Forms.Timer())
        {
            timer.Interval = 80;
            timer.Tick += delegate
            {
                if (done || failure != null) return;
                var panel = OwnDialog(n => n.Contains("多跑楼梯"));
                if (panel == IntPtr.Zero) return;
                var ok = GetDlgItem(panel, 1);
                if (ok == IntPtr.Zero || !IsWindowVisible(ok) || WText(ok) != "确定") return;
                File.WriteAllText(Path.Combine(Folder(), "stair-edit-" + s.key + ".json"), Json().Serialize(ControlReport(panel)));
                try
                {
                    var floor = GetDlgItem(panel, 5066 + s.floorMode);
                    if (SendMessage(floor, 0xf0, IntPtr.Zero, IntPtr.Zero).ToInt32() != 1)
                        SendMessage(floor, 0xf5, IntPtr.Zero, IntPtr.Zero);
                    if(!String.IsNullOrEmpty(s.baselineSide)){
            if(s.baselineSide!="left" && s.baselineSide!="right")throw new InvalidDataException("Unknown stair baseline side");
            var sideButton=GetDlgItem(panel,s.baselineSide=="right"?5115:5114);
            if(sideButton==IntPtr.Zero || SendMessage(sideButton,0xF0,IntPtr.Zero,IntPtr.Zero).ToInt32()!=1)
                throw new InvalidDataException("Stair baseline side not confirmed");
        }
        StairHeight(panel, s.height);
                    WriteControl(GetDlgItem(panel, 5030), s.count.ToString(CultureInfo.InvariantCulture));
                    var rise = GetDlgItem(panel, 5029);
                    if (Math.Abs(double.Parse(WText(rise), CultureInfo.InvariantCulture) - s.height / s.count) > .55)
                    {
                        WriteControl(rise, (s.height / s.count).ToString("0.########", CultureInfo.InvariantCulture));
                    }
                    done = true;
                    SendMessage(ok, 0xf5, IntPtr.Zero, IntPtr.Zero);
                }
                catch (System.Exception ex)
                {
                    failure = ex.Message;
                    var cancel = GetDlgItem(panel, 2);
                    if (cancel != IntPtr.Zero) SendMessage(cancel, 0xf5, IntPtr.Zero, IntPtr.Zero);
                }
            };
            timer.Start();
            try { doc.Editor.Command("TObjEdit", id); }
            finally { timer.Stop(); }
        }
        if (!done) throw new InvalidDataException(failure ?? "Native editable stair form was unavailable");
    }

    static Dictionary<string, string> ReadOnlyStairForm(Document doc, ObjectId id)
    {
        var data = new Dictionary<string, string>();
        bool complete = false;
        using (var timer = new System.Windows.Forms.Timer())
        {
            timer.Interval = 80;
            timer.Tick += delegate
            {
                if (complete) return;
                var panel = OwnDialog(n => n.Contains("多跑楼梯"));
                if (panel == IntPtr.Zero) return;
                var cancel = GetDlgItem(panel, 2);
                if (cancel == IntPtr.Zero || !IsWindowVisible(cancel) || WText(cancel) != "取消") return;
                foreach (int key in new[] { 5423, 5030, 5027, 5028, 5029 })
                    data[key.ToString(CultureInfo.InvariantCulture)] = WText(GetDlgItem(panel, key));
                foreach (int key in new[] { 5066, 5067, 5068 })
                    data[key.ToString(CultureInfo.InvariantCulture)] = SendMessage(GetDlgItem(panel, key), 0xf0, IntPtr.Zero, IntPtr.Zero).ToInt32().ToString(CultureInfo.InvariantCulture);
                complete = true;
                SendMessage(cancel, 0xf5, IntPtr.Zero, IntPtr.Zero);
            };
            timer.Start();
            try { doc.Editor.Command("TObjEdit", id); }
            finally { timer.Stop(); }
        }
        if (!complete) throw new InvalidDataException("Stair read-only form unavailable " + id.Handle);
        return data;
    }

    static bool ReadStair(Document doc, ObjectId id, NativeStairInput s)
    {
        var path = Path.Combine(Folder(), "list-stair-" + s.key + ".txt");
        ListProperties(doc, id, path);
        var log = File.ReadAllText(path);
        var overall = Regex.Match(log, @"楼梯高[ \t]*[:：][ \t]*([\d.]+)");
        var each = Regex.Match(log, @"踏步高[ \t]*[:：][ \t]*([\d.]+)");
        return overall.Success && each.Success
            && Math.Abs(double.Parse(overall.Groups[1].Value, CultureInfo.InvariantCulture) - s.height) < .01
            && Math.Abs(double.Parse(each.Groups[1].Value, CultureInfo.InvariantCulture) - s.height / s.count) < .55;
    }

    static bool SetStairFields(IntPtr panel, NativeStairInput s)
    {
        var height = NearbyEdit(panel, @"^楼梯高[度]?[：:]?$");
        if (height == IntPtr.Zero)
        {
            var combo = Children(panel).FirstOrDefault(x => WClass(x) == "ComboBox" && IsWindowVisible(x));
            if (combo != IntPtr.Zero) height = Children(combo).FirstOrDefault(x => WClass(x) == "Edit");
        }
        var width = GetDlgItem(panel, 5027);
        var pitch = GetDlgItem(panel, 5028);
        var count = GetDlgItem(panel, 5030);
        var radio = GetDlgItem(panel, 5066 + s.floorMode);
        if (radio == IntPtr.Zero || !IsWindowEnabled(radio)) throw new InvalidDataException("Stair display mode unavailable");
        SendMessage(radio, 0xF5, IntPtr.Zero, IntPtr.Zero);
        foreach (var c in Children(panel).Where(x => IsWindowVisible(x) && IsWindowEnabled(x) && WClass(x) == "Button" &&
            (WText(x).Contains(s.baselineSide=="right"?"基线在右":"基线在左") || WText(x).Contains("路径匹配"))))
            SendMessage(c, 0xF5, IntPtr.Zero, IntPtr.Zero);
        foreach (var c in Children(panel).Where(x => IsWindowVisible(x) && IsWindowEnabled(x) && WClass(x) == "Button" &&
            (WText(x).Contains("作为坡道") || WText(x).Contains("有左边梁") || WText(x).Contains("有右边梁"))))
            if (SendMessage(c, 0xF0, IntPtr.Zero, IntPtr.Zero).ToInt32() == 1)
                SendMessage(c, 0xF5, IntPtr.Zero, IntPtr.Zero);
        if(!String.IsNullOrEmpty(s.baselineSide)){
            if(s.baselineSide!="left" && s.baselineSide!="right")throw new InvalidDataException("Unknown stair baseline side");
            var sideButton=GetDlgItem(panel,s.baselineSide=="right"?5115:5114);
            if(sideButton==IntPtr.Zero || SendMessage(sideButton,0xF0,IntPtr.Zero,IntPtr.Zero).ToInt32()!=1)
                throw new InvalidDataException("Stair baseline side not confirmed");
        }
        StairHeight(panel, s.height);
        WriteControl(width, s.width.ToString("0.##", CultureInfo.InvariantCulture));
        WriteControl(pitch, s.pitch.ToString("0.##", CultureInfo.InvariantCulture));
        WriteControl(count, s.count.ToString(CultureInfo.InvariantCulture));
        return Math.Abs(double.Parse(WText(height), CultureInfo.InvariantCulture) - s.height) < .03
            && Math.Abs(double.Parse(WText(width), CultureInfo.InvariantCulture) - s.width) < .02
            && Math.Abs(double.Parse(WText(pitch), CultureInfo.InvariantCulture) - s.pitch) < .02
            && int.Parse(WText(count), CultureInfo.InvariantCulture) == s.count;
    }

    static void FindStairPanel(object sender, PromptPointOptionsEventArgs args)
    {
        if (fieldsSet || stairPanelFailure != null || currentStair == null) return;
        var panel = OwnDialog(n => n == "多跑楼梯");
        if (panel == IntPtr.Zero) return;
        File.WriteAllText(Path.Combine(Folder(), "stair-controls-" + currentStair.key + ".json"), Json().Serialize(ControlReport(panel)));
        try
        {
            fieldsSet = SetStairFields(panel, currentStair);
            if (!fieldsSet) stairPanelFailure = "Public parameter readback differs";
        }
        catch (System.Exception e) { stairPanelFailure = e.Message; }
    }

    static void NativeMultiStairs(Document doc, Job j)
    {
        var items = j.multiFlights ?? new NativeStairInput[0];
        if (items.Length == 0) return;
        var proof = new List<object>();
        var db = doc.Database;
        var ed = doc.Editor;
        foreach (var s in items)
        {
            var before = Whole(db);
            string message = null;
            string handle = null;
            double[] bounds = null;
            try
            {
                currentStair = s;
                fieldsSet = false;
                stairPanelFailure = null;
                if (s.limits != null && s.limits.Length >= 4)
                {
                    using (var view = ed.GetCurrentView())
                    {
                        view.CenterPoint = new Point2d((s.limits[0] + s.limits[2]) / 2, (s.limits[1] + s.limits[3]) / 2);
                        view.Height = Math.Max(12000, (s.limits[3] - s.limits[1]) * 1.8);
                        view.Width = Math.Max(15500, (s.limits[2] - s.limits[0]) * 1.8);
                        ed.SetCurrentView(view);
                    }
                }
                ed.PromptingForPoint += FindStairPanel;
                try
                {
                    ed.Command("TMultiStair", "");
                    if (!fieldsSet && stairPanelFailure == null)
                    {
                        var panel = OwnDialog(n => n == "多跑楼梯");
                        if (panel != IntPtr.Zero) fieldsSet = SetStairFields(panel, s);
                    }
                    if (!fieldsSet) throw new InvalidDataException(stairPanelFailure ?? "Public stair parameters could not be read");
                    ObjectId guide;
                    using (var tr = db.TransactionManager.StartTransaction())
                    {
                        var route = new Polyline();
                        route.SetDatabaseDefaults(db);
                        route.Layer = "Defpoints";
                        foreach (var xy in s.path) route.AddVertexAt(route.NumberOfVertices, new Point2d(xy[0], xy[1]), 0, 0, 0);
                        Append(db, tr, route);
                        guide = route.ObjectId;
                        tr.Commit();
                    }
                    try
                    {
                        using (var finish = new System.Windows.Forms.Timer())
                        {
                            var inserted = DateTime.MaxValue;
                            ObjectEventHandler watch = delegate(object sender, ObjectEventArgs args)
                            {
                                if (args.DBObject.GetRXClass().Name == "TDbMultiStair") inserted = DateTime.Now;
                            };
                            finish.Interval = 250;
                            finish.Tick += delegate
                            {
                                if ((DateTime.Now - inserted).TotalSeconds < .8
                                    || !Convert.ToString(CoreApp.GetSystemVariable("CMDNAMES"), CultureInfo.InvariantCulture).ToUpperInvariant().Contains("TMULTISTAIR"))
                                    return;
                                var focus = GetFocus();
                                if (focus == IntPtr.Zero) return;
                                finish.Stop();
                                PostMessage(focus, 0x100, (IntPtr)27, (IntPtr)0x10001);
                                PostMessage(focus, 0x102, (IntPtr)27, (IntPtr)0x10001);
                                PostMessage(focus, 0x101, (IntPtr)27, (IntPtr)unchecked((int)0xC0010001));
                            };
                            db.ObjectAppended += watch;
                            finish.Start();
                            try
                            {
                                LogPublicCommand(Path.Combine(Folder(), "stair-command-" + s.key + ".txt"),
                                    delegate { ed.Command("TMultiStair", guide, ""); });
                            }
                            finally
                            {
                                finish.Stop();
                                db.ObjectAppended -= watch;
                            }
                        }
                    }
                    finally
                    {
                        using (var tr = db.TransactionManager.StartTransaction())
                        {
                            if (!guide.IsErased) Ent(tr, guide, true).Erase();
                            tr.Commit();
                        }
                    }
                }
                finally
                {
                    ed.PromptingForPoint -= FindStairPanel;
                    currentStair = null;
                }
                var result = Whole(db).Except(before).ToArray();
                if (result.Length != 1) {
                    using(var check=db.TransactionManager.StartTransaction()){
                        var info = result.Select(id=>{var entity=Ent(check,id,false);var ext=entity.GeometricExtents;
                          return id.Handle.ToString()+"/"+id.ObjectClass.Name+"/"+entity.Layer+"/"+ext.MinPoint.ToString()+"/"+ext.MaxPoint.ToString();});
                        throw new InvalidDataException("Unexpected number of stair objects "+result.Length+" "+string.Join(",",info));
                    }
                }
                using (var tx = db.TransactionManager.StartTransaction())
                {
                    var stair = Ent(tx, result[0], false);
                    if (stair.GetRXClass().Name != "TDbMultiStair") throw new InvalidDataException("Unexpected native stair type");
                    var b = stair.GeometricExtents;
                    bounds = new[] { b.MinPoint.X, b.MinPoint.Y, b.MinPoint.Z, b.MaxPoint.X, b.MaxPoint.Y, b.MaxPoint.Z };
                    if (s.limits != null && s.limits.Length >= 4)
                    {
                        double tol = s.tolerance > 0 ? s.tolerance : 180.0;
                        double minW = s.minWidth > 0 ? s.minWidth : Math.Max(0, (s.limits[2] - s.limits[0]) * 0.4);
                        double minH = s.minHeight > 0 ? s.minHeight : Math.Max(0, (s.limits[3] - s.limits[1]) * 0.4);
                        if (b.MinPoint.X < s.limits[0] - tol || b.MaxPoint.X > s.limits[2] + tol
                            || b.MinPoint.Y < s.limits[1] - tol || b.MaxPoint.Y > s.limits[3] + tol
                            || b.MaxPoint.X - b.MinPoint.X < minW || b.MaxPoint.Y - b.MinPoint.Y < minH)
                            throw new InvalidDataException("Native stair layout differs from adopted stairwell");
                    }
                    stair.UpgradeOpen();
                    stair.Layer = "A-楼梯";
                    tx.Commit();
                }
                if (!ReadStair(doc, result[0], s))
                {
                    var creation = OwnDialog(n => n == "多跑楼梯");
                    if (creation != IntPtr.Zero) SendMessage(creation, 0x10, IntPtr.Zero, IntPtr.Zero);
                    ConfirmNativeStair(doc, result[0], s);
                    if (!ReadStair(doc, result[0], s))
                        throw new InvalidDataException("Native stair height or rise differs after public editing");
                }
                handle = result[0].Handle.ToString();
                using (var tx = db.TransactionManager.StartTransaction())
                {
                    foreach (string h in s.originalLines ?? new string[0]) Ent(tx, Id(db, h), true).Erase();
                    tx.Commit();
                }
            }
            catch (System.Exception e)
            {
                message = e.Message;
                using (var tx = db.TransactionManager.StartTransaction())
                {
                    foreach (var id in Whole(db).Except(before)) Ent(tx, id, true).Erase();
                    tx.Commit();
                }
                var panelErr = OwnDialog(n => n == "多跑楼梯");
                if (panelErr != IntPtr.Zero) SendMessage(panelErr, 0x10, IntPtr.Zero, IntPtr.Zero);
                proof.Add(new { key = s.key, handle, bounds, height = s.height, count = s.count, checkedInputs = fieldsSet, issue = message });
                File.WriteAllText(Path.Combine(Folder(), "stairs.json"), Json().Serialize(proof));
                throw new InvalidDataException("Native multi-stair build failed for " + s.key + ": " + e.Message, e);
            }
            finally
            {
                var panel = OwnDialog(n => n == "多跑楼梯");
                if (panel != IntPtr.Zero) SendMessage(panel, 0x10, IntPtr.Zero, IntPtr.Zero);
                if (message == null)
                    proof.Add(new { key = s.key, handle, bounds, height = s.height, count = s.count, checkedInputs = fieldsSet, issue = message });
            }
        }
        File.WriteAllText(Path.Combine(Folder(), "stairs.json"), Json().Serialize(proof));
    }
}
