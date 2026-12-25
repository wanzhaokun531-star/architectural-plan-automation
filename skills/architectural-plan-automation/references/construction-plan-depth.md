# 建筑施工图深度扩展规则（强制执行与机读验收标准）

本规范依据随包母本 [平面标注.dwg](../assets/annotation-template/平面标注.dwg)（含第一部分「平面图例、房间楼面标高表、图纸说明」与第二部分「空调、厨卫符号」最终定案）及全流程实测经验固化，与机读契约 [construction-depth-template.json](../assets/annotation-template/construction-depth-template.json) 一一对应，由 [plan_construction_depth.py](../native/plan_construction_depth.py)、[indoor_ac.py](../native/indoor_ac.py)、[plan_source_intake.py](../native/plan_source_intake.py) 与 [plan_job_review.py](../native/plan_job_review.py) 强制执行与终核。

---

## 一、模板底栏（平面图例 / 房间楼面标高表 / 图纸说明）与换框图签

1. **横排/竖排两套母本复用与刚性/弹性尺寸边界**：
   - 完整复用随包 [平面标注.dwg](../assets/annotation-template/平面标注.dwg) 第一部分两套独立模板块：**横排底栏 `fg54455445`**（句柄 `1648`，`34757.2 × 4250.3`）或 **竖排侧栏 `gf454543`**（句柄 `17E3`，`4200.0 × 28700.0`），表格线位于 `A-表格` 层（ACI `50`），右侧图签（示例块 `vbtyuuo`）独立可选、按不同项目要求替换；
   - **刚性 vs 弹性尺寸**：颜色 `ACI 25`（`PUB_DIM`）标定的表格行高、列宽及内格尺寸**严禁改动**；仅颜色 `ACI 6`（洋红）标出的区域（「图纸说明」宽度或高度）可随图幅大小伸缩适配；
   - **图例补全**：图例中除模板原有 `KD1~KD3`、`PD1~PD3`、卫生间大降板等条目外，凡图面实际绘制了雨水口、雨水立管 `Y1~Yn` 与坡向箭头，**必须在说明或补充定义中体现**；终核按单向覆盖核查“图上出现的每个代号都有定义”。
2. **仅改指定内容与绿色可改文字**：
   - **平面图例**：固定沿用模板内容，**不需要改动**；
   - **房间楼面标高表**：仅修改**结构标高**列内容（默认 `H`、`H-0.050`、`H-0.400` 及「厨房、卫生间、阳台与相邻空间地面以斜坡过渡」），并与图面完成面 `TDbSymbElevation` 分口径互校；
   - **图纸说明**：逐条沿用模板通用说明，**仅改绿色（ACI `3`）文字两项**——`门垛除标注外，门垛均为120或无门垛。` 与 `本工程采用的外墙砌体材料厚度为240。`（200 墙按 `100`、240 墙按 `120` 核实）。
3. **模型与布局双可见及独立分块策略**：
   - 模板底栏与图框图签必须同时在**模型空间与布局空间可见**，且**图框图签**与**底栏（平面图例/标高表/说明）**必须保持**两个独立可选块（严禁打包成单一总块）**；仅历史兼容任务显式配置 `singleSourceOnly: true` 时才启用布局单源限制；终审支持按图幅数量校核模型空间独立图签块与底栏块（`requireModelTitleblock`、`requirePerSheetModelVisibility`），且当设置 `requireModelVisibility=true` 并提供 `modelOrigin` 时，写图自动开启 `mirrorToModelSpace` 将图框图签、底栏、图名、比例与面积文本同步镜像到模型空间；
   - 优先放在最外侧轴号下方（下排）或最外侧轴号与图签之间（右排），禁止侵入 4 道 `Defpoints` 辅助框与外围尺寸区；
   - 原图框（如不足标准 A3 尺寸 `42000 × 29700 mm`）容纳不下时，**优先保持 `1:100` 比例切换大一号标准图幅（如 A3 → A2）**，完整克隆复用原图签样式（或通过 `tftk-cad` 套用对应公司原框）等比落位，彻底清理旧偏小框以防叠印。

---

## 二、图名与建筑面积标注（与 `S01` 严守分界）

项目编号未核定且现用图签缺少该栏时，在 `constructionDepth.titleAndArea.sheets[]` 的对应布局填写 `pendingProjectCodeCell`，其中 `value` 为“待核”，`blankBox` 为经原图核实的纸空间空白范围 `[左, 下, 右, 上]`（mm）。写入后复核新栏及原有设计号、图号。登记“待核”的图纸按遗留项签发规则处理。

1. **严守 `S01`**：房间内部依然禁止出现任何房间面积文字及混排面积段。
2. **图名与 `S06` 建筑面积**：
   - 四幅（或各层）图名使用天正国标图名对象（图名及比例均用 -宋体、间距系数 0.60，图名字高 `5.0 mm`、比例 `3.5 mm`，自带下划线）；
   - 图名下方按需要按 P05 采用 FY_HZ 纸面 4.0 mm、宽 0.7 的天正文字 + 上标 `㎡` 标注本层、主体、附属及总建筑面积（屋顶平面仅标图名与比例）。
3. **图名与图签「图纸名称」同名强校**：
   - 每张图纸图面图名（如`一层建筑平面图`或`一层平面图`）与右侧图签栏「图纸名称」**必须字面 100% 一致**，终核直接拦截一字之差（如`一层平面图` vs `一层建筑平面图`）。

---

## 三、厨卫留洞（`PD1~PD3`）与空调孔（`KD1~KD3`）

1. **模板原生对象强制与空调/入户门/家具避让**（详见 [indoor-ac.md](indoor-ac.md) 与 [ac_room_coverage.py](../native/ac_room_coverage.py)）：
   - **图层与母本原生对象强制（按 [平面标注.dwg](../assets/annotation-template/平面标注.dwg) 第二部分最终定案）**：
     - 空调室内机/外机/留洞孔与 `KD1~KD3` 引注统一归层 **`J-空调机位`（ACI `120`）**；直接克隆第二部分模板对象：`空调柜机`（`1AEC`）、`空调挂机`（`1AB0`）、`低位空调机`（`1AB1`）、`高位空调机`（`1AB2`）、`FGGG` 两台外机（`1AB7`）、空调留洞块 `1AB8` 与 `TDbSymbComposing` 引注 `KD1`（`1AB9`）/`KD2`（`1AD3`）/`KD3`（`1AD8`）；
     - 厨卫留洞孔块与 `PD1~PD3` 引注统一归层 **`J-PM-厨卫`（ACI `33`）**；直接克隆第二部分模板对象：留洞块 `A$C17957AA0`（`1ABA`）与 `TDbSymbComposing` 引注 `PD1`（`1ABC`）/`PD2`（`1ABD`）/`PD3`（`1ACC`）；厨房热水器由圆角矩形 `1AD6`（`A-电气专业设备` ACI `33`）与原生 `TDbText` `"R"`（`1AD5`）成组克隆；
     - `intake` 默认开启 `requireTemplateNativeSymbols=true`、`requireNativeStepSymbols=true` 与 `requireSection2Layers=true`，终审禁止普通直线+单行文字替身及跨层错归（`symbol-layer-mismatch` / `symbol-not-template-native`）；
   - **入户防盗门 (`entryDoorFMD`)**：`intake` 自动将宽度 `≥ 1500 mm` 的非 `FMD` 门候选预填入 `entryDoorFMD`，终审在未填写清单时也会自动扫查大宽度 `M15xx~M29xx` 普通门号，禁止沿用普通 `M` 编号，须核改 `FMD` 系列（如 `FMD1824`、`FMD2024`）；
   - **入口门廊与家具避让、柜机斜放**：检出入口门廊/玄关或家具块时自动开启 `porchReviewRequired` / `furnitureReviewRequired`，`indoorAC` 通过 `porchForbiddenZones` 拦截外机落入入户门廊及门扇开启区；**柜机（`1AEC`）在房间转角处默认 45° 靠角斜放（`cornerAngled: true`）**，校验机身与家具零碰撞；卧室挂机通过 `noBlow` 校验不直吹床头；
   - **客厅、会客厅、餐厅、客餐厅**：统一使用 **`KD2`**（柜机 `Φ120`，孔中距楼面 `200 mm`，离墙边 `200 mm`）；
   - **卧室、书房、茶室、麻将、台球、客房等其他室内主要居留空间**：统一使用 **`KD1`**（挂机 `Φ80`，孔中距楼面 `2600 mm`，离墙边 `200 mm`；遇板底受限改用 **`KD3`** `Φ80`、孔顶距板底 `100 mm`）；
   - **起居室**：**默认不设空调**（禁止放置室内外机或 `KD` 孔）；若整层无“客厅/会客厅”而以“起居厅”作唯一主厅，须在开局 `Invoke-PlanIntake.ps1` 体检中集中确认是否按 `KD2` 设空调。
2. **厨卫留洞与热水器**：
   - **`PD1`**：卫生间排气孔（`Φ120`，孔顶平梁底），**有外窗的卫生间统一居中置于卫生间窗户上**，引线斜向外侧并避开窗号；
   - **厨房热水器与 `PD2` 同步**：厨房靠燃气灶一侧的外墙墙角布置热水器（`1AD6` + `1AD5` `"R"`），并**同步补充燃气排气孔 `PD2`**（`Φ80`，孔中距顶棚 `350`，不可仅画 `PD3` 而漏配 `PD2`）；
   - **`PD3`**：抽油烟机排烟孔（`Φ160`，孔中距顶棚 `350`），**直接对应燃气灶中心**；
   - 同墙同时存在 `PD2` 与 `PD3` 时必须分别画孔、平行向外分别引注；暗卫无外墙且无明确排气井道时列待核，严禁穿卧厅墙直排。

---

## 四、室内楼梯上下行与室外台阶

1. **室内楼梯原生对象与顶层去向**：
   - 室内楼梯必须是**可编辑天正楼梯对象（`TDbRectStair` / `TDbMultiStair`）**，终审不仅查全图存在性，还按 `stairs` 清单逐层/逐梯核对其范围落入原生天正楼梯对象，任一楼层混用普通踏步线均直接拦截 `stair-not-tianzheng-native`；
   - 以「站在本层往哪里走」为基准：通向上一层标 **“上”**、通向下一层标 **“下”**，中间层标 **“上/下”**（严禁重复叠标）；终审强制要求明确 **`topFloorStairToRoof`（顶层楼梯是否继续上屋面，禁止留 `null`）**，不上屋面时自动联动最高层楼梯，仅标 **“下”** 并拦截多余 **“上”**。
2. **室外台阶、门廊柱局部尺寸、室外标高与第三道尺寸**：
   - 室外台阶方向箭头（`上`）与 **`N ≥ 2` 级踢面引注 “砖砌踏步，×等分高”** 必须采用随包 [native-step-symbols.dwg](../assets/native-step-symbols.dwg) 的**天正原生对象（`TDbSymbArrow` + `TDbSymbMultiLeader`，归 `DIM_SYMB` ACI 3）**，禁止使用普通多段线与单行文字替身；依据规则 `C03`，上平台承接最后一级，平台外踏面数 `treadLines = N - 1`；
   - **局部细部尺寸比例与定长界线**：室外台阶局部尺寸（台阶宽 `widthMM`、踏面宽 `treadWidthMM`、平台进深 `landingDepthMM`）与门廊柱截面尺寸（`column-width` / `column-depth`）统一采用 **比例 `1:75`、定长尺寸界线 `500 mm`**（`scale: 75, fixedExtLen: 500`）；
   - **室外地坪标高（如 `-0.450`）**：优先放置于建筑外轮廓近旁无文字、无尺寸、无踏步干扰的开阔留白区，以图面美观整洁为主；
   - **外围第三道洞口尺寸**：有门窗开间的第三道洞口标注合并为**连续不断开的单一 `TDbDimension2` 整链**，按 D24 在承担定位的有效共用轴增加分段测站，保持同一可编辑整链（无门窗开间不拉第三道）；
   - **`N = 1` 单级踏步**：仅标原生 `TDbSymbArrow` **“上”**，禁止写“一等分高”；
   - **坡道**：单独以坡道符号与“上”表达，不套用砖砌踏步文字；非砖砌构造按项目资料覆盖。

---

## 五、露台、阳台、屋顶排水与雨水管（连续顺号与纸面防撞）

1. **分区分级坡向**：
   - 每个独立露台（常用 `2%`）、阳台（常用 `1%`）、天沟（常用 `1%`）及坡屋面（如 `1:2`）各自标注高→低坡向箭头与坡度，屋面坡向与天沟纵坡分标，天沟箭头置入沟内，清理沟内多余通长线与无依据裸檐箭头；
   - 提供标高时校核起点标高严格高于终点标高（零反坡）；自由排水檐口明确豁免、不强加天沟与雨水口。
2. **雨水口与立管连续顺号（`Y1~Yn`）**：
   - 雨水口落实际汇水低点，立管落实际管位；
   - **清理删减无依据立管后，全图雨水立管必须重新连续顺号（`Y1、Y2…Yn`，禁止出现缺号跳号）**；
   - 同根立管跨层对齐容差 `≤ 20 mm`（转折错位须另附依据），且严禁与门窗洞、柱或入口冲突。
3. **SU 屋顶正投影四类全核与待决项闭环**：
   - 终审强制要求明确 `roofSuOverlay.hasSuModel`（`true`/`false`，禁止留 `null`）；存在 SU 模型（`hasSuModel = true`）时，屋顶平面必须完成顶视正投影叠合核对并登记 **主屋面、偏屋低屋面、栏顶/女儿墙、下层可见投影** 四类全覆盖（缺项触发 `roof-su-overlay-incomplete`）；
   - [plan_construction_depth.py](../native/plan_construction_depth.py) 结合同版 PDF 与视口参数检查所有新增标注（`Y1~Yn`、`1:2`/`1%`/`2%`、`PD1~PD3`、`KD1~KD3`、外机框、踏步引注、楼面标高与门窗编号），按最小纸面净距（默认 `minClearanceMM = 1.0 mm`）记录压线、压字或紧贴报警。按[实际出图可读性分级](acceptance.md)判断处置。自动检查与实际分级分别保存，保留未放行状态；所有 `pendingItems`（如檐沟纵坡、雨水口、三层墙顶衔接、未定 `PD2`）由终审自动导出 `construction-depth-pending.csv` 并写入 `同版核对单.txt`。

---

## 六、`review-basis.json` 中 `constructionDepth` 机读配置与自动出图闭合

`plan-intake` 生成的 `review-basis-draft.json` 已内置以下结构骨架，请在集中确认后补全具体条目。`Invoke-PlanDraw.ps1` 会通过 `plan_construction_depth.build_plan_fragment` 在写图前执行快速校验（拦截反坡、断号 `Y#`、`C03` 踏面数错误、门垛/外墙厚缺失及图名/图签不一致），并经 [NativeConstructionDepth.cs](../native/source_plan/NativeConstructionDepth.cs) 在模型空间生成 `PD1~PD3`、楼梯上下行、砖砌踏步、坡向箭头与 `Y1..Yn` 立管，按模型与布局双可见要求生成三栏底栏（与图框图签独立可选取）、`A-表格` (ACI 50)、原公司图签及 `3.5 mm` 黑体面积指标；`Invoke-PlanReview.ps1 -Final` 默认严格执行 `constructionDepth` 全项复核与图面交叉检查（只有与本次发行锁、已登记历史运行树和冻结依据一致的历史复现可豁免；使用当前引擎直接生成时须逐项核实）：

```json
"constructionDepth": {
  "contract": "plan.construction-depth.v1",
  "constructionTemplateDwg": "平面标注.dwg",
  "requireSection2Layers": true,
  "floorOrigins": {
    "1": [545783, -775000],
    "2": [581270, -775000],
    "3": [619977, -775000],
    "4": [670500, -775000]
  },
  "templateClones": [],
  "acSymbols": [],
  "bottomStrip": {
    "required": true,
    "singleSourceOnly": false,
    "requireModelVisibility": true,
    "requireModelTitleblock": true,
    "requirePerSheetModelVisibility": true,
    "requireSeparateFromTitleblock": true,
    "orientation": "horizontal",
    "donorHandle": "1648",
    "preferredSpace": "paper",
    "gridLayer": "A-表格",
    "gridACI": 50,
    "requiredSections": ["平面图例", "房间楼面标高表", "图纸说明"],
    "doorJambText": "120",
    "exteriorWallThicknessText": "240",
    "requireLegendCodes": ["KD1", "KD2", "PD1", "PD3", "Y"]
  },
  "titleAndArea": {
    "requireTitleblockMatch": true,
    "sheets": [
      {
        "layout": "建施-B01",
        "paperSize": "A2",
        "titleblockDwg": "公司原框_A2.dwg",
        "drawingTitle": "一层建筑平面图",
        "titleblockTitle": "一层建筑平面图",
        "areaTexts": ["242.18㎡", "555.37㎡"],
        "isRoof": false
      }
    ]
  },
  "kitchenBathHoles": [
    {"floor": 1, "room": "厨房", "code": "PD3", "wall": "J", "point": [1000, 2000]},
    {"floor": 1, "room": "厨房", "code": "PD2", "wall": "J", "pending": true, "pendingReason": "燃气热水器位置待定"}
  ],
  "stairs": [
    {"floor": 1, "handle": "ST1", "expectedDirections": ["上"], "bounds": [[0, 0], [3000, 3000]]}
  ],
  "outdoorSteps": [
    {"floor": 1, "location": "主入口", "risers": 3, "treadLines": 2, "point": [5000, 1000]}
  ],
  "drainageZones": [
    {"floor": 3, "name": "中露台", "slope": "2%", "outlet": "Y5", "bounds": [[0, 0], [5000, 2000]]}
  ],
  "rainwaterPipes": [
    {"tag": "Y1", "floor": 1, "point": [546983, -766000]},
    {"tag": "Y1", "floor": 4, "point": [671700, -766000]}
  ],
  "paperCollisionCheck": true
}
```
