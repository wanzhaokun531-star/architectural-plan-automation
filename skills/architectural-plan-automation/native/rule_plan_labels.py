"""Bind existing P0, writer, independent reopen and plotted sheet checks to named rules."""
from collections import Counter
from math import dist
from pathlib import Path

from plan_runtime_identity import read, digest
from rule_observations import values, parts
from rule_axis_scope import report, in_view


def historical_prefixes(audit, directory, proofs):
    """Only historical P0 records lack the per-handle projection. Use the same checker."""
    from p0_review import from_basis, source_rows
    from p0_lineage import business_rows
    from p0_openings import check
    from p0_evidence_verifier import ordinary_exterior_numbers
    basis = audit.b
    if not basis.get('sourceSurvey') or not basis.get('p0Evidence'):
        return {}
    survey = directory / basis['sourceSurvey']
    if not survey.is_file() or not (directory/basis['p0Evidence']['path']).is_file():
        return {}
    evidence, path = from_basis(basis, directory/'review-basis.json')
    receipt = survey.parent/'receipt.json'
    if (digest(survey)!=audit.p0.get('surveySHA256') or digest(path)!=audit.p0.get('evidenceSHA256')
            or digest(receipt)!=audit.guard.get('surveyReceiptSHA256')
            or audit.p0.get('sourceSHA256')!=basis['sourceSHA256']):
        raise ValueError('门窗回放的原始体检、项目依据或测读回执不匹配')
    for p in (survey, path, receipt):
        proofs[str(p)] = digest(p)
    original = source_rows(survey,basis['sourceSHA256'])
    guard = evidence['_referenceGuard']
    inputs = dict(evidence['openings'],storeyRegistration=evidence.get('offsetAxisStoreys') or {})
    facts = {}
    check(business_rows(original,guard),business_rows(list(audit.raw.values()),guard),inputs,
          ordinary_numbers=ordinary_exterior_numbers(evidence),prefix_audit=facts)
    return facts


def collect_inputs(audit,writer,basis_directory,replay,proofs):
    from p0_lineage import fingerprint
    result = dict(prefixes=audit.p0.get('openingPrefixAudit',{}), historical=False)
    if not audit.guard:
        return result
    if audit.p0.get('sourceSHA256') and audit.p0['sourceSHA256']!=audit.guard.get('rootSourceSHA256'):
        raise ValueError('逐条文字核查的来源与项目依据不符')
    if basis_directory:
        directory = Path(basis_directory)
        from rule_sill_inputs import survey_kinds, sill_hints
        result['openingGraphics'] = survey_kinds(audit,directory,proofs)
        if replay and audit.p0 and 'openingPrefixAudit' not in audit.p0:
            result.update(prefixes=historical_prefixes(audit,directory,proofs),historical=True)
        if (audit.b.get('p0Evidence') and audit.p0.get('evidenceSHA256')
                and (directory/audit.b['p0Evidence']['path']).is_file()):
            from p0_review import from_basis
            evidence, path = from_basis(audit.b, directory/'review-basis.json')
            if digest(path) != audit.p0['evidenceSHA256']:
                raise ValueError('偏墙原生复核与项目依据指纹不符')
            proofs[str(path)] = digest(path)
            result['offsetFacts'] = evidence.get('offsetWallAxes') or []
        decision = directory/'approved-decisions.json'
        if decision.is_file() and audit.guard.get('decisionsSHA256'):
            document = read(decision)
            if fingerprint(document)!=audit.guard['decisionsSHA256']:
                raise ValueError('项目说明与冻结决策不一致')
            result['notes'] = (document.get('sheetGraphics') or {}).get('texts',[])
            from rule_section_index import detail_hints
            result['detailHints'] = detail_hints(document)
            result['detailInputs'] = {k:document.get(k) for k in
                                      ('rooms','holeRegions','constructionDepth','outdoorSteps','drainageZones')}
            result['axisInputs'] = dict(axes=document.get('axes'), rooms=document.get('rooms'),
                stations=document.get('measuredStations'), lines=(document.get('sheetGraphics') or {}).get('lines'))
            from rule_window_details import finish_references
            result['finishReferences'] = finish_references(document)
            result['sillHints'] = sill_hints(document)
            result['windowAssignments']=(document.get('openings') or {}).get('dimensions') or {}
            result['componentNotes'] = {x['sourceHandle']:x['basis'] for x in
                (document.get('confirmedComponents') or {}).get('columns',[])
                if x.get('sourceHandle') and x.get('basis') and x.get('disposition')=='exclude_non_column'}
            proofs[str(decision)] = digest(decision)
    if writer:
        plan = writer.parent/'prepared-plan.json'
        if plan.is_file():
            resources = read(writer/'receipt.json').get('resourceSHA256',{})
            expected = resources.get('plan.json')
            if expected and expected!=digest(plan):
                raise ValueError('本次写入的普通说明清单指纹不一致')
            if expected:
                proofs[str(plan)] = expected
                prepared = read(plan)
                result['prepared'] = prepared.get('texts',[])
                result['noticeRepairs']=prepared.get('noticeRepairs',[])
                for op in result['noticeRepairs']:
                    layout,field=op['layout'],op['kind']
                    if (field not in ('bottomStripReplacements','titleblockAttributes')
                            or op['word'] not in ('待核','待确认','待调整')):
                        raise ValueError('提示返修超出文字范围')
                    for sheets in (audit.sheets,prepared.get('depthPaperSheets',[])):
                        hits=[s for s in sheets if s.get('layout')==layout]
                        if len(hits)!=1 or (hits[0].get(field) or {}).get(op['key'])!=op['word']:
                            raise ValueError('提示返修与冻结图幅或实际任务不一致')
                result['noticePlanSHA256']=expected
                result['sheetPlan'] = {k:prepared.get(k) for k in
                                       ('donors','dimensions','axes','kitchenBathHoles')}
                result['templateSHA256'] = resources.get('平面标注.dwg')
    if audit.pdf:
        receipt = read(audit.plots/'result.json')
        if 'viewports.json' in receipt['products']:
            views = audit.plots/'viewports.json'
            proofs['plots/viewports.json'] = digest(views)
            result['views'] = read(views)
    return result


def opening_categories(rows,audit,emit):
    from p0_openings import _CODE
    classes = audit.label_inputs.get('prefixes',{})
    if not classes:
        return
    entry = {str(x['handle']).upper():x for x in (audit.b.get('constructionDepth') or {}).get('entryDoorFMD',[])
             if x.get('handle')}
    expected = {x['handle']:x for x in audit.b.get('captions',[]) if x.get('number')}
    measured, errors, pending = {}, [], []
    for h in sorted(set(expected)|set(entry)):
        item = classes.get(h)
        obj = audit.model.get(h,{})
        if not item:
            pending.append(h)
            continue
        number = obj.get('openingLabel')
        shown = [s for s in values(obj) if _CODE.fullmatch(s)]
        prefix = item['expected']
        code = _CODE.fullmatch(number or '')
        measured[h] = dict(item,visible=shown,adoptedNumber=expected.get(h,{}).get('number'),
                           entryDoor=entry.get(h),actual=number)
        if entry.get(h,{}).get('pending') or expected.get(h,{}).get('needsConfirmation'):
            pending.append(h)
            continue
        if (not code or code.group(1)!=prefix or number!=item['native'] or
                number not in shown or set(shown)!={number} or set(item['labels'])!={number} or
                (h in expected and expected[h]['number']!=number) or
                (h in entry and (prefix!='FMD' or entry[h].get('number',number)!=number))):
            errors.append(h)
    if measured or pending:
        report(rows,emit,'O04','opening-category-prefix',
               dict(openings=measured, historicalP0Projection=audit.label_inputs['historical'],
                    unresolved=sorted(pending)),set(measured)|set(pending),errors,pending,
               '复用源墙内外侧、原生类别和门型采用记录，对照天正自身号、图面号码及入户门表。未核复杂组合分段及非标准编码。')


def layouts_for(obj,views):
    """Clipped footprint in an active paper viewport, not a claim about PDF glyphs."""
    from plotted_caption_heights import active_views, project
    if not views or not obj.get('bounds'):
        return None
    hits = []
    for layout in views:
        try:
            active = active_views(views,layout)
        except ValueError:
            return None
        for view in active:
            if obj.get('visibleForPlot',True) and project(obj['bounds'],view,0,[obj.get('layer')]):
                hits.append(layout)
                break
    return sorted(hits)


def note_key(note):
    return (note.get('value'),tuple((note.get('p') or [])[:2]),note.get('layer'),note.get('height'))


def project_notes(rows,audit,emit):
    inp = audit.label_inputs
    if not inp.get('notes') or 'prepared' not in inp:
        return {}
    floors = audit.guard.get('floors',[])
    layouts = {f['view']:f.get('layout') for f in floors if f.get('view') is not None}
    planned = Counter(note_key(x) for x in inp['prepared'])
    created = audit.account.get('created',{})
    if not created:
        return {}
    matched, errors, pending = {}, [], []
    for i,record in enumerate(inp['notes']):
        key = note_key(record)
        text,pt,layer,height = key
        if not text or len(pt)!=2 or not layer or not height:
            continue
        ref = 'texts['+str(i)+']'
        layout = layouts.get(in_view(pt,floors))
        hits = [h for h,o in audit.model.items() if h in created and o['type'] in ('AcDbText','AcDbMText','TDbText')
                and o.get('layer')==layer and o.get('textInsertion') and dist(o['textInsertion'][:2],pt)<=.01]
        if not planned[key] or len(hits)!=1 or hits[0] in matched:
            pending.append(ref)
            continue
        planned[key] -= 1
        h = hits[0]
        obj = audit.model[h]
        actual = ''.join(values(obj))
        leaf = parts(obj)
        projected = layouts_for(obj,inp.get('views'))
        matched[h] = dict(source=ref,text=text,actual=actual,layer=layer,point=pt,height=height,
                          type=obj['type'],viewports=projected,layout=layout)
        if obj['type']=='AcDbText' and (actual!=text or not leaf or
                abs(leaf[0].get('height',0)-height)>.01):
            errors.append(h)
        elif actual!=text or not layout or projected is None or layout not in projected:
            pending.append(h)
    if matched or pending:
        report(rows,emit,'B01','adopted-plan-notes',
               dict(notes=matched,unresolved=pending),list(matched)+pending,errors,pending,
               '核本单已采用的独立说明、实际写入计划及重开文字和视口。未验证构造材料及固定模板全部条文。')
    return matched


def native_roles(rows,audit,generated,notes,emit):
    links = generated.get('facts',{}).get('byKey',{})
    ledger = audit.account.get('ledger',{})
    if not ledger or not notes:
        return
    roles = {}
    bad, pending = [], []
    for h,note in notes.items():
        roles[h] = dict(role='note',type=note['type'],text=note['actual'])
    def require(h,role,kind):
        obj = audit.model.get(h,{})
        if h in roles or obj.get('type')!=kind:
            bad.append(h)
        roles[h] = dict(role=role,type=obj.get('type'),required=kind)
    for h,item in ledger.items():
        if item.get('operation')=='room':
            targets = item.get('replacements',[])
            if len(targets)!=1:
                pending.append(h)
            else:
                require(targets[0],'room','TDbText')
    for name,kind in [('dimensions','TDbDimension2'),('axes','TDbAxisLabelSet')]:
        for x in audit.b.get(name,[]):
            h = links.get(x['key'])
            if h:
                require(h,name,kind)
            else:
                pending.append(x['key'])
    for cap in audit.b.get('captions',[]):
        h = cap['handle']
        if cap.get('number'):
            obj = audit.model.get(h,{})
            if obj.get('type') not in ('TDbOpening','TDbGroupOpening','TDbCornerWin'):
                pending.append(h)
                continue
            if h in roles or cap['number']!=obj.get('openingLabel') or cap['number'] not in values(obj):
                bad.append(h)
            roles[h] = dict(role='opening',type=obj['type'],number=obj.get('openingLabel'))
    report(rows,emit,'N03','native-annotation-roles',dict(roles=roles,unresolved=pending),
           roles,bad,pending,'按用途区分独立说明与专用原生对象，核已绑定房名、尺寸、轴号及门窗自身号。未展开所有块属性。')


def vertical_core(rows,audit,source,emit):
    spec = audit.b.get('constructionDepth') or {}
    stairs = spec.get('stairs') or []
    roof = spec.get('topFloorStairToRoof')
    evidence = audit.ink.get('stairDirectionAudit',[])
    if type(roof)!=bool or not stairs or not evidence:
        return
    tops = [s for s in stairs if s.get('isTopFloor')]
    if not tops and all(type(s.get('floor')) in (int,float) for s in stairs):
        top = max(s['floor'] for s in stairs)
        tops = [s for s in stairs if s['floor']==top]
    errors, pending = [], []
    directions, archived = {}, {}
    for top in tops:
        h = top.get('handle')
        if not h or not top.get('expectedDirections'):
            continue
        target = top.get('goesToRoof')
        if target is None:
            target = roof
        expected = sorted(top['expectedDirections'])
        actual = sorted(x for x in values(audit.model.get(h,{})) if x in ('上','下'))
        plots = [x for x in evidence if x.get('handle')==h and x.get('layout')==top.get('layout')]
        observed = sorted(x.get('direction','') for x in plots)
        directions[h] = dict(layout=top.get('layout'),goesToRoof=target,expected=expected,
                             native=actual,plotted=plots)
        if target is False and '上' in actual+observed:
            errors.append(h)
        elif not actual or actual!=expected or actual!=observed or any(x.get('collisionIndices') for x in plots):
            pending.append(h)
    if not directions:
        return
    for c in audit.guard.get('changes',[]):
        h = c.get('handle')
        if c.get('approved') is not True or c.get('operation')!='modify' or not c.get('evidence'):
            continue
        old = source.get(h,{})
        if old.get('type') not in ('TDbText','AcDbText','AcDbMText'):
            continue
        purpose = str(c.get('purpose',''))
        if not any(k in purpose for k in ('留档','归档')) or not any(
                k in purpose for k in ('电梯','井位','屋面楼梯','地下室楼梯')):
            continue
        obj = audit.raw.get(h,{})
        expected = (c.get('expected') or {}).get('bounds')
        projected = layouts_for(obj,audit.label_inputs.get('views'))
        actual = obj.get('bounds')
        location = old.get('bounds')
        other = []
        if location and values(old):
            for ref,r in audit.model.items():
                if ref==h or r['type'] not in ('AcDbText','AcDbMText','TDbText') or not r.get('bounds'):
                    continue
                lo,hi = r['bounds']
                if (all(lo[i]<=location[1][i] and hi[i]>=location[0][i] for i in (0,1))
                        and values(r)==values(old)):
                    other.append(ref)
            pending.extend(other)
        archived[h] = dict(floor=c.get('floor'),source=values(old),actual=values(obj),overlappingCopies=other,
                           expected=expected,bounds=actual,viewports=projected,authority=c['evidence'])
        if not actual or not expected or not values(old) or projected is None:
            pending.append(h)
        elif (values(old)!=values(obj) or any(dist(p[:2],q[:2])>.01 for p,q in zip(actual,expected))):
            errors.append(h)
        elif projected:
            pending.append(h)
    report(rows,emit,'SE12','vertical-core-direction-and-archive',
           dict(topStairs=directions,archive=archived,unresolved=pending),
           set(directions)|set(archived),errors,pending,
           '核本单顶层去向、原生梯方向与实打关联，复核逐项批准留档的旧注记。未核其他楼梯通行，不据此删除构件。')


def notice_markers(rows,audit,emit):
    from plan_depth_strip_and_titleblock import _collect_bottom_strips, _strip_text_leaves
    spec = audit.b.get('constructionDepth') or {}
    if not audit.paper or not audit.ink.get('checkedLayouts') or not audit.depth:
        return
    notices = ('待确认','待调整','待核')
    configured = spec.get('pendingItems') or []
    by_layout = audit.depth.get('titleblockFieldsByLayout',{})
    sections = (spec.get('bottomStrip') or {}).get('requiredSections')
    from rule_notice_cells import compare_cells,repair_results,template_roles
    models,layouts = (_collect_bottom_strips(list(audit.model.values()),audit.paper,sections)
                      if sections else ([],[]))
    floor_views = audit.guard.get('floors',[])
    views = {f.get('layout'):f.get('view') for f in floor_views}
    pending, errors, details = [], [], {}
    open_issues = {(x.get('code'),x.get('reason')) for x in audit.depth.get('pendingItems',[])}
    listed = [x for x in configured if (x.get('code'),x.get('reason')) in open_issues]

    def counts(items,word):
        return {x['handle']:sum(t['value'].strip()==word for t in _strip_text_leaves(x)) for x in items}

    for sheet in audit.sheets:
        layout = sheet.get('layout')
        if not layout:
            continue
        fields = by_layout.get(layout,{})
        marked = {k:rec['value'] for k,rec in fields.items() if rec.get('value') in notices}
        replacements = {k:t for k,t in (sheet.get('bottomStripReplacements') or {}).items() if t in notices}
        requested = {k:t for k,t in (sheet.get('titleblockAttributes') or {}).items() if t in notices}
        for field,word in requested.items():
            if marked.get(field)!=word:
                pending.append(layout+'/'+field+'提示变化')
        if any(x.get('code')=='项目编号' for x in configured) and not fields.get('项目编号',{}).get('value'):
            pending.append(layout+'/项目编号缺读')
        if not marked and not replacements and not requested and not configured:
            continue
        titles = {}
        for field,word in marked.items():
            found = [x for x in listed if x['code']==field]
            titles[field] = dict(value=word,listed=bool(found))
            if not found or word=='待核':
                pending.append(layout+'/'+field)
        strips = {}
        for old,word in replacements.items():
            paper_hits = counts([x for x in layouts if x.get('layout')==layout],word)
            model_hits = counts([x for x in models if x.get('bounds') and views.get(layout) is not None
                         and in_view([(u+v)/2 for u,v in zip(*x['bounds'])],floor_views)==views[layout]],word)
            cells=compare_cells([x for x in models if x['handle'] in model_hits],
                                [x for x in layouts if x['handle'] in paper_hits],
                                word,sheet.get('mirrorToModelSpace'),
                                template_roles((getattr(audit,'label_inputs',{}) or {}).get('templateSHA256'),old))
            strips[old] = dict(expected=word,model=model_hits,paper=paper_hits,cells=cells)
            if cells['state']=='mismatch' and list(replacements.values()).count(word)==1:
                errors.append(layout+'/底栏结构标高单元格不符')
            elif cells['state']=='unbound' or list(replacements.values()).count(word)>1:
                pending.append(layout+'/底栏单元格归属')
            if not paper_hits or len(paper_hits)!=1 or (sheet.get('mirrorToModelSpace') and len(model_hits)!=1):
                pending.append(layout+'/底栏归属')
            elif not sum(paper_hits.values()) or (sheet.get('mirrorToModelSpace') and not sum(model_hits.values())):
                errors.append(layout+'/底栏提示缺失')
            elif word=='待核' or not any(word in str(x.get('reason','')) for x in listed):
                pending.append(layout+'/底栏提示')
        if layout not in audit.ink['checkedLayouts']:
            pending.append(layout+'/实打')
        details[layout] = dict(fields=titles,requested=requested,strip=strips)
    repair_results(audit,rows,details,errors,pending)
    if details or errors:
        report(rows,emit,'Q08','pending-notice-readback',
               dict(sheets=details,retainedItems=listed,unresolved=sorted(set(pending))),
               details,errors,pending,
               '核逐幅图签、底栏占位及待核清单。项目用语“待核”不自动视作“待确认”，按实测表格线、表头和房名核模型与纸空间单元格。')


def check_labels(rows,audit,source,generated,emit):
    if not source or not getattr(audit,'label_inputs',None) or not audit.guard:
        return
    opening_categories(rows,audit,emit)
    notes = project_notes(rows,audit,emit)
    native_roles(rows,audit,generated,notes,emit)
    vertical_core(rows,audit,source,emit)
    notice_markers(rows,audit,emit)
