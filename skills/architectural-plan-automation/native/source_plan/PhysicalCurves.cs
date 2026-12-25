using System;
using System.Collections.Generic;
using System.Linq;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;

// Both readers explode block instances into world coordinates before calling this adapter.
internal static class PhysicalCurves
{
    static double[] Point(Point3d p) { return new[] {p.X, p.Y, p.Z}; }

    internal static void Read(Entity e, Dictionary<string,object> data)
    {
        var circle = e as Circle;
        var arc = e as Arc;
        var pl = e as Polyline;
        if (circle == null && arc == null && pl == null) {
            if (e is Ellipse || e is Spline || e is Polyline2d || e is Polyline3d)
                data["incomplete"] = true;
            return;
        }
        var normal = circle != null ? circle.Normal : arc != null ? arc.Normal : pl.Normal;
        if (Math.Abs(normal.Z) < 1 - 1e-10) {
            data["incomplete"] = true;
            return;
        }
        double sign = Math.Sign(normal.Z);
        if (pl != null) {
            var indices = Enumerable.Range(0, pl.NumberOfVertices);
            data["vertices"] = indices.Select(i => Point(pl.GetPoint3dAt(i))).ToArray();
            data["closed"] = pl.Closed;
            data["bulges"] = indices.Select(i => sign * pl.GetBulgeAt(i)).ToArray();
        } else if (arc != null) {
            data["center"] = Point(arc.Center);
            data["radius"] = arc.Radius;
            data["a"] = Point(arc.StartPoint);
            data["b"] = Point(arc.EndPoint);
            data["sweep"] = sign * arc.TotalAngle;
        } else {
            data["center"] = Point(circle.Center);
            data["radius"] = circle.Radius;
        }
    }
}
