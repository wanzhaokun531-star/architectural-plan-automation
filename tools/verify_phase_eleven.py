"""Read-only native/plot regression for acceptance of a previously issued check print."""
from argparse import ArgumentParser
from pathlib import Path
from collections import Counter
import numpy as np
import pymupdf as pdf
from verify_phase_seven import compare, rows, read, table, require, digest, MM
from verify_phase_ten import project_geometry
from plan_release_admission import verify_merged_print


def annotations(sheet):
    return [p for block in sheet['blocks'] for p in block['parts']
            if p.get('kind')=='text' and p.get('visibleForPlot',True)]


def paper_check(old,new,report,dest):
    layouts=report['layouts']
    merged=report['formalArtifacts']['mergedPDF']
    require(digest(new/merged['name'])==merged['sha256'],'merged SHA')
    verify_merged_print(new/merged['name'], new/'plots', layouts)
    before=read(old/'read-0/paper.json')
    after=read(new/'read-0/paper.json')
    lines=[]
    changes={'原图合计 360.86㎡（待核）':'原图合计 360.86㎡',
             '室外地坪暂按   -0.450':'室外地坪   -0.450',
             '阳台及露台完成面暂降 50':'阳台及露台完成面降 50'}
    with pdf.open() as out:
        for i,layout in enumerate(layouts,1):
            prior,current=annotations(before[layout]),annotations(after[layout])
            previous=Counter(r['value'] for r in prior)
            present=Counter(r['value'] for r in current)
            require(Counter(changes.get(r['value'],r['value']) for r in prior)==present,layout)
            require(present['未经签发不得用于施工']==1 and present['待核']>=1,layout+' draft')
            page=out.new_page(width=700,height=665)
            page.insert_text((15,25),layout+'  项目设计条件    左为上轮，右为本轮',fontname='china-s',fontsize=15)
            with pdf.open(old/'plots'/f'sheet-{i}.pdf') as left,pdf.open(new/'plots'/f'sheet-{i}.pdf') as right:
                pix=[]
                for j,doc in enumerate((left,right)):
                    img=doc[0].get_pixmap(dpi=300,colorspace=pdf.csGRAY)
                    pix.append(np.frombuffer(img.samples,dtype='uint8').reshape(img.height,img.width))
                    x=16+340*j
                    page.show_pdf_page(pdf.Rect(x,38,x+326,635),doc,0,clip=pdf.Rect(1003,91,1183,356))
                changed=pix[0]!=pix[1]
                other=changed.copy()
                for a,b in changes.items():
                    require(previous[a]==present[b]==1,layout+' title field')
                    coords=[r['bounds'] for r in prior+current if r['value'] in (a,b)]
                    xmin,ymin=np.min([r[0] for r in coords],axis=0)[:2]-1.25
                    xmax,ymax=np.max([r[1] for r in coords],axis=0)[:2]+1.25
                    f=300/25.4
                    ys=slice(round(img.height-f*ymax),round(img.height-f*ymin))
                    xs=slice(round(f*xmin),round(f*xmax))
                    n=int(np.count_nonzero(changed[ys,xs]))
                    require(n>0 and np.any(pix[1][ys,xs]<128),'blank change')
                    other[ys,xs]=False
                    lines.append([layout,a,b,n])
                require(not np.any(other),f'{layout} unexpected ink {np.count_nonzero(other)}')
            page.insert_text((16,651),report['drawingSHA256'],fontname='cour',fontsize=10)
        out.save(dest/'三幅图框实打对照.pdf',garbage=4,deflate=True)
    table(dest,'图框逐项.csv','布局 旧字段 本轮字段 300dpi变化像素数',lines)


def check(old,new,bundle,source,dest):
    compare(old,new,dest,bundle)
    r=read(new/'review.json')
    p0=read(new/'p0-independent.json')
    model=rows(new/'read-0')
    prior=rows(old/'read-0')
    require(not r['issues'] and not r['counts'] and p0['verified'] and not p0['issues']
            and r['independentP0']=='passed' and r['paperCollision']['status']=='已通过','technical review')
    require(r['releaseState']=='rejected' and not r['allRulesPassed'] and
            not r['releaseAdmission']['canPublish'] and not r.get('pendingAuthorization'),'review-only')
    require(p0['drawingSHA256']==r['drawingSHA256'] and digest(source)==p0['surveySHA256'],'model')
    require(p0['adoptedLayout']['baselineSHA256']==read(old/'review.json')['drawingSHA256'],'basis')
    changed=[h for h in model if model[h]!=prior[h]]
    require(len(changed)==3 and all(model[h]['layer']=='PUB_TITLE' for h in changed),'frame scope')
    require(len(model)==len(prior)==518,'model coverage')
    ev=read(bundle/'p0-evidence.json')
    adopted=read(Path(ev['layoutAdoption']['recordFile']))
    require(adopted['answers']==p0['adoptedLayout']['answers'],'confirmation')
    require(digest(Path(ev['layoutAdoption']['recordFile']))==p0['adoptedLayout']['recordSHA256'],'confirmation SHA')
    require(p0['openingPrefixAudit']['1652']['ordinaryApproval']=='M0924','door')
    walls=read(new/'walls/storey-wall-height-readback.json')
    require(walls['outputSHA256']==r['drawingSHA256'] and walls['verified'] and len(walls['walls'])==82,'wall readback')
    captions=read(new/'plotted-caption-heights.json')
    require(captions['drawingSHA256']==r['drawingSHA256'] and len(captions['captions'])==46,'caption plot')
    require(len(read(new/'indoor-ac-print.json'))==11 and not read(new/'indoor-ac-check.json')['issues'],'AC print')
    originals={x['handle']:x for x in read(source)['objects']}
    depth=read(bundle/'review-basis.json')['constructionDepth']
    project_geometry(dest,model,originals,depth,read(bundle.parent/'project11/inputs.json'))
    detail=[]
    for w in adopted['walls']:
        h=w['handle']
        require(w['height']==model[h]['wallHeight']==prior[h]['wallHeight'],'wall '+h)
        detail.append([h,w['floor'],originals[h]['wallHeight'],prior[h]['wallHeight'],model[h]['wallHeight']])
    table(dest,'四段墙高.csv','墙 楼层 源属性mm 上轮深化mm 本次重开mm',detail)
    table(dest,'平面采用.csv','范围 采用原文',adopted['answers'].items())
    print(r['counts'],r['releaseState'],len(r['pendingItems']),r['drawingSHA256'])
    paper_check(old,new,r,dest)


if __name__=='__main__':
    ap=ArgumentParser()
    for name in ('old','new','bundle','source','dest'):
        ap.add_argument(name,type=Path)
    check(**vars(ap.parse_args()))
