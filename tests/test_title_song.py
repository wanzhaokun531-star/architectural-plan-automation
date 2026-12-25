import pytest
from native_title import title_ok


def title(units):
    fields=dict(NameText='首层平面图',ScaleText='1:100',NameHeight='5.0',ScaleHeight='3.5',Scale=str(units),
                ShowScale='是',NameStyle='-宋体',ScaleStyle='-宋体',DimStyle='国标',SpaceCoef='0.60',TextColor='7')
    def txt(key,lo,hi):
        return dict(kind='text',value=fields[key+'Text'],height=float(fields[key+'Height'])*units*.755274,
                    bounds=[[lo*units,units],[hi*units,6*units]],aci=7,titleFace='宋体',style='-宋体',width=1)
    return dict(type='TDbDrawingName',layer='DIM_SYMB',titleProbe=dict(verified=True,properties=fields),
                parts=[txt('Name',0,25),txt('Scale',27,36),dict(kind='titleStroke',a=[0,0],b=[36*units,0])])


@pytest.mark.parametrize('u',[1,100])
def test_song_title(u):
    obj=title(u)
    assert title_ok(obj,'首层平面图','1:100',u)
    assert not title_ok(obj,'首层平面图','1:75',u)
    assert not title_ok(obj,'首层平面图','1:100',u*2)
    obj['parts'].pop()
    assert not title_ok(obj,'首层平面图','1:100',u)


@pytest.mark.parametrize('key,bad',[('NameStyle','FY_HZ'),('ScaleStyle','FY_HZ'),('DimStyle','传统'),
                                   ('ShowScale','否'),('SpaceCoef','0.65'),('TextColor','256'),
                                   ('NameHeight','3.5'),('ScaleHeight','5.0'),('Scale','75')])
def test_native_properties(key,bad):
    obj=title(100)
    obj['titleProbe']['properties'][key]=bad
    assert not title_ok(obj,'首层平面图','1:100',100)


@pytest.mark.parametrize('key,bad',[('titleFace','新宋体'),('width',.7),('height',5),('aci',256),('style','FY_HZ')])
def test_title_leaves(key,bad):
    obj=title(1)
    obj['parts'][0][key]=bad
    assert not title_ok(obj,'首层平面图','1:100',1)


def test_shift_whole_group_below_total_only_with_clear_margin():
    from native_title import clear_south_dimension
    sheet=dict(titleAt=[50,23],titleModelUnitsPerPaperMM=100,areaTexts=['A','B'])
    panel=dict(paperX=100,paperY=140,center=[10000,14000],height=260)
    dim=dict(side='south',role='total',baseline=[0,3000],points=[[0,0],[20000,0]])
    clear_south_dimension(sheet,panel,[dim])
    assert sheet['titleAt']==[50,20]
    sheet.update(titleAt=[50,23],bottomStripBox=[10,5,205,15])
    clear_south_dimension(sheet,panel,[dim])
    assert sheet['titleAt']==[50,23]


def test_side_title_keeps_clear_of_axis_and_strip():
    from native_title import clear_south_dimension
    panel=dict(paperX=150,paperY=150,center=[15000,15000],height=264,width=260)
    sheet=dict(titleAt=[133,23],titleCenterX=150,drawingTitle='一层平面图',titleModelUnitsPerPaperMM=100,
               areaTexts=['本层建筑面积：204.14㎡','总建筑面积：391.35㎡'],
               bottomStripBox=[310,5,350,292],bottomStripOrientation='vertical')
    dim=dict(side='south',role='total',orientation='horizontal',baseline=[8000,3000],points=[[8000,0],[22000,0]])
    clear_south_dimension(sheet,panel,[dim])
    assert sheet['titlePlacement']['side']=='right' and sheet['titleCenterX']>220
    sheet['titleAt']=[133,23]
    clear_south_dimension(sheet,panel,[dim],[dict(centre=[26700,3500])])
    assert sheet['titlePlacement']['side']=='left' and sheet['titleCenterX']<80
    sheet.update(titleAt=[133,23],titleCenterX=150)
    dim['baseline']=[8000,5500]
    clear_south_dimension(sheet,panel,[dim])
    assert sheet['titleAt']==[133,23] and sheet['titleCenterX']==150 and 'titlePlacement' not in sheet
