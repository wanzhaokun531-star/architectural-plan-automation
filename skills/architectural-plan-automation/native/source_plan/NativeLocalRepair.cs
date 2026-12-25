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
    public string titleSourceHandle { get; set; }
    public string existingTitleHandle { get; set; }
    public string existingScaleHandle { get; set; }
    public double titleModelUnitsPerPaperMM { get; set; }

}

public class ShortValuePlacement
{
    public string handle { get; set; }
    public string dimensionKey { get; set; }
    public int index { get; set; }
    public double[] from { get; set; }
    public double[] to { get; set; }
}

public class ElevationTextMove
{
    public string handle { get; set; }
    public string value { get; set; }
    public double[] anchor { get; set; }
    public double[] from { get; set; }
    public double textOffsetX { get; set; }
    public double textOffsetY { get; set; }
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

public class MeasuredAdjustment {
    public string handle,kind,reason,objectType,sourceLayer,targetLayer;
    public double[] start,end,change;
    public double before,after;
}

public class FurnitureSet {
    public string name, layer;
    public double[] bounds;
    public Item[] members;
}

public class PersistedPlanCorrection
{
    public string retiredPaperHandle {get;set;}
    public string renamedStyleHandle {get;set;}
    public string renamedStyleName {get;set;}
    public ReferenceGroupMove[] floorPacking {get;set;}
    public FurnitureSet[] furnitureSets {get;set;}
    public string[][] cabinetGroups {get;set;}
    public MeasuredAdjustment[] measuredAdjustments {get;set;}
    public SourceChange[] sourceChanges{get;set;}
    public string rootSourceSHA256{get;set;}
    public string originalSHA256{get;set;}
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
    public DimensionChainLayout[] dimensionChainLayouts { get; set; }
    public VisibleExtensionLayout[] visibleExtensionLayouts { get; set; }
    public NativeCalloutElbow[] calloutElbows { get; set; }
    public ElevationTextMove[] elevationTextMoves { get; set; }
    public PendingProjectCodeCell[] pendingProjectCodeCells { get; set; }
    public ColumnReplacement[] columnReplacements { get; set; }
    public FlightInsertion[] lastFlights { get; set; }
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

    static void AdditionalGeometry(Database db, Job j, bool afterSleeves = false)
    {
        var strokes = j.architecturalLines ?? new PlanStroke[0];
        if (strokes.Length == 0) return;
        using (var tx = db.TransactionManager.StartTransaction())
        {
            foreach (var s in strokes)
            {
                // The native sleeve has an opaque mask. Its direct connection must plot above it.
                bool connector = s.layer == "J-空调机位" && !s.closed && s.points != null && s.points.Length == 2;
                if (connector != afterSleeves) continue;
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
            var media = ps.GetCanonicalMediaNameList(layout).Cast<string>().FirstOrDefault(mediaName =>
                mediaName.IndexOf(sizeToken, StringComparison.OrdinalIgnoreCase) >= 0 && mediaName.Contains(dimToken));
            if (string.IsNullOrEmpty(media))
                throw new InvalidDataException("PLOT_MEDIA_MISSING: 未找到匹配的图幅 " + sizeToken + " (" + dimToken + ")");
            ps.SetCanonicalMediaName(layout, media);
            ps.SetPlotPaperUnits(layout, PlotPaperUnit.Millimeters);
            ps.SetPlotRotation(layout, PlotRotation.Degrees000);
            ps.SetPlotType(layout, Autodesk.AutoCAD.DatabaseServices.PlotType.Layout);
            ps.SetUseStandardScale(layout, true);
            ps.SetStdScaleType(layout, StdScaleType.StdScale1To1);
            string ctbName = "FY-XS-2026.9-A3 A4.ctb";
            if (!db.PlotStyleMode)
                throw new InvalidDataException("PSTYLEMODE_MISMATCH: 图纸当前为 STB 模式(PSTYLEMODE=0)，与 CTB 样式表不匹配，禁止自动 CONVERTPSTYLES");
            bool hasCtb = ps.GetPlotStyleSheetList().Cast<string>().Any(sheetName => string.Equals(sheetName, ctbName, StringComparison.OrdinalIgnoreCase));
            if (!hasCtb)
                throw new InvalidDataException("PLOT_STYLESHEET_MISSING: 未找到打印样式表 " + ctbName);
            ps.SetCurrentStyleSheet(layout, ctbName);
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
            // Old sheet furniture stays editable in model space. Freeze only the new dedicated layer.
            if(job.layers.Any(item=>item.layer=="参考-旧图签附注")){
                var sheetLayers=(LayerTable)tx.GetObject(db.LayerTableId,OpenMode.ForRead);
                vp.FreezeLayersInViewport(new ObjectIdCollection(new[]{sheetLayers["参考-旧图签附注"]}).GetEnumerator());
            }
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
            foreach(var settings in panel.sourceNoteViews ?? new ExtraView[0]){
                var view=new Viewport();
                view.SetDatabaseDefaults(db);paper.AppendEntity(view);tx.AddNewlyCreatedDBObject(view,true);
                view.Layer="Defpoints";
                view.CenterPoint=new Point3d(settings.paper[0],settings.paper[1],0);
                view.Width=settings.width;view.Height=settings.height;
                view.ViewDirection=Vector3d.ZAxis;view.ViewTarget=Point3d.Origin;
                view.ViewCenter=new Point2d(settings.center[0],settings.center[1]);
                view.CustomScale=.01;view.On=true;view.Locked=true;
            }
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
                // Old sheet furniture stays editable in model space. Freeze only the new dedicated layer.
                if(job.layers.Any(item=>item.layer=="参考-旧图签附注")){
                    var sheetLayers=(LayerTable)tx.GetObject(db.LayerTableId,OpenMode.ForRead);
                    detail.FreezeLayersInViewport(new ObjectIdCollection(new[]{sheetLayers["参考-旧图签附注"]}).GetEnumerator());
                }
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
                if (!PlanTextProperties.IsOpening(entity.GetRXClass().Name)) throw new InvalidDataException("Opening identity " + row.handle);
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

    static void CorrectDimensionGlyphs(Database db, string[] handles, string folder,
        Dictionary<string, Tuple<double, double>> dimMeta, VisibleExtensionLayout[] extensions)
    {
        var layouts = (extensions ?? new VisibleExtensionLayout[0]).ToDictionary(c=>c.handle, StringComparer.OrdinalIgnoreCase);
        var targets = (handles ?? new string[0]).Union(layouts.Keys, StringComparer.OrdinalIgnoreCase).ToArray();
        if (targets.Length == 0) return;
        var previous = new Dictionary<string, Point3d[]>();
        var handleExpectedScale = new Dictionary<string, double>();
        foreach (string h in targets)
        {
            VisibleExtensionLayout layout;
            layouts.TryGetValue(h, out layout);
            var meta = dimMeta == null ? null : dimMeta[h];
            using (var tx = db.TransactionManager.StartTransaction())
            {
                var root = Ent(tx, Id(db, h), false);
                if (root.GetRXClass().Name != "TDbDimension2") throw new InvalidDataException("Dimension identity " + h);
                previous[h] = Gr(root);
                double scale;
                if (!PlanTextProperties.TryGetNumber(root.AcadObject, "Scale", out scale) ||
                    scale <= 0 || (meta != null && Math.Abs(scale-meta.Item1) > .01))
                    throw new InvalidDataException("Unexpected dimension scale " + h);
                handleExpectedScale[h] = scale;
                tx.Commit();
            }
            ApplyDimensionStyle(db, h, layout, meta == null ? (double?)null : meta.Item2);
        }
        int n = 0;
        using (var tx = db.TransactionManager.StartOpenCloseTransaction())
        {
            foreach (string h in targets)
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
        File.WriteAllText(Path.Combine(folder, "actual-dimension-styles.json"), Json().Serialize(new { groups = targets.Length, segments = n }));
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

    // The four-grip native elevation has a fixed measurement point and a separate text grip.
    static void OffsetElevationText(Entity mark, string value, Point3d anchor, double dx, double[] from, double dy = 0)
    {
        var grips = Gr(mark);
        if (mark.GetRXClass().Name != "TDbSymbElevation" || grips.Length != 4 ||
            grips[0].DistanceTo(anchor) > .025 || Double.IsNaN(dx) || Double.IsInfinity(dx) ||
            (from != null && (from.Length != 2 || grips[3].DistanceTo(Pt(from)) > .025)))
            throw new InvalidDataException("Prior elevation geometry differs: " + mark.Handle);
        var words = new List<string>();
        CollectRoomWords(mark, words, 0);
        if (words.Count != 1 || words[0].Replace("%%P", "±") != value)
            throw new InvalidDataException("Prior elevation text differs: " + mark.Handle);
        if (Double.IsNaN(dy) || Double.IsInfinity(dy) || Math.Abs(dy) > 500 ||
            (dy != 0 && from == null))
            throw new InvalidDataException("Unbound vertical elevation text move");
        var target = grips[3] + new Vector3d(dx, dy, 0);
        if (dy != 0)
        {
            using (var trial = (Entity)mark.Clone())
            {
                Grip(trial, 3, target);
                var probe = Gr(trial);
                if (probe.Length != 4 || probe[0].DistanceTo(anchor) > .025 || probe[3].DistanceTo(target) > .025)
                    throw new InvalidDataException("Native elevation grip did not accept vertical move " +
                        mark.Handle + ": " + String.Join(" ", probe.Select(p => p.ToString()).ToArray()));
            }
        }
        Grip(mark, 3, target);
        var after = Gr(mark);
        words.Clear();
        CollectRoomWords(mark, words, 0);
        if (after.Length != 4 || after[0].DistanceTo(anchor) > .025 ||
            after[3].DistanceTo(target) > .025 || words.Count != 1 || words[0].Replace("%%P", "±") != value)
            throw new InvalidDataException("Elevation text move changed geometry or value: " + mark.Handle);
        mark.RecordGraphicsModified(true);
    }

    static void PlaceDimensionText(Database db, ShortValuePlacement[] placements, IDictionary<string, string> generated,
                                   DimensionChainLayout[] completeLayouts)
    {
        if (placements == null || placements.Length == 0) return;
        var reserved = new HashSet<ObjectId>((completeLayouts ?? new DimensionChainLayout[0]).Select(item => Id(db, item.handle)));
        var seen = new HashSet<Tuple<ObjectId, int>>();
        using (var tx = db.TransactionManager.StartTransaction())
        {
            foreach (var a in placements)
            {
                string handle = a.handle;
                if (!String.IsNullOrWhiteSpace(a.dimensionKey) &&
                    (!String.IsNullOrWhiteSpace(handle) || generated == null || !generated.TryGetValue(a.dimensionKey, out handle)))
                    throw new InvalidDataException("Unresolved dimension key: " + a.dimensionKey);
                var id = Id(db, handle);
                if (reserved.Contains(id) || !seen.Add(Tuple.Create(id, a.index)))
                    throw new InvalidDataException("Conflicting dimension text placements: " + handle);
                var e = Ent(tx, id, true);
                var g = Gr(e);
                int segments = g.Length % 2 == 1 ? (g.Length - 3) / 2 : (g.Length - 6) / 2;
                if (e.GetRXClass().Name != "TDbDimension2" || segments < 1 ||
                    a.index < segments + 3 || a.index >= 2 * segments + 3 ||
                    (a.from != null && g[a.index].DistanceTo(LayoutPoint(a.from)) > .05))
                    throw new InvalidDataException("Actual short dimension " + handle);
                var target = LayoutPoint(a.to);
                Grip(e, a.index, target);
                var next = Gr(e);
                if (next.Length != g.Length || next[a.index].DistanceTo(target) > .025 ||
                    next.Take(segments + 3).Where((v, i) => v.DistanceTo(g[i]) > .025).Any())
                    throw new InvalidDataException("Short value or station moved unexpectedly " + handle);
                e.RecordGraphicsModified(true);
            }
            tx.Commit();
        }
    }

    // Retain the same native member IDs and draw order. Entire batches are transactional.
    static void GroupFurniture(Database db,FurnitureSet[] sets,string dir){
        if(sets==null || sets.Length==0)return;
        var roots=Whole(db);
        var groups=new Dictionary<string,string[]>();
        using(var tx=db.TransactionManager.StartTransaction()){
            var table=(BlockTable)tx.GetObject(db.BlockTableId,OpenMode.ForWrite);
            var model=(BlockTableRecord)tx.GetObject(Model(db),OpenMode.ForWrite);
            var order=(DrawOrderTable)tx.GetObject(model.DrawOrderTableId,OpenMode.ForWrite);
            var ordered=order.GetFullDrawOrder(0).Cast<ObjectId>().ToArray();
            foreach(var set in sets){
                if(!Regex.IsMatch(set.name,@"^PLAN_(DINING|SEATING|TABLE|APPLIANCE|COUNTER|CABINET)_[0-9A-F]+$") ||
                   table.Has(set.name) || (set.layer!="A-家具" && set.layer!="A-洁具、厨具") ||
                   set.bounds.Length!=4 || set.bounds.Any(x=>Double.IsNaN(x)||Double.IsInfinity(x)) ||
                   set.members.Length<2 || set.members.Length>2000)
                    throw new InvalidDataException("Invalid furniture group");
                var members=set.members.ToDictionary(x=>Id(db,x.h));
                var ids=ordered.Where(members.ContainsKey).ToArray();
                if(ids.Length!=members.Count)throw new InvalidDataException("Missing model furniture "+set.name);
                var at=new Point3d((set.bounds[0]+set.bounds[2])/2,(set.bounds[1]+set.bounds[3])/2,0);
                var block=new BlockTableRecord{Name=set.name};
                var def=table.Add(block);tx.AddNewlyCreatedDBObject(block,true);
                foreach(var id in ids){
                    if(!roots.Remove(id))throw new InvalidDataException("Duplicate furniture member");
                    var e=Ent(tx,id,false);
                    var a=members[id];
                    if(e.OwnerId!=model.ObjectId || e.Layer!=a.layer || e.GetRXClass().Name!=a.type ||
                       !(e is Line || e is Arc || e is Circle || e is Polyline || e is Ellipse) || !e.Visible ||
                       !(e.Layer=="0" || e.Layer=="A-家具" || e.Layer=="A-洁具、厨具" ||
                         String.Equals(e.Layer,"FURNITURE",StringComparison.OrdinalIgnoreCase)))
                        throw new InvalidDataException("Unexpected loose furniture "+a.h);
                    var box=e.GeometricExtents;
                    if(box.MinPoint.X<set.bounds[0]-.1 || box.MinPoint.Y<set.bounds[1]-.1 ||
                       box.MaxPoint.X>set.bounds[2]+.1 || box.MaxPoint.Y>set.bounds[3]+.1)
                        throw new InvalidDataException("Stale furniture envelope "+a.h);
                }
                var insert=new BlockReference(at,def);
                var added=Append(db,tx,insert);insert.Layer=set.layer;insert.ColorIndex=256;
                order.MoveAbove(new ObjectIdCollection(new[]{added}),ids.Last());
                block.AssumeOwnershipOf(new ObjectIdCollection(ids));
                foreach(var id in ids){
                    var e=Ent(tx,id,true);
                    if(e.OwnerId!=def)throw new InvalidDataException("Furniture ownership mismatch");
                    e.TransformBy(Matrix3d.Displacement(Point3d.Origin-at));
                    e.Layer="0";e.ColorIndex=256;
                }
                roots.Add(added);groups.Add(added.Handle.ToString(),ids.Select(x=>x.Handle.ToString()).ToArray());
            }
            tx.Commit();
        }
        if(!roots.SetEquals(Whole(db)))throw new InvalidDataException("Furniture grouping mismatch");
        File.WriteAllText(Path.Combine(dir,"repair-summary.json"),Json().Serialize(new { furnitureSets=groups }));
    }

    static void RepairPersistedAnnotations(Document doc, string dir)
    {
        CaptureWriterIdentity(dir);
        var db = doc.Database;
        var spec = Json().Deserialize<PersistedPlanCorrection>(File.ReadAllText(Path.Combine(dir, "project-repair.json")));
        CheckSourceRemoval(db,spec.rootSourceSHA256,spec.originalSHA256,spec.sourceChanges,null,null,spec.columnReplacements,spec.openingDeletes);
        var roots = Whole(db);

        if(spec.furnitureSets!=null){
            if(String.IsNullOrEmpty(spec.originalSHA256)||spec.furnitureSets.Length==0||spec.floorPacking!=null)
                throw new InvalidDataException("Missing furniture basis");
            GroupFurniture(db,spec.furnitureSets,dir);
            doc.Editor.Regen();
            db.SaveAs(Path.Combine(dir,"candidate.dwg"),DwgVersion.Current);
            return;
        }
        if(spec.floorPacking!=null){
            // Only a complete, non-overlapping partition of model space is admissible.
            if(String.IsNullOrEmpty(spec.originalSHA256) || spec.rootSourceSHA256!=null || spec.floorPacking.Length<2)
                throw new InvalidDataException("Missing original packing basis");
            var seen=new HashSet<ObjectId>();
            using(var tx=db.TransactionManager.StartTransaction()){
                foreach(var group in spec.floorPacking){
                    if(group.handles.Length==0 || group.displacement.Length!=2 ||
                       group.displacement.Any(v=>Double.IsNaN(v)||Double.IsInfinity(v)))
                        throw new InvalidDataException("Invalid model group");
                    var shift=new Vector3d(group.displacement[0],group.displacement[1],0);
                    foreach(var handle in group.handles){
                        var id=Id(db,handle);
                        if(!roots.Contains(id)||!seen.Add(id))throw new InvalidDataException("Unexpected model object "+handle);
                        if(shift.Length>0)Ent(tx,id,true).TransformBy(Matrix3d.Displacement(shift));
                    }
                }
                if(!seen.SetEquals(roots))throw new InvalidDataException("Incomplete model partition");
                tx.Commit();
            }
            if(!roots.SetEquals(Whole(db)))throw new InvalidDataException("Model membership changed");
            var grouped = new Dictionary<string,string[]>();
            using(var tx=db.TransactionManager.StartTransaction()){
                var table=(BlockTable)tx.GetObject(db.BlockTableId,OpenMode.ForWrite);
                foreach(var handles in spec.cabinetGroups ?? new string[0][]){
                    if(handles.Length<3 || handles.Distinct().Count()!=handles.Length ||
                        spec.floorPacking.Count(g=>handles.All(h=>g.handles.Contains(h)))!=1)
                        throw new InvalidDataException("Incomplete cabinet group");
                    var ids=handles.Select(h=>Id(db,h)).ToArray();
                    var name="PLAN_CABINET_"+handles[0];
                    if(table.Has(name))throw new InvalidDataException("Block already exists "+name);
                    var shell=Ent(tx,ids[0],false) as Polyline;
                    if(shell==null || !shell.Closed || shell.NumberOfVertices!=4)
                        throw new InvalidDataException("Cabinet needs a rectangular boundary");
                    var bounds=shell.GeometricExtents;
                    var at=bounds.MinPoint;
                    var block=new BlockTableRecord { Name=name };
                    var def=table.Add(block);tx.AddNewlyCreatedDBObject(block,true);
                    foreach(var id in ids){
                        if(!roots.Remove(id))throw new InvalidDataException("Invalid cabinet member");
                        var e=Ent(tx,id,true);
                        if(e.Layer!="0" || !(e is Line || e is Polyline))
                            throw new InvalidDataException("Only ungrouped linework allowed");
                        var bb=e.GeometricExtents;
                        if(bb.MinPoint.X<at.X-31 || bb.MinPoint.Y<at.Y-31 ||
                            bb.MaxPoint.X>bounds.MaxPoint.X+31 || bb.MaxPoint.Y>bounds.MaxPoint.Y+31)
                            throw new InvalidDataException("Cabinet member outside frame");
                        var copy=(Entity)e.Clone();
                        copy.TransformBy(Matrix3d.Displacement(Point3d.Origin-at));
                        copy.ColorIndex=256;
                        block.AppendEntity(copy);tx.AddNewlyCreatedDBObject(copy,true);
                        e.Erase();
                    }
                    var insert=new BlockReference(at,def);
                    var added=Append(db,tx,insert);insert.Layer="0";insert.ColorIndex=256;
                    roots.Add(added);grouped.Add(added.Handle.ToString(),handles);
                }
                tx.Commit();
            }
            if(!roots.SetEquals(Whole(db)))throw new InvalidDataException("Cabinet replacement mismatch");
            db.SaveAs(Path.Combine(dir,"candidate.dwg"),DwgVersion.Current);
            File.WriteAllText(Path.Combine(dir,"repair-summary.json"),Json().Serialize(new { movedGroups=spec.floorPacking.Length, objects=seen.Count, cabinets=grouped }));
            return;
        }
        // Only on a source-bound, separate working database. Match all handles before saving.
        if(spec.retiredPaperHandle!=null){
            string layoutName;
            using(var tx=db.TransactionManager.StartTransaction()){
                var paper=(Layout)tx.GetObject(Id(db,spec.retiredPaperHandle),OpenMode.ForRead);
                if(paper.ModelType)throw new InvalidDataException("Expected paper layout");
                layoutName=paper.LayoutName;
                tx.Commit();
            }
            LayoutManager.Current.DeleteLayout(layoutName);
        }
        if(spec.measuredAdjustments!=null){
            using(var tx=db.TransactionManager.StartTransaction()){
                if(spec.renamedStyleHandle!=null){
                    var style=(TextStyleTableRecord)tx.GetObject(Id(db,spec.renamedStyleHandle),OpenMode.ForWrite);
                    if(style.Name=="Standard" || String.IsNullOrWhiteSpace(spec.renamedStyleName))throw new InvalidDataException("Style");
                    style.Name=spec.renamedStyleName;
                }
                foreach(var a in spec.measuredAdjustments){
                    var e=Ent(tx,Id(db,a.handle),true);
                    if(String.IsNullOrWhiteSpace(a.reason))throw new InvalidDataException("Adjustment needs source basis");
                    if(a.kind=="sourceAnnotation" || a.kind=="sourceRole"){
                        if(e.GetRXClass().Name!=a.objectType || e.Layer!=a.sourceLayer ||
                           !(e is Line || e is Polyline || e is MText || e is DBText || e is BlockReference))
                            throw new InvalidDataException("Changed source entity "+a.handle);
                        if(a.kind=="sourceAnnotation"){
                            if(!(e is Polyline || e is MText || e is DBText))throw new InvalidDataException("Annotation type "+a.handle);
                            roots.Remove(e.ObjectId);e.Erase();continue;
                        }
                        EnsureDepthLayer(tx,db,a.targetLayer,7);e.Layer=a.targetLayer;
                    }else if(a.kind=="fixture"){
                        if(!(e is BlockReference) || e.GeometricExtents.MinPoint.DistanceTo(Pt(a.start))>1 ||
                            e.GeometricExtents.MaxPoint.DistanceTo(Pt(a.end))>1)throw new InvalidDataException("Fixture bounds "+a.handle);
                        e.TransformBy(Matrix3d.Displacement(Pt(a.change)-Point3d.Origin));
                    }else{
                        var g=Gr(e);
                        if(e.GetRXClass().Name!="TDbWall" || g[0].DistanceTo(Pt(a.start))>.1 || g[1].DistanceTo(Pt(a.end))>.1)
                            throw new InvalidDataException("Wall baseline "+a.handle);
                        if(a.kind=="openLobby"){
                            double width;
                            if(!PlanTextProperties.TryGetNumber(e.AcadObject,"TotalWidth",out width) ||
                               Math.Abs(width-a.before)>.1 || Math.Abs(g[0].DistanceTo(g[1])-a.after)>.1)
                                throw new InvalidDataException("Lobby divider dimensions "+a.handle);
                            roots.Remove(e.ObjectId);e.Erase();continue;
                        }else if(a.kind=="mountProjection"){
                            var delta=Pt(a.change)-Point3d.Origin;
                            if(delta.Length<=0 || Math.Abs(delta.Length-a.after)>.1 ||
                                (g[0]-g[1]).GetNormal().DotProduct(delta)<delta.Length-.01 ||
                                a.before<=0)throw new InvalidDataException("Mount projection must extend the same wall");
                            EnsureDepthLayer(tx,db,a.targetLayer,4);
                            var p=new Polyline();
                            var norm=(g[1]-g[0]).GetNormal().CrossProduct(Vector3d.ZAxis)*(a.before*.5);
                            var top=g[0];var bottom=g[0]+delta;
                            foreach(var corner in new[]{top-norm,bottom-norm,bottom+norm,top+norm})
                                p.AddVertexAt(p.NumberOfVertices,new Point2d(corner.X,corner.Y),0,0,0);
                            p.Closed=true;p.Layer=a.targetLayer;
                            var ms=(BlockTableRecord)tx.GetObject(SymbolUtilityServices.GetBlockModelSpaceId(db),OpenMode.ForWrite);
                            ms.AppendEntity(p);tx.AddNewlyCreatedDBObject(p,true);roots.Add(p.ObjectId);continue;
                        }else if(a.kind=="end"){
                            var d=Pt(a.change)-Point3d.Origin;
                            if((g[1]-g[0]).GetNormal().DotProduct(d)<d.Length-.01 || d.Length>250)throw new InvalidDataException("Corner direction");
                            Grip(e,1,g[1]+d);
                            if(Gr(e)[1].DistanceTo(g[1]+d)>.1)throw new InvalidDataException("Corner not joined");
                        }else if(a.kind=="width"){
                            var obj=e.AcadObject;
                            double l,r;
                            if(a.after<=0 || !PlanTextProperties.TryGetNumber(obj,"LeftWidth",out l) ||
                                !PlanTextProperties.TryGetNumber(obj,"RightWidth",out r) || Math.Abs(l-a.before/2)>.1 || Math.Abs(r-l)>.1)
                                throw new InvalidDataException("Unverified symmetric wall "+a.handle);
                            PlanTextProperties.SetProperty(obj,"LeftWidth",a.after/2);
                            PlanTextProperties.SetProperty(obj,"RightWidth",a.after/2);
                            VerifyNumericProperty(obj,"TotalWidth",a.after,a.handle);
                            if(Gr(e)[0].DistanceTo(g[0])>.1 || Gr(e)[1].DistanceTo(g[1])>.1)throw new InvalidDataException("Wall axis changed");
                        }else throw new InvalidDataException("Unknown measured adjustment");
                    }
                    e.RecordGraphicsModified(true);
                }
                tx.Commit();
            }
        }
        HashSet<ObjectId> addedCols, retiredCols;
        ReplaceColumns(doc, spec.columnReplacements, dir, out addedCols, out retiredCols);
        roots.UnionWith(addedCols);
        roots.ExceptWith(retiredCols);

        if (spec.normalizeDimensionPlot)
            CalibratePlottedDimensions(doc, dir);

        if (spec.elevationTextMoves != null && spec.elevationTextMoves.Length > 0)
        {
            using (var tx = db.TransactionManager.StartTransaction())
            {
                foreach (var move in spec.elevationTextMoves)
                {
                    if (move.anchor == null || move.anchor.Length != 2 || move.from == null)
                        throw new InvalidDataException("Elevation text move requires measured anchor and text grip");
                    OffsetElevationText(Ent(tx, Id(db, move.handle), true), move.value, Pt(move.anchor), move.textOffsetX, move.from, move.textOffsetY);
                }
                tx.Commit();
            }
        }

        LayoutDimensionChains(db, spec.dimensionChainLayouts);
        CorrectDimensionGlyphs(db, spec.dimensionHandles, dir, null, spec.visibleExtensionLayouts);
        CorrectCalloutElbows(db, spec.calloutElbows);
        PlaceDimensionText(db, spec.shortValuePlacements, null, spec.dimensionChainLayouts);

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
                    if (!String.IsNullOrWhiteSpace(s.titleSourceHandle))
                    {
                        var oldTitle = Ent(tx, Id(db, s.existingTitleHandle), true) as DBText;
                        var oldScale = Ent(tx, Id(db, s.existingScaleHandle), true) as DBText;
                        var anchor = new Point3d(s.x, s.y, 0);
                        if (oldTitle == null || oldScale == null || oldTitle.OwnerId != paper.ObjectId ||
                            oldScale.OwnerId != paper.ObjectId || oldTitle.TextString != s.title ||
                            oldScale.TextString != s.scale || oldTitle.Position.DistanceTo(anchor) > .05)
                            throw new InvalidDataException("Existing title group differs: " + s.layout);
                        var bounds = oldTitle.GeometricExtents;
                        var start = new Point3d(bounds.MinPoint.X, bounds.MinPoint.Y - 1.2, 0);
                        var end = new Point3d(bounds.MaxPoint.X + 12, bounds.MinPoint.Y - 1.2, 0);
                        var lines = paper.Cast<ObjectId>().Where(id => {
                            var line = tx.GetObject(id, OpenMode.ForRead) as Line;
                            return line != null && line.Layer == oldTitle.Layer &&
                                   line.StartPoint.DistanceTo(start) < .05 && line.EndPoint.DistanceTo(end) < .05;
                        }).ToList();
                        if (lines.Count != 1) throw new InvalidDataException("Existing title underline differs: " + s.layout);
                        if(spec.rootSourceSHA256!=null)
                            CopyNativeSheetTitle(db, tx, paper, s.titleSourceHandle, s.title, s.scale, anchor, s.titleModelUnitsPerPaperMM);
                        else
                            CopySheetTitle(db, tx, paper, s.titleSourceHandle, s.title, s.scale, anchor, s.titleModelUnitsPerPaperMM);
                        tx.GetObject(lines[0], OpenMode.ForWrite).Erase();
                        oldTitle.Erase();
                        oldScale.Erase();
                        continue;
                    }
                    if(spec.rootSourceSHA256!=null)
                        throw new InvalidDataException("修订须指定天正原生图名原型");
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

        WritePendingProjectCodeCells(doc, spec.pendingProjectCodeCells);
        if (spec.lastFlights != null)
        {
            if (spec.rootSourceSHA256 != null || String.IsNullOrEmpty(spec.originalSHA256) ||
                addedCols.Count == 0 || spec.lastFlights.Length < 2 || spec.lastFlights.Any(f => f.kind != "TRStair"))
                throw new InvalidDataException("未绑定的末步建梯");
            InsertNativeFlights(doc, new Job { nativeFlights = spec.lastFlights },
                s => File.AppendAllText(Path.Combine(dir,"stage.log"),s+Environment.NewLine), roots);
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
            dimensionChainLayouts = (spec.dimensionChainLayouts ?? new DimensionChainLayout[0]).Length,
            elevationTextMoves = (spec.elevationTextMoves ?? new ElevationTextMove[0]).Length,
            pendingProjectCodeCells = (spec.pendingProjectCodeCells ?? new PendingProjectCodeCell[0]).Length,
            axes = (spec.axes ?? new PersistedAxisCorrection[0]).Length,
            rooms = (spec.rooms ?? new RoomPrintMove[0]).Length,
            sheetTitles = (spec.sheetTitles ?? new SheetCaption[0]).Length,
            captions = (spec.captions ?? new Caption[0]).Length,
            columnsReplaced = addedCols.Count,
            flightsInserted = (spec.lastFlights ?? new FlightInsertion[0]).Length,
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
