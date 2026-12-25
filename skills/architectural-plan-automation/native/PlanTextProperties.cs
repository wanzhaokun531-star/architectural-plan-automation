using System;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Collections.Generic;
using System.Linq;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;

internal static class PlanTextProperties
{
    internal const double DimensionWidth = 0.7;
    internal const double CaptionHeight = 2.5;
    internal const string CaptionStyle = "_TCH_WINDOW";
    internal const string CaptionLayer = "A-WINDOW-TEXT";

    internal static bool IsOpening(string type)
    {
        return type == "TDbOpening" || type == "TDbCornerWin";
    }

    // Copy values while the owning document is live. Never leave the native
    // grip array for finalization during MDI document shutdown.
    internal static Point3d[] ReadGrips(Entity entity)
    {
        using (var points = new Point3dCollection())
        {
            entity.GetGripPoints(points, new IntegerCollection(), new IntegerCollection());
            return points.Cast<Point3d>().ToArray();
        }
    }

    static void LabelCentres(Entity e, string label, List<Tuple<Point3d,double>> found, int depth)
    {
        if (depth > 8) throw new InvalidDataException("opening nesting");
        var text = e as DBText;
        var multi = e as MText;
        if (text != null || multi != null)
        {
            if ((text != null ? text.TextString : multi.Text) == label)
            {
                var b = e.GeometricExtents;
                found.Add(Tuple.Create(b.MinPoint + (b.MaxPoint-b.MinPoint)*0.5, text!=null?text.Rotation:multi.Rotation));
            }
            return;
        }
        if (e is Curve || e is Solid || e is Hatch || e is Face) return;
        using (var parts = new DBObjectCollection())
        {
            e.Explode(parts);
            foreach (DBObject part in parts) using (part)
            {
                var child = part as Entity;
                if (child != null) LabelCentres(child, label, found, depth+1);
            }
        }
    }

    static Tuple<Point3d,double> LabelGeometry(Entity e, string label)
    {
        var found = new List<Tuple<Point3d,double>>();
        LabelCentres(e, label, found, 0);
        if (found.Count != 1) throw new InvalidDataException("Opening label is not unique: " + label);
        return found[0];
    }

    static bool MovesOnlyLabel(Entity entity, Point3d[] original, int index, Vector3d delta,
                               string label, Point3d expected)
    {
        entity.MoveGripPointsAt(new IntegerCollection(new[] { index }), delta);
        var after = ReadGrips(entity);
        return after.Length == original.Length
            && Enumerable.Range(0, original.Length).All(i => i == index || after[i].DistanceTo(original[i]) <= .01)
            && LabelGeometry(entity, label).Item1.DistanceTo(expected) <= .02;
    }

    internal static void MoveOpeningLabel(Entity entity, Vector3d delta)
    {
        if (delta.Length <= .01) return;
        var type = entity.GetRXClass().Name;
        if (!IsOpening(type)) throw new InvalidDataException("Unsupported opening: " + type);
        string label = Convert.ToString(Value(entity.AcadObject, "Label"));
        var centre = LabelGeometry(entity, label).Item1;
        var target = centre + delta;
        var original = ReadGrips(entity);
        if (original.Length < 4) throw new InvalidDataException("Opening has no caption grip: " + entity.Handle);
        int caption = original.Length - 1;
        var measured=Enumerable.Range(0,original.Length).Where(i=>original[i].DistanceTo(centre)<=.02).ToArray();
        if (measured.Length==1) caption=measured[0];
        else if (type == "TDbCornerWin")
        {
            var matches = new List<int>();
            for (int i=0; i<original.Length; ++i)
                using (var copy = (Entity)entity.Clone())
                {
                    try { if (MovesOnlyLabel(copy, original, i, delta, label, target)) matches.Add(i); }
                    catch (Autodesk.AutoCAD.Runtime.Exception) { }
                    catch (InvalidDataException) { }
                }
            if (matches.Count != 1) throw new InvalidDataException("Cannot identify a unique corner-window caption grip: " + entity.Handle);
            caption = matches[0];
        }
        if (!MovesOnlyLabel(entity, original, caption, delta, label, target))
        {
            var after=ReadGrips(entity);
            var changes=Enumerable.Range(0,Math.Min(original.Length,after.Length)).Select(i=>
                i+":"+original[i].DistanceTo(after[i]).ToString("F3",CultureInfo.InvariantCulture));
            throw new InvalidDataException("Opening geometry or caption position changed: "+entity.Handle+
                " grip="+caption+" motion=["+String.Join(",",changes)+"] labelError="+
                LabelGeometry(entity,label).Item1.DistanceTo(target).ToString("F3",CultureInfo.InvariantCulture));
        }
    }

    internal static int CaptionWing(Entity entity,string label,Point3d[] grips)
    {
        var angle=LabelGeometry(entity,label).Item2;
        var parallel=new[]{1,2}.Where(i=>{
            var v=grips[i]-grips[0];
            return v.Length>.02 && Math.Abs(Math.Sin(angle-Math.Atan2(v.Y,v.X)))<.001;
        }).ToArray();
        if(parallel.Length!=1)throw new InvalidDataException("No unique native caption wing: "+entity.Handle);
        return parallel[0];
    }

    internal static object Value(object opening, string name)
    {
        return opening.GetType().InvokeMember(name, BindingFlags.GetProperty, null, opening, null);
    }

    internal static bool TryGetValue(object comObj, string name, out object value)
    {
        value = null;
        if (comObj == null) return false;
        try
        {
            value = Value(comObj, name);
            return true;
        }
        catch (MissingMemberException) { return false; }
        catch (TargetInvocationException) { return false; }
        catch (COMException) { return false; }
        catch (ArgumentException) { return false; }
    }

    internal static bool TryGetString(object comObj, string name, out string value)
    {
        value = null;
        object raw;
        if (!TryGetValue(comObj, name, out raw) || raw == null) return false;
        value = Convert.ToString(raw, CultureInfo.InvariantCulture);
        return true;
    }

    internal static double Number(object opening, string name)
    {
        return Convert.ToDouble(Value(opening, name), CultureInfo.InvariantCulture);
    }

    internal static bool TryGetNumber(object comObj, string name, out double value)
    {
        value = 0.0;
        object raw;
        if (!TryGetValue(comObj, name, out raw) || raw == null) return false;
        try
        {
            value = Convert.ToDouble(raw, CultureInfo.InvariantCulture);
            return true;
        }
        catch (FormatException) { return false; }
        catch (InvalidCastException) { return false; }
    }

    internal static void SetProperty(object comObj, string name, object value)
    {
        comObj.GetType().InvokeMember(name, BindingFlags.SetProperty, null, comObj, new object[] { value });
    }

    internal static void SetCaptionStyleAndLayer(object opening)
    {
        string current;
        if (TryGetString(opening, "TextStyle", out current) && !string.Equals(current, CaptionStyle, StringComparison.OrdinalIgnoreCase))
        {
            SetProperty(opening, "TextStyle", CaptionStyle);
            string after;
            if (!TryGetString(opening, "TextStyle", out after) || !string.Equals(after, CaptionStyle, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("Native opening TextStyle did not persist: " + after);
        }
        if (TryGetString(opening, "TextLayer", out current) && !string.Equals(current, CaptionLayer, StringComparison.OrdinalIgnoreCase))
        {
            SetProperty(opening, "TextLayer", CaptionLayer);
            string after;
            if (!TryGetString(opening, "TextLayer", out after) || !string.Equals(after, CaptionLayer, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("Native opening TextLayer did not persist: " + after);
        }
    }

    internal static void SetCaptionHeight(object opening)
    {
        if (Math.Abs(Number(opening, "TextHeight") - CaptionHeight) < 0.000001) return;
        opening.GetType().InvokeMember("TextHeight", BindingFlags.SetProperty, null, opening, new object[] { CaptionHeight });
        if (Math.Abs(Number(opening, "TextHeight") - CaptionHeight) > 0.000001)
            throw new InvalidDataException("Native opening TextHeight did not persist");
    }
}
