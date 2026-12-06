# 室内空调机位与穿墙孔通用强制规则

## 应设房间与选孔绑定

按楼层、房间位置和实际功能逐间登记：
1. **客厅、会客厅、餐厅、客餐厅**（合用空间按客餐厅计）：设置空调，穿墙孔统一标 **`KD2`**（柜机 `Φ120`，孔中距楼面 `200 mm`，离墙边 `200 mm`）。
2. **卧室（含主卧、次卧、老人房、儿童房、客房、保姆房等）、茶室、书房、棋牌室、麻将室、台球室、影音室、健身房**等其他室内主要居留空间：设置空调，穿墙孔统一标 **`KD1`**（挂机 `Φ80`，孔中距楼面 `2600 mm`，离墙边 `200 mm`；遇结构板底高度受限时采用 **`KD3`** `Φ80`，孔顶距板底 `100 mm`）。
3. **起居室**：**默认不设置空调**（不放置室内外机，也不标 `KD1`/`KD2`/`KD3`）。仅当整层无“客厅/会客厅”而以“起居厅”充当唯一主会客空间时，在开局 `Invoke-PlanIntake.ps1` 体检中列出并由用户集中确认是否按 `KD2` 设空调。
4. 同名卧室逐间计数；客厅上空属于挑空，茶水间、玄关、过道、储藏、衣帽间、厨卫、洗衣房按非空调空间排除。native/ac_room_coverage.py 的 `required_room`、`is_excluded_living_room`、`ambiguous_living_hall`、`expected_kd_for_room` 与 `indoor_ac.py` 的门禁校验会在生成前与终核时强制校核。共用区域如共用设备，须列明服务范围与容量依据。

## 外机选位

1. 先从原图识别空调板、平台、阳台和已有外机符号，再逐间核对可用槽位、相邻实墙和直穿条件。能服务本房的既有位置优先复用；原图在正面明确设置的机位可沿用。双机平台分别配对，已占与备用槽位分别登记，保留原平台和栏板。
2. 以首层主入口确定正面外法向 `frontNormal`。对本房能直穿一面实墙的候选位置，依次优先采用既有可用机位、背立面、侧立面、已有依据的正立面阳台侧端或凹口。在侧立面上沿正面外法向的反方向比较外机中心，靠后的位置优先。同等条件再比接管长度。逐间记录候选墙、外机方位、采用或排除的原因。卧室只有一个候选且缺少后侧实墙段比对时，在核对单列提醒。
3. **同层相邻外机最小水平净距为 300 mm，恰好 300 mm 合格。** 按两台机身实际外轮廓间的最短距离量取，旋转机身按旋转后的四边计。设备资料要求更大净距时采用较大值。分层配对、按图纸单位换算毫米。既有机位也核净距，并与雨水立管、装饰柱及已定位室外障碍核对。实物占用的候选须另选；没有可同时满足的方案时逐项列明冲突。
4. 有可识别的封闭房间时，以原生墙网和服务房间定位点核室内机与孔的归属。借用邻室的外墙须重新选位。既有平台按实际设备或平台用途识别；匿名闭合轮廓可用 `slot.platformLabelHandle` 指向轮廓内的设备平台、空调板等原生文字。普通散水、家具及图框不作为既有机位。

## 室内机与出风

挂机可选窗旁实墙，或与外墙垂直、靠近管孔的内墙端部，机背贴安装墙。柜机优先比较靠外墙或阳台的厅角，斜放时机背朝墙角。机型按家具、可用空间和项目条件确定。出风口线与箭头在机身同一面，朝本房有效活动区，避开床头、沙发及书桌等固定座位的直吹方向。按落位后的机身检查开门、通行和家具遮挡；旋转、镜像后重新核对出风面和箭头。

## 连接管与孔

从室内机实际接管边，经套管中心，用一条无折点直线穿过本房的一面实墙，接到对应外机边。机组尽量靠孔，逐间量接管边到墙内表面及孔中心的距离。遇门窗洞、柱、柜体等冲突时，先调整机位、孔位或出墙侧。仍无法直穿的房间单列待定。孔位避开梁柱，梁底、柜顶净空、外机支承和冷凝水排向等按可用项目资料核实。

KD 是穿墙孔编号，标孔引线可折，连接管仍画直线。图例注明用途、孔径及孔中心/孔顶定位高度：标准模板采用 **`KD1`** 挂机孔 `Φ80`（孔中心距楼面 `2600 mm`、离墙边 `200 mm`）、**`KD2`** 柜机孔 `Φ120`（孔中心距楼面 `200 mm`、离墙边 `200 mm`）、**`KD3`** 挂机孔 `Φ80`（孔顶距板底 `100 mm`、离墙边 `200 mm`）。特殊项目若有不同孔径或高度，按该项目图例采用并写明 `kdOverrideBasis`。各例的孔距、孔离墙边尺寸及机位坐标均按具体平面实测。

## AC 图块与重开验收

外机的闭合矩形框、一根对角线和完整的 AC 文字组成一个可整体选取、移动和旋转的 CAD 块。文字通常居中；遇原窗号或其他标注，可在框内移至空白端，按出图比例检查可读性。

保存后独立重开最终 DWG，按应设房间清单逐间核实室内机、外机槽位、孔号及配对。对照实际机身、箭头、房间和家具核出风，从管线两个端点核接管边、孔中心共线、穿一面实墙、零折点，并检查避让门窗和柱。点选外机核块内三项构成，按同版实打核 AC、窗号及 KD 引线。记录房间、机位来源、内外机方位、出风、孔距及待定项，分别统计已服务房间和备用机位。

归档图例参照冷江张府一、二层、毛嘴韩场邓府二层及娄底桥头河杨宁二层建筑平面。已确认的选位实例包括童府二层起居厅从南墙直穿、外机收在阳台东侧，以及苏府首层茶室复用东侧原机位、挂机向西出风。

## 执行入口与项目输入

上述要求适用于各项目的完整建筑平面生成与最终验收。专项局部操作按其委托范围执行。整图体检把已识别的应设房间与已有空调机位初筛写入 `intake-confirmation.md` 及 `review-basis-draft.json` 的 `indoorAC`。补全该字段后，正常的 `Invoke-PlanDraw.ps1 -PlanSpec … -ReviewBasis …` 会优先复用已核验同指纹体检 `survey.json`（也可显式传 `-AcModel`，找不到时再只读启动 CAD 读取），在写图前比选机位并写入实体（按 [平面标注.dwg](../assets/annotation-template/平面标注.dwg) 第二部分最终定案，整图施工图深化中的空调柜机/挂机/高低位单双台外机/留洞块及 `KD1~KD3` 统一归入 `J-空调机位` 层 `ACI 120`；专项 `acOnly` 会话内兼容 `A-空调设备 / A-空调连接管 / A-空调套管 / A-空调标注` 四层与 `A-空调机位`、`J-空调机位`、`A-空调燃气专业设备` 原有外机块）。`Invoke-PlanReview.ps1 -Final` 从独立重开的 DWG 枚举实际房间和设备，输出 `indoor-ac-check.json`，并逐间对照同版 PDF 的直管、室内机、KD 引线/文字、框内 `AC` 字形及纸面与门窗号非重叠，输出 `indoor-ac-print.json`。缺少依据、漏设或核验失败均不能取得完整平面验收通过。竖向检修、梁底和柜顶等仅凭平面无法确认的项目条件随房间登记。

独立调用 [空调执行脚本](../native/indoor_ac.py) 时，使用含 Shapely、SciPy 的 Python 环境，同版实打读取使用 PyMuPDF。已有家具平面的空调专项修订优先走受控锁入口 `tools/Invoke-PlanIndoorAC.ps1`（内部启用 `acOnly` 模式，保持非空调实体及既有文字/标注样式不变）；以下命令均在 Skill 根目录运行。`prepare` 输出可供 `SourcePlan` 使用的写图数据，正常生成入口会自动合并这些数据，手工调用时只合并一次。

```powershell
tools/Invoke-PlanIndoorAC.ps1 -Drawing source.dwg -Basis review-basis.json -Output revised.dwg -WorkDirectory ac-run
python -B -X utf8 native/indoor_ac.py apply review-basis.json --drawing source.dwg --work ac-run --output revised.dwg
python -B -X utf8 native/indoor_ac.py prepare review-basis.json --model source-read/model.jsonl --drawing source.dwg --output ac-geometry.json
python -B -X utf8 native/indoor_ac.py check review-basis.json --model final-read/model.jsonl --drawing final.dwg --output ac-check.json
```

所有点采用当前 DWG 模型空间世界坐标。mmPerUnit 为每绘图单位对应的毫米数，默认 1。floor 用实际楼层，view 可单列实际布局名称。按项目提供下列数据。

| indoorAC 字段 | 填写及执行方式 |
|---|---|
| frontNormal、entranceEvidence | 主入口立面的水平外法向与判定依据。阳台侧端方案在槽位的 balconySide 中给出侧端可用 boundary 多边形、sideNormal 及实际栏板或边线的 evidence 句柄。 |
| slots | 按可独立使用的槽位建字典。frame 为顺序排列的矩形四角，对角线连接第一与第三角。给出 textHeight，可用 textAt 和 angle（弧度）避让窗号。原板填 host 句柄。已有合规外机可填 reuseBlock（兼容 `A-空调设备`、`A-空调机位`、`A-空调、燃气专业设备` 三层）；普通静态平台中可识别的原机框由写图器按实例分离，平台保留。备用位标 reserved。外机不得落入 `porchForbiddenZones`（入户门廊及门扇开启禁放区）。共享定义中带属性、动态或无法确认的设备须先核实。 |
| porchForbiddenZones | 顶层多边形列表（`[[x,y], ...]`）。定义首层入户门廊及门扇开启范围等禁放外机区域；`select()` 选位与 `check()` 终核双阶段硬拦截落入该区的外机框。当体检检出入口门廊/玄关（`porchReviewRequired=true`）时，未填写禁放区且未显式确认 `porchClearanceConfirmed=true` 将直接阻断通过。 |
| systems | 每台室内机登记 rooms（每间填 floor、name、handle 或可定位到最终房名的 point）、kind、实际送风目标 target 和 candidates。共用机组填 sharedBasis 说明服务区域与容量依据。按家具与实墙核定可安装墙段，提供 roomBoundary、固定座位/餐桌/床头的 noBlow 多边形（`select()` 与重开实测 `check()` 均拦截直吹 `noBlow` 的出风射线；模型检出家具块 `furnitureReviewRequired=true` 时，客厅/餐厅柜机须填写 `noBlow` 或 `furnitureReview`）及项目实际评估距离 jetLength；家具与竖向约束另记 furnitureReview、installationNotes。 |
| kdOpeningClearanceMM | 同版 PDF 实打检查时 `KD` 孔号与门窗编号间的最小纸面净距（默认 `1.0 mm`），拦截“未压线但紧贴窗号”。 |
| outdoorClearanceMM、outdoorObstacles | 相邻外机采用至少 300 mm，项目可按设备要求提高。补充障碍以楼层、类型和多边形实测轮廓登记。生成时同时采用施工图深化清单中的本层雨水管，正式复核另读成图实物。 |
| systems[].rearWallReview | 逐段记录比选过的后侧实墙句柄与受限原因，可追溯到原图的门窗、柱、雨水管或室内送风条件。 |
| candidates | 每个可行位置给出 slot、室内机四角 body、出风向量 air、墙句柄 wall、孔中心 hole、墙外法向 normal、套管长度 sleeveLength、孔号 kd、从孔中心起的标注折线 leader 和文字插入点 labelAt。按实测平台和墙段列出可用既有、侧面及背面候选，再考虑阳台侧端；候选比选覆盖全体房间，同一槽位一次分配。机组接管边与外机接管边由脚本和孔法线求交。 |
| holes、kdTextHeight、legendLayouts | 每种孔号填 kind、diameterMM、heightMM，分别对应机型、孔径及孔中心距楼面高度。kdTextHeight 用绘图单位。新增图例时，legendLayouts 按实际布局名给纸空间文字起点；沿用图内图例时逐项核实其数值。 |
| obstacles | 可补充已定位的结构、柜体等需避让轮廓。原生墙、门窗洞和柱在绘前及重开时直接取图核对。 |

原生 KD 引注按同层实际套管中心与引线起点逐一配对，并核对孔号。两孔的文字靠近时，仍按各自引线起点归属。同孔重复、引线脱孔或多余引注进入核对单并阻断。

脚本按已核实的项目候选选位，逐房实打还要看箭头、门窗号、KD 标注与家具之间的关系。现场净空、冷量及冷凝水去向按专项资料确认。

对归档图的空调纸面专项复核使用 `Invoke-PlanReview.ps1 -AcPlotCheck`，传入原方案、被核 DWG、项目依据和新工作目录。直接只读重开被核 DWG，按冻结的全部布局实打，核对每台机组的 KD、AC 字迹及机位。通过后在工作目录生成同版合并 PDF，整图 P0 验收另见 `-Final`。

已有家具平面的空调专项修订使用 apply，依据最外层的 sourceSHA256 绑定输入 DWG。输出 DWG 和工作目录均取新路径。源图上的独立合规外机用 reuseBlock 采用。修订原有空调布置时，在 indoorAC.retireAC 列出本次需重画的空调专层对象句柄，其他建筑对象保持。apply 独立读取源图、写副本、重开实打核验，通过后发布新文件。可运行 native/test_indoor_ac.py 检查几何与拒绝条件。
