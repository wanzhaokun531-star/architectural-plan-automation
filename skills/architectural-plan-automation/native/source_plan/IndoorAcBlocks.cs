using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;

public class OutdoorSymbol {
    public double[][] frame { get; set; }
    public double[] textAt { get; set; }
    public double height { get; set; }
    public double angle { get; set; }
    public string host { get; set; }
    public string layer { get; set; }
}

public class OutdoorLabelLayout {
    public double[][] frame { get; set; }
    public double[][] diagonal { get; set; }
    public double[] textCenter { get; set; }
    public double? textRotationRad { get; set; }
}

public partial class SourcePlan {
    // Measure the rendered DBText leaf while retaining its native owner for editing.
    static Point3d[] OutdoorLetterCorners(Entity entity, int depth) {
        var word = entity as DBText;
        if (word != null) {
            if (word.TextString != "AC" || word.IsMirroredInX || word.IsMirroredInY ||
                !word.Normal.IsEqualTo(Vector3d.ZAxis))
                throw new InvalidDataException("Expected unmirrored AC lettering in the template plane");
            var turn = Matrix3d.Rotation(word.Rotation, Vector3d.ZAxis, word.Position);
            using (var flat = (DBText)word.Clone()) {
                flat.TransformBy(turn.Inverse());
                var ext = flat.GeometricExtents;
                var lo = ext.MinPoint;
                var hi = ext.MaxPoint;
                return new[] { lo, new Point3d(hi.X, lo.Y, lo.Z), hi, new Point3d(lo.X, hi.Y, hi.Z) }
                    .Select(p => p.TransformBy(turn)).ToArray();
            }
        }
        if (depth >= 4 || !(entity is MText || entity.GetRXClass().Name == "TDbText"))
            throw new InvalidDataException("Expected one native AC text in outdoor block");
        using (var parts = new DBObjectCollection()) {
            entity.Explode(parts);
            try {
                if (parts.Count != 1 || !(parts[0] is Entity))
                    throw new InvalidDataException("Ambiguous outdoor symbol lettering");
                return OutdoorLetterCorners((Entity)parts[0], depth + 1);
            } finally { foreach (DBObject part in parts) part.Dispose(); }
        }
    }

    static void LayoutOutdoorLabel(Database db, Transaction tx, BlockReference insert, OutdoorLabelLayout layout) {
        if (insert.IsDynamicBlock || insert.AttributeCollection.Count != 0 ||
            layout.frame == null || layout.frame.Length != 4 || layout.diagonal == null ||
            layout.diagonal.Length != 2 || !layout.textRotationRad.HasValue ||
            Double.IsNaN(layout.textRotationRad.Value) || Double.IsInfinity(layout.textRotationRad.Value))
            throw new InvalidDataException("Invalid static outdoor symbol layout");
        var inverse = insert.BlockTransform.Inverse();
        var expected = layout.frame.Select(p => LayoutPoint(p).TransformBy(inverse)).ToArray();
        var ends = layout.diagonal.Select(p => LayoutPoint(p).TransformBy(inverse)).ToArray();
        var center = LayoutPoint(layout.textCenter).TransformBy(inverse);
        var rotation = layout.textRotationRad.Value;
        var targetDir = new Vector3d(Math.Cos(rotation), Math.Sin(rotation), 0).TransformBy(inverse).GetNormal();

        var source = (BlockTableRecord)tx.GetObject(insert.BlockTableRecord, OpenMode.ForRead);
        var members = source.Cast<ObjectId>().Select(id => Ent(tx, id, false)).ToArray();
        var border = members.OfType<Polyline>().SingleOrDefault();
        var line = members.OfType<Line>().SingleOrDefault();
        if (members.Length != 3 || !AtFrame(border, expected) || line == null)
            throw new InvalidDataException("Expected source frame, one diagonal and AC lettering");
        var corners = Enumerable.Range(0,4).Select(border.GetPoint3dAt).ToArray();
        Func<Point3d,Point3d,bool> isDiagonal = (a,b) => Enumerable.Range(0,4).Any(i =>
            a.DistanceTo(corners[i]) < .025 && b.DistanceTo(corners[(i+2)%4]) < .025);
        if (!isDiagonal(line.StartPoint,line.EndPoint) || !isDiagonal(ends[0],ends[1]))
            throw new InvalidDataException("Outdoor diagonal must join opposite corners");
        var text = members.Single(e => e != border && e != line);
        var before = OutdoorLetterCorners(text, 0);
        var priorCenter = before[0] + (before[2] - before[0]) * .5;
        var direction = (before[1] - before[0]).GetNormal();
        var angle = Math.Atan2(targetDir.Y, targetDir.X) - Math.Atan2(direction.Y, direction.X);
        var transform = Matrix3d.Displacement(center - priorCenter) *
                        Matrix3d.Rotation(angle, Vector3d.ZAxis, priorCenter);
        var desired = before.Select(p => p.TransformBy(transform)).ToArray();
        var axis = corners[1] - corners[0];
        var side = corners[3] - corners[0];
        if (Math.Abs(axis.GetNormal().DotProduct(side.GetNormal())) > 1e-7 ||
            desired.Any(p => {
                var v = p - corners[0];
                double x = v.DotProduct(axis.GetNormal()), y = v.DotProduct(side.GetNormal());
                return x <= 0 || x >= axis.Length || y <= 0 || y >= side.Length;
            }))
            throw new InvalidDataException("AC label must lie inside its native rectangular frame");

        var table = (BlockTable)tx.GetObject(db.BlockTableId, OpenMode.ForWrite);
        var record = new BlockTableRecord { Name = source.Name + "_LAYOUT_" + insert.Handle,
                                           Origin = source.Origin, Units = source.Units };
        var newId = table.Add(record);
        tx.AddNewlyCreatedDBObject(record, true);
        using (var map = new IdMapping()) {
            db.DeepCloneObjects(new ObjectIdCollection(members.Select(e=>e.ObjectId).ToArray()), newId, map, false);
            var newLine = (Line)tx.GetObject(map[line.ObjectId].Value, OpenMode.ForWrite);
            newLine.StartPoint = ends[0];
            newLine.EndPoint = ends[1];
            var newText = Ent(tx, map[text.ObjectId].Value, true);
            newText.TransformBy(transform);
            var actual = OutdoorLetterCorners(newText, 0);
            if (desired.Where((p,i) => p.DistanceTo(actual[i]) > .025).Any())
                throw new InvalidDataException("Native AC letter orientation, size or position did not persist");
        }
        insert.BlockTableRecord = newId;
        insert.RecordGraphicsModified(true);
    }

    static bool AtFrame(Polyline outline, Point3d[] corners) {
        return outline != null && outline.Closed && outline.NumberOfVertices == 4 &&
            Enumerable.Range(0,4).All(i=>Math.Abs(outline.GetBulgeAt(i))<1e-10 &&
                corners.Any(p=>p.DistanceTo(outline.GetPoint3dAt(i))<.02));
    }

    static bool HasAcText(Entity e, int depth) {
        if (e == null || depth > 4) return false;
        var dt = e as DBText;
        if (dt != null) return dt.TextString == "AC";
        if (e.GetRXClass().Name != "TDbText") return false;
        using (var sub = new DBObjectCollection()) {
            try { e.Explode(sub); } catch (Autodesk.AutoCAD.Runtime.Exception) { return false; }
            foreach (DBObject item in sub) using (item) {
                var ce = item as Entity;
                if (ce != null && HasAcText(ce, depth + 1)) return true;
            }
        }
        return false;
    }

    static bool IsMachine(BlockReference insert, Point3d[] corners) {
        int frames=0, diagonals=0, labels=0, other=0;
        using (var pieces = new DBObjectCollection()) {
            insert.Explode(pieces);
            foreach (DBObject part in pieces) using (part) {
                var line=part as Line;
                if (AtFrame(part as Polyline,corners)) frames++;
                else if (line!=null && Enumerable.Range(0,4).Any(i=>
                    corners[i].DistanceTo(line.StartPoint)<.02 && corners[(i+2)%4].DistanceTo(line.EndPoint)<.02)) diagonals++;
                else if (part is Entity && HasAcText((Entity)part, 0)) labels++;
                else other++;
            }
        }
        return frames==1 && diagonals>=1 && diagonals<=2 && labels<=1 && other==0;
    }

    // Keep the platform reference and isolate its per-instance change from shared definitions.
    static bool AdoptPlatform(Database db, Transaction tx, BlockTable table, OutdoorSymbol spec,
                              ObjectId definition, Point3d origin) {
        var root=Ent(tx,Id(db,spec.host),false) as BlockReference;
        if (root==null || root.IsDynamicBlock || root.AttributeCollection.Count!=0)
            throw new InvalidDataException("Unsupported source AC platform "+spec.host);
        var corners=spec.frame.Select(Pt).ToArray();
        if (IsMachine(root,corners)) {
            if(!root.IsWriteEnabled)root.UpgradeOpen(); root.BlockTableRecord=definition;
            root.Normal=Vector3d.ZAxis; root.ScaleFactors=new Scale3d(1);
            root.Rotation=0; root.Position=origin; root.Layer=string.IsNullOrEmpty(spec.layer) ? "A-空调设备" : spec.layer;
            root.ColorIndex = 256;
            return true;
        }
        var old=(BlockTableRecord)tx.GetObject(root.BlockTableRecord,OpenMode.ForRead);
        var keep=new ObjectIdCollection(); int matches=0;
        foreach (ObjectId childId in old) {
            var child=(Entity)tx.GetObject(childId,OpenMode.ForRead);
            if (child is BlockReference || child is Polyline) {
                using (var copy=child.GetTransformedCopy(root.BlockTransform)) {
                    if (copy is BlockReference && IsMachine((BlockReference)copy,corners)) {matches++;continue;}
                    if (AtFrame(copy as Polyline,corners))
                        throw new InvalidDataException("Unbound outline inside platform "+spec.host);
                }
            }
            keep.Add(childId);
        }
        if(matches>1)throw new InvalidDataException("Ambiguous source AC platform "+spec.host);
        if(matches==1) {
            var record=new BlockTableRecord(); record.Name="*U"; record.Origin=old.Origin;
            var newId=table.Add(record);tx.AddNewlyCreatedDBObject(record,true);
            if(keep.Count>0) {
                using(var map=new IdMapping()) db.DeepCloneObjects(keep,newId,map,false);
            }
            if(!root.IsWriteEnabled)root.UpgradeOpen();root.BlockTableRecord=newId;
        }
        return false;
    }

    static void AddOutdoorSymbols(Database db, OutdoorSymbol[] symbols) {
        if (symbols == null || symbols.Length == 0) return;
        using (var tx = db.TransactionManager.StartTransaction()) {
            var table = (BlockTable)tx.GetObject(db.BlockTableId, OpenMode.ForWrite);
            var styles = (TextStyleTable)tx.GetObject(db.TextStyleTableId, OpenMode.ForRead);
            var definitions = new Dictionary<string, ObjectId>();
            foreach (var s in symbols) {
                if (s.frame.Length != 4 || !(s.height > 0)) throw new InvalidDataException("Invalid AC symbol dimensions");
                var origin = new Point3d(s.frame.Average(p=>p[0]), s.frame.Average(p=>p[1]), 0);
                var local = s.frame.Select(p=>Point3d.Origin + (Pt(p)-origin)).ToArray();
                var labelAt = Point3d.Origin + (Pt(s.textAt)-origin);
                var key = Json().Serialize(new { frame=local.Select(XYZ), anchor=XYZ(labelAt), s.height, s.angle });
                ObjectId definition;
                if (!definitions.TryGetValue(key, out definition)) {
                    var record = new BlockTableRecord();
                    int index = definitions.Count+1;
                    do { record.Name = "AC_OUTDOOR_" + index++; } while (table.Has(record.Name));
                    definition = table.Add(record);
                    tx.AddNewlyCreatedDBObject(record,true);
                    var frame = new Polyline();
                    for (int i=0; i<4; ++i) frame.AddVertexAt(i,new Point2d(local[i].X,local[i].Y),0,0,0);
                    frame.Closed = true;
                    var diagonal = new Line(local[0],local[2]);
                    var label = new DBText();
                    label.TextStyleId = styles["FY_HZ"]; label.Height = s.height;
                    label.WidthFactor = .7; label.Rotation = s.angle; label.TextString = "AC";
                    label.HorizontalMode = TextHorizontalMode.TextCenter;
                    label.VerticalMode = TextVerticalMode.TextVerticalMid; label.AlignmentPoint = labelAt;
                    foreach (var part in new Entity[]{frame,diagonal,label}) {
                        part.Layer = "0"; part.ColorIndex = 256;
                        record.AppendEntity(part); tx.AddNewlyCreatedDBObject(part,true);
                    }
                    label.AdjustAlignment(db);
                    definitions.Add(key,definition);
                }
                if (!String.IsNullOrEmpty(s.host) && AdoptPlatform(db,tx,table,s,definition,origin)) continue;
                var insert = new BlockReference(origin,definition);
                insert.SetDatabaseDefaults(db);
                insert.Layer = string.IsNullOrEmpty(s.layer) ? "A-空调设备" : s.layer;
                insert.ColorIndex = 256;
                Append(db,tx,insert);
            }
            tx.Commit();
        }
    }
}
