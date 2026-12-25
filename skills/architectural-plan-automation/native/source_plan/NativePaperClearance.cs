using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;

public sealed class NativeCalloutElbow
{
    public string handle { get; set; }
    public string code { get; set; }
    public double[] anchor { get; set; }
    public double[] from { get; set; }
    public double[] to { get; set; }
}

public sealed class VisibleExtensionLayout
{
    public string handle { get; set; }
    public double[][] stations { get; set; }
    public double baselineDistance { get; set; }
    public double visibleStart { get; set; }
    public double? expectedStart { get; set; }
}

public partial class SourcePlan
{
    static void CorrectCalloutElbows(Database db, NativeCalloutElbow[] requests)
    {
        if (requests == null || requests.Length == 0) return;
        using (var tx = db.TransactionManager.StartTransaction())
        {
            foreach (var request in requests)
            {
                var entity = Ent(tx, Id(db, request.handle), true);
                var anchor = LayoutPoint(request.anchor);
                var prior = LayoutPoint(request.from);
                var target = LayoutPoint(request.to);
                var points = Gr(entity);
                if (entity.GetRXClass().Name != "TDbSymbComposing" || points.Length < 2 ||
                    points[0].DistanceTo(anchor) > .05 || points[1].DistanceTo(prior) > .05 ||
                    String.IsNullOrWhiteSpace(request.code) || target.DistanceTo(anchor) < 1)
                    throw new InvalidDataException("Native callout or measured grip differs " + request.handle);
                var words = new List<string>();
                CollectRoomWords(entity, words, 0);
                if (String.Concat(words).Trim() != request.code)
                    throw new InvalidDataException("Unexpected callout content " + request.handle);
                Grip(entity, 1, target);
                points = Gr(entity);
                if (points[0].DistanceTo(anchor) > .05 || points[1].DistanceTo(target) > .05)
                    throw new InvalidDataException("Callout grip change did not persist " + request.handle);
            }
            tx.Commit();
        }
    }

    static bool InStyleFamily(string value, string name)
    {
        return value.Equals(name, StringComparison.OrdinalIgnoreCase) ||
            value.StartsWith(name + "&&", StringComparison.OrdinalIgnoreCase);
    }

    // Template import uses Replace for dependent records. Reserve a free family
    // in the transient donor database before that import, never rename a user record.
    static string IsolateTemplateFamily(Database db, Database library)
    {
        const string template = "_TCH_ARCH";
        var names = new List<string>();
        using (var tx = db.TransactionManager.StartTransaction())
        {
            foreach (ObjectId id in (DimStyleTable)tx.GetObject(db.DimStyleTableId, OpenMode.ForRead))
                names.Add(((DimStyleTableRecord)tx.GetObject(id, OpenMode.ForRead)).Name);
        }
        string seed = template;
        int suffix = 0;
        while (names.Any(n => InStyleFamily(n, seed)))
            seed = template + "_SEED" + (++suffix).ToString(CultureInfo.InvariantCulture);
        if (seed == template) return seed;
        using (var tx = library.TransactionManager.StartTransaction())
        {
            var table = (DimStyleTable)tx.GetObject(library.DimStyleTableId, OpenMode.ForRead);
            foreach (var id in table.Cast<ObjectId>().ToArray())
            {
                var record = (DimStyleTableRecord)tx.GetObject(id, OpenMode.ForRead);
                if (!InStyleFamily(record.Name, template)) continue;
                record.UpgradeOpen();
                record.Name = seed + record.Name.Substring(template.Length);
            }
            tx.Commit();
        }
        return seed;
    }

    static bool SameProfile(DimStyleTableRecord a, DimStyleTableRecord b)
    {
        return a.Dimtxsty == b.Dimtxsty && a.Dimtmove == b.Dimtmove &&
            a.DimfxlenOn == b.DimfxlenOn && (!b.DimfxlenOn || Math.Abs(a.Dimfxlen-b.Dimfxlen) < .00001) &&
            Math.Abs(a.Dimscale-b.Dimscale) < .00001 && Math.Abs(a.Dimtxt-b.Dimtxt) < .00001 &&
            Math.Abs(a.Dimexo-b.Dimexo) < .00001 && Math.Abs(a.Dimexe-b.Dimexe) < .00001 &&
            Math.Abs(a.Dimasz-b.Dimasz) < .00001 && Math.Abs(a.Dimgap-b.Dimgap) < .00001 &&
            Math.Abs(a.Dimdle-b.Dimdle) < .00001 && Math.Abs(a.Dimlfac-b.Dimlfac) < .00001 &&
            a.Dimblk == b.Dimblk && a.Dimblk1 == b.Dimblk1 && a.Dimblk2 == b.Dimblk2 &&
            a.Dimsah == b.Dimsah && a.Dimtad == b.Dimtad && a.Dimdec == b.Dimdec &&
            a.Dimlunit == b.Dimlunit && a.Dimzin == b.Dimzin &&
            a.Dimclrd.ColorIndex == b.Dimclrd.ColorIndex && a.Dimclre.ColorIndex == b.Dimclre.ColorIndex && a.Dimclrt.ColorIndex == b.Dimclrt.ColorIndex &&
            a.Dimlwd == b.Dimlwd && a.Dimlwe == b.Dimlwe;
    }

    static void ApplyDimensionStyle(Database db, string handle, VisibleExtensionLayout layout, double? requestedFixed)
    {
        if (layout != null && (layout.stations == null || layout.stations.Length < 2 ||
            !(layout.visibleStart > 0 && layout.visibleStart < layout.baselineDistance) || requestedFixed > 0))
            throw new InvalidDataException("Expected witnesses between measured stations and baseline");
        var id = Id(db, handle);
        string sharedName;
        bool created = false;
        int stationCount;
        double startMM = 0, fixedMM = 0;
        string sourceStyle;
        object com;
        Point3d[] prior;
        double nativeScale;
        ObjectId textStyle = ObjectId.Null;
        double glyphHeight = 0, arrowSize = 0, extensionTail = 0;
        using (var tx = db.TransactionManager.StartTransaction())
        {
            var root = Ent(tx, id, false);
            prior = Gr(root);
            stationCount = prior.Length % 2 == 1 ? (prior.Length-1)/2 : (prior.Length-4)/2;
            if (root.GetRXClass().Name != "TDbDimension2" || stationCount < 2)
                throw new InvalidDataException("Dimension identity or grips " + handle);
            if (layout != null)
            {
                var stations = layout.stations.Select(LayoutPoint).ToArray();
                var direction = (stations.Last() - stations.First()).GetNormal();
                var normal = new Vector3d(-direction.Y, direction.X, 0);
                if (stationCount != stations.Length || stations.Where((pt, i) => pt.DistanceTo(prior[i+2]) > .025 ||
                    Math.Abs(Math.Abs((prior[0]-pt).DotProduct(normal))-layout.baselineDistance) > .025).Any())
                    throw new InvalidDataException("Dimension station or baseline differs " + handle);
            }
            com = root.AcadObject;
            if (!PlanTextProperties.TryGetString(com, "DimStyle", out sourceStyle) ||
                !PlanTextProperties.TryGetNumber(com, "Scale", out nativeScale) || nativeScale <= 0)
                throw new InvalidDataException("Unreadable native dimension style " + handle);
            if (!sourceStyle.StartsWith("_TCH_ARCH", StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("Different dimension family " + sourceStyle);
            var table = (DimStyleTable)tx.GetObject(db.DimStyleTableId, OpenMode.ForRead);
            var fonts = (TextStyleTable)tx.GetObject(db.TextStyleTableId, OpenMode.ForRead);
            if (!fonts.Has("_TCH_DIM"))
            {
                fonts.UpgradeOpen();
                using (var font = new TextStyleTableRecord { Name="_TCH_DIM", FileName="simplex.shx",
                    BigFontFileName="gbcbig.shx", XScale=PlanTextProperties.DimensionWidth })
                {
                    fonts.Add(font);
                    tx.AddNewlyCreatedDBObject(font, true);
                }
            }
            textStyle = fonts["_TCH_DIM"];
            glyphHeight = 2.8 * nativeScale;
            using (var children = new DBObjectCollection())
            {
                root.Explode(children);
                try
                {
                    var dims = children.Cast<DBObject>().OfType<Dimension>().ToList();
                    if (dims.Count != stationCount - 1 || dims.Select(d => d.DimensionStyle).Distinct().Count() != 1)
                        throw new InvalidDataException("Mixed or unexpected source dimension styles " + handle);
                    foreach (var dim in dims)
                    using (var effective = dim.GetDimstyleData())
                    {
                        double ds = effective.Dimscale;
                        if (!(ds > 0) || (layout != null && (effective.DimfxlenOn ||
                            (layout.expectedStart.HasValue && Math.Abs(effective.Dimexo*ds-layout.expectedStart.Value) > .05))))
                            throw new InvalidDataException("Unexpected effective witness clearance " + handle);
                        double start = layout == null ? effective.Dimexo*ds : layout.visibleStart;
                        double fixedLength = requestedFixed ?? (effective.DimfxlenOn ? effective.Dimfxlen*ds : 0);
                        if (dim != dims[0] && (Math.Abs(start-startMM) > .05 || Math.Abs(fixedLength-fixedMM) > .05 ||
                            Math.Abs(arrowSize-effective.Dimasz*ds) > .05 || Math.Abs(extensionTail-effective.Dimexe*ds) > .05))
                            throw new InvalidDataException("Mixed effective dimension parameters " + handle);
                        startMM = start;
                        fixedMM = fixedLength;
                        arrowSize = effective.Dimasz*ds;
                        extensionTail = effective.Dimexe*ds;
                    }
                    // T20 derives child styles from the named root at the native
                    // drawing scale. The exploded child's style already includes that scale.
                    if (!table.Has(sourceStyle)) throw new InvalidDataException("Missing T20 root style " + sourceStyle);
                    var sourceDefinition = (DimStyleTableRecord)tx.GetObject(table[sourceStyle], OpenMode.ForRead);
                    using (var dedicated = (DimStyleTableRecord)sourceDefinition.Clone())
                    {
                        dedicated.Dimexo = startMM / nativeScale;
                        dedicated.Dimtxsty = textStyle;
                        dedicated.Dimtxt = 2.8;
                        dedicated.Dimtmove = 2;
                        dedicated.DimfxlenOn = fixedMM > 0;
                        if (fixedMM > 0) dedicated.Dimfxlen = fixedMM / nativeScale;
                        var actualFont = (TextStyleTableRecord)tx.GetObject(textStyle, OpenMode.ForRead);
                        if (!String.Equals(actualFont.Name, "_TCH_DIM", StringComparison.OrdinalIgnoreCase) ||
                            Math.Abs(actualFont.XScale - PlanTextProperties.DimensionWidth) > .001 ||
                            !String.Equals(Path.GetFileNameWithoutExtension(actualFont.FileName), "simplex", StringComparison.OrdinalIgnoreCase) ||
                            !String.Equals(Path.GetFileNameWithoutExtension(actualFont.BigFontFileName), "gbcbig", StringComparison.OrdinalIgnoreCase))
                            throw new InvalidDataException("Original dimension glyph style is not the bound project typography " + handle);
                        // Never infer ownership from a prefix. Reuse matching records
                        // without opening them for write. Skip occupied child names too.
                        bool perimeter = layout != null || (fixedMM <= 0 &&
                            (sourceStyle.StartsWith("_TCH_ARCH_PLAN_", StringComparison.OrdinalIgnoreCase) ||
                             sourceStyle.StartsWith("_TCH_ARCH_WITNESS_", StringComparison.OrdinalIgnoreCase)));
                        var scaleLabel = nativeScale.ToString("0.####", CultureInfo.InvariantCulture);
                        var stem = (perimeter ? "_TCH_ARCH_PLAN_" : "_TCH_ARCH_LOCAL_") + scaleLabel;
                        var names = table.Cast<ObjectId>().Select(styleId =>
                            ((DimStyleTableRecord)tx.GetObject(styleId, OpenMode.ForRead)).Name).ToArray();
                        for (int suffix = 1; ; suffix++)
                        {
                            sharedName = suffix == 1 ? stem : stem + "_" + suffix.ToString(CultureInfo.InvariantCulture);
                            if (table.Has(sharedName))
                            {
                                var existing = (DimStyleTableRecord)tx.GetObject(table[sharedName], OpenMode.ForRead);
                                if (!SameProfile(existing, dedicated)) continue;
                                string child = sharedName + "&&" + scaleLabel;
                                if (!table.Has(child)) continue;
                                var scaled = (DimStyleTableRecord)tx.GetObject(table[child], OpenMode.ForRead);
                                double ds = scaled.Dimscale;
                                if (ds <= 0 || scaled.Dimtxsty != textStyle || scaled.DimfxlenOn != (fixedMM > 0) ||
                                    (fixedMM > 0 && Math.Abs(scaled.Dimfxlen*ds-fixedMM) > .05) ||
                                    Math.Abs(scaled.Dimtxt*ds-glyphHeight) > .05 || Math.Abs(scaled.Dimasz*ds-arrowSize) > .05 ||
                                    Math.Abs(scaled.Dimexe*ds-extensionTail) > .05 || Math.Abs(scaled.Dimexo*ds-startMM) > .05) continue;
                                break;
                            }
                            if (names.Any(n => InStyleFamily(n, sharedName))) continue;
                            dedicated.Name = sharedName;
                            table.UpgradeOpen();
                            table.Add(dedicated);
                            tx.AddNewlyCreatedDBObject(dedicated, true);
                            created = true;
                            break;
                        }
                    }
                }
                finally { foreach (DBObject child in children) child.Dispose(); }
            }
            tx.Commit();
        }
        // The public T20 setter owns its transaction. Do not hold a database write lock across it.
        if (!String.Equals(sourceStyle, sharedName, StringComparison.OrdinalIgnoreCase))
            PlanTextProperties.SetProperty(com, "DimStyle", sharedName);
        string assignedStyle;
        if (!PlanTextProperties.TryGetString(com, "DimStyle", out assignedStyle) ||
            !String.Equals(sharedName, assignedStyle, StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("T20 did not bind the requested dimension style " + handle);
        using (var tx = db.TransactionManager.StartTransaction())
        {
            var root = Ent(tx, id, true);
            var after = Gr(root);
            var diagnostic = Path.Combine(Folder(), (layout != null ? "visible-extension-" : "local-dimension-") + root.Handle + "-readback.json");
            var observations = new Dictionary<string,object> { { "prior", prior.Select(XYZ).ToArray() },
                { "afterStyle", after.Select(XYZ).ToArray() }, { "styleBefore", sourceStyle },
                { "styleRequested", sharedName }, { "styleAfter", assignedStyle }, { "stationCount", stationCount },
                { "created", created }, { "fixedMM", fixedMM }, { "startMM", startMM },
                { "nativeScale", nativeScale }, { "sourceGlyphHeight", glyphHeight }, { "sourceArrowSize", arrowSize },
                { "sourceExtensionTail", extensionTail } };
            File.WriteAllText(diagnostic, Json().Serialize(observations));
            var textFirst = stationCount + 2;
            var textEnd = textFirst + stationCount - 1;
            if (after.Length != prior.Length || prior.Take(textFirst).Where((p, i) => p.DistanceTo(after[i]) > .05).Any())
                throw new InvalidDataException("Native dimension baseline or station moved after style change " + handle);
            for (int i = textFirst; i < textEnd; i++)
                if (prior[i].DistanceTo(Gr(root)[i]) > .025) Grip(root, i, prior[i]);
            after = Gr(root);
            observations["afterTextRestore"] = after.Select(XYZ).ToArray();
            File.WriteAllText(diagnostic, Json().Serialize(observations));
            if (prior.Where((pt,i) => pt.DistanceTo(after[i]) > .05).Any())
                throw new InvalidDataException("Failed restoring actual dimension text grips " + handle);
            // T20 can create a separate &&<scale> record on first assignment and
            // substitute a derived SHX style even when the named root uses _TCH_DIM.
            using (var first = new DBObjectCollection())
            {
                root.Explode(first);
                try
                {
                    var styleIds = first.Cast<DBObject>().OfType<Dimension>().Select(d=>d.DimensionStyle).Distinct().ToArray();
                    if (styleIds.Length != 1) throw new InvalidDataException("Inconsistent assigned dimension style " + handle);
                    var child = (DimStyleTableRecord)tx.GetObject(styleIds[0], OpenMode.ForRead);
                    if (!InStyleFamily(child.Name, sharedName))
                        throw new InvalidDataException("Different dimension family " + child.Name);
                    observations["childStyle"] = child.Name;
                    if (created)
                    {
                        if (!child.IsWriteEnabled) child.UpgradeOpen();
                        child.Dimtxsty = textStyle;
                        child.Dimtxt = glyphHeight / child.Dimscale;
                        child.Dimtmove = 2;
                        child.DimfxlenOn = fixedMM > 0;
                        if (fixedMM > 0) child.Dimfxlen = fixedMM / child.Dimscale;
                    }
                }
                finally { foreach (DBObject child in first) child.Dispose(); }
            }
            root.RecordGraphicsModified(true);
            using (var children = new DBObjectCollection())
            {
                root.Explode(children);
                try
                {
                    var dims = children.Cast<DBObject>().OfType<Dimension>().ToList();
                    if (dims.Count != stationCount-1) throw new InvalidDataException("Dimension segment count changed");
                    foreach (var dim in dims)
                    using (var effective = dim.GetDimstyleData())
                    {
                        if (effective.DimfxlenOn != (fixedMM > 0) ||
                            (fixedMM > 0 && Math.Abs(effective.Dimfxlen*effective.Dimscale-fixedMM) > .05) ||
                            Math.Abs(effective.Dimexo * effective.Dimscale - startMM) > .05)
                            throw new InvalidDataException("Native DIMEXO did not persist " + handle +
                                " actual=" + (effective.Dimexo*effective.Dimscale).ToString(CultureInfo.InvariantCulture));
                        var sizes = new[] { effective.Dimtxt * effective.Dimscale, effective.Dimasz * effective.Dimscale,
                            effective.Dimexe * effective.Dimscale };
                        observations["resultGlyphArrowTail"] = sizes;
                        observations["sourceTextStyle"] = textStyle.ToString();
                        observations["resultTextStyle"] = effective.Dimtxsty.ToString();
                        File.WriteAllText(diagnostic, Json().Serialize(observations));
                        if (effective.Dimtxsty != textStyle || Math.Abs(sizes[0]-glyphHeight) > .05 ||
                            Math.Abs(sizes[1]-arrowSize) > .05 || Math.Abs(sizes[2]-extensionTail) > .05)
                            throw new InvalidDataException("Derived dimension font, arrows or witness tail changed " + handle);
                    }
                }
                finally { foreach (DBObject child in children) child.Dispose(); }
            }
            tx.Commit();
        }
    }
}
