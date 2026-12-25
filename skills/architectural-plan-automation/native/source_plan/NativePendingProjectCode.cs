using System;
using System.IO;
using System.Text.RegularExpressions;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;

public class PendingProjectCodePlacement
{
    public string value { get; set; }
    public double[] blankBox { get; set; }
}

public class PendingProjectCodeCell
{
    public double[] mirrorModelOrigin { get; set; }
    public string layout { get; set; }
    public string blockHandle { get; set; }
    public string blockName { get; set; }
    // Paper space millimetres: left, bottom, right, top of a verified empty rectangle.
    public double[] blankBox { get; set; }
}

public partial class SourcePlan
{
    static bool OverlapsProjectCell(Extents3d a, Extents3d b)
    {
        return a.MinPoint.X <= b.MaxPoint.X && a.MaxPoint.X >= b.MinPoint.X &&
               a.MinPoint.Y <= b.MaxPoint.Y && a.MaxPoint.Y >= b.MinPoint.Y;
    }

    static void CheckProjectCellEntity(Transaction tx, Entity entity, Matrix3d toPaper,
        Extents3d cell, int depth, ref ObjectId labelStyle, bool checkLabels = true)
    {
        if (depth > 32) throw new InvalidDataException("图签嵌套过深，无法验证空白栏。");
        var att = entity as AttributeReference;
        var def = entity as AttributeDefinition;
        var t = entity as DBText;
        var mt = entity as MText;
        string raw = att != null ? att.Tag : def != null ? def.Tag :
                     t != null ? t.TextString : mt != null ? mt.Text : "";
        var label = Regex.Replace(raw ?? "", @"\s+", "");
        if (checkLabels && Regex.IsMatch(label, @"^(项目编号|工程编号)([:：].*)?$"))
            throw new InvalidDataException("图签已有项目编号栏，应核对原栏，不能增设第二栏。");
        if (!entity.Visible || (att != null && att.Invisible) || (def != null && def.Invisible)) return;
        if (!entity.LayerId.IsNull)
        {
            var layer = (LayerTableRecord)tx.GetObject(entity.LayerId, OpenMode.ForRead);
            if (layer.IsOff || layer.IsFrozen || !layer.IsPlottable) return;
        }
        if (t != null && string.IsNullOrWhiteSpace(t.TextString)) return;
        if (mt != null && string.IsNullOrWhiteSpace(mt.Text)) return;
        if (checkLabels && Regex.IsMatch(label, @"^(项目名称|工程名称)[:：]?$"))
            labelStyle = t != null ? t.TextStyleId : mt.TextStyleId;

        var block = entity as BlockReference;
        if (block != null)
        {
            foreach (ObjectId id in block.AttributeCollection)
                CheckProjectCellEntity(tx, (Entity)tx.GetObject(id, OpenMode.ForRead),
                    toPaper, cell, depth + 1, ref labelStyle, checkLabels);
            var contents = (BlockTableRecord)tx.GetObject(block.BlockTableRecord, OpenMode.ForRead);
            var nestedToPaper = toPaper * block.BlockTransform;
            foreach (ObjectId id in contents)
                CheckProjectCellEntity(tx, (Entity)tx.GetObject(id, OpenMode.ForRead),
                    nestedToPaper, cell, depth + 1, ref labelStyle, checkLabels);
            return;
        }
        var ext = entity.GeometricExtents;
        ext.TransformBy(toPaper);
        if (!OverlapsProjectCell(ext, cell)) return;
        // A sheet border's extents enclose the whole page. Check its actual edges.
        if (entity is Polyline || entity is Polyline2d || entity is Polyline3d)
        {
            using (var pieces = new DBObjectCollection())
            {
                entity.Explode(pieces);
                try
                {
                    foreach (DBObject piece in pieces)
                    {
                        var child = piece as Entity;
                        if (child != null)
                            CheckProjectCellEntity(tx, child, toPaper, cell, depth + 1, ref labelStyle, checkLabels);
                    }
                }
                finally { foreach (DBObject piece in pieces) piece.Dispose(); }
            }
            return;
        }
        throw new InvalidDataException("拟设项目编号栏已有可打印图元，请重新选择经核空白范围。");
    }

    static void WritePendingProjectCodeCells(Document doc, PendingProjectCodeCell[] requests)
    {
        if (requests == null || requests.Length == 0) return;
        var db = doc.Database;
        using (var tx = db.TransactionManager.StartTransaction())
        {
            foreach (var req in requests)
            {
                var layout = (Layout)tx.GetObject(LayoutManager.Current.GetLayoutId(req.layout), OpenMode.ForRead);
                var br = tx.GetObject(Id(db, req.blockHandle), OpenMode.ForRead) as BlockReference;
                if (layout.ModelType || br == null || !br.Visible || br.OwnerId != layout.BlockTableRecordId ||
                    br.Name != req.blockName || br.IsDynamicBlock)
                    throw new InvalidDataException("项目编号局修的布局或原图签身份不符。");
                WritePendingProjectCodeCell(db, tx, layout, br, req.blankBox, req.mirrorModelOrigin);
            }
            tx.Commit();
        }
    }

    static bool SameSheetMirror(BlockReference paper, BlockReference mirror, double[] origin)
    {
        if (origin == null || origin.Length < 2 || origin.Length > 3 ||
            Array.Exists(origin, n => double.IsNaN(n) || double.IsInfinity(n))) return false;
        var modelOrigin = new Point3d(origin[0], origin[1], origin.Length == 3 ? origin[2] : 0.0);
        var expected = Matrix3d.Displacement(modelOrigin - Point3d.Origin)
                     * Matrix3d.Scaling(100.0, Point3d.Origin) * paper.BlockTransform;
        foreach (var pt in new[] { Point3d.Origin, new Point3d(1, 0, 0), new Point3d(0, 1, 0), new Point3d(0, 0, 1) })
            if (pt.TransformBy(expected).DistanceTo(pt.TransformBy(mirror.BlockTransform)) > 0.0001) return false;
        return true;
    }

    static void WritePendingProjectCodeCell(Database db, Transaction tx, Layout layout,
        BlockReference br, double[] b, double[] mirrorOrigin)
    {
        if (layout.ModelType || br == null || !br.Visible || br.IsDynamicBlock || br.OwnerId != layout.BlockTableRecordId)
            throw new InvalidDataException("待核栏必须绑定本布局中本次采用的可见静态图签。");
        if (b == null || b.Length != 4 || Array.Exists(b, n => double.IsNaN(n) || double.IsInfinity(n))
            || b[2] - b[0] < 36 || b[3] - b[1] < 8)
            throw new InvalidDataException("项目编号栏须有可容纳标签和待核正文的纸面空白范围。");
        var cell = new Extents3d(new Point3d(b[0], b[1], 0), new Point3d(b[2], b[3], 0));
        var record = (BlockTableRecord)tx.GetObject(br.BlockTableRecord, OpenMode.ForRead);
        if (record.IsFromExternalReference) throw new InvalidDataException("外部参照图签须先转为本图幅独立的定义。");
        BlockReference modelMirror = null;
        var ids = record.GetBlockReferenceIds(true, true);
        foreach (ObjectId id in ids)
        {
            if (id == br.ObjectId) continue;
            var other = tx.GetObject(id, OpenMode.ForRead) as BlockReference;
            if (other == null || modelMirror != null || other.OwnerId != Model(db) ||
                !SameSheetMirror(br, other, mirrorOrigin))
                throw new InvalidDataException("图签另有不能归属本页的引用，请为本图幅提供独立的图签。");
            modelMirror = other;
        }
        if (mirrorOrigin != null && modelMirror == null)
            throw new InvalidDataException("本页未读到配置所指的模型图签镜像。");
        var frame = br.GeometricExtents;
        if (b[0] <= frame.MinPoint.X || b[1] <= frame.MinPoint.Y ||
            b[2] >= frame.MaxPoint.X || b[3] >= frame.MaxPoint.Y)
            throw new InvalidDataException("项目编号栏超出图签范围。");
        ObjectId style = ObjectId.Null;
        CheckProjectCellEntity(tx, br, Matrix3d.Identity, cell, 0, ref style);
        var paper = (BlockTableRecord)tx.GetObject(layout.BlockTableRecordId, OpenMode.ForRead);
        var viewports = layout.GetViewports();
        foreach (ObjectId id in paper)
        {
            if (id == br.ObjectId) continue;
            var e = (Entity)tx.GetObject(id, OpenMode.ForRead);
            var vp = e as Viewport;
            if (vp != null)
            {
                // Viewport 1 is the paper display itself. Active floating viewports display
                // model geometry even when their frame layer is nonplotting.
                if (vp.Number == 1 || (viewports.Count > 0 && id == viewports[0]) || !vp.On) continue;
                if (OverlapsProjectCell(vp.GeometricExtents, cell))
                    throw new InvalidDataException("拟设项目编号栏被活动模型视口覆盖。");
                continue;
            }
            ObjectId unusedStyle = ObjectId.Null;
            CheckProjectCellEntity(tx, e, Matrix3d.Identity, cell, 0, ref unusedStyle, false);
        }
        if (style.IsNull) throw new InvalidDataException("图签缺少可见的工程名称标签，无法确认栏位或字体。");
        if (!record.IsWriteEnabled) record.UpgradeOpen();
        var inverse = br.BlockTransform.Inverse();
        var x = new[] { b[0], b[2], b[2], b[0] };
        var y = new[] { b[1], b[1], b[3], b[3] };
        for (int i = 0; i < 4; i++)
        {
            int next = (i + 1) % 4;
            var line = new Line(new Point3d(x[i], y[i], 0), new Point3d(x[next], y[next], 0));
            line.SetDatabaseDefaults(db);
            line.Layer = "0";
            line.TransformBy(inverse);
            record.AppendEntity(line);
            tx.AddNewlyCreatedDBObject(line, true);
        }
        var words = new[] { "项目编号", "待核" };
        double previousRight = b[0];
        for (int i = 0; i < words.Length; i++)
        {
            var word = new DBText();
            word.SetDatabaseDefaults(db);
            word.Layer = "0";
            word.TextStyleId = style;
            word.TextString = words[i];
            word.Height = 3.5;
            word.Position = new Point3d(b[0] + (i == 0 ? 2.0 : (b[2] - b[0]) * 0.57),
                                        (b[1] + b[3]) * 0.5 - 1.75, 0);
            word.TransformBy(inverse);
            record.AppendEntity(word);
            tx.AddNewlyCreatedDBObject(word, true);
            var ink = word.GeometricExtents;
            ink.TransformBy(br.BlockTransform);
            if (ink.MinPoint.X <= previousRight || ink.MaxPoint.X >= b[2] ||
                ink.MinPoint.Y <= b[1] || ink.MaxPoint.Y >= b[3])
                throw new InvalidDataException("项目编号文字超出独立栏位或与相邻文字相交。");
            previousRight = ink.MaxPoint.X;
        }
        if (!br.IsWriteEnabled) br.UpgradeOpen();
        br.RecordGraphicsModified(true);
        if (modelMirror != null)
        {
            if (!modelMirror.IsWriteEnabled) modelMirror.UpgradeOpen();
            modelMirror.RecordGraphicsModified(true);
        }
    }
}
