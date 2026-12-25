"""Offline verification index. Rasterizes existing marked PDF pages for inspection only."""
import argparse
import base64
import csv
from html import escape
from pathlib import Path

import pymupdf
from verify_phase_one import digest,read,require


def index(folder):
    result=read(folder/'第六阶段实测.json')
    base=result['final']
    qa=Path(base['audit'])
    doc=read(qa/'review.json')
    require(doc['releaseState']=='rejected' and digest(base['drawing'])==base['sha'],'not a rejected candidate')
    marked=Path(base['diagnostic'])
    require(digest(marked)==doc['diagnosticPreview']['sha256'],'preview identity')
    def png(page,scale):
        raw=page.get_pixmap(matrix=pymupdf.Matrix(scale,scale),alpha=False).tobytes('png')
        return 'data:image/png;base64,'+base64.b64encode(raw).decode()
    def records(name):
        with (folder/name).open(encoding='utf-8-sig') as f:
            return list(csv.reader(f))[1:]
    def table(head,body):
        def line(row,cell):
            return '<tr>'+''.join(f'<{cell}>{escape(str(s))}</{cell}>' for s in row)+'</tr>'
        return '<table><thead>'+line(head,'th')+'</thead><tbody>'+''.join(line(row,'td') for row in body)+'</tbody></table>'
    intro="""<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>平面核对 | 第六阶段实测</title><style>
:root{--ink:#182d36;--sea:#096956;--rust:#a5321d;--line:#d2dedd}
*{box-sizing:border-box}body{margin:0;background:#f0f4f4;color:var(--ink);font:15px/1.68 "Microsoft YaHei",sans-serif}
main{width:min(1450px,97%);margin:auto;padding:20px 1vw 60px}header,nav,.space{display:flex;align-items:center;gap:14px;flex-wrap:wrap}
header,.space{justify-content:space-between}h1,h2,p{margin:8px 0}h1{font-size:26px}h2{font-size:19px}
small{font-size:13px;color:#52676c}a{color:var(--sea);text-underline-offset:4px}button{font:inherit;cursor:pointer;background:white;
border:1px solid #a8c0bf;color:var(--sea);padding:6px 14px;border-radius:5px}button[aria-pressed=true]{background:var(--sea);color:white}
nav{margin:12px auto}.notice{color:var(--rust);padding:4px 12px;background:#ffeae3;font-weight:bold}
section{padding:18px;background:white;border:1px solid var(--line);margin-top:14px;border-radius:8px}
.flex{display:grid;grid-template-columns:3fr 1fr;gap:14px}.view{height:clamp(460px,68vh,920px);overflow:auto;background:white;border:1px solid var(--line)}
.view img[hidden]{display:none}.view img{width:100%;height:100%;object-fit:contain;cursor:zoom-in}.view.zoom img{width:230%;height:auto;max-width:none;cursor:zoom-out}
input,select{padding:8px;border:1px solid var(--line);font:inherit;max-width:100%}td,th{border-bottom:1px solid var(--line);padding:7px 11px;text-align:left;vertical-align:top}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th{background:#e9f3ef;white-space:nowrap}
tbody tr:hover{background:#f2f8f8}.scroll{max-height:410px;overflow:auto}thead{position:sticky;top:0}.hot{color:var(--rust)}.muted{color:#536871}
body.zoom .flex{display:block}body.zoom aside{display:none}li{margin:9px 0}ol{padding-left:22px}
@media(max-width:875px){.flex{display:block}.view{height:58vh}.space{gap:4px}h1{font-size:21px}main{width:99%}}
</style><main><header><div><small>日常 .41　 /　阶段 06　 /　离线核查</small><h1>平面核对 · 深化平面图</h1></div>
<span class="notice">终核未通过　禁止施工</span></header>
<nav><a href="#draw">三层实打</a><a href="#times">耗时</a><a href="#open">21 条遗留</a><a href="#rules">规则检索</a><a href="#cases">截图对照</a>
<a href="12项截图复核.pdf">打开实打对照 PDF</a></nav>"""
    body=[intro,'<div class="flex" id="draw"><section><div class="space"><nav>']
    for i in range(3):
        body.append(f'<button onclick="show({i})" data-page="{i}">建施-B0{i+1}</button>')
    body.append('</nav><button onclick="zoom()">放大 / 适合窗口</button></div><div id="view" class="view">')
    with pymupdf.open(marked) as pdf:
        for i,p in enumerate(pdf):
            body.append(f'<img alt="第{i+1}层诊断实打" onclick="zoom()" src="{png(p,2.25)}"'+(' hidden' if i else '')+'>')
    body.append('</div><small>点图放大，滚动查看细部。仅供诊断，图像源自本次标记实打。</small></section>')
    body.append("""<aside><section><h2 id="title">本层核查</h2><p id="detail"></p><a href="局修试排/placement-report.json">局修定位记录</a></section>
<section><h2>本次核查范围</h2><p>82 道墙、46 樘门窗、三幅四侧的轴网与标注。三层终核仍有两处门号压线。</p>
<p>3 处空调机位未定。原图面积 360.86 ㎡ 仍待核。</p><p>室外暂按 −0.450 m，阳台、露台暂降 50 mm。三层保留上屋面。</p></section>""")
    body.append('<section><h2>本轮 DWG</h2><small style="overflow-wrap:anywhere">'+base['sha']+'</small></section></aside></div>')
    body.append('<section id="times"><h2>单幅局修至诊断图</h2><div class="scroll">')
    data=records('快图对比.csv')
    body.append(table(['版本','用例','出图 / 次数','入口中位秒','首图中位秒','首图最长秒','拒绝次数'],
                      [['新版' if r[0]=='new' else '旧版',r[1],r[5]+' / '+r[2],r[3],r[7] or '无图',r[8] or '无图',r[9]] for r in data]))
    body.append('</div><p>旧版未生成快图，无法比较首图提速。所有局修用例都保留冲突拒绝状态。</p>')
    if 'repeat' in result:
        body.append('<h2>整图生成耗时</h2><div class="scroll">')
        body.append(table(['版本','次数','总中位秒','最长秒','门窗中位秒','写图加门窗中位秒','失败'],
                          [['第六阶段' if r[0]=='new' else '第五阶段',r[1],r[2],r[3],r[4],r[6],r[8]] for r in records('整图对比.csv')]))
        body.append('</div><p>含写图、门窗两批和柱转换。源图读取与完整终核另计。首批复用写图宿主，宜同时看两阶段合计。</p>')
    body.append('</section><section id="open"><h2>终核遗留</h2><div class="scroll">')
    body.append(table(['序号','对象','图幅','复核明细'],[[i+1,*r[1:]] for i,r in enumerate(records('终核遗留.csv'))]))
    body.append('</div><h2>设计待核</h2><p>3 张图签的项目编号待核。其余 4 组与终核记录有重叠，不重复计数。</p><div class="scroll">')
    body.append(table(['图签或部位','项目','说明'],records('设计待核.csv')))
    body.append('</div></section>')
    labels={'unverified':'未验证','partial':'部分验证','failed':'失败','paused':'暂停','not-applicable':'不适用','pending':'待定'}
    body.append('<section id="rules"><div class="space"><h2>258 条规则逐项对账</h2><nav><input id="term" type="search" placeholder="输入规则编号或内容" oninput="searchRows()"><select id="state" onchange="searchRows()"><option value="">全部状态</option>')
    for k,v in labels.items():
        body.append(f'<option value="{v}">{v} · {base["rules"]["after"][k]}</option>')
    body.append('</select><small id="num"></small></nav></div><div class="scroll" id="list">')
    data=records('258条规则对账.csv')
    body.append(table(['编号','原第五稿','本轮','证据边界','原失败逐项说明'],
                [[r[0],labels[r[1]],labels[r[2]],r[3],r[4]] for r in sorted(data,key=lambda r:(r[2]!='failed',r[1]!='failed',r[0]))]))
    body.append('</div></section><section id="cases"><h2>截图对应位置与实测</h2><div class="scroll">')
    body.append(table(['序号','项目','层','复核说明','对照页'],[[*r[:4],r[-1]] for r in records('截图证据.csv')]))
    body.append("""</div></section></main><script>
const view=document.getElementById('view'),pages=[...view.children];
function show(i){document.body.classList.remove('zoom');view.classList.remove('zoom');
 pages.forEach((p,j)=>p.hidden=i!==j);document.querySelectorAll('[data-page]').forEach((b,j)=>b.setAttribute('aria-pressed',String(j===i)));
 document.getElementById('title').textContent=['一层 · 客厅','二层 · 公卫和书房','三层 · 公卫和书房'][i];
 document.getElementById('detail').textContent=['客厅直穿管路与柜体、门扇或相邻服务区冲突。三樘已确认的门调整后，净垛为 100 mm。','EEC 开启线压到 E84 门号 M0824。衣帽间书房缺可用机位。','1238 开启线压到 11D0 门号 M0824。衣帽间书房缺可用机位。'][i];
 view.scrollTo(0,0)}
function zoom(){view.classList.toggle('zoom');document.body.classList.toggle('zoom')}
function searchRows(){let n=0;const term=document.getElementById('term').value.toLowerCase().trim(),s=document.getElementById('state').value;
 document.querySelectorAll('#list tbody tr').forEach(row=>{row.hidden=!!((s&&row.cells[2].textContent!==s)||!row.textContent.toLowerCase().includes(term));if(!row.hidden)n++;
 row.classList.toggle('hot',row.cells[2].textContent==='失败')});document.getElementById('num').textContent=n+' 条';document.getElementById('list').scrollTop=0}
show(0);searchRows()</script></html>""")
    (folder/'快速核查.html').write_text(''.join(body),'utf8')


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('folder',type=Path)
    index(cli.parse_args().folder)
