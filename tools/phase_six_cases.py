"""Make a project-specific read-only visual review of actual plot crops."""
import argparse
from pathlib import Path
from contextlib import ExitStack
import pymupdf as pdf
from verify_phase_one import read, digest, capture, require
from verify_phase_three import rows
from verify_phase_two import table

# Actual plot-space windows in points. Never used as input to the CAD writer.
CASES=[
('第二道尺寸',1,(275,105,650,171),'首层北侧改为 3700、2600、3600、2300，合计 12200 mm。原 199、2401 的伪分段已退出。','轴网回归/测站差异.csv'),
('第三道洞口链',1,(466,118,650,213),'在有效轴处断开墙段。原 1650 分为 1050 和 600，门窗洞口保持原宽。','轴网回归/测站差异.csv'),
('储藏间门垛',1,(333,270,435,355),'1479 向南移 10 mm，净垛由 110 改为 100 mm，门扇开向储藏间。','构件回归/平开门净垛与开向.csv'),
('轴线与分侧显号',1,(268,68,658,277),'首层北侧显 1、2、3、5、6。原穿过储藏间的局部墙轴不再伸到北侧主链。','轴网回归/三层四侧轴位.csv'),
('东侧厨卫及空调孔',1,(593,239,703,447),'PD2、PD3 斜段缩至 7.96 mm，PD1 向下折。客厅无合适机位，暂不画相应 KD2。','首层引线.csv'),
('室内门开启方向',1,(306,281,632,429),'1479、AF4 改向西开，B60 改向东开。三樘净垛均为 100 mm，保留原洞宽高。','构件回归/平开门净垛与开向.csv'),
('雨水与台阶',1,(410,481,638,618),'Y2 斜段由 11.82 缩至 6.17 mm，台阶说明右移避让柱尺寸。雨水方案仍待核。','设备回归/立管实物和图例.csv'),
('天正图名与面积',1,(352,731,557,817),'模型和布局原生图名共 6 个，试改通过。中心对齐视口 163 mm，保留原图合计 360.86 ㎡ 待核。','图名与建筑面积.csv'),
('3 号轴与引线',1,(350,587,544,735),'首层 3 号轴在北侧显号，南侧显 1、2、4、6，取消旧稿 3、4 号近邻折线。','轴网回归/三层四侧轴位.csv'),
('模型面积残字和说明栏',1,(870,538,1019,696),'按模型查到 184A、1866、186D 与说明栏相交。本版旧实例已退出，纸面另核 100 门垛、200 墙厚。','旧图退出.csv'),
('轴线实体比例',1,(412,171,527,394),'同一条 X=246400 的线，旧句柄 38E1 比例 826.4463，新句柄 38C9 比例 1。42 条轴线逐根读回。','轴网回归/DOTE属性.csv'),
('书房空调与书柜',2,(553,209,684,358),'二、三层柜体存在，原压柜机位退出。两个书房各核 6 个候选，柜顶净高未知，机位未定。','设备回归/逐房机位.csv'),
('二层 M0824',2,(509,367,605,428),'EEC 的开启线压到 E84 号门的编号。相邻两门编号未互撞，不满足 L04 换侧例外。','局修试排/placement-report.json'),
('三层 M0824',3,(509,367,605,428),'1238 的开启线压到 11D0 号门的编号。两层合计 4 条实打报警，实际 2 处，均列为必须修正。','局修试排/placement-report.json')]


def create(base,current,dest):
    old,new=rows(base/'read-0'),rows(current/'read-0')
    for q in [base,current]:
        info=read(q/'review.json')
        capture(q/'plots',Path(info['drawing']))
    require(old['38E1']['linetypeScale']==826.4463 and new['38C9']['linetypeScale']==1,'line')
    require(old['38E1']['vertices']==new['38C9']['vertices'],'geometry')
    require(all(x in old and x not in new for x in ('184A','1866','186D')),'residuals')
    stamp=info['drawingSHA256'][:16]
    with pdf.open() as out,ExitStack() as sources:
        docs={(q,i):sources.enter_context(pdf.open(q/f'plots/sheet-{i}.pdf')) for q in [base,current] for i in (1,2,3)}
        navy=(.08,.18,.26)
        teal=(.03,.41,.37)
        warn=(.72,.22,.08)
        grey=(.31,.38,.42)
        toc=[]
        for index,(name,floor,rect,note,evidence) in enumerate(CASES):
            require((dest/evidence).exists(),evidence)
            if not index%2:
                page=out.new_page(width=1000,height=826)
                page.insert_font(fontname='ya',fontfile='C:/Windows/Fonts/msyh.ttc')
                def text(x,y,s,size,color=navy):
                    end=page.insert_text((x,y),s,fontsize=size,fontname='ya',color=color)
                    require(end>0,'text')
                text(36,35,'平面核对    /    实打对照',19)
                text(368,33,'第六阶段     '+stamp,11,grey)
                text(810,34,'未通过终核   ·   禁止施工',13,warn)
                page.draw_line((36,51),(964,51),color=navy,width=1)
                text(36,806,'两栏使用相同裁切范围与放大倍率。模型属性按独立重开数据复核。',11,grey)
                text(910,806,f'{index//2+1:02d}   /   07',11,grey)
            top=64+index%2*365
            n=f'{index+1:02d}' if index<12 else '补查'
            toc.append([1,n+'  '+name,len(out)])
            text(36,top+18,n+'    '+name,17,teal if index<12 else warn)
            text(806,top+17,'建施-B0'+str(floor)+'   /   '+str(floor)+' 层',12,grey)
            for x,version,q in [(36,'原第五稿',base),(510,'第六阶段',current)]:
                target=pdf.Rect(x,top+53,x+454,top+281)
                page.draw_rect(target,color=(.79,.83,.85),width=.55)
                text(x,top+44,version,12,grey)
                page.show_pdf_page(target+(5,5,-5,-5),docs[q,floor],0,clip=pdf.Rect(*rect))
            text(36,top+306,note,13,navy if index<12 else warn)
            text(36,top+329,'复核文件    '+evidence,10,grey)
            page.draw_line((36,top+350),(964,top+350),color=(.75,.8,.81),width=.65)
        out.set_toc(toc)
        out.subset_fonts()
        out.save(dest/'12项截图复核.pdf',garbage=4,deflate=True)
    table(dest,'截图证据.csv','原序号 项目 层 说明 证据 PDF页',
          [[i+1 if i<12 else '补查',name,floor,note,evidence,i//2+1]
           for i,(name,floor,_,note,evidence) in enumerate(CASES)])
    table(dest,'终核遗留.csv','检查 对象 图幅 详情',
          [[item.get(k) for k in ('check','object','view','detail')] for item in info['issues']])


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    for name in ['base','current','dest']:
        cli.add_argument('--'+name,required=True,type=Path)
    args=cli.parse_args()
    create(args.base,args.current,args.dest)
