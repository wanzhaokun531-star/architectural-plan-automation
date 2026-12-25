"""Measure framed, millimetre architectural linework before selecting native templates."""
import argparse
import json
import math
import re
import shutil
import subprocess
import unicodedata
from itertools import combinations
from pathlib import Path

from owned_plan_host import cad_serial_guard, file_hash


def plan_title_identity(text):
    """Ignore layout-only spacing/scale/height notes, never floor or roof identity."""
    value = re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(text)))
    value = re.sub(r'^(?:比例)?1:\d+(?:\.\d+)?', '', value)
    value = re.sub(r'(?:比例)?1:\d+(?:\.\d+)?$', '', value)
    value = re.sub(r'(?<=层)\(层高[=:]?[0-9][0-9.]*(?:MM|M|毫米|米)?\)', '', value, flags=re.I)
    if re.fullmatch(r'(?:屋顶层?|屋面)(?:平面图|平面布置图)', value):
        return ('roof',)
    match = re.fullmatch(r'第?(地下|负)?(首|[一二三四五六七八九十]|[1-9][0-9]*)层(平面图|平面布置图)', value)
    if match:
        ordinal = match[2]
        number = 1 if ordinal == '首' else ('一二三四五六七八九十'.index(ordinal)+1 if not ordinal.isdecimal() else int(ordinal))
        return ('floor', -number if match[1] else number)
    # An unfamiliar title can only match the same literal wording. Do not
    # extract a floor number from structural notes or arbitrary mixed text.
    return ('literal', value) if value else None


def point_inside(box, point, tolerance=.1):
    return all(box[i] - tolerance <= point[i] <= box[i+2] + tolerance for i in (0, 1))


def envelope(points):
    return [min(p[0] for p in points), min(p[1] for p in points),
            max(p[0] for p in points), max(p[1] for p in points)]


def source_visible(entity):
    if entity.dxf.get('invisible', 0):
        return False
    layers = entity.doc.layers
    # DXF permits references to unlisted layers, which use default visible properties.
    if entity.dxf.layer not in layers:
        return True
    layer = layers.get(entity.dxf.layer)
    return not layer.is_off() and not layer.is_frozen()


def rectangle_bounds(entity, *, tolerance=.1, allow_retraced_start=False):
    """Recognize four straight perimeter edges, including explicit closure in older DXFs."""
    vertices = list(entity.get_points('xyb'))
    if (len(vertices) not in (4, 5, 6) or not entity.dxf.extrusion.isclose((0, 0, 1)) or
            any(bulge != 0 or not math.isfinite(x) or not math.isfinite(y) for x, y, bulge in vertices)):
        return None
    points = [(x, y) for x, y, _ in vertices]
    if len(points) == 6:
        # Some open DXF borders close at vertex five and retrace part of the first edge.
        # The last segment must add no edge to the rectangle's footprint.
        if (not allow_retraced_start or entity.closed or
                not point_inside(envelope(points[:2]), points[-1], tolerance)):
            return None
        points.pop()
    if len(points) == 5:
        if math.dist(points[0], points[-1]) > tolerance:
            return None
        points.pop()
    elif not entity.closed:
        return None
    box = envelope(points)
    left, bottom, right, top = box
    if min(right - left, top - bottom) <= 2 * tolerance:
        return None
    corners = [(left, bottom), (right, bottom), (right, top), (left, top)]
    order = [next((i for i, corner in enumerate(corners) if math.dist(point, corner) <= tolerance), -1)
             for point in points]
    if set(order) != {0, 1, 2, 3} or any(abs(a - b) == 2 for a, b in zip(order, order[1:] + order[:1])):
        return None
    return box


def sheet_borders(rectangles, notes):
    def encloses(outer, inner):
        return point_inside(outer, inner[:2]) and point_inside(outer, inner[2:])

    previous, sheets, untitled = {}, [], []
    ordered = sorted(rectangles, key=lambda item: (-(item[0][2]-item[0][0])*(item[0][3]-item[0][1]), item[1]))
    for box, handle, layer in ordered:
        inside = [note for note in notes if point_inside(box, note[2])]
        titles = tuple(h for h, value, _ in inside
                       if (identity := plan_title_identity(value)) and identity[0] in ('floor', 'roof'))
        if titles and titles in previous:
            outer, other_handle = previous[titles]
            if not encloses(outer, box):
                raise ValueError(f'待核图框 {other_handle}、{handle} 共用图名但边界未嵌套')
            previous[titles] = (box, handle)
            continue
        if titles:
            previous[titles] = (box, handle)
            sheets.append((box, handle, inside, layer))
        else:
            untitled.append((box, handle, inside, layer))
    for box, handle, inside, layer in sheets:
        yield box, handle, inside
    for box, handle, inside, layer in untitled:
        owners = [outer for outer, _, _, sheet_layer in sheets if sheet_layer==layer and encloses(outer, box)]
        if len(owners)==1:
            # A drawing field can exclude the title strip. Independent fields in
            # the same border still need their own sheet identities.
            siblings = [b for b, _, _, other_layer in untitled if layer==other_layer and encloses(owners[0], b)]
            if all(encloses(box, b) or encloses(b, box) for b in siblings):
                continue
        yield box, handle, inside


def frames(model, *, require_height=True, allow_empty=False):
    rectangles, notes = [], []
    for entity in model:
        if not source_visible(entity):
            continue
        kind, attr = entity.dxftype(), entity.dxf
        if kind in ('MTEXT', 'TEXT'):
            notes.append((attr.handle, entity.plain_text().strip(), list(attr.insert)[:2]))
        if kind != 'LWPOLYLINE' or not re.search(r'图框|图纸框|PUB_TITLE|BORDER', attr.layer, re.I):
            continue
        box = rectangle_bounds(entity, allow_retraced_start=True)
        if box is not None:
            rectangles.append((box, attr.handle, attr.layer.casefold()))
    result, unresolved = [], []
    for box, handle, inside in sheet_borders(rectangles, notes):
        identities = {i for _,v,_ in inside if (i:=plan_title_identity(v)) and i[0]=='floor'}
        heights = [(h,m) for h,v,_ in inside if (m:=re.fullmatch(r'层高\s*[:：=]?\s*(\d+(?:\.\d+)?)\s*(mm|毫米|m|米)',v,re.I))]
        has_roof = any(plan_title_identity(text) == ('roof',) for _, text, _ in inside)
        if has_roof and not identities:
            continue  # A positively identified non-storey sheet.
        if has_roof or len(identities)!=1 or (require_height and len(heights)!=1):
            unresolved.append(f'{handle}（楼层 {sorted(n for _, n in identities)}，层高注记 {len(heights)}）')
            continue
        floor = next(iter(identities))
        titles = [h for h,v,_ in inside if plan_title_identity(v)==floor]
        row = dict(floor=floor[1], frame=handle, bounds=box, titles=titles)
        if len(heights)==1:
            hh,m=heights[0]
            row.update(heightSource=hh,heightMM=float(m[1])*(1000 if m[2].lower() in ('m','米') else 1))
        result.append(row)
    if unresolved:
        raise ValueError('待核图框无法唯一归层或确定层高：' + '、'.join(unresolved))
    if (not result and not allow_empty) or len({r['floor'] for r in result})!=len(result):
        raise ValueError('原图框、楼层名与带单位层高无法唯一对应')
    return sorted(result,key=lambda r:r['floor'])


def measured_swings(entities):
    """Aperture is measured between supported jambs. Arcs identify the hinged leaves."""
    planes={}
    for ent in entities:
        kind=ent.dxftype()
        a=ent.dxf
        if kind=='LINE':
            if abs(a.start.z-a.end.z)>.001:continue
            z=a.start.z
        elif kind in ('LWPOLYLINE','ARC'):
            if abs(abs(a.extrusion.normalize().z)-1)>1e-10:continue
            z=ent.ocs().to_wcs(a.center if kind=='ARC' else (0,0,a.elevation)).z
        else:continue
        planes.setdefault(round(z,3),[]).append(ent)
    return [dict(row,planeZ=z) for z,items in planes.items() for row in swings_in_plane(items)]


def swings_in_plane(entities):
    lines, arcs, leaf_boxes = [], [], []
    protected = re.compile(r'家具|家私|陈设|FURN|图框|TITLE|文字|AXIS|标注',re.I)
    for ent in entities:
        a=ent.dxf
        if not source_visible(ent) or protected.search(a.layer):
            continue
        if ent.dxftype()=='LINE':
            p,q=list(a.start)[:2],list(a.end)[:2]
            lines.append((p,q,a.handle,a.layer))
        elif ent.dxftype()=='ARC' and 55<=(a.end_angle-a.start_angle)%360<=125:
            arcs.append((tuple(ent.ocs().to_wcs(a.center))[:2],tuple(ent.start_point)[:2],tuple(ent.end_point)[:2],a.handle,a.layer))
        elif ent.dxftype()=='LWPOLYLINE' and (ent.closed or len(ent)>4):
            pts=list(ent.vertices_in_wcs())
            box=envelope(pts)
            spans=[box[i+2]-box[i] for i in (0,1)]
            if len(pts) in (4,5) and 10<=min(spans)<=85 and max(spans)>=180:
                leaf_boxes.append((box,a.handle,a.layer))
    choices=[]
    for ai,ci in ((0,1),(1,0)):
        caps=[(p[ai],*sorted((p[ci],q[ci])),h,layer) for p,q,h,layer in lines
              if abs(p[ai]-q[ai])<.1 and 75<=abs(p[ci]-q[ci])<=450]
        faces=[(p[ci],p[ai],q[ai],layer) for p,q,_,layer in lines if abs(p[ci]-q[ci])<.1]
        for left,right in combinations(sorted(caps),2):
            lo,hi=left[0],right[0]
            if not 500<=hi-lo<=6000 or left[4]!=right[4] or max(abs(left[i]-right[i]) for i in (1,2))>.1:
                continue
            layer=left[4]
            def supported(cap):
                return any(l==layer and min(abs(c-cap[1]),abs(c-cap[2]))<.1
                           and min(abs(x-cap[0]),abs(y-cap[0]))<.1
                           and (min(x,y)<lo-.1 or max(x,y)>hi+.1) for c,x,y,l in faces)
            if not supported(left) or not supported(right):
                continue
            leaves=[]
            for box,leaf,leaf_layer in leaf_boxes:
                if leaf_layer!=layer or box[ai]<lo-.2 or box[ai+2]>hi+.2 or box[ai+2]-box[ai]>85:
                    continue
                ends=(box[ci],box[ci+2])
                if min(abs(t-edge) for t in ends for edge in left[1:3])>.2:
                    continue
                mid=(left[1]+left[2])/2
                free=max(ends,key=lambda t:abs(t-mid))
                arcs_here=[]
                for c,p,q,h,l in arcs:
                    if l!=layer or not lo-.2<=c[ai]<=hi+.2 or not left[1]-130<=c[ci]<=left[2]+130:
                        continue
                    dist=min(math.hypot(max(box[ai]-v[ai],0,v[ai]-box[ai+2]),v[ci]-free) for v in (p,q))
                    if dist<=45 and all(lo-75<=v[ai]<=hi+75 for v in (p,q)):
                        arcs_here.append((dist,h))
                if len(arcs_here)==1:
                    leaves.append(dict(leaf=leaf,arc=arcs_here[0][1],leafBounds=box,hingeStation=(box[ai]+box[ai+2])/2,
                                       side=1 if free>mid else -1))
            if leaves and min(min(abs(v['hingeStation']-lo),abs(v['hingeStation']-hi)) for v in leaves)<=85:
                choices.append(dict(axis='H' if ai==0 else 'V',center=(left[1]+left[2])/2,lo=lo,hi=hi,
                                    widthMM=hi-lo,thicknessMM=left[2]-left[1],jambs=[left[3],right[3]],leaves=leaves))
    used=set()
    doors=[]
    for row in sorted(choices,key=lambda r:r['widthMM']):
        handles={l['arc'] for l in row['leaves']}
        if not handles & used:
            doors.append(row)
            used.update(handles)
    return doors


def radial_stairs(model, roster):
    circles={}
    lines=[]
    for entity in model:
        if not source_visible(entity):
            continue
        a=entity.dxf
        if re.search(r'家具|FURN|文字|图框|TITLE',a.layer,re.I):
            continue
        if entity.dxftype()=='ARC':
            if abs(abs(a.extrusion.normalize().z)-1)>1e-10:continue
            center=entity.ocs().to_wcs(a.center)
            key=(round(center.x,2),round(center.y,2),round(center.z,3),a.layer)
            start,end=entity.start_point-center,entity.end_point-center
            if a.extrusion.z<0:start,end=end,start
            circles.setdefault(key,[]).append((a.radius,a.handle,math.degrees(math.atan2(start.y,start.x)),
                                                (a.end_angle-a.start_angle)%360))
        elif entity.dxftype()=='LINE':
            lines.append((a.start,a.end,a.handle,a.layer))
    result=[]
    for (x,y,z,layer),curves in circles.items():
        radii={round(c[0],2) for c in curves}
        if len(radii)<2 or max(radii)-min(radii)<400:
            continue
        spokes={}
        for p,q,handle,lay in lines:
            if lay!=layer or max(abs(p.z-z),abs(q.z-z))>.01:continue
            u,v=(p.x-x,p.y-y),(q.x-x,q.y-y)
            r,s=math.hypot(*u),math.hypot(*v)
            if min(r,s)<1 or abs(r-s)<400 or max(min(abs(n-a) for a in radii) for n in (r,s))>.1:
                continue
            if abs(u[0]*v[1]-u[1]*v[0])/max(r,s)>.1 or u[0]*v[0]+u[1]*v[1]<=0:
                continue
            key=(round(min(r,s),1),round(max(r,s),1))
            angle=round(math.degrees(math.atan2(u[1],u[0]))%360,2)%360
            if not all(any(abs(radius-length)<=.1 and (angle-start+.011)%360<=span+.022
                           for radius,_,start,span in curves) for length in (r,s)):continue
            spokes.setdefault(key,{}).setdefault(angle,[]).append(handle)
        for (inner,outer),by_angle in spokes.items():
            if len(by_angle)<4:continue
            floors=[f['floor'] for f in roster if point_inside(f['bounds'],(x,y))]
            if len(floors)==1:
                result.append(dict(floor=floors[0],center=[x,y],insideRadiusMM=inner,outsideRadiusMM=outer,
                    sourceCurves=[h for r,h,start,span in curves if min(abs(r-inner),abs(r-outer))<=.1
                                  and any((angle-start+.011)%360<=span+.022 for angle in by_angle)],radialStations=[dict(angle=angle,handles=by_angle[angle])
                    for angle in sorted(by_angle)],nativeReplacementVerified=False))
    return result


def inspect(source, dxf, unit_basis=None):
    import ezdxf
    doc=ezdxf.readfile(dxf)
    digest=file_hash(source)
    if doc.units!=4 and not (unit_basis and unit_basis.get('sourceSHA256')==digest
           and unit_basis.get('unitMM')==1 and str(unit_basis.get('basis','')).strip()):
        raise ValueError('线稿单位与毫米不一致，需提供与本张原 DWG 指纹相符的毫米采用依据')
    model=doc.modelspace()
    roster=frames(model)
    doors=measured_swings(model)
    for row in doors:
        pair=[(row['lo']+row['hi'])/2,row['center']]
        point=pair if row['axis']=='H' else pair[::-1]
        floors=[v['floor'] for v in roster if point_inside(v['bounds'],point)]
        if len(floors)!=1:
            raise ValueError('门洞不能唯一定位到源图幅 '+str(row['jambs']))
        row['floor']=floors[0]
    return dict(contract='plan.framed-linework.v1',sourceSHA256=digest,
                readbackSHA256=file_hash(dxf),drawingUnits=doc.units,unitBasis=unit_basis,floors=roster,
                hingedOpenings=doors,radialStairs=radial_stairs(model,roster),nativeConstructionVerified=False)


@cad_serial_guard()
def export_original(source, directory, machine):
    from plan_skill_scope import require_plan_inputs
    require_plan_inputs(source, directory)
    directory.mkdir(parents=True,exist_ok=False)
    source=Path(source).resolve(strict=True)
    digest=file_hash(source)
    copy=directory/'input.dwg'
    shutil.copyfile(source,copy)
    script=directory/'export.scr'
    script.write_text('(setvar "FILEDIA" 0)\n(command "_.DXFOUT" (strcat (getvar "DWGPREFIX") "source.dxf") "16")\n',encoding='ascii')
    console=Path(machine['acadPath']).with_name('accoreconsole.exe')
    with (directory/'export.log').open('wb') as log:
        result=subprocess.run([str(console),'/i',str(copy),'/s',str(script)],cwd=directory,
                              stdout=log,stderr=subprocess.STDOUT,timeout=100)
    if result.returncode or file_hash(source)!=digest:
        raise ValueError('原图或原始 CAD 导出凭据异常')
    return directory/'source.dxf'


def read_original(source, directory, machine, unit_basis=None):
    return inspect(source, export_original(source, directory, machine), unit_basis)


def compare_openings(survey, saved, offset):
    """Match independent native jamb grips to original jambs and measure open-leaf reach."""
    if not saved.get('readOnly') or len(offset)<2:
        raise ValueError('需要重开 DWG 的只读事实和源图复制变换')
    native=[r for r in saved['entities'] if not r.get('owner') and r.get('space')=='model'
            and r.get('type') in ('TDbOpening','TDbGroupOpening') and r.get('visible')]
    results=[]
    for o in survey['hingedOpenings']:
        ai=0 if o['axis']=='H' else 1
        ci=1-ai
        matches=[]
        for r in native:
            g=r.get('openingInk',{}).get('grips',[])
            if len(g)<3:continue
            ends=sorted([g[1][ai]-offset[ai],g[2][ai]-offset[ai]])
            if max(abs(ends[0]-o['lo']),abs(ends[1]-o['hi']),
                   abs(g[0][ci]-offset[ci]-o['center']))<=.1:
                matches.append(r)
        row=dict(floor=o['floor'],sourceJambs=o['jambs'],widthMM=o['widthMM'],
                 sourceLeafCount=len(o['leaves']),nativeMatches=[r['id'] for r in matches])
        if len(matches)==1 and len(o['leaves'])==1:
            leaf=o['leaves'][0]
            bb=leaf['leafBounds']
            edge=bb[ci+2] if leaf['side']==1 else bb[ci]
            reach=(edge-o['center'])*leaf['side']
            straight=matches[0]['openingInk']['straight']
            if straight:
                saved_reach=max((v[ci]-offset[ci]-o['center'])*leaf['side'] for seg in straight for v in seg)
                row.update(sourceReachMM=reach,savedReachMM=saved_reach,reachDeltaMM=saved_reach-reach,
                           sourceSideReachMatches=abs(saved_reach-reach)<=.1)
        results.append(row)
    used={h for r in results for h in r['nativeMatches']}
    return dict(sourceSHA256=survey['sourceSHA256'],drawingSHA256=saved['drawingSHA256'],doors=results,
                unassignedNative=[r['id'] for r in native if r['id'] not in used])


def confirmed_uniform_height(survey, adoption):
    if not adoption:
        return None
    handles = sorted(tuple(sorted(o['jambs'])) for o in survey['hingedOpenings'])
    value = adoption.get('heightMM')
    if (adoption.get('sourceSHA256') != survey['sourceSHA256'] or
            adoption.get('basis') != 'user-confirmed' or not handles or
            sorted(tuple(sorted(pair)) for pair in adoption.get('sourceJambs', [])) != handles or
            type(value) not in (int, float) or not math.isfinite(value) or value <= 0):
        raise ValueError('门洞洞高依据须关联本份原图和逐樘门洞')
    return value


if __name__=='__main__':
    from plan_skill_scope import activate_plan_process
    activate_plan_process()
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('source','out'):
        parser.add_argument('--'+name,type=Path,required=True)
    parser.add_argument('--unit-basis',type=Path)
    parser.add_argument('--door-height-basis',type=Path)
    parser.add_argument('--work',type=Path,required=True)
    parser.add_argument('--machine',type=Path,default=Path(__file__).resolve().parents[1]/'host/machine.json')
    args=parser.parse_args()
    if args.out.suffix.lower() != '.json' or args.out.exists() or args.out.resolve() == args.source.resolve():
        parser.error('原图读取报告须使用新的 .json 文件')
    basis=json.loads(args.unit_basis.read_text(encoding='utf-8-sig')) if args.unit_basis else None
    result=read_original(args.source,args.work,json.loads(args.machine.read_text(encoding='utf-8-sig')),basis)
    if args.door_height_basis:
        adoption=json.loads(args.door_height_basis.read_text(encoding='utf-8-sig'))
        confirmed_uniform_height(result,adoption)
        result['doorHeightAdoption']=adoption
    with args.out.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
