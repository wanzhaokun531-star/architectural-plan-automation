using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text.RegularExpressions;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.Colors;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;
using Autodesk.AutoCAD.PlottingServices;

public class DepthTemplateClone
{
    public OutdoorLabelLayout outdoorLabelLayout { get; set; }
    public string handle { get; set; }
    public string layer { get; set; }
    public double[] anchor { get; set; }
    public double[] endPoint { get; set; }
    public string text { get; set; }
    public double rotation { get; set; }
    public double scale { get; set; }
    public bool normalizeBlockScale { get; set; }
    public bool centerOnAnchor { get; set; }
}

public class DepthHoleSpec
{
    public string code { get; set; }
    public string layer { get; set; }
    public double[] point { get; set; }
    public double diameterMM { get; set; }
    public double[][] leader { get; set; }
    public double[] labelAt { get; set; }
    public double textHeight { get; set; }
    public string donor { get; set; }
    public string holeBlockDonor { get; set; }
    public double rotation { get; set; }
    public double scale { get; set; }
}

public class DepthWaterHeaterSpec
{
    public double[] textCenter { get; set; }
    public string layer { get; set; }
    public string textLayer { get; set; }
    public double[] center { get; set; }
    public double rotation { get; set; }
    public double scale { get; set; }
    public string boxDonor { get; set; }
    public string textDonor { get; set; }
}

public class DepthSlopeArrowSpec
{
    public string kind { get; set; }
    public string value { get; set; }
    public string arrowLabel { get; set; }
    public string layer { get; set; }
    public double[] start { get; set; }
    public double[] end { get; set; }
    public double[] labelAt { get; set; }
    public double[][] noteLeader { get; set; }
    public double textHeight { get; set; }
    public string donor { get; set; }
    public string noteDonor { get; set; }
}

public class DepthRainwaterPipeSpec
{
    public string tag { get; set; }
    public string layer { get; set; }
    public double[] point { get; set; }
    public double radiusMM { get; set; }
    public double[][] leader { get; set; }
    public double[] labelAt { get; set; }
    public double textHeight { get; set; }
    public string donor { get; set; }
}

public class DepthLegendRow
{
    public string code { get; set; }
    public string label { get; set; }
}

public class DepthElevationRow
{
    public string room { get; set; }
    public string elevation { get; set; }
}

public class DepthBottomStripTable
{
    public string orientation { get; set; }
    public DepthLegendRow[] legendItems { get; set; }
    public DepthElevationRow[] elevationRows { get; set; }
    public string[] notes { get; set; }
}

public class DepthPaperSheetSpec
{
    public string layout { get; set; }
    public string paperSize { get; set; }
    public string titleblockDwg { get; set; }
    public bool replaceDefaultBorder { get; set; }
    public Dictionary<string, string> titleblockAttributes { get; set; }
    public PendingProjectCodePlacement pendingProjectCodeCell { get; set; }
    public string drawingTitle { get; set; }
    public string areaSourceHandle { get; set; }
    public string titleSourceHandle { get; set; }
    public double titleModelUnitsPerPaperMM { get; set; }
    public string drawingScale { get; set; }
    public bool insertTitleGroup { get; set; }
    public double titleCenterX { get; set; }
    public double[] titleAt { get; set; }
    public string[] areaLines { get; set; }
    public string bottomStripDonor { get; set; }
    public double[] bottomStripBox { get; set; }
    public Dictionary<string, string> bottomStripReplacements { get; set; }
    public string bottomStripExtraNote { get; set; }
    public DepthBottomStripTable bottomStripTable { get; set; }
    public bool mirrorToModelSpace { get; set; }
    public double[] modelOrigin { get; set; }
}

public partial class SourcePlan
{
    static void EnsureDepthLayer(Transaction tx, Database db, string name, short aci)
    {
        if (string.IsNullOrEmpty(name)) return;
        var lt = (LayerTable)tx.GetObject(db.LayerTableId, OpenMode.ForRead);
        if (lt.Has(name)) return;
        lt.UpgradeOpen();
        var rec = new LayerTableRecord();
        rec.Name = name;
        rec.Color = Color.FromColorIndex(ColorMethod.ByAci, aci);
        rec.IsPlottable = true;
        lt.Add(rec);
        tx.AddNewlyCreatedDBObject(rec, true);
    }

    static ObjectId EnsureSimHeiStyle(Transaction tx, Database db)
    {
        var styles = (TextStyleTable)tx.GetObject(db.TextStyleTableId, OpenMode.ForRead);
        if (styles.Has("FY_SIMHEI")) return styles["FY_SIMHEI"];
        styles.UpgradeOpen();
        var rec = new TextStyleTableRecord();
        rec.Name = "FY_SIMHEI";
        rec.Font = new Autodesk.AutoCAD.GraphicsInterface.FontDescriptor("黑体", false, false, 134, 0);
        rec.XScale = 0.7;
        rec.TextSize = 0;
        var id = styles.Add(rec);
        tx.AddNewlyCreatedDBObject(rec, true);
        return id;
    }

    static bool IsUnknownComMember(System.Exception ex)
    {
        if (ex == null) return false;
        if (ex is MissingMemberException) return true;
        var com = ex as System.Runtime.InteropServices.COMException;
        if (com != null && com.ErrorCode == unchecked((int)0x80020006)) return true; // DISP_E_UNKNOWNNAME
        return ex.InnerException != null && IsUnknownComMember(ex.InnerException);
    }

    static void TrySetNativeText(Entity e, string propName, string value)
    {
        if (e == null || value == null) return;
        var t = e as DBText;
        if (t != null) { t.TextString = value; return; }
        var mt = e as MText;
        if (mt != null) { mt.Contents = value; return; }
        var comObj = e.AcadObject;
        if (comObj == null)
            throw new InvalidDataException("Native entity has no AcadObject for property " + propName);
        comObj.GetType().InvokeMember(propName, BindingFlags.SetProperty, null, comObj, new object[] { value });
    }

    static void SetFirstSupportedNativeText(Entity e, string[] propNames, string value)
    {
        if (e == null || value == null) return;
        var t = e as DBText;
        if (t != null) { t.TextString = value; return; }
        var mt = e as MText;
        if (mt != null) { mt.Contents = value; return; }
        var comObj = e.AcadObject;
        if (comObj == null)
            throw new InvalidDataException("Native entity has no AcadObject for text properties");
        foreach (var propName in propNames)
        {
            try
            {
                comObj.GetType().InvokeMember(propName, BindingFlags.SetProperty, null, comObj, new object[] { value });
                return;
            }
            catch (System.Exception ex)
            {
                if (!IsUnknownComMember(ex)) throw;
            }
        }
        throw new InvalidDataException("Native entity " + e.GetRXClass().Name + " supports none of properties: " + string.Join(",", propNames));
    }

    static void ClearNativeTextIfSupported(Entity e, string propName)
    {
        if (e == null) return;
        var comObj = e.AcadObject;
        if (comObj == null) return;
        try
        {
            comObj.GetType().InvokeMember(propName, BindingFlags.SetProperty, null, comObj, new object[] { "" });
        }
        catch (System.Exception ex)
        {
            if (!IsUnknownComMember(ex)) throw;
        }
    }

    static Dictionary<string, ObjectId> LoadTemplateSeeds(Database db, string templateRelPath, IEnumerable<string> handles)
    {
        var seeds = new Dictionary<string, ObjectId>(StringComparer.OrdinalIgnoreCase);
        var cleanHandles = (handles ?? new string[0]).Where(h => !string.IsNullOrWhiteSpace(h)).Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
        if (string.IsNullOrWhiteSpace(templateRelPath) || cleanHandles.Length == 0) return seeds;
        var full = Path.IsPathRooted(templateRelPath) ? templateRelPath : Path.Combine(Folder(), templateRelPath);
        if (!File.Exists(full)) return seeds;
        using (var src = new Database(false, true))
        {
            src.ReadDwgFile(full, FileOpenMode.OpenForReadAndAllShare, true, "");
            src.CloseInput(true);
            var ids = new ObjectIdCollection(cleanHandles.Select(h => Id(src, h)).ToArray());
            using (var map = new IdMapping())
            {
                src.WblockCloneObjects(ids, Model(db), map, DuplicateRecordCloning.MangleName, false);
                foreach (var h in cleanHandles)
                {
                    var oid = Id(src, h);
                    if (map.Contains(oid) && map[oid].IsCloned && map[oid].Value.IsValid)
                        seeds[h] = map[oid].Value;
                }
            }
        }
        return seeds;
    }

    static void DrawDepthLeaderAndText(Database db, Transaction tx, BlockTableRecord owner, ObjectId styleId, string layer, double[][] leader, string text, double[] labelAt, double height)
    {
        if (leader != null && leader.Length >= 2)
        {
            var pl = new Polyline();
            pl.SetDatabaseDefaults(db);
            pl.Layer = layer;
            pl.ColorIndex = 256;
            for (int i = 0; i < leader.Length; i++)
                pl.AddVertexAt(i, new Point2d(leader[i][0], leader[i][1]), 0, 0, 0);
            owner.AppendEntity(pl);
            tx.AddNewlyCreatedDBObject(pl, true);
        }
        if (!string.IsNullOrWhiteSpace(text) && labelAt != null && labelAt.Length >= 2)
        {
            var label = new DBText();
            label.SetDatabaseDefaults(db);
            label.Layer = layer;
            label.ColorIndex = 256;
            label.TextStyleId = styleId;
            label.Height = height > 0 ? height : 250.0;
            label.WidthFactor = 0.7;
            label.TextString = text;
            label.Position = Pt(labelAt);
            owner.AppendEntity(label);
            tx.AddNewlyCreatedDBObject(label, true);
        }
    }

    static Dictionary<string, ObjectId> LoadAllConstructionTemplateSeeds(Database db, Job j)
    {
        var requestedDonors = new List<string>();
        foreach (var c in j.templateClones ?? new DepthTemplateClone[0]) if (!string.IsNullOrEmpty(c.handle)) requestedDonors.Add(c.handle);
        foreach (var h in j.kitchenBathHoles ?? new DepthHoleSpec[0])
        {
            if (!string.IsNullOrEmpty(h.donor)) requestedDonors.Add(h.donor);
            if (!string.IsNullOrEmpty(h.holeBlockDonor)) requestedDonors.Add(h.holeBlockDonor);
        }
        foreach (var wh in j.waterHeaters ?? new DepthWaterHeaterSpec[0])
        {
            requestedDonors.Add(string.IsNullOrEmpty(wh.boxDonor) ? "1AD6" : wh.boxDonor);
            requestedDonors.Add(string.IsNullOrEmpty(wh.textDonor) ? "1AD5" : wh.textDonor);
        }
        foreach (var a in j.slopeArrows ?? new DepthSlopeArrowSpec[0])
        {
            if (!string.IsNullOrEmpty(a.donor)) requestedDonors.Add(a.donor);
            if (!string.IsNullOrEmpty(a.noteDonor)) requestedDonors.Add(a.noteDonor);
        }
        foreach (var p in j.rainwaterPipes ?? new DepthRainwaterPipeSpec[0]) if (!string.IsNullOrEmpty(p.donor)) requestedDonors.Add(p.donor);
        foreach (var s in j.depthPaperSheets ?? new DepthPaperSheetSpec[0]) if (!string.IsNullOrEmpty(s.bottomStripDonor)) requestedDonors.Add(s.bottomStripDonor);
        var seeds = LoadTemplateSeeds(db, j.constructionTemplateDwg, requestedDonors);

        if (j.slopeArrows != null && j.slopeArrows.Length > 0)
        {
            var stepLib = Path.Combine(Folder(), "native-step-symbols.dwg");
            if (File.Exists(stepLib))
            {
                var needed = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                foreach (var a in j.slopeArrows)
                {
                    if (a.kind == "step")
                    {
                        needed.Add("C720F");
                        bool leftShelf = (a.noteLeader != null && a.noteLeader.Length >= 3 && a.noteLeader[2][0] < a.noteLeader[1][0]);
                        needed.Add(leftShelf ? "C7263" : "C720E");
                    }
                    else if (a.kind == "slope")
                    {
                        needed.Add("EA55B");
                    }
                }
                var stepHandles = needed.ToArray();
                if (stepHandles.Length > 0)
                {
                    using (var src = new Database(false, true))
                    {
                        src.ReadDwgFile(stepLib, FileOpenMode.OpenForReadAndAllShare, true, "");
                        src.CloseInput(true);
                        var ids = new ObjectIdCollection(stepHandles.Select(h => Id(src, h)).ToArray());
                        using (var map = new IdMapping())
                        {
                            src.WblockCloneObjects(ids, Model(db), map, DuplicateRecordCloning.MangleName, false);
                            foreach (var h in stepHandles)
                            {
                                var oid = Id(src, h);
                                if (map.Contains(oid) && map[oid].IsCloned && map[oid].Value.IsValid)
                                    seeds["STEP:" + h] = map[oid].Value;
                            }
                        }
                    }
                }
            }
        }
        return seeds;
    }

    static void CleanupTemplateSeeds(Database db, Dictionary<string, ObjectId> seeds)
    {
        if (seeds == null || seeds.Count == 0) return;
        using (var tx = db.TransactionManager.StartTransaction())
        {
            foreach (var seedId in seeds.Values)
            {
                if (!seedId.IsErased) Ent(tx, seedId, true).Erase();
            }
            tx.Commit();
        }
    }

    static bool TryGetCalloutTextCenterX(Entity ent, out double centerX)
    {
        centerX = 0.0;
        using (var parts = new DBObjectCollection())
        {
            try { ent.Explode(parts); } catch (Autodesk.AutoCAD.Runtime.Exception) { return false; }
            foreach (DBObject ob in parts) using (ob)
            {
                var t = ob as DBText;
                if (t != null && !string.IsNullOrWhiteSpace(t.TextString))
                {
                    try { var bb = t.GeometricExtents; centerX = 0.5 * (bb.MinPoint.X + bb.MaxPoint.X); return true; }
                    catch (Autodesk.AutoCAD.Runtime.Exception) { }
                }
                var mt = ob as MText;
                if (mt != null && !string.IsNullOrWhiteSpace(mt.Text))
                {
                    try { var bb = mt.GeometricExtents; centerX = 0.5 * (bb.MinPoint.X + bb.MaxPoint.X); return true; }
                    catch (Autodesk.AutoCAD.Runtime.Exception) { }
                }
            }
        }
        return false;
    }

    static void PositionDepthCallout(Entity ent, DepthHoleSpec hole, List<Tuple<ObjectId, Point3d, Point3d>> mirrorQueue)
    {
        if (hole.point == null || hole.point.Length < 2) return;
        var p0 = Pt(hole.point);
        var grips = Gr(ent);
        if (grips.Length >= 1)
            ent.TransformBy(Matrix3d.Displacement(p0 - grips[0]));

        Point3d elbow = (hole.leader != null && hole.leader.Length >= 2)
            ? Pt(hole.leader[1])
            : (hole.labelAt != null && hole.labelAt.Length >= 2 ? Pt(hole.labelAt) : p0);

        bool wantRight = (elbow.X - p0.X) > 30.0;
        grips = Gr(ent);
        double txtX;
        bool shelfIsLeft = (grips.Length >= 3)
            ? (grips[2].X < grips[1].X - 1.0)
            : (TryGetCalloutTextCenterX(ent, out txtX) && txtX < (grips.Length >= 2 ? grips[1].X : p0.X));

        if (wantRight && shelfIsLeft && mirrorQueue != null)
        {
            mirrorQueue.Add(Tuple.Create(ent.ObjectId, p0, elbow));
            return;
        }

        if (hole.leader != null && hole.leader.Length >= 2 && grips.Length >= 2)
        {
            Grip(ent, 1, elbow);
        }
    }

    // Green numbers may be separate DBTexts or runs in a formatted TDbText.
    // Never substitute the same digits in a diameter or an offset in the legend.
    static string StripField(string value,Entity e,Dictionary<string,string> replacements)
    {
        if(String.IsNullOrEmpty(value))return value;
        string result=value;
        foreach(var item in replacements)
        {
            if(item.Key==item.Value)continue;
            if(Regex.IsMatch(item.Key,@"^\d+$"))
            {
                if(!Regex.IsMatch(item.Value,@"^\d+$"))throw new InvalidDataException("墙垛说明数值无效");
                if(result.Trim()==item.Key && e.ColorIndex==3)
                    return result.Replace(item.Key,item.Value);
                var field=item.Key=="120"||item.Key=="100"?"门垛均为":"外墙砌体材料厚度为";
                // Only field-local formatting controls may come between the label and number.
                result=Regex.Replace(result,"("+field+@"(?:[\s{}]|\\[A-Za-z][^;]*;|\^[A-Za-z])*)"+item.Key+@"(?!\d)",
                    m=>m.Groups[1].Value+item.Value);
            }
            else if(item.Key.StartsWith("H",StringComparison.Ordinal))
                result=Regex.Replace(result,@"(?<![A-Za-z0-9])"+Regex.Escape(item.Key)+@"(?![\d.-])",m=>item.Value);
            else if(e.ColorIndex==3 && result.Trim()==item.Key)
                result=item.Value;
        }
        return result;
    }

    static void ApplyConstructionDepthModel(Database db, Job j, Dictionary<string, ObjectId> sharedSeeds = null)
    {
        bool hasAny = (j.templateClones != null && j.templateClones.Length > 0)
            || (j.kitchenBathHoles != null && j.kitchenBathHoles.Length > 0)
            || (j.waterHeaters != null && j.waterHeaters.Length > 0)
            || (j.slopeArrows != null && j.slopeArrows.Length > 0)
            || (j.rainwaterPipes != null && j.rainwaterPipes.Length > 0);
        if (!hasAny) return;

        bool ownSeeds = (sharedSeeds == null);
        var seeds = sharedSeeds ?? LoadAllConstructionTemplateSeeds(db, j);
        var mirrorQueue = new List<Tuple<ObjectId, Point3d, Point3d>>();

        using (var tx = db.TransactionManager.StartTransaction())
        {
            EnsureDepthLayer(tx, db, "A-表格", 50);
            EnsureDepthLayer(tx, db, "J-PM-厨卫", 33);
            EnsureDepthLayer(tx, db, "A-电气专业设备", 33);
            EnsureDepthLayer(tx, db, "J-空调机位", 120);
            EnsureDepthLayer(tx, db, "DIM_SYMB", 3);
            EnsureDepthLayer(tx, db, "A-楼梯标识", 7);
            EnsureDepthLayer(tx, db, "A-排水坡向", 7);
            EnsureDepthLayer(tx, db, "A-雨水立管", 4);

            var ms = (BlockTableRecord)tx.GetObject(Model(db), OpenMode.ForWrite);
            var styles = (TextStyleTable)tx.GetObject(db.TextStyleTableId, OpenMode.ForRead);
            var styleId = styles.Has("FY_HZ") ? styles["FY_HZ"] : db.Textstyle;

            foreach (var cloneSpec in j.templateClones ?? new DepthTemplateClone[0])
            {
                if (cloneSpec.outdoorLabelLayout != null &&
                    (!String.Equals(cloneSpec.handle, "1AB1", StringComparison.OrdinalIgnoreCase) || !seeds.ContainsKey(cloneSpec.handle)))
                    throw new InvalidDataException("Missing outdoor symbol donor for label layout");
                if (string.IsNullOrEmpty(cloneSpec.handle) || !seeds.ContainsKey(cloneSpec.handle)) continue;
                var rawSeed = Ent(tx, seeds[cloneSpec.handle], false);
                var seedBr = rawSeed as BlockReference;
                if (seedBr != null && (cloneSpec.normalizeBlockScale || cloneSpec.scale > 0) && cloneSpec.anchor != null && cloneSpec.anchor.Length >= 2)
                {
                    var br = new BlockReference(Pt(cloneSpec.anchor), seedBr.BlockTableRecord);
                    br.SetDatabaseDefaults(db);
                    br.ScaleFactors = new Scale3d(cloneSpec.scale > 0 ? cloneSpec.scale : 1.0);
                    br.Rotation = cloneSpec.rotation;
                    br.Layer = !string.IsNullOrEmpty(cloneSpec.layer) ? cloneSpec.layer : seedBr.Layer;
                    br.ColorIndex = 256;
                    ms.AppendEntity(br);
                    tx.AddNewlyCreatedDBObject(br, true);
                    if (cloneSpec.centerOnAnchor)
                    {
                        try
                        {
                            var ex = br.GeometricExtents;
                            var mid = ex.MinPoint + (ex.MaxPoint - ex.MinPoint) * 0.5;
                            br.TransformBy(Matrix3d.Displacement(Pt(cloneSpec.anchor) - mid));
                        }
                        catch (Autodesk.AutoCAD.Runtime.Exception) { }
                    }
                    if (cloneSpec.outdoorLabelLayout != null)
                        LayoutOutdoorLabel(db, tx, br, cloneSpec.outdoorLabelLayout);
                    continue;
                }
                if (cloneSpec.outdoorLabelLayout != null)
                    throw new InvalidDataException("Outdoor label layout requires a placed static block reference");
                var ent = (Entity)rawSeed.Clone();
                ms.AppendEntity(ent);
                tx.AddNewlyCreatedDBObject(ent, true);
                if (!string.IsNullOrEmpty(cloneSpec.layer)) ent.Layer = cloneSpec.layer;
                ent.ColorIndex = 256;
                if (!string.IsNullOrEmpty(cloneSpec.text)) TrySetNativeText(ent, "Text", cloneSpec.text);
                var grips = Gr(ent);
                if (cloneSpec.anchor != null && cloneSpec.anchor.Length >= 2 && grips.Length >= 1)
                    ent.TransformBy(Matrix3d.Displacement(Pt(cloneSpec.anchor) - grips[0]));
                if (cloneSpec.endPoint != null && cloneSpec.endPoint.Length >= 2 && Gr(ent).Length >= 2)
                    Grip(ent, 1, Pt(cloneSpec.endPoint));
            }

            foreach (var hole in j.kitchenBathHoles ?? new DepthHoleSpec[0])
            {
                string layer = string.IsNullOrEmpty(hole.layer) ? "J-PM-厨卫" : hole.layer;
                if (!string.IsNullOrEmpty(hole.holeBlockDonor) && seeds.ContainsKey(hole.holeBlockDonor) && hole.point != null && hole.point.Length >= 2)
                {
                    var holeBr = Ent(tx, seeds[hole.holeBlockDonor], false) as BlockReference;
                    if (holeBr != null)
                    {
                        var blk = new BlockReference(Pt(hole.point), holeBr.BlockTableRecord);
                        blk.SetDatabaseDefaults(db);
                        blk.ScaleFactors = new Scale3d(hole.scale > 0 ? hole.scale : 1.0);
                        blk.Rotation = hole.rotation;
                        blk.Layer = layer;
                        blk.ColorIndex = 256;
                        ms.AppendEntity(blk);
                        tx.AddNewlyCreatedDBObject(blk, true);
                        try
                        {
                            var ex = blk.GeometricExtents;
                            var mid = ex.MinPoint + (ex.MaxPoint - ex.MinPoint) * 0.5;
                            blk.TransformBy(Matrix3d.Displacement(Pt(hole.point) - mid));
                        }
                        catch (Autodesk.AutoCAD.Runtime.Exception) { }
                    }
                }
                if (!string.IsNullOrEmpty(hole.donor) && seeds.ContainsKey(hole.donor))
                {
                    var ent = (Entity)Ent(tx, seeds[hole.donor], false).Clone();
                    ms.AppendEntity(ent);
                    tx.AddNewlyCreatedDBObject(ent, true);
                    ent.Layer = layer;
                    ent.ColorIndex = 256;
                    if (!string.IsNullOrEmpty(hole.code)) TrySetNativeText(ent, "Text", hole.code);
                    PositionDepthCallout(ent, hole, mirrorQueue);
                    continue;
                }
                if (hole.point != null && hole.point.Length >= 2)
                {
                    double r = (hole.diameterMM > 0 ? hole.diameterMM : 120.0) * 0.5;
                    var circ = new Circle(Pt(hole.point), Vector3d.ZAxis, r);
                    circ.SetDatabaseDefaults(db);
                    circ.Layer = layer;
                    circ.ColorIndex = 256;
                    ms.AppendEntity(circ);
                    tx.AddNewlyCreatedDBObject(circ, true);
                    DrawDepthLeaderAndText(db, tx, ms, styleId, layer, hole.leader, hole.code, hole.labelAt, hole.textHeight);
                }
            }

            foreach (var wh in j.waterHeaters ?? new DepthWaterHeaterSpec[0])
            {
                if (wh.center == null || wh.center.Length < 2) continue;
                string boxKey = string.IsNullOrEmpty(wh.boxDonor) ? "1AD6" : wh.boxDonor;
                string txtKey = string.IsNullOrEmpty(wh.textDonor) ? "1AD5" : wh.textDonor;
                string boxLayer = string.IsNullOrEmpty(wh.layer) ? "A-电气专业设备" : wh.layer;
                string txtLayer = string.IsNullOrEmpty(wh.textLayer) ? "J-PM-厨卫" : wh.textLayer;
                var targetPt = Pt(wh.center);
                double sc = wh.scale > 0 ? wh.scale : 1.0;
                Point3d boxMid = Point3d.Origin;
                bool haveMid = false;
                if (seeds.ContainsKey(boxKey))
                {
                    var boxEnt = (Entity)Ent(tx, seeds[boxKey], false).Clone();
                    ms.AppendEntity(boxEnt);
                    tx.AddNewlyCreatedDBObject(boxEnt, true);
                    try
                    {
                        var ext = boxEnt.GeometricExtents;
                        boxMid = ext.MinPoint + (ext.MaxPoint - ext.MinPoint) * 0.5;
                        haveMid = true;
                        boxEnt.TransformBy(Matrix3d.Displacement(targetPt - boxMid));
                    }
                    catch (Autodesk.AutoCAD.Runtime.Exception) { }
                    if (Math.Abs(sc - 1.0) > 1e-4)
                        boxEnt.TransformBy(Matrix3d.Scaling(sc, targetPt));
                    if (Math.Abs(wh.rotation) > 1e-6)
                        boxEnt.TransformBy(Matrix3d.Rotation(wh.rotation, Vector3d.ZAxis, targetPt));
                    boxEnt.Layer = boxLayer;
                    boxEnt.ColorIndex = 256;
                }
                if (seeds.ContainsKey(txtKey))
                {
                    var txtEnt = (Entity)Ent(tx, seeds[txtKey], false).Clone();
                    ms.AppendEntity(txtEnt);
                    tx.AddNewlyCreatedDBObject(txtEnt, true);
                    if (haveMid)
                    {
                        txtEnt.TransformBy(Matrix3d.Displacement(targetPt - boxMid));
                    }
                    else
                    {
                        try
                        {
                            var textExt = txtEnt.GeometricExtents;
                            var tMid = textExt.MinPoint + (textExt.MaxPoint - textExt.MinPoint) * 0.5;
                            txtEnt.TransformBy(Matrix3d.Displacement(targetPt - tMid));
                        }
                        catch (Autodesk.AutoCAD.Runtime.Exception) { }
                    }
                    if (Math.Abs(sc - 1.0) > 1e-4)
                        txtEnt.TransformBy(Matrix3d.Scaling(sc, targetPt));
                    if (wh.textCenter != null && wh.textCenter.Length >= 2)
                    {
                        var ink = txtEnt.GeometricExtents;
                        var centre = ink.MinPoint + (ink.MaxPoint - ink.MinPoint) * 0.5;
                        txtEnt.TransformBy(Matrix3d.Displacement(Pt(wh.textCenter) - centre));
                    }
                    else if (Math.Abs(wh.rotation) > 1e-6)
                        txtEnt.TransformBy(Matrix3d.Rotation(wh.rotation, Vector3d.ZAxis, targetPt));
                    txtEnt.Layer = txtLayer;
                    txtEnt.ColorIndex = 256;
                }
            }

            foreach (var arr in j.slopeArrows ?? new DepthSlopeArrowSpec[0])
            {
                string layer = string.IsNullOrEmpty(arr.layer) ? (arr.kind == "slope" ? "A-排水坡向" : arr.kind == "step" ? "DIM_SYMB" : "A-楼梯标识") : arr.layer;
                if (!string.IsNullOrEmpty(arr.donor) && seeds.ContainsKey(arr.donor))
                {
                    var ent = (Entity)Ent(tx, seeds[arr.donor], false).Clone();
                    ms.AppendEntity(ent);
                    tx.AddNewlyCreatedDBObject(ent, true);
                    ent.Layer = layer;
                    ent.ColorIndex = 256;
                    if (!string.IsNullOrEmpty(arr.value))
                    {
                        SetFirstSupportedNativeText(ent, new[] { "UpText", "Text" }, arr.value);
                    }
                    var grips = Gr(ent);
                    if (arr.start != null && grips.Length >= 1)
                        ent.TransformBy(Matrix3d.Displacement(Pt(arr.start) - grips[0]));
                    if (arr.end != null && Gr(ent).Length >= 2)
                        Grip(ent, 1, Pt(arr.end));
                    continue;
                }
                if (arr.kind == "step" && arr.start != null && arr.end != null && seeds.ContainsKey("STEP:C720F"))
                {
                    var p0 = Pt(arr.start);
                    var p1 = Pt(arr.end);
                    var arrowEnt = (Entity)Ent(tx, seeds["STEP:C720F"], false).Clone();
                    ms.AppendEntity(arrowEnt);
                    tx.AddNewlyCreatedDBObject(arrowEnt, true);
                    arrowEnt.Layer = layer;
                    arrowEnt.ColorIndex = 3;
                    string aLbl = !string.IsNullOrWhiteSpace(arr.arrowLabel) ? arr.arrowLabel.Trim() : "上";
                    if (aLbl != "上") TrySetNativeText(arrowEnt, "Text", aLbl);
                    var ag = Gr(arrowEnt);
                    if (ag.Length >= 1) arrowEnt.TransformBy(Matrix3d.Displacement(p0 - ag[0]));
                    if (Gr(arrowEnt).Length >= 2) Grip(arrowEnt, 1, p1);

                    if (!string.IsNullOrWhiteSpace(arr.value) && arr.value.Trim() != "上")
                    {
                        string noteTxt = arr.value.Trim();
                        Point3d tip, elbow, shelfEnd;
                        if (arr.noteLeader != null && arr.noteLeader.Length >= 2)
                        {
                            tip = Pt(arr.noteLeader[0]);
                            elbow = Pt(arr.noteLeader[1]);
                            shelfEnd = arr.noteLeader.Length >= 3 ? Pt(arr.noteLeader[2]) : new Point3d(elbow.X + 2200.0, elbow.Y, 0);
                        }
                        else
                        {
                            var lp = Pt(arr.labelAt ?? arr.end);
                            tip = new Point3d(lp.X, p1.Y, 0);
                            elbow = new Point3d(lp.X, lp.Y - 45.0, 0);
                            shelfEnd = new Point3d(lp.X + 2200.0, lp.Y - 45.0, 0);
                        }
                        string leaderKey = !string.IsNullOrEmpty(arr.noteDonor) && seeds.ContainsKey(arr.noteDonor)
                            ? arr.noteDonor
                            : (shelfEnd.X >= elbow.X ? "STEP:C720E" : "STEP:C7263");
                        if (seeds.ContainsKey(leaderKey))
                        {
                            var leadEnt = (Entity)Ent(tx, seeds[leaderKey], false).Clone();
                            ms.AppendEntity(leadEnt);
                            tx.AddNewlyCreatedDBObject(leadEnt, true);
                            leadEnt.Layer = layer;
                            leadEnt.ColorIndex = 3;
                            if (noteTxt != "砖砌踏步，三等分高")
                            {
                                SetFirstSupportedNativeText(leadEnt, new[] { "UpText", "Text" }, noteTxt);
                                ClearNativeTextIfSupported(leadEnt, "DownText");
                            }
                            var lg = Gr(leadEnt);
                            if (lg.Length >= 1) leadEnt.TransformBy(Matrix3d.Displacement(elbow - lg[0]));
                            if (Gr(leadEnt).Length >= 3) Grip(leadEnt, 2, tip);
                            if (noteTxt != "砖砌踏步，三等分高" && shelfEnd.DistanceTo(elbow) > 100.0 && Gr(leadEnt).Length >= 2)
                            {
                                Grip(leadEnt, 1, shelfEnd);
                                if (Gr(leadEnt).Length >= 3) Grip(leadEnt, 2, tip);
                            }
                        }
                    }
                    continue;
                }
                if (arr.kind == "slope" && arr.start != null && arr.end != null && seeds.ContainsKey("STEP:EA55B"))
                {
                    var p0 = Pt(arr.start);
                    var p1 = Pt(arr.end);
                    var slopeEnt = (Entity)Ent(tx, seeds["STEP:EA55B"], false).Clone();
                    ms.AppendEntity(slopeEnt);
                    tx.AddNewlyCreatedDBObject(slopeEnt, true);
                    slopeEnt.Layer = layer;
                    slopeEnt.ColorIndex = 256;
                    if (!string.IsNullOrWhiteSpace(arr.value)) TrySetNativeText(slopeEnt, "Text", arr.value.Trim());
                    var sg = Gr(slopeEnt);
                    if (sg.Length >= 1) slopeEnt.TransformBy(Matrix3d.Displacement(p0 - sg[0]));
                    if (Gr(slopeEnt).Length >= 2) Grip(slopeEnt, 1, p1);
                    continue;
                }
                if (arr.start != null && arr.end != null)
                {
                    var p0 = Pt(arr.start);
                    var p1 = Pt(arr.end);
                    var shaft = new Polyline();
                    shaft.SetDatabaseDefaults(db);
                    shaft.Layer = layer;
                    shaft.ColorIndex = 256;
                    shaft.AddVertexAt(0, new Point2d(p0.X, p0.Y), 0, 0, 0);
                    shaft.AddVertexAt(1, new Point2d(p1.X, p1.Y), 0, 0, 0);
                    ms.AppendEntity(shaft);
                    tx.AddNewlyCreatedDBObject(shaft, true);

                    var dir = (p1 - p0);
                    if (dir.Length > 1e-3)
                    {
                        var u = dir.GetNormal();
                        var n = new Vector3d(-u.Y, u.X, 0);
                        double headLen = (arr.kind == "step") ? 160.0 : 180.0;
                        double headHalfW = (arr.kind == "step") ? 55.0 : 70.0;
                        var tipBase = p1 - u * headLen;
                        var h1 = tipBase + n * headHalfW;
                        var h2 = tipBase - n * headHalfW;
                        if (arr.kind == "step")
                        {
                            var headSolid = new Solid(p1, h1, h2, h2);
                            headSolid.SetDatabaseDefaults(db);
                            headSolid.Layer = layer;
                            headSolid.ColorIndex = 256;
                            ms.AppendEntity(headSolid);
                            tx.AddNewlyCreatedDBObject(headSolid, true);
                        }
                        else
                        {
                            var head = new Polyline();
                            head.SetDatabaseDefaults(db);
                            head.Layer = layer;
                            head.ColorIndex = 256;
                            head.AddVertexAt(0, new Point2d(h1.X, h1.Y), 0, 0, 0);
                            head.AddVertexAt(1, new Point2d(p1.X, p1.Y), 0, 0, 0);
                            head.AddVertexAt(2, new Point2d(h2.X, h2.Y), 0, 0, 0);
                            ms.AppendEntity(head);
                            tx.AddNewlyCreatedDBObject(head, true);
                        }
                        if (arr.kind == "step")
                        {
                            string tailLbl = !string.IsNullOrWhiteSpace(arr.arrowLabel) ? arr.arrowLabel : "上";
                            var tailPos = p0 - u * 180.0;
                            var upTxt = new DBText();
                            upTxt.SetDatabaseDefaults(db);
                            upTxt.Layer = layer;
                            upTxt.ColorIndex = 256;
                            upTxt.TextStyleId = styleId;
                            upTxt.Height = arr.textHeight > 0 ? arr.textHeight : 250.0;
                            upTxt.WidthFactor = 0.7;
                            upTxt.TextString = tailLbl;
                            upTxt.HorizontalMode = TextHorizontalMode.TextCenter;
                            upTxt.VerticalMode = TextVerticalMode.TextVerticalMid;
                            upTxt.Position = tailPos;
                            upTxt.AlignmentPoint = tailPos;
                            ms.AppendEntity(upTxt);
                            tx.AddNewlyCreatedDBObject(upTxt, true);
                            upTxt.AdjustAlignment(db);
                        }
                    }
                    if (arr.kind == "step")
                    {
                        if (!string.IsNullOrWhiteSpace(arr.value) && arr.value.Trim() != "上")
                        {
                            double hTxt = arr.textHeight > 0 ? arr.textHeight : 250.0;
                            double[] lblPt = arr.labelAt ?? arr.end;
                            if (arr.noteLeader != null && arr.noteLeader.Length >= 2)
                            {
                                DrawDepthLeaderAndText(db, tx, ms, styleId, layer, arr.noteLeader, arr.value, lblPt, hTxt);
                            }
                            else
                            {
                                // Auto-draw template-style L-shaped green leader + horizontal underline shelf under text
                                double shelfW = Math.Max(1400.0, arr.value.Length * hTxt * 0.75);
                                var lp = Pt(lblPt);
                                double shelfY = lp.Y - 45.0;
                                double[][] autoLead = new[]
                                {
                                    new[] { lp.X + 40.0, p1.Y },
                                    new[] { lp.X + 40.0, shelfY },
                                    new[] { lp.X + shelfW, shelfY }
                                };
                                DrawDepthLeaderAndText(db, tx, ms, styleId, layer, autoLead, arr.value, new[] { lp.X + 70.0, lp.Y }, hTxt);
                            }
                        }
                    }
                    else
                    {
                        DrawDepthLeaderAndText(db, tx, ms, styleId, layer, null, arr.value, arr.labelAt ?? arr.end, arr.textHeight);
                    }
                }
            }

            foreach (var pipe in j.rainwaterPipes ?? new DepthRainwaterPipeSpec[0])
            {
                string layer = string.IsNullOrEmpty(pipe.layer) ? "A-雨水立管" : pipe.layer;
                if (!string.IsNullOrEmpty(pipe.donor) && seeds.ContainsKey(pipe.donor))
                {
                    var ent = (Entity)Ent(tx, seeds[pipe.donor], false).Clone();
                    ms.AppendEntity(ent);
                    tx.AddNewlyCreatedDBObject(ent, true);
                    ent.Layer = layer;
                    ent.ColorIndex = 256;
                    if (!string.IsNullOrEmpty(pipe.tag))
                    {
                        SetFirstSupportedNativeText(ent, new[] { "UpText", "Text" }, pipe.tag);
                        ClearNativeTextIfSupported(ent, "DownText");
                    }
                    PositionDepthCallout(ent, new DepthHoleSpec { point = pipe.point, leader = pipe.leader, labelAt = pipe.labelAt }, mirrorQueue);
                    if (ent.GetRXClass().Name == "TDbSymbComposing" && pipe.point != null && pipe.point.Length >= 2 && pipe.radiusMM > 0)
                    {
                        var circ = new Circle(Pt(pipe.point), Vector3d.ZAxis, pipe.radiusMM);
                        circ.SetDatabaseDefaults(db);
                        circ.Layer = layer;
                        circ.ColorIndex = 256;
                        ms.AppendEntity(circ);
                        tx.AddNewlyCreatedDBObject(circ, true);
                    }
                    continue;
                }
                if (pipe.point != null && pipe.point.Length >= 2)
                {
                    var circ = new Circle(Pt(pipe.point), Vector3d.ZAxis, pipe.radiusMM > 0 ? pipe.radiusMM : 55.0);
                    circ.SetDatabaseDefaults(db);
                    circ.Layer = layer;
                    circ.ColorIndex = 256;
                    ms.AppendEntity(circ);
                    tx.AddNewlyCreatedDBObject(circ, true);
                    DrawDepthLeaderAndText(db, tx, ms, styleId, layer, pipe.leader, pipe.tag, pipe.labelAt, pipe.textHeight);
                }
            }

            if (ownSeeds)
            {
                foreach (var seedId in seeds.Values)
                {
                    if (!seedId.IsErased) Ent(tx, seedId, true).Erase();
                }
            }
            tx.Commit();
        }
        if (mirrorQueue.Count > 0)
        {
            var activeDoc = Autodesk.AutoCAD.ApplicationServices.Core.Application.DocumentManager.MdiActiveDocument;
            if (activeDoc != null)
            {
                var oldMirr = Autodesk.AutoCAD.ApplicationServices.Core.Application.GetSystemVariable("MIRRTEXT");
                var oldSnap = Autodesk.AutoCAD.ApplicationServices.Core.Application.GetSystemVariable("OSMODE");
                var oldOrtho = Autodesk.AutoCAD.ApplicationServices.Core.Application.GetSystemVariable("ORTHOMODE");
                var oldPick = Autodesk.AutoCAD.ApplicationServices.Core.Application.GetSystemVariable("PICKSTYLE");
                try
                {
                    Autodesk.AutoCAD.ApplicationServices.Core.Application.SetSystemVariable("MIRRTEXT", 0);
                    Autodesk.AutoCAD.ApplicationServices.Core.Application.SetSystemVariable("OSMODE", 0);
                    Autodesk.AutoCAD.ApplicationServices.Core.Application.SetSystemVariable("ORTHOMODE", 0);
                    Autodesk.AutoCAD.ApplicationServices.Core.Application.SetSystemVariable("PICKSTYLE", 0);
                    foreach (var item in mirrorQueue)
                    {
                        var cid = item.Item1;
                        var p0 = item.Item2;
                        var elbow = item.Item3;
                        var before = Whole(db);
                        using (var sel = Autodesk.AutoCAD.EditorInput.SelectionSet.FromObjectIds(new[] { cid }))
                        {
                            activeDoc.Editor.Command("_.MIRROR", sel, "", p0, new Point3d(p0.X, p0.Y + 1000.0, 0), "_Y");
                        }
                        var added = Whole(db).Except(before).ToArray();
                        var targetId = added.Length == 1 ? added[0] : (!cid.IsErased ? cid : ObjectId.Null);
                        if (!targetId.IsNull)
                        {
                            using (var mtx = db.TransactionManager.StartTransaction())
                            {
                                var me = Ent(mtx, targetId, true);
                                var mg = Gr(me);
                                if (mg.Length >= 1 && mg[0].DistanceTo(p0) > 1.0)
                                    me.TransformBy(Matrix3d.Displacement(p0 - mg[0]));
                                if (Gr(me).Length >= 2)
                                    Grip(me, 1, elbow);
                                mtx.Commit();
                            }
                        }
                    }
                }
                finally
                {
                    Autodesk.AutoCAD.ApplicationServices.Core.Application.SetSystemVariable("MIRRTEXT", oldMirr);
                    Autodesk.AutoCAD.ApplicationServices.Core.Application.SetSystemVariable("OSMODE", oldSnap);
                    Autodesk.AutoCAD.ApplicationServices.Core.Application.SetSystemVariable("ORTHOMODE", oldOrtho);
                    Autodesk.AutoCAD.ApplicationServices.Core.Application.SetSystemVariable("PICKSTYLE", oldPick);
                }
            }
        }
    }

    static string NormalizeSuperscriptM2(string line)
    {
        if (string.IsNullOrEmpty(line)) return "";
        string s = line.Replace("m^U2^U", "㎡");
        return System.Text.RegularExpressions.Regex.Replace(s, @"(?<=[0-9\s])m2(?![0-9A-Za-z])", "㎡");
    }

    static BlockReference ApplyDepthPaperTitleblock(Database db, Transaction tx, BlockTableRecord paper, DepthPaperSheetSpec spec, int index, Dictionary<string, ObjectId> titleblockCache)
    {
        if (string.IsNullOrWhiteSpace(spec.titleblockDwg)) return null;
        var full = Path.IsPathRooted(spec.titleblockDwg) ? spec.titleblockDwg : Path.Combine(Folder(), spec.titleblockDwg);
        if (!File.Exists(full)) return null;
        string cacheKey = Path.GetFullPath(full);

        if (spec.replaceDefaultBorder)
        {
            foreach (ObjectId oid in paper.Cast<ObjectId>().ToArray())
            {
                var e = tx.GetObject(oid, OpenMode.ForRead) as Entity;
                if (e == null || e is Viewport) continue;
                if (e.Layer == "0" && (e is Line || e is Polyline || e is DBText))
                {
                    e.UpgradeOpen();
                    e.Erase();
                }
            }
        }

        var bt = (BlockTable)tx.GetObject(db.BlockTableId, OpenMode.ForWrite);
        ObjectId baseDefId;
        if (!titleblockCache.TryGetValue(cacheKey, out baseDefId))
        {
            var srcDefName = "PLAN_TITLEBLOCK_SRC_" + titleblockCache.Count;
            if (!bt.Has(srcDefName))
            {
                var srcBtr = new BlockTableRecord { Name = srcDefName };
                bt.Add(srcBtr);
                tx.AddNewlyCreatedDBObject(srcBtr, true);
                using (var src = new Database(false, true))
                {
                    src.ReadDwgFile(full, FileOpenMode.OpenForReadAndAllShare, true, "");
                    src.CloseInput(true);
                    using (var st = src.TransactionManager.StartTransaction())
                    {
                        var sm = (BlockTableRecord)st.GetObject(Model(src), OpenMode.ForRead);
                        var ids = new ObjectIdCollection(sm.Cast<ObjectId>().ToArray());
                        if (ids.Count > 0)
                            using (var map = new IdMapping())
                                src.WblockCloneObjects(ids, srcBtr.ObjectId, map, DuplicateRecordCloning.MangleName, false);
                        st.Commit();
                    }
                }
            }
            baseDefId = bt[srcDefName];
            titleblockCache[cacheKey] = baseDefId;
        }

        var attrs = new Dictionary<string, string>(spec.titleblockAttributes ?? new Dictionary<string, string>(), StringComparer.OrdinalIgnoreCase);
        if (!string.IsNullOrEmpty(spec.drawingTitle) && !attrs.ContainsKey("图纸名称"))
            attrs["图纸名称"] = spec.drawingTitle;

        ObjectId insertDefId = baseDefId;
        if (attrs.Count > 0 || spec.pendingProjectCodeCell != null)
        {
            var btrName = "PLAN_TITLEBLOCK_" + index;
            if (!bt.Has(btrName))
            {
                var btr = new BlockTableRecord { Name = btrName };
                bt.Add(btr);
                tx.AddNewlyCreatedDBObject(btr, true);
                var baseDef = (BlockTableRecord)tx.GetObject(baseDefId, OpenMode.ForRead);
                var pieces = new ObjectIdCollection(baseDef.Cast<ObjectId>().ToArray());
                if (pieces.Count > 0)
                    using (var map = new IdMapping())
                        db.DeepCloneObjects(pieces, btr.ObjectId, map, false);
            }
            insertDefId = bt[btrName];
            var sheetDef = (BlockTableRecord)tx.GetObject(insertDefId, OpenMode.ForRead);
            foreach (ObjectId oid in sheetDef)
            {
                var e = tx.GetObject(oid, OpenMode.ForRead) as Entity;
                var txt = e as DBText;
                if (txt != null && attrs.ContainsKey(txt.TextString.Trim()))
                {
                    txt.UpgradeOpen();
                    txt.TextString = attrs[txt.TextString.Trim()];
                }
            }
        }

        var br = new BlockReference(Point3d.Origin, insertDefId);
        br.SetDatabaseDefaults(db);
        br.Layer = "PUB_TITLE";
        paper.AppendEntity(br);
        tx.AddNewlyCreatedDBObject(br, true);
        return br;
    }

    static BlockReference ApplyDepthBottomStrip(Database db, Transaction tx, BlockTableRecord paper, ObjectId styleId, DepthPaperSheetSpec spec, int index, Dictionary<string, ObjectId> stripSeeds)
    {
        var bt = (BlockTable)tx.GetObject(db.BlockTableId, OpenMode.ForWrite);
        string btrName = "PLAN_DEPTH_STRIP_" + index;
        double left = (spec.bottomStripBox != null && spec.bottomStripBox.Length >= 1) ? spec.bottomStripBox[0] : 18.0;
        double bottom = (spec.bottomStripBox != null && spec.bottomStripBox.Length >= 2) ? spec.bottomStripBox[1] : 7.6;
        double right = (spec.bottomStripBox != null && spec.bottomStripBox.Length >= 3) ? spec.bottomStripBox[2] : 523.5;
        double top = (spec.bottomStripBox != null && spec.bottomStripBox.Length >= 4) ? spec.bottomStripBox[3] : 0.0;

        if (!string.IsNullOrEmpty(spec.bottomStripDonor) && stripSeeds.ContainsKey(spec.bottomStripDonor))
        {
            var donorEnt = Ent(tx, stripSeeds[spec.bottomStripDonor], false) as BlockReference;
            if (donorEnt != null)
            {
                var donorDef = (BlockTableRecord)tx.GetObject(donorEnt.BlockTableRecord, OpenMode.ForRead);
                var stripDef = new BlockTableRecord { Name = btrName, Origin = donorDef.Origin };
                bt.Add(stripDef);
                tx.AddNewlyCreatedDBObject(stripDef, true);
                var pieces = donorDef.Cast<ObjectId>().ToArray();
                using (var map = new IdMapping())
                {
                    if (pieces.Length > 0)
                        db.DeepCloneObjects(new ObjectIdCollection(pieces), stripDef.ObjectId, map, false);
                }
                var reps = spec.bottomStripReplacements ?? new Dictionary<string, string>();
                foreach (ObjectId oid in stripDef)
                {
                    var e = tx.GetObject(oid, OpenMode.ForRead) as Entity;
                    if (e == null) continue;
                    var t=e as DBText;
                    var mt=e as MText;
                    string current=null;
                    if(t!=null) current=t.TextString;
                    else if(mt!=null)current=mt.Contents;
                    else if(e.GetRXClass().Name=="TDbText")
                        PlanTextProperties.TryGetString(e.AcadObject,"Text",out current);
                    var updated=StripField(current,e,reps);
                    if(current==updated) continue;
                    e.UpgradeOpen();
                    if(mt!=null)mt.Contents=updated;
                    else TrySetNativeText(e,"Text",updated);
                }
                var stripRef = new BlockReference(Point3d.Origin, stripDef.ObjectId);
                stripRef.SetDatabaseDefaults(db);
                stripRef.Layer = "A-表格";
                paper.AppendEntity(stripRef);
                tx.AddNewlyCreatedDBObject(stripRef, true);
                var ex = stripRef.GeometricExtents;
                double srcW = Math.Max(1.0, ex.MaxPoint.X - ex.MinPoint.X);
                double srcH = Math.Max(1.0, ex.MaxPoint.Y - ex.MinPoint.Y);
                double targetW = Math.Max(1.0, right - left);
                double scale;
                if (top > bottom)
                {
                    double targetH = top - bottom;
                    if (srcW > srcH * 2.0)
                    {
                        scale = targetH / srcH;
                        double scaledW = srcW * scale;
                        if (targetW > scaledW + 1.0)
                        {
                            double extraSrcX = (targetW - scaledW) / scale;
                            double maxX = ex.MaxPoint.X;
                            double tol = 120.0;
                            foreach (ObjectId oid in stripDef)
                            {
                                var ent = tx.GetObject(oid, OpenMode.ForRead) as Entity;
                                if (ent == null) continue;
                                var ln = ent as Line;
                                if (ln != null)
                                {
                                    bool sHit = Math.Abs(ln.StartPoint.X - maxX) <= tol;
                                    bool eHit = Math.Abs(ln.EndPoint.X - maxX) <= tol;
                                    if (sHit || eHit)
                                    {
                                        ln.UpgradeOpen();
                                        if (sHit) ln.StartPoint = new Point3d(ln.StartPoint.X + extraSrcX, ln.StartPoint.Y, ln.StartPoint.Z);
                                        if (eHit) ln.EndPoint = new Point3d(ln.EndPoint.X + extraSrcX, ln.EndPoint.Y, ln.EndPoint.Z);
                                    }
                                    continue;
                                }
                                var pl = ent as Polyline;
                                if (pl != null)
                                {
                                    bool anyHit = false;
                                    for (int vi = 0; vi < pl.NumberOfVertices; vi++)
                                        if (Math.Abs(pl.GetPoint2dAt(vi).X - maxX) <= tol) { anyHit = true; break; }
                                    if (anyHit)
                                    {
                                        pl.UpgradeOpen();
                                        for (int vi = 0; vi < pl.NumberOfVertices; vi++)
                                        {
                                            var pt = pl.GetPoint2dAt(vi);
                                            if (Math.Abs(pt.X - maxX) <= tol)
                                                pl.SetPointAt(vi, new Point2d(pt.X + extraSrcX, pt.Y));
                                        }
                                    }
                                    continue;
                                }
                                string txtVal = null;
                                var dt = ent as DBText;
                                var mt = ent as MText;
                                if (dt != null) txtVal = dt.TextString;
                                else if (mt != null) txtVal = mt.Text;
                                else if (ent.GetRXClass().Name == "TDbText") PlanTextProperties.TryGetString(ent.AcadObject, "Text", out txtVal);
                                if (txtVal != null && txtVal.Trim() == "图纸说明")
                                {
                                    ent.UpgradeOpen();
                                    ent.TransformBy(Matrix3d.Displacement(new Vector3d(extraSrcX * 0.5, 0, 0)));
                                }
                            }
                            stripRef.RecordGraphicsModified(true);
                            ex = stripRef.GeometricExtents;
                            srcW = Math.Max(1.0, ex.MaxPoint.X - ex.MinPoint.X);
                        }
                        if (srcW * scale > targetW + 0.5)
                            scale = Math.Min(targetW / srcW, targetH / srcH);
                    }
                    else
                    {
                        scale = Math.Min(targetW / srcW, targetH / srcH);
                    }
                }
                else if (srcH > srcW * 2.0)
                {
                    scale = Math.Min(targetW / srcW, 404.4 / srcH);
                }
                else
                {
                    scale = targetW / srcW;
                }
                if (!string.IsNullOrEmpty(spec.bottomStripExtraNote))
                {
                    Entity anchorEnt = null;
                    double anchorY = double.MaxValue;
                    foreach (ObjectId oid in stripDef)
                    {
                        var ent = tx.GetObject(oid, OpenMode.ForRead) as Entity;
                        if (ent == null) continue;
                        string tv = null;
                        var dt = ent as DBText;
                        var mt = ent as MText;
                        if (dt != null) tv = dt.TextString;
                        else if (mt != null) tv = mt.Text;
                        else if (ent.GetRXClass().Name == "TDbText") PlanTextProperties.TryGetString(ent.AcadObject, "Text", out tv);
                        if (!string.IsNullOrEmpty(tv) && (tv.Contains("卫生间结构降板") || tv.Contains("家具及厨卫")))
                        {
                            double cy = ent.GeometricExtents.MinPoint.Y;
                            if (cy < anchorY) { anchorY = cy; anchorEnt = ent; }
                        }
                    }
                    if (anchorEnt != null)
                    {
                        var clone = anchorEnt.Clone() as Entity;
                        if (clone != null)
                        {
                            stripDef.UpgradeOpen();
                            stripDef.AppendEntity(clone);
                            tx.AddNewlyCreatedDBObject(clone, true);
                            clone.TransformBy(Matrix3d.Displacement(new Vector3d(0, -480.0, 0)));
                            var cdt = clone as DBText;
                            var cmt = clone as MText;
                            if (cdt != null) cdt.TextString = spec.bottomStripExtraNote;
                            else if (cmt != null) cmt.Contents = spec.bottomStripExtraNote;
                            else if (clone.GetRXClass().Name == "TDbText") TrySetNativeText(clone, "Text", spec.bottomStripExtraNote);
                            stripRef.RecordGraphicsModified(true);
                            ex = stripRef.GeometricExtents;
                        }
                    }
                }
                stripRef.TransformBy(Matrix3d.Scaling(scale, ex.MinPoint));
                ex = stripRef.GeometricExtents;
                stripRef.TransformBy(Matrix3d.Displacement(new Point3d(left, bottom, 0) - ex.MinPoint));
                return stripRef;
            }
        }

        if (spec.bottomStripTable == null) return null;
        var tbl = spec.bottomStripTable;
        var def = new BlockTableRecord { Name = btrName };
        bt.Add(def);
        tx.AddNewlyCreatedDBObject(def, true);
        double w = Math.Max(200.0, right - left);
        double h = 48.0;
        double c1 = w * 0.36;
        double c2 = w * 0.64;

        Action<double, double, double, double> gridLine = (x1, y1, x2, y2) =>
        {
            var ln = new Line(new Point3d(x1, y1, 0), new Point3d(x2, y2, 0));
            ln.SetDatabaseDefaults(db);
            ln.Layer = "A-表格";
            ln.ColorIndex = 256;
            def.AppendEntity(ln);
            tx.AddNewlyCreatedDBObject(ln, true);
        };
        Action<string, double, double, double> cellTxt = (txt, x, y, th) =>
        {
            if (string.IsNullOrWhiteSpace(txt)) return;
            var t = new DBText();
            t.SetDatabaseDefaults(db);
            t.Layer = "PUB_TEXT";
            t.ColorIndex = 256;
            t.TextStyleId = styleId;
            t.Height = th;
            t.WidthFactor = 0.7;
            t.TextString = txt;
            t.Position = new Point3d(x, y, 0);
            def.AppendEntity(t);
            tx.AddNewlyCreatedDBObject(t, true);
        };

        gridLine(0, 0, w, 0);
        gridLine(w, 0, w, h);
        gridLine(w, h, 0, h);
        gridLine(0, h, 0, 0);
        gridLine(0, h - 7, w, h - 7);
        gridLine(c1, 0, c1, h);
        gridLine(c2, 0, c2, h);

        cellTxt("平面图例", 4, h - 5.2, 3.2);
        cellTxt("房间楼面标高表", c1 + 4, h - 5.2, 3.2);
        cellTxt("图纸说明", c2 + 4, h - 5.2, 3.2);

        double ry = h - 12.0;
        foreach (var item in tbl.legendItems ?? new DepthLegendRow[0])
        {
            cellTxt((item.code ?? "") + " " + (item.label ?? ""), 4, ry, 2.5);
            ry -= 4.5;
        }
        ry = h - 12.0;
        foreach (var row in tbl.elevationRows ?? new DepthElevationRow[0])
        {
            cellTxt((row.room ?? "") + "  " + (row.elevation ?? ""), c1 + 4, ry, 2.5);
            ry -= 4.5;
        }
        ry = h - 12.0;
        foreach (var note in tbl.notes ?? new string[0])
        {
            cellTxt(note, c2 + 4, ry, 2.5);
            ry -= 4.5;
        }

        var ins = new BlockReference(new Point3d(left, bottom, 0), def.ObjectId);
        ins.SetDatabaseDefaults(db);
        ins.Layer = "A-表格";
        paper.AppendEntity(ins);
        tx.AddNewlyCreatedDBObject(ins, true);
        return ins;
    }

    static void TitleHeights(Entity entity, string title, string scale, List<double> titles, List<double> scales, int depth)
    {
        if (depth > 8 || !entity.Visible) return;
        var text = entity as DBText;
        var multi = entity as MText;
        if (text != null || multi != null) {
            var word = text != null ? text.TextString : multi.Text;
            double height = text != null ? text.Height : multi.TextHeight;
            if (word == title) titles.Add(height);
            if (word == scale) scales.Add(height);
            return;
        }
        if (entity is Curve || entity is Solid || entity is Face || entity is Hatch) return;
        using (var children = new DBObjectCollection()) {
            entity.Explode(children);
            foreach (DBObject obj in children) using (obj) {
                var child = obj as Entity;
                if (child != null) TitleHeights(child, title, scale, titles, scales, depth + 1);
            }
        }
    }

    static double[] ReadSheetTitleHeights(Entity titleEntity, string title, string scale)
    {
        var titles = new List<double>();
        var scales = new List<double>();
        TitleHeights(titleEntity, title, scale, titles, scales, 0);
        if (titles.Count != 1 || scales.Count != 1 || titles[0] <= 0 || scales[0] <= 0)
            throw new InvalidDataException("Cannot measure two distinct native title text leaves");
        return new[] { titles[0], scales[0] };
    }

    static Entity CopySheetTitle(Database db, Transaction tx, BlockTableRecord paper, string handle,
                                string title, string scale, Point3d anchor, double units)
    {
        var seed = Ent(tx, Id(db, handle), false);
        if (seed.OwnerId != Model(db) || seed.GetRXClass().Name != "TDbDrawingName" ||
            Double.IsNaN(units) || Double.IsInfinity(units) || units <= 0)
            throw new InvalidDataException("Invalid native sheet title source or plotted units: " + handle);
        EnsureSongStyle(db,tx);
        var copy = (Entity)seed.Clone();
        paper.AppendEntity(copy);
        tx.AddNewlyCreatedDBObject(copy, true);
        ConfigureTitle(copy,title,scale,1,anchor);
        return copy;
    }

    static void ApplyConstructionDepthPaper(Document doc, Job j, Dictionary<string, ObjectId> sharedSeeds = null)
    {
        if (j.depthPaperSheets == null || j.depthPaperSheets.Length == 0) return;
        var db = doc.Database;
        var lm = LayoutManager.Current;
        bool ownSeeds = (sharedSeeds == null);
        var stripSeeds = sharedSeeds ?? LoadTemplateSeeds(
            db,
            j.constructionTemplateDwg,
            j.depthPaperSheets.Select(s => s.bottomStripDonor)
        );
        var titleblockCache = new Dictionary<string, ObjectId>(StringComparer.OrdinalIgnoreCase);

        using (var tx = db.TransactionManager.StartTransaction())
        {
            EnsureDepthLayer(tx, db, "A-表格", 50);
            EnsureDepthLayer(tx, db, "PUB_TEXT", 7);
            EnsureDepthLayer(tx, db, "PUB_TITLE", 7);
            EnsureDepthLayer(tx, db, "DIM_SYMB", 7);
            var styles = (TextStyleTable)tx.GetObject(db.TextStyleTableId, OpenMode.ForRead);
            var hzStyle = styles.Has("FY_HZ") ? styles["FY_HZ"] : db.Textstyle;
            var heiStyle = EnsureSimHeiStyle(tx, db);
            var dict = (DBDictionary)tx.GetObject(db.LayoutDictionaryId, OpenMode.ForRead);

            // Isolate duplicate model-space sheet furniture only. Never freeze a source layer.
            string mirrorLayer = null;
            if (j.panels != null && j.panels.Any(p => p.separateMirrors))
            {
                var table = (LayerTable)tx.GetObject(db.LayerTableId, OpenMode.ForRead);
                mirrorLayer = "A-图框布局副本";
                for (int k = 1; table.Has(mirrorLayer); k++) mirrorLayer = "A-图框布局副本-" + k;
                EnsureDepthLayer(tx, db, mirrorLayer, 7);
            }
            for (int idx = 0; idx < j.depthPaperSheets.Length; idx++)
            {
                var s = j.depthPaperSheets[idx];
                if (string.IsNullOrWhiteSpace(s.layout)) continue;
                ObjectId layoutId = lm.GetLayoutId(s.layout);
                if (layoutId.IsNull)
                {
                    layoutId = lm.CreateLayout(s.layout);
                    dict = (DBDictionary)tx.GetObject(db.LayoutDictionaryId, OpenMode.ForRead);
                }
                var layout = (Layout)tx.GetObject(layoutId, OpenMode.ForWrite);
                if (!string.IsNullOrWhiteSpace(s.paperSize))
                {
                    string psUpper = s.paperSize.ToUpperInvariant();
                    string sizeToken = psUpper == "A2" ? "full_bleed_A2" : psUpper == "A1" ? "full_bleed_A1" : "full_bleed_A3";
                    string dimToken = psUpper == "A2" ? "594.00_x_420.00" : psUpper == "A1" ? "841.00_x_594.00" : "420.00_x_297.00";
                    try
                    {
                        var val = PlotSettingsValidator.Current;
                        val.SetPlotConfigurationName(layout, "FY-XS-2026.9-PDF.pc3", null);
                        val.RefreshLists(layout);
                        var media = val.GetCanonicalMediaNameList(layout).Cast<string>().FirstOrDefault(
                            m => m.IndexOf(sizeToken, StringComparison.OrdinalIgnoreCase) >= 0 && m.Contains(dimToken));
                        if (string.IsNullOrEmpty(media))
                            throw new InvalidDataException("PLOT_MEDIA_MISSING: 未找到匹配的图幅 " + sizeToken + " (" + dimToken + ")");
                        val.SetCanonicalMediaName(layout, media);
                        val.SetPlotPaperUnits(layout, PlotPaperUnit.Millimeters);
                        val.SetPlotRotation(layout, PlotRotation.Degrees000);
                        val.SetPlotType(layout, Autodesk.AutoCAD.DatabaseServices.PlotType.Layout);
                        val.SetUseStandardScale(layout, true);
                        val.SetStdScaleType(layout, StdScaleType.StdScale1To1);
                        string ctbName = psUpper == "A1" ? "FY-XS-2026.9-A1.ctb" : "FY-XS-2026.9-A3 A4.ctb";
                        if (!db.PlotStyleMode)
                            throw new InvalidDataException("PSTYLEMODE_MISMATCH: 图纸当前为 STB 模式(PSTYLEMODE=0)，与 CTB 样式表不匹配，禁止自动 CONVERTPSTYLES");
                        bool hasCtb = val.GetPlotStyleSheetList().Cast<string>().Any(sheetName => string.Equals(sheetName, ctbName, StringComparison.OrdinalIgnoreCase));
                        if (!hasCtb)
                            throw new InvalidDataException("PLOT_STYLESHEET_MISSING: 未找到打印样式表 " + ctbName);
                        val.SetCurrentStyleSheet(layout, ctbName);
                        layout.PlotPlotStyles = true;
                        layout.PrintLineweights = true;
                    }
                    catch (System.Exception ex)
                    {
                        throw new InvalidDataException("Layout plot configuration failed for " + layout.LayoutName + " (" + s.paperSize + "): " + ex.Message, ex);
                    }
                }

                var paper = (BlockTableRecord)tx.GetObject(layout.BlockTableRecordId, OpenMode.ForWrite);
                var tbPaperRef = ApplyDepthPaperTitleblock(db, tx, paper, s, idx, titleblockCache);
                var stripPaperRef = ApplyDepthBottomStrip(db, tx, paper, hzStyle, s, idx, stripSeeds);
                bool doMirror = (s.mirrorToModelSpace && s.modelOrigin != null && s.modelOrigin.Length >= 2);
                BlockTableRecord ms = doMirror ? (BlockTableRecord)tx.GetObject(Model(db), OpenMode.ForWrite) : null;
                Point3d originPt = doMirror ? Pt(s.modelOrigin) : Point3d.Origin;
                bool isolated = mirrorLayer != null && j.panels.Any(p => p.separateMirrors && p.name == layout.LayoutName);
                if (isolated)
                {
                    var table = (LayerTable)tx.GetObject(db.LayerTableId, OpenMode.ForRead);
                    foreach (ObjectId id in paper)
                    {
                        var vp = tx.GetObject(id, OpenMode.ForRead) as Viewport;
                        if (vp == null || vp.Number == 1) continue;
                        vp.UpgradeOpen();
                        vp.FreezeLayersInViewport(new ObjectIdCollection(new[]{table[mirrorLayer]}).GetEnumerator());
                    }
                }
                Action<Entity> mirrorEntity = (ent) =>
                {
                    if (!doMirror || ent == null) return;
                    var cp = (Entity)ent.Clone();
                    cp.TransformBy(Matrix3d.Scaling(100.0, Point3d.Origin));
                    cp.TransformBy(Matrix3d.Displacement(originPt - Point3d.Origin));
                    if (isolated) cp.Layer = mirrorLayer;
                    ms.AppendEntity(cp);
                    tx.AddNewlyCreatedDBObject(cp, true);
                };
                if (s.pendingProjectCodeCell == null) mirrorEntity(tbPaperRef);
                mirrorEntity(stripPaperRef);

                if (!string.IsNullOrWhiteSpace(s.drawingTitle) && s.areaSourceHandle != null)
                {
                    WriteTitleGroup(db,tx,paper,s);
                }
                else if (!string.IsNullOrWhiteSpace(s.drawingTitle))
                {
                    double txX = (s.titleAt != null && s.titleAt.Length >= 1) ? s.titleAt[0] : 395.0;
                    double txY = (s.titleAt != null && s.titleAt.Length >= 2) ? s.titleAt[1] : 101.0;
                    if (!String.IsNullOrWhiteSpace(s.titleSourceHandle))
                    {
                        mirrorEntity(CopySheetTitle(db, tx, paper, s.titleSourceHandle, s.drawingTitle,
                            s.drawingScale, new Point3d(txX, txY, 0), s.titleModelUnitsPerPaperMM));
                    }
                    else
                    {
                        var titleEnt = new DBText();
                        titleEnt.SetDatabaseDefaults(db);
                        titleEnt.Layer = "PUB_TEXT";
                        titleEnt.TextStyleId = hzStyle;
                        titleEnt.Height = 5.0;
                        titleEnt.WidthFactor = 0.7;
                        titleEnt.TextString = s.drawingTitle;
                        titleEnt.Position = new Point3d(txX, txY, 0);
                        paper.AppendEntity(titleEnt);
                        tx.AddNewlyCreatedDBObject(titleEnt, true);
                        mirrorEntity(titleEnt);

                        var ext = titleEnt.GeometricExtents;
                        var ul = new Line(new Point3d(ext.MinPoint.X, ext.MinPoint.Y - 1.2, 0), new Point3d(ext.MaxPoint.X + 12.0, ext.MinPoint.Y - 1.2, 0));
                        ul.Layer = "PUB_TEXT";
                        paper.AppendEntity(ul);
                        tx.AddNewlyCreatedDBObject(ul, true);
                        mirrorEntity(ul);

                        if (!string.IsNullOrWhiteSpace(s.drawingScale))
                        {
                            var scEnt = new DBText();
                            scEnt.SetDatabaseDefaults(db);
                            scEnt.Layer = "PUB_TEXT";
                            scEnt.TextStyleId = hzStyle;
                            scEnt.Height = 3.5;
                            scEnt.WidthFactor = 0.7;
                            scEnt.TextString = s.drawingScale;
                            scEnt.Position = new Point3d(ext.MaxPoint.X + 2.0, txY, 0);
                            paper.AppendEntity(scEnt);
                            tx.AddNewlyCreatedDBObject(scEnt, true);
                            mirrorEntity(scEnt);
                        }
                    }

                    double areaY = txY - 6.4;
                    foreach (var line in s.areaLines ?? new string[0])
                    {
                        string clean = NormalizeSuperscriptM2(line);
                        if (string.IsNullOrWhiteSpace(clean)) continue;
                        var ar = new DBText();
                        ar.SetDatabaseDefaults(db);
                        ar.Layer = "PUB_TEXT";
                        ar.TextStyleId = heiStyle;
                        ar.Height = 3.5;
                        ar.WidthFactor = 0.7;
                        ar.TextString = clean;
                        ar.Position = new Point3d(txX - 0.3, areaY, 0);
                        paper.AppendEntity(ar);
                        tx.AddNewlyCreatedDBObject(ar, true);
                        mirrorEntity(ar);
                        areaY -= 6.0;
                    }
                }
                if (s.pendingProjectCodeCell != null)
                {
                    if (s.pendingProjectCodeCell.value != "待核")
                        throw new InvalidDataException("增设项目编号栏仅用于显式标为待核的项目。");
                    WritePendingProjectCodeCell(db, tx, layout, tbPaperRef, s.pendingProjectCodeCell.blankBox, null);
                    mirrorEntity(tbPaperRef);
                }
            }

            if (ownSeeds)
            {
                foreach (var seedId in stripSeeds.Values)
                {
                    if (!seedId.IsErased) Ent(tx, seedId, true).Erase();
                }
            }
            tx.Commit();
        }
    }
}
