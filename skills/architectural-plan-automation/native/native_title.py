"""Measured native titles and area superscripts. Shared by assembly and final review."""
import json
from functools import lru_cache
import re
from math import isfinite
from pathlib import Path
from plan_depth_titles import _norm, _area_text, _native_title_underline


@lru_cache(maxsize=1)
def heights():
    profile=json.loads((Path(__file__).resolve().parents[1]/'assets/annotation-template/standard.json').read_text('utf-8-sig'))['textProfiles']
    template=Path(__file__).resolve().parents[1]/'assets/annotation-template/construction-depth-template.json'
    ta=json.loads(template.read_text('utf-8-sig'))['titleAndArea']
    return ta['titleHeightMM'],ta['scaleHeightMM'],profile['general']['heightMM']


def uses_native_group(sheet):
    return 'areaSourceHandle' in sheet


def parts(r):
    return [p for p in (r.get('parts') or []) if p.get('kind')=='text' and p.get('visibleForPlot') is not False and _norm(p.get('value'))]


def area_value(r):
    return _area_text(''.join(p['value'] for p in parts(r))).replace('m²','㎡')


def style(p, height, u):
    return (p.get('style')=='FY_HZ' and abs(p.get('height',0)/u-height)<.05 and
            abs(p.get('width',0)-.7)<.01 and
            all(str(p.get(k,'')).lower().removesuffix('.shx')==v for k,v in
                [('font','tssdeng'),('bigfont','hztxt')]))


def area_ok(row, u=1):
    if row.get('type')!='TDbText' or row.get('visibleForPlot') is False:
        return False
    a=parts(row)
    count=0
    for i,p in enumerate(a):
        prev=a[i-1] if i else {}
        raised=i and prev['value'].endswith('m') and p['value']=='2'
        if not style(p,heights()[2]/(2 if raised else 1),u):
            return False
        if raised:
            count+=1
            l=prev.get('bounds')
            r=p.get('bounds')
            if not l or not r or not (0 < (r[0][1]-l[0][1])/u < 3.5 and -.1 <= (r[0][0]-l[1][0])/u <= 2):
                return False
    value=area_value(row)
    return count==value.count('㎡') and count>0 and len(re.findall(r'(?<![\d.])\d+\.\d{2}㎡',value))==count


def nominal_title_height(row,leaf,u=1):
    """Use T20 paper height. SimSun exploded DBText uses the font's Latin cap height."""
    props=(row.get('titleProbe') or {}).get('properties') or {}
    if not (u>0 and leaf.get('style')=='-宋体' and leaf.get('titleFace') in ('宋体','SimSun')
            and leaf.get('aci')==7 and abs(leaf.get('width',0)-1)<.01 and not leaf.get('bigfont')):
        return None
    key=next((k for k in ('Name','Scale') if leaf.get('value')==props.get(k+'Text')),None)
    if not key or props.get(key+'Style')!='-宋体':
        return None
    try:
        height=float(props[key+'Height'])
        ratio=leaf['height']/u/height
    except (KeyError,TypeError,ValueError,ZeroDivisionError):
        return None
    # Checked on the T20 2020 host for SimSun. A substituted SHX or wrong scale must fail.
    return height if .74<ratio<.77 else None


def title_ok(row,name,scale,u):
    leaves=parts(row)
    proof=row.get('titleProbe') or {}
    props=proof.get('properties') or {}
    if (len(leaves)!=2 or row.get('type')!='TDbDrawingName' or row.get('layer')!='DIM_SYMB'
            or not proof.get('verified') or props.get('DimStyle')!='国标' or props.get('ShowScale')!='是'
            or props.get('TextColor')!='7' or props.get('NameText')!=name or props.get('ScaleText')!=scale):
        return False
    try:
        if not (abs(float(props['Scale'])-u)<.001 and abs(float(props['SpaceCoef'])-.6)<.001):
            return False
    except (KeyError,TypeError,ValueError):
        return False
    for value,h in zip([name,scale],heights()):
        if not any(p['value']==value and abs((nominal_title_height(row,p,u) or 0)-h)<.01 for p in leaves):
            return False
    return _native_title_underline(row,_norm(name))


def model_matches(row, target):
    if not row or not row.get('bounds') or not title_ok(row,target['title'],target['scale'],target['units']):
        return False
    return all(abs(a-b)<.06 for a,b in zip(row['bounds'][0],target['anchor']))


def bind_titles(depth, rows, changes):
    src={r['handle']:r for r in rows}
    edits={}
    blocked={r['handle'] for r in changes}
    for sheet in (depth.get('titleAndArea') or {}).get('sheets',[]):
        title=sheet.get('drawingTitle')
        if not title:
            continue
        if heights()!=(5.,3.5,4.):
            raise ValueError('原生图名写入版本和字高策略不符')
        h=sheet.get('titleSourceHandle')
        if h in blocked or src.get(h,{}).get('type')!='TDbDrawingName':
            raise ValueError('图幅缺独立保留的 TDbDrawingName 原型 '+str(sheet.get('layout')))
        if sheet.get('areaTexts'):
            seed=sheet.get('areaSourceHandle')
            if seed in blocked or src.get(seed,{}).get('type')!='TDbText':
                raise ValueError('图幅缺保留的 TDbText 面积原型 '+str(sheet.get('layout')))
        sheet.setdefault('mirrorToModelSpace',bool((depth.get('bottomStrip') or {}).get('requireModelVisibility',False) and sheet.get('modelOrigin')))
        if not sheet['mirrorToModelSpace']:
            continue
        origin=sheet.get('modelOrigin')
        u=sheet.get('titleModelUnitsPerPaperMM',0)
        at=sheet.get('titleAt')
        if h in edits or not origin or not at or min(len(origin),len(at))<2 or not isfinite(u) or u<=0:
            raise ValueError('须逐幅绑定不同原图图名、定位点和模型单位 '+h)
        edits[h]=dict(title=title,scale=sheet.get('drawingScale') or '1:100',units=u,
                      anchor=[origin[i]+at[i]*u for i in (0,1)])
    return edits




def clear_south_dimension(sheet,panel,dimensions,axes=()):
    '''Reserve 8 mm for the GB title and 2 mm above it, in plotted coordinates.'''
    anchor=sheet.get('titleAt')
    center=panel.get('center')
    units=sheet.get('titleModelUnitsPerPaperMM')
    py=panel.get('paperY')
    if not (anchor and center and units and units>0 and py and anchor[1]<py):
        return
    left=panel['paperX']-max(25,3*len(sheet.get('drawingTitle',''))+10)
    right=2*panel['paperX']-left
    sheet.pop('titlePlacement',None)
    candidates=[]
    outer_left=outer_right=panel['paperX']
    for dim in dimensions:
        base=dim.get('baseline')
        points=dim.get('points')
        if not base or not points or dim.get('side')!='south' or dim.get('role')!='total':
            continue
        y=py+(base[1]-center[1])/units
        xs=[panel['paperX']+(p[0]-center[0])/units for p in points]
        if (py-panel['height']/2<=y<py and anchor[1]<=y<anchor[1]+10 and
                min(xs)<=right and max(xs)>=left):
            candidates.append(y-10)
            outer_left=min(outer_left,min(xs))
            outer_right=max(outer_right,max(xs))
    if not candidates:
        return
    strip=sheet.get('bottomStripBox') or []
    lines=len(sheet.get('areaTexts') or [])
    depth=6*lines+.5 if lines else 0
    # Try the vacant end of the chain on the same sheet. Keep the title, scale
    # and all area lines together. No changes to the viewport or dimension.
    def span(text,height):
        return sum(1 if ord(c)>255 else .6 for c in text)*height
    width=max([span(sheet.get('drawingTitle',''),5.6)+14,40]+[
        span(t,3.0) for t in sheet.get('areaTexts',[])])
    if len(strip)==4 and strip[0]>=panel['paperX'] and sheet.get('bottomStripOrientation')=='vertical':
        left_limit=panel['paperX']-panel.get('width',0)/2
        right_limit=strip[0]
        allowed=[('right',outer_right+8,right_limit-5),
                 ('left',left_limit+5,outer_left-8)]
        for side,lo,hi in allowed:
            if hi-lo<width+2:
                continue
            x=(lo+hi)/2
            y=max(min(candidates)+16,7+depth)
            if y+10>=min(py,strip[3]):
                continue
            # Reject conflicts with the other chains and axis circles on the sheet.
            zone=[x-width/2-1,y-depth-1,x+width/2+1,y+9]
            def hits(x1,y1,x2,y2):
                return x2>=zone[0] and x1<=zone[2] and y2>=zone[1] and y1<=zone[3]
            def paper(pt):
                return (panel['paperX']+(pt[0]-center[0])/units,py+(pt[1]-center[1])/units)
            blocked=False
            for dim in dimensions:
                if not dim.get('baseline') or not dim.get('points'):
                    continue
                pts=list(map(paper,dim['points']))
                dx,dy=paper(dim['baseline'])
                if dim.get('orientation')=='horizontal':
                    if hits(min(p[0] for p in pts)-3,dy-4,max(p[0] for p in pts)+3,dy+4):
                        blocked=True
                elif hits(dx-4,min(p[1] for p in pts)-3,dx+4,max(p[1] for p in pts)+3):
                    blocked=True
            for axis in axes:
                if axis.get('centre'):
                    ax,ay=paper(axis['centre'])
                    if hits(ax-4,ay-4,ax+4,ay+4):
                        blocked=True
            if not blocked:
                sheet['titleCenterX']=x
                sheet['titleAt']=[anchor[0],y]
                sheet['titlePlacement']=dict(side=side,freeBand=[lo,hi],maxTop=y+9,minBottom=y-depth-1)
                return
    limit=7.0
    if len(strip)==4 and strip[0]<right and strip[2]>left:
        limit=max(limit,strip[3]+2)
    if min(candidates)-depth>=limit:
        sheet['titleAt']=[anchor[0],min(candidates)]


def inserted_title(sheet,model):
    if not sheet.get('insertTitleGroup'):
        return next((r for r in model if r.get('handle')==sheet.get('titleSourceHandle')),None)
    x=sheet['titleCenterX']
    o=sheet['modelOrigin']
    u=sheet['titleModelUnitsPerPaperMM']
    matches=[r for r in model if r.get('type')=='TDbDrawingName' and r.get('bounds')
             and r.get('visibleForPlot') is not False and r.get('handle')!=sheet.get('titleSourceHandle')
             and abs((sum(p[0] for p in r['bounds'])/2-o[0])/u-x)<.1
             and abs((r['bounds'][0][1]-o[1])/u-sheet['titleAt'][1])<.1
             and title_ok(r,sheet['drawingTitle'],sheet.get('drawingScale') or '1:100',u)]
    return matches[0] if len(matches)==1 else None


def audit_inserted(sheet,group,model,issue):
    layout=sheet['layout']
    actual=inserted_title(sheet,model)
    if not actual:
        issue('native-title-model',layout,'模型图名缺失、重复或未与视口居中')
    for tag,r in [('布局',group),('模型',actual)]:
        if r and (r.get('titleProbe') or {}).get('verified') is not True:
            issue('native-title-edit',r['handle'],tag+'图名及比例试改未核到原生文字')
    if abs(sum(p[0] for p in group['bounds'])/2-sheet['titleCenterX'])>.1:
        issue('native-title-center',layout,'图名偏离本层采用的整组中心')
    for item in model:
        if item.get('handle') in (sheet['titleSourceHandle'],sheet['areaSourceHandle']):
            issue('sheet-source-residual',item['handle'],'旧图名或面积源实例尚未退出')



def audit_frame(sheet,info,rows,issue):
    """Compare both inserted blocks, and scan model-space text even on non-plot layers."""
    layout=sheet['layout']
    u=sheet['titleModelUnitsPerPaperMM']
    origin=sheet['modelOrigin']
    paper=info.get('blocks') or []
    def same_bounds(r,ref):
        return (r.get('bounds') and ref.get('bounds') and
                all(abs((r['bounds'][j][i]-origin[i])/u-ref['bounds'][j][i])<.1
                    for j in (0,1) for i in (0,1)))
    for prefix in ('PLAN_DEPTH_STRIP_', 'PLAN_TITLEBLOCK_'):
        group=[g for g in paper if g.get('blockName','').startswith(prefix)]
        if len(group)!=1:
            issue('sheet-block-unique',layout,prefix+' 布局须有唯一独立实例')
            continue
        ref=group[0]
        mirrors=[r for r in rows if r.get('type')=='AcDbBlockReference'
                 and r.get('blockName')==ref['blockName'] and same_bounds(r,ref)]
        if len(mirrors)!=1:
            issue('sheet-block-mirror',layout,prefix+' 模型与布局未一一对应')
            continue
        mirror=mirrors[0]
        if mirror.get('visibleForPlot') is False or mirror.get('layer')!=ref.get('layer'):
            issue('sheet-block-layer',mirror['handle'],'模型对应块不可见或图层不符')
        for block in (mirror,ref):
            values=block.get('blockTexts') or block.get('texts',[])
            if prefix=='PLAN_TITLEBLOCK_':
                for value in [sheet['drawingTitle'],layout]:
                    if _norm(value) not in {_norm(s) for s in values}:
                        issue('sheet-frame-field',block['handle'],'缺少图签字段 '+value)
                continue
            leaves=block.get('blockParts') or block.get('parts') or []
            green=''.join(_norm(v['value']) for v in leaves if v.get('value') and v.get('aci')==3)
            for key,phrase in [('jambNoteMM','门垛均为'),('wallNoteMM','外墙砌体材料厚度为')]:
                if sheet.get(key) and not re.search(phrase+str(sheet[key])+r'(?!\d)',green):
                    issue('sheet-note-field',block['handle'],'说明字段与墙厚依据不符 '+phrase)
            if sheet.get('jambNoteMM') and not any(re.search(r'(%%c|Φ|φ)120(?!\d)',s,re.I) for s in values):
                issue('sheet-hole-size',block['handle'],'原图例 Φ120 被改写或缺失')
        if prefix!='PLAN_DEPTH_STRIP_':
            continue
        a,b=mirror['bounds']
        for r in rows:
            if r.get('handle')==mirror['handle']:
                continue
            # The border surrounds the entire drawing. Test actual WCS text leaves,
            # including those of a nested insert and non-plot reference layers.
            for leaf in (r.get('blockParts') or r.get('parts') or []):
                text=leaf.get('value') or ''
                if not ('建筑面积' in text or '平面图' in text):
                    continue
                bounds=leaf.get('bounds') or r.get('bounds')
                if not bounds:
                    issue('sheet-model-text-unlocated',r['handle'],'文字缺少边界 '+text)
                    break
                lo,hi=bounds
                if min(hi[0],b[0])>max(lo[0],a[0]) and min(hi[1],b[1])>max(lo[1],a[1]):
                    issue('sheet-model-overlap',r['handle'],layout+' 模型说明栏与旧文字相交')
                    break


def audit_sheet(sheet,texts,model,issue):
    layout=sheet.get('layout','')
    title,scale=sheet['drawingTitle'],sheet.get('drawingScale') or '1:100'
    shown=[r for r in texts if r.get('visibleForPlot') is not False]
    titles=[r for r in shown if r.get('type')=='TDbDrawingName']
    if len(titles)!=1 or not title_ok(titles[0],title,scale,1):
        issue('native-title-group',layout,'原生图名须唯一，实测正文、比例、字形及下划线须齐全')
        return
    group=titles[0]
    if any(_norm(v)==_norm(title) for r in shown if r.get('type') in ('AcDbText','AcDbMText','TDbText') for v in r.get('texts',[])):
        issue('native-title-duplicate',layout,'同页残留重复的普通文字图名')
    if not group.get('bounds'):
        issue('native-title-group',layout,'缺少图名边界')
        return
    if sheet.get('insertTitleGroup'):
        audit_inserted(sheet,group,model,issue)
    def center(r):
        return (r['bounds'][0][0]+r['bounds'][1][0])/2
    band=sheet.get('titlePlacement')
    def check_band(obj):
        if not band:
            return
        (x0,y0),(x1,y1)=obj['bounds']
        lo,hi=band['freeBand']
        if (x0<lo or x1>hi or y0<band['minBottom'] or y1>band['maxTop'] or
                (band['side']=='right' and x1>sheet['bottomStripBox'][0]-5)):
            issue('native-title-clearance',obj['handle'],layout+' 侧放图名或面积超出本侧空白范围')
    check_band(group)
    top=group['bounds'][0][1]
    for value in sheet.get('areaTexts',[]):
        raw=_area_text(value).replace('m²','㎡')
        found=[r for r in shown if r.get('type')=='TDbText' and area_value(r)==raw]
        if len(found)!=1 or not area_ok(found[0]) or not found[0].get('bounds'):
            issue('native-area-style',layout,'缺原生面积文字、两位小数、正确字体或真实上标 '+value)
            continue
        a=found[0]
        check_band(a)
        if abs(center(a)-center(group))>.1 or top-a['bounds'][1][1]<1.9:
            issue('native-area-position',a['handle'],'图名和面积未居中或行间净距不足')
        top=a['bounds'][0][1]
        if sheet.get('mirrorToModelSpace'):
            u=sheet.get('titleModelUnitsPerPaperMM',0)
            o=sheet.get('modelOrigin')
            matches=[r for r in model if u and o and r.get('type')=='TDbText' and r.get('bounds')
                     and area_value(r)==raw and area_ok(r,u)
                     and all(abs((r['bounds'][j][i]-o[i])/u-a['bounds'][j][i])<.1 for i in (0,1) for j in (0,1))]
            if len(matches)!=1:
                issue('native-area-model',layout,'模型与布局面积未逐行对应 '+value)
