using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.EditorInput;
using Autodesk.AutoCAD.Geometry;
using Autodesk.AutoCAD.PlottingServices;
using Autodesk.AutoCAD.Runtime;
using CoreApp = Autodesk.AutoCAD.ApplicationServices.Core.Application;

public class PlanStroke
{
    public string layer { get; set; }
    public double[][] points { get; set; }
    public bool closed { get; set; }
}

public class PageDetails
{
    public string name { get; set; }
    public string size { get; set; }
    public string[] notes { get; set; }
    public double[] stairDetailCenter { get; set; }
}

public class PersistedAxisCorrection
{
    public string handle { get; set; }
    public string connector { get; set; }
    public double[] beforeCentre { get; set; }
    public double[] beforeAnchor { get; set; }
    public double[] centre { get; set; }
    public double[] anchor { get; set; }
}

public class RoomPrintMove
{
    public string handle { get; set; }
    public string name { get; set; }
    public double[] from { get; set; }
    public double[] to { get; set; }
}

public class SheetCaption
{
    public string layout { get; set; }
    public string title { get; set; }
    public double x { get; set; }
    public double y { get; set; }
    public string scale { get; set; }
}

public class ShortValuePlacement
{
    public string handle { get; set; }
    public int index { get; set; }
    public double[] from { get; set; }
    public double[] to { get; set; }
}

public class ColumnReplacement
{
    public string handle { get; set; }
    public double[] center { get; set; }
    public double width { get; set; }
    public double deep { get; set; }
    public double height { get; set; }
    public double elevation { get; set; }
    public double rotation { get; set; }
    public string hatchLayer { get; set; }
    public bool? retireSource { get; set; }
}

public class PersistedPlanCorrection
{
    public PersistedAxisCorrection[] axes { get; set; }
    public Caption[] captions { get; set; }
    public double adoptedHeight { get; set; }
    public double measuredHeight { get; set; }
    public RoomPrintMove[] rooms { get; set; }
    public SheetCaption[] sheetTitles { get; set; }
    public string[] dimensionHandles { get; set; }
    public bool typographyOnly { get; set; }
    public bool normalizeDimensionPlot { get; set; }
    public ShortValuePlacement[] shortValuePlacements { get; set; }
    public ColumnReplacement[] columnReplacements { get; set; }
    public string[] openingDeletes { get; set; }
    public OpeningAdd[] openingAdds { get; set; }
    public OpeningUpdate[] openingUpdates { get; set; }
}

public partial class SourcePlan
{
    public static double PhysicalGlyphScale;

    static void NormalizeViewScale(Document doc, Job j)
    {
        var ids = new List<ObjectId>();
        foreach (var c in j.captions ?? new Caption[0])
        {
            var path = Path.Combine(Folder(), "list-source-" + c.handle + ".txt");
            if (!File.Exists(path)) continue;
            var log = File.ReadAllText(path);
            var m = Regex.Match(log, @"(?m)^[ \t]*比例[ \t]*[:：][ \t]*(\d+(?:\.\d+)?)");
            if (m.Success && Math.Abs(double.Parse(m.Groups[1].Value, CultureInfo.InvariantCulture) - 100.0) > .01)
                ids.Add(Id(doc.Database, c.handle));
        }
        if (ids.Count > 0)
        {
            using (var sel = SelectionSet.FromObjectIds(ids.ToArray()))
            {
                LogPublicCommand(Path.Combine(Folder(), "scale-openings.txt"),
                    delegate { doc.Editor.Command("TChScale", 100, sel, "", ""); });
            }
        }
    }

    static void CollectRoomWords(Entity e, List<string> values, int depth)
    {
        var t = e as DBText;
        if (t != null) { values.Add(t.TextString); return; }
        var mt = e as MText;
        if (mt != null) { values.Add(mt.Text); return; }
        if (depth >= 6 || e is Curve || e is Hatch || e is Solid || e is Face) return;
        using (var parts = new DBObjectCollection())
        {
            try { e.Explode(parts); }
            catch (Autodesk.AutoCAD.Runtime.Exception) { return; }
            foreach (DBObject a in parts) using (a)
            {
                var child = a as Entity;
                if (child != null) CollectRoomWords(child, values, depth + 1);
            }
        }
    }

    static void VerifyRoomSource(Entity original, string name, string h)
    {
        var expected = (name ?? "").Replace(" ", "");
        var br = original as BlockReference;
        if (br != null && br.IsDynamicBlock)
        {
            using (var props = br.DynamicBlockReferencePropertyCollection)
            {
                foreach (DynamicBlockReferenceProperty prop in props)
                {
                    var str = prop.Value as string;
                    if (!string.IsNullOrEmpty(str) && str.Replace(" ", "") == expected) return;
                }
            }
        }
        var words = new List<string>();
        CollectRoomWords(original, words, 0);
        if (string.Concat(words).Replace(" ", "") != expected)
            throw new InvalidDataException("Room identity " + h);
    }

    static void AdditionalGeometry(Database db, Job j)
    {
        var strokes = j.architecturalLines ?? new PlanStroke[0];
        if (strokes.Length == 0) return;
        using (var tx = db.TransactionManager.StartTransaction())
        {
            foreach (var s in strokes)
            {
                var p = new Polyline();
                p.SetDatabaseDefaults(db);
                p.Layer = s.layer;
                foreach (var pt in s.points ?? new double[0][])
                    p.AddVertexAt(p.NumberOfVertices, new Point2d(pt[0], pt[1]), 0, 0, 0);
                p.Closed = s.closed;
                Append(db, tx, p);
            }
            tx.Commit();
        }
    }

    static void PaperText(Database db, Transaction tx, BlockTableRecord paper, ObjectId style, string content, double x, double y, double h)
    {
        if (String.IsNullOrWhiteSpace(content)) return;
        var t = new DBText();
        t.SetDatabaseDefaults(db);
        t.Layer = "0";
        t.TextStyleId = style;
        t.Height = h;
        t.WidthFactor = .7;
        t.TextString = content;
        t.Position = new Point3d(x, y, 0);
        paper.AppendEntity(t);
        tx.AddNewlyCreatedDBObject(t, true);
    }

    static void PaperLine(Transaction tx, BlockTableRecord paper, double x, double y, double x2, double y2)
    {
        var e = new Line(new Point3d(x, y, 0), new Point3d(x2, y2, 0));
        e.Layer = "0";
        paper.AppendEntity(e);
        tx.AddNewlyCreatedDBObject(e, true);
    }

    static void PaperSheet(Document doc, Job job, Panel panel, PageDetails details)
    {
        bool large = string.Equals(details.size, "A2", StringComparison.OrdinalIgnoreCase);
        double w = large ? 594 : 420;
        double h = large ? 420 : 297;
        var db = doc.Database;
        var lm = LayoutManager.Current;
        var id = lm.CreateLayout(panel.name);
        lm.CurrentLayout = panel.name;
        using (var tx = db.TransactionManager.StartTransaction())
        {
            var layout = (Layout)tx.GetObject(id, OpenMode.ForWrite);
            var ps = PlotSettingsValidator.Current;
            ps.SetPlotConfigurationName(layout, "FY-XS-2026.9-PDF.pc3", null);
            ps.RefreshLists(layout);
            string sizeToken = large ? "full_bleed_A2" : "full_bleed_A3";
            string dimToken = large ? "594.00_x_420.00" : "420.00_x_297.00";
            var media = ps.GetCanonicalMediaNameList(layout).Cast<string>().First(mediaName =>
                mediaName.IndexOf(sizeToken, StringComparison.OrdinalIgnoreCase) >= 0 && mediaName.Contains(dimToken));
            ps.SetCanonicalMediaName(layout, media);
            ps.SetPlotPaperUnits(layout, PlotPaperUnit.Millimeters);
            ps.SetPlotRotation(layout, PlotRotation.Degrees000);
            ps.SetPlotType(layout, Autodesk.AutoCAD.DatabaseServices.PlotType.Layout);
            ps.SetUseStandardScale(layout, true);
            ps.SetStdScaleType(layout, StdScaleType.StdScale1To1);
            ps.SetCurrentStyleSheet(layout, "FY-XS-2026.9-A3 A4.ctb");
            layout.PlotPlotStyles = true;
            layout.PrintLineweights = true;
            var paper = (BlockTableRecord)tx.GetObject(layout.BlockTableRecordId, OpenMode.ForWrite);
            foreach (ObjectId oid in paper.Cast<ObjectId>().ToArray())
            {
                var v = tx.GetObject(oid, OpenMode.ForRead) as Viewport;
                if (v != null && v.Number != 1) { v.UpgradeOpen(); v.Erase(); }
            }
            var vp = new Viewport();
            vp.SetDatabaseDefaults(db);
            paper.AppendEntity(vp);
            tx.AddNewlyCreatedDBObject(vp, true);
            vp.Layer = "Defpoints";
            vp.CenterPoint = new Point3d(panel.paperX > 0 ? panel.paperX : (large ? 206 : 140), large ? 213 : 155, 0);
            vp.Width = panel.width;
            vp.Height = panel.height;
            vp.ViewDirection = Vector3d.ZAxis;
            vp.ViewTarget = Point3d.Origin;
            vp.ViewCenter = new Point2d(panel.center[0], panel.center[1]);
            vp.CustomScale = .01;
            vp.On = true;
            vp.Locked = true;
            var style = ((TextStyleTable)tx.GetObject(db.TextStyleTableId, OpenMode.ForRead))["FY_HZ"];
            double inset = 8;
            PaperLine(tx, paper, inset, inset, w - inset, inset);
            PaperLine(tx, paper, w - inset, inset, w - inset, h - inset);
            PaperLine(tx, paper, w - inset, h - inset, inset, h - inset);
            PaperLine(tx, paper, inset, h - inset, inset, inset);
            double[] breaks = { inset, w * .28, w * .58, w * .78, w * .89, w - inset };
            PaperLine(tx, paper, inset, 29, w - inset, 29);
            string[] labels = { "工程名称", "图名", "楼层／内容", "比例", "图号" };
            string[] vals = { job.project, panel.title, panel.level, "1:100", panel.code };
            for (int i = 0; i < 5; i++)
            {
                if (i > 0) PaperLine(tx, paper, breaks[i], inset, breaks[i], 29);
                PaperText(db, tx, paper, style, labels[i], breaks[i] + 3, 22, 2.8);
                PaperText(db, tx, paper, style, vals[i], breaks[i] + 3, 12, i == 1 ? 5 : 4);
            }
            double x = large ? 389 : 260;
            double y = large ? 293 : 209;
            PaperText(db, tx, paper, style, "图纸说明", x, y, 4);
            PaperLine(tx, paper, x, y - 4, w - 19, y - 4);
            var notes = details.notes ?? new string[0];
            for (int i = 0; i < notes.Length; i++)
                PaperText(db, tx, paper, style, notes[i], x, y - 15 - i * 8, 4);
            if (details.stairDetailCenter != null && details.stairDetailCenter.Length >= 2)
            {
                var detail = new Viewport();
                detail.SetDatabaseDefaults(db);
                paper.AppendEntity(detail);
                tx.AddNewlyCreatedDBObject(detail, true);
                detail.Layer = "Defpoints";
                detail.CenterPoint = new Point3d(465, 130, 0);
                detail.Width = 143;
                detail.Height = 132;
                detail.ViewDirection = Vector3d.ZAxis;
                detail.ViewTarget = Point3d.Origin;
                detail.ViewCenter = new Point2d(details.stairDetailCenter[0], details.stairDetailCenter[1]);
                detail.CustomScale = .02;
                detail.On = true;
                detail.Locked = true;
                PaperText(db, tx, paper, style, "楼梯全梯踏步布置   1:50", 414, 50, 4);
            }
            tx.Commit();
        }
        doc.Editor.Regen();
    }

    static void ReadLabelHeight(Entity e, string value, List<double> heights, int depth)
    {
        var t = e as DBText;
        if (t != null) { if (t.TextString == value) heights.Add(t.Height); return; }
        if (depth > 8 || e is Curve || e is Solid || e is Face || e is MText || e is Hatch) return;
        using (var parts = new DBObjectCollection())
        {
            try { e.Explode(parts); }
            catch (Autodesk.AutoCAD.Runtime.Exception) { return; }
            foreach (DBObject obj in parts) using (obj)
            {
                var ent = obj as Entity;
                if (ent != null) ReadLabelHeight(ent, value, heights, depth + 1);
            }
        }
    }

    static bool NormalizeOpeningHeights(Document doc, Caption[] rows, string directory)
    {
        var db = doc.Database;
        var visible = new Dictionary<string, string>();
        var paperScale = new Dictionary<string, double>();
        foreach (var row in rows)
        {
            object opening;
            using (var tx = db.TransactionManager.StartOpenCloseTransaction())
            {
                var entity = Ent(tx, Id(db,row.handle), false);
                if (entity.GetRXClass().Name != "TDbOpening") throw new InvalidDataException("Opening identity " + row.handle);
                opening = entity.AcadObject;
            }
            PlanTextProperties.SetCaptionStyleAndLayer(opening);
            PlanTextProperties.SetCaptionHeight(opening);
            string number = Convert.ToString(PlanTextProperties.Value(opening, "Label"));
            if (String.IsNullOrWhiteSpace(number)) continue;
            visible.Add(row.handle, number);
            paperScale.Add(row.handle, PlanTextProperties.Number(opening, "Scale"));
        }
        if (visible.Count == 0) return false;
        Func<double[]> measure = delegate {
            using (var tx = db.TransactionManager.StartOpenCloseTransaction())
            {
                return visible.Select(pair => {
                    var heights = new List<double>();
                    ReadLabelHeight(Ent(tx,Id(db,pair.Key),false), pair.Value, heights, 0);
                    return heights.Single() / paperScale[pair.Key];
                }).ToArray();
            }
        };
        doc.Editor.Regen();
        var before = measure();
        bool resize = before.Any(h => Math.Abs(h - PlanTextProperties.CaptionHeight) > .0002);
        if (resize)
        {
            if (before.Any(h => h<=0 || Math.Abs(h - before[0]) > .0002))
                throw new InvalidDataException("Opening labels require different shared font corrections");
            try {
                PhysicalGlyphScale = PlanTextProperties.CaptionHeight / before[0];
                PlanOpeningFont.Normalize(doc);
            } finally { PhysicalGlyphScale = 0; }
            doc.Editor.Regen();
        }
        var after = measure();
        if (after.Any(h => Math.Abs(h - PlanTextProperties.CaptionHeight) > .0002))
            throw new InvalidDataException("Effective opening glyph height differs after correction: " + after[0]);
        File.WriteAllText(Path.Combine(directory, "glyph-measurement.json"),
            Json().Serialize(new { handles=visible.Keys.ToArray(), beforePaperMM=before, afterPaperMM=after }));
        return resize;
    }

    static double ParseDimStyleScale(string styleName, double fallbackScale)
    {
        if (!string.IsNullOrEmpty(styleName))
        {
            int idx = styleName.LastIndexOf("&&", StringComparison.Ordinal);
            if (idx >= 0)
            {
                double parsed;
                if (double.TryParse(styleName.Substring(idx + 2), NumberStyles.Float, CultureInfo.InvariantCulture, out parsed) && parsed > 0)
                    return parsed;
            }
        }
        return fallbackScale > 0 ? fallbackScale : 100.0;
    }

    static void CorrectDimensionGlyphs(Database db, string[] handles, string folder, Dictionary<string, Tuple<double, double>> dimMeta = null)
    {
        var effective = new Dictionary<ObjectId, double>();
        var styleScales = new Dictionary<ObjectId, double>();
        var styleFixedExt = new Dictionary<ObjectId, double>();
        var styleHasNonFixed = new HashSet<ObjectId>();
        var handleExpectedScale = new Dictionary<string, double>(StringComparer.OrdinalIgnoreCase);
        var previous = new Dictionary<string, Point3d[]>();
        using (var tx = db.TransactionManager.StartTransaction())
        {
            var st = (TextStyleTable)tx.GetObject(db.TextStyleTableId, OpenMode.ForRead);
            TextStyleTableRecord target;
            if (st.Has("_TCH_DIM")) target = (TextStyleTableRecord)tx.GetObject(st["_TCH_DIM"], OpenMode.ForWrite);
            else
            {
                st.UpgradeOpen();
                target = new TextStyleTableRecord();
                target.Name = "_TCH_DIM";
                st.Add(target);
                tx.AddNewlyCreatedDBObject(target, true);
            }
            target.FileName = "simplex.shx";
            target.BigFontFileName = "gbcbig.shx";
            target.XScale = PlanTextProperties.DimensionWidth;
            target.TextSize = 0;
            target.ObliquingAngle = 0;
            foreach (string h in handles)
            {
                var root = Ent(tx, Id(db, h), false);
                if (root.GetRXClass().Name != "TDbDimension2") throw new InvalidDataException("Dimension identity " + h);
                previous[h] = Gr(root);
                double comScale = 0.0;
                PlanTextProperties.TryGetNumber(root.AcadObject, "Scale", out comScale);
                double reqScale = (dimMeta != null && dimMeta.ContainsKey(h) && dimMeta[h].Item1 > 0) ? dimMeta[h].Item1 : (comScale > 0 ? comScale : 100.0);
                double reqFixed = (dimMeta != null && dimMeta.ContainsKey(h)) ? dimMeta[h].Item2 : 0.0;
                handleExpectedScale[h] = reqScale;
                int childDims = 0;
                using (var parts = new DBObjectCollection())
                {
                    root.Explode(parts);
                    foreach (DBObject child in parts) using (child)
                    {
                        var d = child as Dimension;
                        if (d == null) continue;
                        childDims++;
                        if (d.DimensionStyle.IsNull || d.Dimscale <= 0)
                            throw new InvalidDataException("Dimension style or scale missing " + h);
                        var dStyleRec = (DimStyleTableRecord)tx.GetObject(d.DimensionStyle, OpenMode.ForRead);
                        double styleBaseScale = dStyleRec.Dimscale > 0 ? dStyleRec.Dimscale : d.Dimscale;
                        double parsedScale = ParseDimStyleScale(dStyleRec.Name, reqScale);
                        if (!effective.ContainsKey(d.DimensionStyle))
                        {
                            effective[d.DimensionStyle] = styleBaseScale;
                            styleScales[d.DimensionStyle] = parsedScale;
                        }
                        if (reqFixed > 0) styleFixedExt[d.DimensionStyle] = reqFixed;
                        else styleHasNonFixed.Add(d.DimensionStyle);
                    }
                }
                if (childDims == 0) throw new InvalidDataException("No exploded dimension children " + h);
            }
            foreach (var entry in effective)
            {
                var style = (DimStyleTableRecord)tx.GetObject(entry.Key, OpenMode.ForWrite);
                if (!style.Name.StartsWith("_TCH_ARCH", StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("Different dimension family " + style.Name);
                double sScale = styleScales.ContainsKey(entry.Key) ? styleScales[entry.Key] : 100.0;
                style.Dimtxsty = target.ObjectId;
                style.Dimtxt = (2.8 * sScale) / entry.Value;
                style.Dimtmove = 2;
                if (styleFixedExt.ContainsKey(entry.Key) && !styleHasNonFixed.Contains(entry.Key))
                {
                    style.DimfxlenOn = true;
                    style.Dimfxlen = styleFixedExt[entry.Key] / entry.Value;
                }
            }
            foreach (string h in handles)
                Ent(tx, Id(db, h), true).RecordGraphicsModified(true);
            tx.Commit();
        }
        int n = 0;
        using (var tx = db.TransactionManager.StartOpenCloseTransaction())
        {
            foreach (string h in handles)
            {
                var e = Ent(tx, Id(db, h), false);
                var gp = Gr(e);
                int segments = gp.Length % 2 == 1 ? (gp.Length - 3) / 2 : (gp.Length - 6) / 2;
                if (gp.Length != previous[h].Length || gp.Take(segments + 3).Where((pt, i) => pt.DistanceTo(previous[h][i]) > .025).Any())
                    throw new InvalidDataException("Dimension node moved " + h);
                double hScale = handleExpectedScale.ContainsKey(h) ? handleExpectedScale[h] : 100.0;
                using (var parts = new DBObjectCollection())
                {
                    e.Explode(parts);
                    foreach (DBObject ob in parts) using (ob)
                    {
                        var d = ob as Dimension;
                        if (d == null) continue;
                        using (var defs = d.GetDimstyleData())
                        {
                            var ts = (TextStyleTableRecord)tx.GetObject(defs.Dimtxsty, OpenMode.ForRead);
                            double expScale = ParseDimStyleScale(d.DimensionStyleName, hScale);
                            double expTxt = 2.8 * expScale;
                            double actualTxt = defs.Dimtxt * defs.Dimscale;
                            if (ts.Name != "_TCH_DIM" || Math.Abs(ts.XScale - PlanTextProperties.DimensionWidth) > .001 || (Math.Abs(actualTxt - expTxt) > .05 && Math.Abs(actualTxt - 2.8 * hScale) > .05))
                                throw new InvalidDataException("Actual dimension typography " + h + " " + d.DimensionStyleName + " " + ts.Name + " " + actualTxt + " want=" + expTxt + " " + ts.XScale);
                            ++n;
                        }
                    }
                }
            }
        }
        File.WriteAllText(Path.Combine(folder, "actual-dimension-styles.json"), Json().Serialize(new { groups = handles.Length, segments = n }));
    }

    static void CalibratePlottedDimensions(Document doc, string dir)
    {
        bool viewed = false, done = false;
        string error = null, before = null;
        using (var timer = new System.Windows.Forms.Timer())
        {
            timer.Interval = 120;
            timer.Tick += delegate
            {
                if (viewed) return;
                var panel = OwnDialog(n => n.Contains("文字样式"));
                if (panel == IntPtr.Zero) return;
                viewed = true;
                try
                {
                    var list = GetDlgItem(panel, 1039);
                    var idx = SendTextMessage(list, 0x158, (IntPtr)(-1), "_TCH_DIM");
                    if (idx.ToInt32() < 0) throw new InvalidDataException("Dimension western typography was unavailable");
                    SendMessage(list, 0x14e, idx, IntPtr.Zero);
                    SendMessage(panel, 0x111, (IntPtr)((1 << 16) | 1039), list);
                    if (WText(list) != "_TCH_DIM"
                        || WText(GetDlgItem(panel, 1030)).TrimEnd('：', ':') != "字宽方向"
                        || WText(GetDlgItem(panel, 1031)).TrimEnd('：', ':') != "字高方向")
                        throw new InvalidDataException("Unexpected dimension style fields");
                    var width = GetDlgItem(panel, 1022);
                    var height = GetDlgItem(panel, 1023);
                    before = Json().Serialize(ControlReport(panel));
                    double h = double.Parse(WText(height), CultureInfo.InvariantCulture);
                    double w = double.Parse(WText(width), CultureInfo.InvariantCulture);
                    if (h <= 0 || w <= 0) throw new InvalidDataException("Dimension typography ratios are not positive");
                    WriteControl(height, "1");
                    WriteControl(width, "1");
                    if (Math.Abs(double.Parse(WText(height), CultureInfo.InvariantCulture) - 1.0) > 1e-6
                        || Math.Abs(double.Parse(WText(width), CultureInfo.InvariantCulture) - 1.0) > 1e-6)
                        throw new InvalidDataException("Dimension western ratio readback differs");
                    done = true;
                    SendMessage(panel, 0x111, (IntPtr)1, GetDlgItem(panel, 1));
                }
                catch (System.Exception ex)
                {
                    error = ex.Message;
                    SendMessage(panel, 0x111, (IntPtr)2, GetDlgItem(panel, 2));
                }
            };
            timer.Start();
            try { doc.Editor.Command("TStyleEx"); }
            finally { timer.Stop(); }
        }
        if (before != null) File.WriteAllText(Path.Combine(dir, "dim-western-before.json"), before);
        if (!done) throw new InvalidDataException(error ?? "No native dimension style form");
    }

    static void ReplaceColumns(Document doc, ColumnReplacement[] items, string dir, out HashSet<ObjectId> addedIds, out HashSet<ObjectId> retiredIds)
    {
        addedIds = new HashSet<ObjectId>();
        retiredIds = new HashSet<ObjectId>();
        if (items == null || items.Length == 0) return;

        var matPath = Path.Combine(dir, "column-material.dwg");
        if (!File.Exists(matPath)) throw new InvalidDataException("Missing column-material.dwg for native TDbColumn replacement");
        var db = doc.Database;
        ObjectId seedClone = ObjectId.Null;
        using (var lib = new Database(false, true))
        {
            lib.ReadDwgFile(matPath, FileOpenMode.OpenForReadAndAllShare, true, "");
            lib.CloseInput(true);
            ObjectId libSeed = ObjectId.Null;
            using (var ltx = lib.TransactionManager.StartOpenCloseTransaction())
            {
                foreach (ObjectId oid in (BlockTableRecord)ltx.GetObject(Model(lib), OpenMode.ForRead))
                {
                    if (Ent(ltx, oid, false).GetRXClass().Name == "TDbColumn") { libSeed = oid; break; }
                }
            }
            if (libSeed.IsNull) throw new InvalidDataException("No TDbColumn template found in column-material.dwg");
            seedClone = Clone(db, lib, libSeed);
        }

        var proof = new List<object>();
        try
        {
            using (var tx = db.TransactionManager.StartTransaction())
            {
                var seedEnt = Ent(tx, seedClone, false);
                foreach (var col in items)
                {
                    ObjectId srcId = ObjectId.Null;
                    Extents3d? srcExt = null;
                    double[] targetCenter = col.center;
                    double targetW = col.width;
                    double targetD = col.deep;
                    if (!string.IsNullOrWhiteSpace(col.handle))
                    {
                        srcId = Id(db, col.handle);
                        var srcEnt = Ent(tx, srcId, false);
                        srcExt = srcEnt.GeometricExtents;
                        var b = srcExt.Value;
                        if (targetCenter == null || targetCenter.Length < 2)
                            targetCenter = new[] { (b.MinPoint.X + b.MaxPoint.X) * 0.5, (b.MinPoint.Y + b.MaxPoint.Y) * 0.5 };
                        if (targetW <= 0) targetW = b.MaxPoint.X - b.MinPoint.X;
                        if (targetD <= 0) targetD = b.MaxPoint.Y - b.MinPoint.Y;
                    }
                    if (targetCenter == null || targetCenter.Length < 2 || targetW <= 0 || targetD <= 0 || col.height <= 0)
                        throw new InvalidDataException("Invalid TDbColumn specification for " + (col.handle ?? "new-column"));

                    var newEnt = (Entity)seedEnt.Clone();
                    var newId = Append(db, tx, newEnt);
                    var acad = newEnt.AcadObject;
                    PlanTextProperties.SetProperty(acad, "Width", targetW);
                    PlanTextProperties.SetProperty(acad, "Deep", targetD);
                    PlanTextProperties.SetProperty(acad, "Height", col.height);
                    PlanTextProperties.SetProperty(acad, "Elevation", col.elevation);
                    if (Math.Abs(col.rotation) > 1e-9)
                        PlanTextProperties.SetProperty(acad, "Rotation", col.rotation);
                    string hatchLayer = string.IsNullOrWhiteSpace(col.hatchLayer) ? "A-柱子填充" : col.hatchLayer;
                    PlanTextProperties.SetProperty(acad, "HatchLayer", hatchLayer);
                    newEnt.Layer = "A-COLUMN";
                    newEnt.ColorIndex = 256;

                    var curExt = newEnt.GeometricExtents;
                    var curMid = curExt.MinPoint + (curExt.MaxPoint - curExt.MinPoint) * 0.5;
                    newEnt.TransformBy(Matrix3d.Displacement(new Vector3d(targetCenter[0] - curMid.X, targetCenter[1] - curMid.Y, 0.0)));

                    double rw, rd, rh;
                    if (newEnt.GetRXClass().Name != "TDbColumn"
                        || !PlanTextProperties.TryGetNumber(acad, "Width", out rw) || Math.Abs(rw - targetW) > .05
                        || !PlanTextProperties.TryGetNumber(acad, "Deep", out rd) || Math.Abs(rd - targetD) > .05
                        || !PlanTextProperties.TryGetNumber(acad, "Height", out rh) || Math.Abs(rh - col.height) > .05)
                        throw new InvalidDataException("TDbColumn property readback mismatch for " + (col.handle ?? newId.Handle.ToString()));

                    if (!srcId.IsNull && (col.retireSource ?? true))
                    {
                        if (Math.Abs(col.rotation) < 1e-6 && srcExt.HasValue)
                        {
                            var finalExt = newEnt.GeometricExtents;
                            var se = srcExt.Value;
                            if (Math.Abs(finalExt.MinPoint.X - se.MinPoint.X) > 1.0
                                || Math.Abs(finalExt.MaxPoint.X - se.MaxPoint.X) > 1.0
                                || Math.Abs(finalExt.MinPoint.Y - se.MinPoint.Y) > 1.0
                                || Math.Abs(finalExt.MaxPoint.Y - se.MaxPoint.Y) > 1.0)
                                throw new InvalidDataException("TDbColumn footprint differs from retired source " + col.handle);
                        }
                        if (!srcId.IsErased)
                        {
                            Ent(tx, srcId, true).Erase();
                            retiredIds.Add(srcId);
                        }
                    }

                    addedIds.Add(newId);
                    proof.Add(new
                    {
                        sourceHandle = col.handle,
                        handle = newId.Handle.ToString(),
                        type = newEnt.GetRXClass().Name,
                        width = targetW,
                        deep = targetD,
                        height = col.height,
                        center = targetCenter,
                        hatchLayer = hatchLayer,
                    });
                }
                tx.Commit();
            }
        }
        finally
        {
            if (!seedClone.IsNull && !seedClone.IsErased)
            {
                using (var tx = db.TransactionManager.StartTransaction())
                {
                    Ent(tx, seedClone, true).Erase();
                    tx.Commit();
                }
            }
        }
        File.WriteAllText(Path.Combine(dir, "columns-replaced.json"), Json().Serialize(proof));
    }

    static void RepairPersistedAnnotations(Document doc, string dir)
    {
        CaptureWriterIdentity(dir);
        var db = doc.Database;
        var spec = Json().Deserialize<PersistedPlanCorrection>(File.ReadAllText(Path.Combine(dir, "project-repair.json")));
        var roots = Whole(db);

        HashSet<ObjectId> addedCols, retiredCols;
        ReplaceColumns(doc, spec.columnReplacements, dir, out addedCols, out retiredCols);
        roots.UnionWith(addedCols);
        roots.ExceptWith(retiredCols);

        if (spec.normalizeDimensionPlot)
            CalibratePlottedDimensions(doc, dir);

        if (spec.dimensionHandles != null && spec.dimensionHandles.Length > 0)
            CorrectDimensionGlyphs(db, spec.dimensionHandles, dir);

        if (spec.shortValuePlacements != null && spec.shortValuePlacements.Length > 0)
        {
            using (var tx = db.TransactionManager.StartTransaction())
            {
                foreach (var a in spec.shortValuePlacements)
                {
                    var e = Ent(tx, Id(db, a.handle), true);
                    var g = Gr(e);
                    int segments = g.Length % 2 == 1 ? (g.Length - 3) / 2 : (g.Length - 6) / 2;
                    if (e.GetRXClass().Name != "TDbDimension2" || a.index < segments + 3
                        || (a.from != null && a.from.Length >= 2 && g[a.index].DistanceTo(Pt(a.from)) > .05))
                        throw new InvalidDataException("Actual short dimension " + a.handle);
                    Grip(e, a.index, Pt(a.to));
                    var next = Gr(e);
                    if (next[a.index].DistanceTo(Pt(a.to)) > .025
                        || next.Take(segments + 3).Where((v, i) => v.DistanceTo(g[i]) > .025).Any())
                        throw new InvalidDataException("Short value or station moved unexpectedly " + a.handle);
                    e.RecordGraphicsModified(true);
                }
                tx.Commit();
            }
        }

        if ((spec.axes != null && spec.axes.Length > 0)
            || (spec.rooms != null && spec.rooms.Length > 0)
            || (spec.sheetTitles != null && spec.sheetTitles.Length > 0))
        {
            using (var tx = db.TransactionManager.StartTransaction())
            {
                foreach (var a in spec.axes ?? new PersistedAxisCorrection[0])
                {
                    var axis = Ent(tx, Id(db, a.handle), true);
                    var g = Gr(axis);
                    if (axis.GetRXClass().Name != "TDbAxisLabelSet"
                        || g[0].DistanceTo(Pt(a.beforeAnchor)) > .02
                        || g[1].DistanceTo(Pt(a.beforeCentre)) > .02)
                        throw new InvalidDataException("Prior axis readback differs " + a.handle);
                    axis.TransformBy(Matrix3d.Displacement(Pt(a.centre) - g[1]));
                    g = Gr(axis);
                    if (g[0].DistanceTo(Pt(a.anchor)) > .02 || g[1].DistanceTo(Pt(a.centre)) > .02)
                        throw new InvalidDataException("Template axis ends " + a.handle);
                    var ext = Ent(tx, Id(db, a.connector), true) as Line;
                    if (ext == null || ext.Layer != "A-DOTE")
                        throw new InvalidDataException("Axis extension " + a.connector);
                    if (ext.EndPoint.DistanceTo(Pt(a.beforeAnchor)) < .02) ext.EndPoint = Pt(a.anchor);
                    else if (ext.StartPoint.DistanceTo(Pt(a.beforeAnchor)) < .02) ext.StartPoint = Pt(a.anchor);
                    else throw new InvalidDataException("Axis extension endpoint differs " + a.connector);
                }
                foreach (var move in spec.rooms ?? new RoomPrintMove[0])
                {
                    var room = Ent(tx, Id(db, move.handle), true);
                    var rx = room.GetRXClass().Name;
                    var words = new List<string>();
                    CollectRoomWords(room, words, 0);
                    if ((rx != "TDbText" && rx != "AcDbText" && rx != "AcDbMText")
                        || String.Concat(words).Replace(" ", "") != (move.name ?? "").Replace(" ", ""))
                        throw new InvalidDataException("Room identity " + move.handle);
                    var e = room.GeometricExtents;
                    var ctr = e.MinPoint + (e.MaxPoint - e.MinPoint) * .5;
                    if (move.from != null && move.from.Length >= 2
                        && (Math.Abs(ctr.X - move.from[0]) > .05 || Math.Abs(ctr.Y - move.from[1]) > .05))
                        throw new InvalidDataException("Room bounds " + move.handle);
                    room.TransformBy(Matrix3d.Displacement(Pt(move.to) - ctr));
                }
                foreach (var s in spec.sheetTitles ?? new SheetCaption[0])
                {
                    var l = (Layout)tx.GetObject(LayoutManager.Current.GetLayoutId(s.layout), OpenMode.ForRead);
                    var paper = (BlockTableRecord)tx.GetObject(l.BlockTableRecordId, OpenMode.ForWrite);
                    var style = ((TextStyleTable)tx.GetObject(db.TextStyleTableId, OpenMode.ForRead))["FY_FS"];
                    var title = new DBText();
                    title.SetDatabaseDefaults(db);
                    title.Layer = "0";
                    title.TextStyleId = style;
                    title.Height = 7;
                    title.WidthFactor = .7;
                    title.TextString = s.title;
                    title.HorizontalMode = TextHorizontalMode.TextCenter;
                    var at = new Point3d(s.x, s.y, 0);
                    title.Position = at;
                    title.AlignmentPoint = at;
                    paper.AppendEntity(title);
                    tx.AddNewlyCreatedDBObject(title, true);
                    title.AdjustAlignment(db);
                    var bb = title.GeometricExtents;
                    PaperLine(tx, paper, bb.MinPoint.X - 1.5, s.y - 1.4, bb.MaxPoint.X + 1.5, s.y - 1.4);
                    string scaleLabel = string.IsNullOrWhiteSpace(s.scale) ? "1:100" : s.scale;
                    PaperText(db, tx, paper, style, scaleLabel, bb.MaxPoint.X + 4.5, s.y, 5);
                }
                tx.Commit();
            }
        }

        HashSet<ObjectId> deletedOpenings, addedOpenings;
        int openingsDeleted = ApplyOpeningDeletes(doc, spec.openingDeletes, out deletedOpenings);
        roots.ExceptWith(deletedOpenings);
        int openingsAdded = ApplyOpeningAdds(doc, spec.openingAdds, dir, out addedOpenings);
        roots.UnionWith(addedOpenings);
        int openingsUpdated = ApplyOpeningUpdates(doc, spec.openingUpdates);

        if (spec.captions != null && spec.captions.Length > 0)
        {
            NormalizeOpeningHeights(doc, spec.captions, dir);
            foreach (var c in spec.captions) c.newNumber = false;
            if (!spec.typographyOnly) PlaceCaptions(doc, spec.captions, false);
        }

        if (!roots.SetEquals(Whole(db)))
            throw new InvalidDataException("Annotation correction changed model membership");

        doc.Editor.Regen();
        db.SaveAs(Path.Combine(dir, "candidate.dwg"), DwgVersion.Current);
        File.WriteAllText(Path.Combine(dir, "repair-summary.json"), Json().Serialize(new
        {
            normalizedDimensionPlot = spec.normalizeDimensionPlot,
            dimensions = (spec.dimensionHandles ?? new string[0]).Length,
            shortValues = (spec.shortValuePlacements ?? new ShortValuePlacement[0]).Length,
            axes = (spec.axes ?? new PersistedAxisCorrection[0]).Length,
            rooms = (spec.rooms ?? new RoomPrintMove[0]).Length,
            sheetTitles = (spec.sheetTitles ?? new SheetCaption[0]).Length,
            captions = (spec.captions ?? new Caption[0]).Length,
            columnsReplaced = addedCols.Count,
            openingsDeleted = openingsDeleted,
            openingsAdded = openingsAdded,
            openingsUpdated = openingsUpdated
        }));
    }

    [CommandMethod("SOURCEPLANREPAIR")]
    public static void Repair()
    {
        string dir = Folder();
        try
        {
            RepairPersistedAnnotations(CoreApp.DocumentManager.MdiActiveDocument, dir);
            File.WriteAllText(Path.Combine(dir, "done"), "OK");
        }
        catch (System.Exception ex) { File.WriteAllText(Path.Combine(dir, "problem.txt"), ex.ToString()); }
    }
}
