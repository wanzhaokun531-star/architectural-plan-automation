import unittest
import sys
from pathlib import Path
from copy import deepcopy
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills'/'architectural-plan-automation'/'native'))
import daily_details as daily

def wall(h,start,end,left=120,right=120):
    a,b=start
    c,d=end
    bounds=[[a,b-right],[c,d+left]] if b==d else [[a-left,b],[c+right,d]]
    return dict(handle=h,type='TDbWall',wallTotalWidth=left+right,wallStart=start,wallEnd=end,bounds=bounds)

def fixture(x,length=2500):
    rows=[wall('1',[0,0],[length,0]),wall('2',[0,0],[0,3000]),wall('3',[length,0],[length,3000]),
        dict(type='TDbOpening',handle='A',grips=[[x+450,0],[x,0],[x+900,0]])]
    caps=[dict(handle='A',kind='door',number='M0924',view=1)]
    return rows,caps

class Details(unittest.TestCase):
    def test_short_wall(self):
        rows,caps=fixture(120,1240)
        doors=daily.measure_doors(rows,caps)
        self.assertEqual(doors['A']['gaps'],[0,100])
        self.assertEqual(doors['A']['target'],100)
        with self.assertRaises(ValueError):
            daily.adopt_jambs(dict(captions=caps),{},rows,dict(A=dict(side=0,maxShift=10,reference='A')),dict(openings=dict(doors=dict(A=dict(type='ordinary')))))
    def test_shift_and_reopen(self):
        rows,caps=fixture(220)
        plan=dict(captions=caps)
        basis=deepcopy(plan)
        from tempfile import TemporaryDirectory
        from plan_runtime_identity import digest
        path=Path(self.enterContext(TemporaryDirectory()))/'adoption.md'
        basis['sourceSHA256']='A'*64
        quote='A 确认沿墙位移 [20,0] mm'
        path.write_text(basis['sourceSHA256']+'\n'+quote,'utf8')
        ref=dict(recordFile=str(path),recordSHA256=digest(path))
        doors=daily.adopt_jambs(plan,basis,rows,dict(A=dict(side=0,maxShift=20,reference='A',basis='user-confirmed',quote=quote,**ref)),
            dict(confirmationRecords=[ref],openings=dict(doors=dict(A=dict(type='ordinary')))))
        self.assertEqual(plan['openingMoves'][0]['delta'],[20,0])
        basis['dailyDetails']=dict(doors=doors)
        issues=[]
        daily.inspect(rows,basis,rows,issues)
        self.assertEqual(issues[0]['check'],'daily-jamb-position')
        for pt in rows[-1]['grips']:pt[0]+=20
        issues=[]
        daily.inspect(rows,basis,rows,issues)
        self.assertFalse(issues)
    def test_room_not_dbtext(self):
        p=dict(texts=[dict(value='卧室',p=[0,0],layer='A-房间名称')])
        labels=daily.lettering(p,[],{})
        self.assertFalse(p['texts'])
        issues=[]
        daily.inspect([dict(handle='X',type='AcDbText',layer='A-房间名称')],dict(dailyDetails=dict(labels=labels)),[],issues)
        self.assertEqual(len(issues),2)
    def test_detect_double(self):
        rows=[dict(type='AcDbLine',handle=str((x,y)),vertices=[[x,y],[x+1000,y]]) for x in [0,1060] for y in range(0,2700,270)]
        self.assertEqual(daily.inventory(rows)[0]['well'],2060)
        self.assertEqual(daily.inventory(rows[:10]),[])
        issues=[]
        daily.inspect(rows,dict(noStairsBasis='no'),rows,issues)
        self.assertEqual(issues[0]['check'],'line-stair-unresolved')
    def test_radial(self):
        import math
        source=[dict(type='AcDbArc',handle=str(r),geometry=dict(center=[0,0],radius=r)) for r in [1300,2500]]
        self.assertFalse(daily.inventory(source))
        for i in range(12):
            source.append(dict(type='AcDbLine',handle=str(i),vertices=[[r*math.cos(i*.2),r*math.sin(i*.2)] for r in [1300,2500]]))
        self.assertEqual(daily.inventory(source)[0]['kind'],'TAStair')
    def test_cluster(self):
        model=[dict(handle=str(i),type='TDbOpening',parts=[dict(kind='text',bounds=[[0,y],[250,y+250]])]) for i,y in enumerate([0,277,554])]
        issues=[]
        daily.inspect(model,dict(dailyDetails=dict(groups=[dict(handles=['0','1','2'],minimumMM=100)])),[],issues)
        self.assertEqual(issues[0]['check'],'door-group-clearance')

if __name__=='__main__':unittest.main()
