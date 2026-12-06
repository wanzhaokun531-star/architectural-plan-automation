---
name: architectural-plan-automation
description: "Use when 用户需要把定稿方案 DWG 生成建筑施工图平面、修订已有平面、增补室内空调或只读复核成图，涉及 AutoCAD 2020、天正原生对象、轴网、尺寸链、门窗编号、房名、标高、室内空调与通用 SourcePlan 数据驱动深化。适用范围为建筑平面。"
---

# 建筑施工图平面自动化

将定稿方案与已确认的项目参数转换为可编辑、可逐项重开核验的建筑施工图平面。严格遵守**独立执行红线**：禁止调用、导入或转交给 `tianzheng-linework`，禁止借用其转换件或回执作为本次成果；用户最新明确要求优先，立面、剖面与结构计算按对应任务处理。

## 一、强制启动与统一架构工作流

正式平面终核执行 [P0 独立质量核验](references/independent-quality.md)。体检独立枚举内外门窗及偏墙，出图前集中确认缺乏来源的门类、空间用途与完成面高差。原图事实、设计决定及生成配置须可分别回查。核定的外窗用 LC，室内推拉门用 M，外推拉门用 LM。

卫生间按[原图围合、房名与排风](references/independent-quality.md#卫生间围合房名与排风)逐间深化。入户数和便器数均不能替代房间数。逐间核原生墙、门洞、所属外窗及成图房名、PD1 实物与引注。

空调外机先核既有可用机位，再按背立面、侧立面靠后位置、正立面有依据的凹口逐间比选。重开按同层两台机身外轮廓核最短净距，300 mm 合格；同时核雨水立管与装饰柱。卧室单候选缺后侧墙段比对时列入核对单。[空调选位规则](references/indoor-ac.md)

1. **先核统一引擎与分流路由**：在技能根目录（`$planSkill`）运行预检（有原图时必传 `--source`）：
   ```powershell
   python -B -X utf8 "$planSkill/native/runtime_preflight.py" --list-modes --source "<原图.dwg>"
   ```
   本包已全面收口为统一数据驱动架构：**[SourcePlan.dll](tools/SourcePlan.dll)** + **[SourcePlanLevel.arx](tools/SourcePlanLevel.arx)** + **[PlanDrawingReview.dll](tools/PlanDrawingReview.dll)** + **[OwnedHostHelpers.dll](host/controller/OwnedHostHelpers.dll)**，根据 `sourceRoute` 与 `sourcePlanEngine` 选定唯一路线：
   显式使用 `-PlanSpec` 时，在预检命令中加入 `--direct`。这样已登记原图也会按本次采用的默认发行核验。
   - **已登记项目复跑**（`sourceRoute.matched == true 且 admittedModes 包含 generate`）：经 [Invoke-PlanDraw.ps1](tools/Invoke-PlanDraw.ps1) `-Mode generate` 自动路由到本机已验发行运行。
   - **任意新原图整图深化（默认主线）**：**必须先跑 1 次只读原图体检**收集全部确认项，再构造纯数据 `plan.json` + `review-basis.json`，直接调用 `tools/Invoke-PlanDraw.ps1 -PlanSpec <plan.json> -ReviewBasis <basis.json>`。
2. **新图开局一次性体检与集中确认（禁止碎片打断/废弃试打）**：
   - 运行 [Invoke-PlanIntake.ps1](tools/Invoke-PlanIntake.ps1) `-Source "<原图.dwg>" -WorkDirectory "<新过程目录>"`（单次只读 CAD 扫描，输出 `intake-summary.json`、`intake-confirmation.md` 及预填骨架 `plan-draft.json`、`review-basis-draft.json` 和 `p0-evidence-draft.json`）。
   - 通用引擎 [SourcePlan.dll](tools/SourcePlan.dll) 已内置：`_TCH_DIM` 西文宽 `0.7` 与 `Dimtmove=2` 自动校准、局部踏步与柱截面尺寸 `1:75` 比例及定长尺寸界线 `500 mm`、`TDbOpening` 特性字高 `2.5` 及 `$xx$_TCH_WINDOW` 样式/图层归一、空白门窗/墙洞首次编号、**`openingUpdates` 原生 `TDbOpening`/`TDbCornerWin` 宽/高/窗台高改写与墙垛越界保护、已确认外立面 `openingDeletes`/`openingAdds` 洞口增删及重开回读校验**、经确认非标门垛原位微移（`openingMoves`）、动态块与非 `DBText` 房名兼容、`columnReplacements` 原生柱（`TDbColumn`）替换、`TMultiStair` 多跑楼梯、`600 mm` 以下短尺寸自动交替 `oppositeText` 预避让（1:75 局部标注自动缩放阈值）、第二部分纯模板空调/留洞块居中落位（柜机靠角 45° 斜放）与右向镜像防倒字（`MIRRTEXT=0`）、厨房靠燃气灶侧墙角热水器（`1AD6+1AD5`）与同步 `PD2` 燃气孔、卫生间 `PD1` 按本室可用外窗中心或经确认的实墙孔位布置、天正原生 `TDbSymbArrow`/`TDbSymbMultiLeader` 室外踏步箭头与引注（源自 `assets/native-step-symbols.dwg`），以及原位局部标注微调；同时体检自动筛查 **0 层残留/ACI 250 对象、潜在 0 层家具块、非原生柱轮廓及墙缺口二维块门**。
   - **严禁**跳过此步或分 3~4 轮陆续发问；应把体检检出的 **全部门窗“原号 vs 天正实测宽高”冲突、空白原编号洞口、楼层层高/完成面标高缺省、组合门高差、屋面缺失项及室内空调设位需求** 在同一轮内**一次性向用户确认完毕**。
   - 当目标是“整套建筑平面深化”时，**严禁先跑一版后续会被整图丢弃的试打图**。
   - **严禁**为一个常规新户型从头克隆整套发行包或现场编辑编译 C++/C#（[source_bound_draw.py](native/source_bound_draw.py) + [SourcePlan.dll](tools/SourcePlan.dll) 为全数据驱动引擎，只有遇到炸碎纯线墙、旋转镜像多栋或未覆盖异形对象时，才允许报告边界并扩展通用引擎）。
3. **只走受控隔离入口，区分快速局部微调与正式终核发布**：
   - 全新整图写图走 [Invoke-PlanDraw.ps1](tools/Invoke-PlanDraw.ps1)；局部房名/短尺寸/轴号/图名/字高校正走 [Invoke-PlanLocalRepair.ps1](tools/Invoke-PlanLocalRepair.ps1)；室内空调专项走 [Invoke-PlanIndoorAC.ps1](tools/Invoke-PlanIndoorAC.ps1)；正式验收复核走 [Invoke-PlanReview.ps1](tools/Invoke-PlanReview.ps1)。严禁触碰用户日常 AutoCAD 进程，所有输出写入新路径。
   - **纸面净空与文字排版未 100% 通过前，严禁反复重跑完整终核发布**：必须先通过 `Invoke-PlanLocalRepair.ps1 -PlotCheck` 快速局部修图与单会话实打核对，确认纸面零压字、2.8 mm 尺寸字高合格后，再跑 **1 次** `Invoke-PlanReview.ps1 -Final` 完成最终发布。

## 二、任务路由决策表（唯一推荐入口）

| 任务场景 | 前置准入条件 | 唯一推荐入口与关键参数 |
|---|---|---|
| **新原图一次性只读体检（`intake`）** | 持有原始方案 DWG | `tools/Invoke-PlanIntake.ps1 -Source <原图> -WorkDirectory <新目录>` |
| **任意新原图整图深化（`generate` 主线）** | 已完成体检与一次性确认，基于 `plan-draft.json`、`review-basis-draft.json` 和 `p0-evidence-draft.json` 补全纯数据配置 | `tools/Invoke-PlanDraw.ps1 -Source <原图> -PlanSpec <plan.json> -ReviewBasis <basis.json> -Output <新DWG> [-AcModel <survey.json>]` |
| **已有成图局部标注微调（`local-repair`）** | 已生成候选图与 `project-repair.json` | `tools/Invoke-PlanLocalRepair.ps1 -Source <原图> -Drawing <成图> -RepairSpec <project-repair.json> -Output <新DWG> -WorkDirectory <新目录> [-Basis <依据> -PlotCheck]` |
| **已有成图室内空调专项修订（`indoor-ac` / `acOnly`）** | 已有家具成图与 `review-basis.json`（含 `indoorAC` 及 `sourceSHA256`） | `tools/Invoke-PlanIndoorAC.ps1 -Drawing <成图> -Basis <依据.json> -Output <新DWG> -WorkDirectory <新目录>` |
| **已有成图独立终核 / 局部修（`review`）** | 已有成图与冻结依据（`ReviewBasis`） | `tools/Invoke-PlanReview.ps1 -Source <原图> -Drawing <成图> -Basis <依据.json> -WorkDirectory <新目录> [-Repair] [-Final]` |
| **已登记项目分流复跑** | `sourceRoute.matched == true 且 admittedModes 包含 generate` | `tools/Invoke-PlanDraw.ps1 -Source <原图> -Output <新DWG> -Mode generate`（自动绑定 [local-generation-routes.json](assets/local-generation-routes.json)） |
| **普通 CAD 线稿分层清点（`linework-inspect`）** | 只读读取可见图框、图名与层高 | `tools/Invoke-PlanDraw.ps1 -InspectFramedLinework -Source <原图> -Output <清点.json>` |
| **楼梯按层高计算与原生命令构建** | 已提供层高与楼梯参数 | `tools/Build-StoreyStair.ps1 -AutoCADDirectory <ACAD目录> -Output <dll>`（详见[楼梯设计](references/stair-design.md)） |

归档图纸面空调专项检查可用 `Invoke-PlanReview.ps1 -AcPlotCheck`。此模式只读原件并打印冻结的全部布局，记录专项结果。

## 三、核心硬约束速查（重开 + 同版实打为准）

| 约束域 | 核心标准（现行强制参数） | 关键验收规则 |
|---|---|---|
| **三套强制文字**（N06/L08/Y10） | `FY_HZ`：`tssdeng.shx+hztxt.shx`，纸面 `4.0`，宽 `0.7`<br>`_TCH_WINDOW`：`simplex.shx+gbcbig.shx`，纸面 `2.5`，宽 `0.65`，固定高及天正对象特性文字高度均为 `2.5`，同版 PDF 逐樘量取纸面字高 `2.5 mm`<br>`_TCH_DIM`：`simplex.shx+gbcbig.shx`，纸面 `2.8`，宽 `0.7` | 来源锁定于 `assets/annotation-template/standard.json` 与 `typography.tsv`；禁止覆盖或回退旧值；同时核样式定义、渲染叶字宽及有效字高 |
| **禁留与面积**（D23/S01/S06） | **取消全部室内尺寸与房间面积**；图名下建筑面积采用黑体 `3.5 mm` + 上标 `㎡` | 仅保留房名及门窗号（屋顶只标图名/比例）；**图面图名与右图签「图纸名称」须字面 100% 一致** |
| **四道辅助框与换框**（Y07/Y08） | 每幅模型保留 **4 道 `Defpoints` 实体辅助框**；原框装不下时不缩 `1:100` 比例，优先升大标准图幅（如 A3→A2）并复用原图签 | 辅助框 ACI 8 虚线不打印；换框时清理旧偏小框，保持原图签样式/字段等比独立落位 |
| **模板底栏**（图例/表/说明） | 完整复用 [平面标注.dwg](assets/annotation-template/平面标注.dwg) 横排 `fg54455445`（`1648`）或竖排 `gf454543`（`17E3`）母本；`ACI 25` 尺寸锁死、`ACI 6` 洋红区随图幅伸缩；图例不改、标高表仅改结构标高、说明**仅改绿色（ACI 3）门垛与外墙厚** | **模型与布局均可见，图框图签（可替换）与底栏图例必须各自独立可选（严禁打包成总块）**；下排或右排置入且不侵入 4 道辅助框；表格线归 `A-表格`（ACI 50） |
| **室内空调**（各项目强制） | **图层按第二部分定案归 `J-空调机位`（ACI 120）**，克隆 `空调柜机`/`空调挂机`/`低位空调机`/`高位空调机`/`FGGG` 及留洞 `1AB8`+`KD1~KD3`；**客厅/餐厅 `KD2`（Φ120/200，柜机靠墙角 45° 斜放），卧室等 `KD1`（Φ80/2600）或 `KD3`（距板底 100）；起居室默认不设** | 执行[通用规则与输入说明](references/indoor-ac.md)与[ac_room_coverage.py](native/ac_room_coverage.py)；**外机禁入入户门廊 (`porchForbiddenZones`)、斜放柜机避开家具碰撞、卧室挂机禁直吹床头 (`noBlow`)**，强制校模板原生符号与图层 |
| **厨卫留洞**（PD1~PD3） | **图层按第二部分定案归 `J-PM-厨卫`（ACI 33）**，克隆留洞 `A$C17957AA0`（`1ABA`）与 `TDbSymbComposing` `PD1`（`1ABC`）/`PD2`（`1ABD`）/`PD3`（`1ACC`）；**厨房靠燃气灶侧墙角布置热水器（`1AD6` 矩形 + `1AD5` `"R"`，`A-电气专业设备` ACI 33）并同步补充 `PD2` 燃气孔**，`PD3` 对应燃气灶中心；**卫生间 `PD1` 核对本室可用外窗中心，有来源的特殊孔位逐室复核** | 强制校验 `TDbSymbComposing`/`TDbSymbMultiLeader` 及 `J-PM-厨卫` 归层；有热水器必同步落位非待核 `PD2`，同墙 `PD2`/`PD3` 分孔分引注；暗卫无外墙时进待核 CSV 与核对单 |
| **楼梯、室外台阶与局部标注** | **室内楼梯必用可编辑天正楼梯 (`TDbRectStair`/`TDbMultiStair`)**；按本层去向标 `上`/`下`（**顶层不上屋面禁标 `上`**）；室外台阶方向箭头（`上`）与 `N ≥ 2` 引注 **“砖砌踏步，×等分高”** 必须使用**天正原生 `TDbSymbArrow` 与 `TDbSymbMultiLeader`**（`DIM_SYMB` ACI 3）；**室外台阶与门廊柱局部尺寸统一改用 `1:75` 比例、定长尺寸界线 `500 mm`**；**室外标高（如 `-0.450`）置于无文字尺寸的留白处以美观为主**；**外围第三道洞口尺寸在有门窗开间内连续不断开** | 拒绝普通踏步线及普通直线/文字踏步替身；室外踏步依 `C03` 核平台外踏面 `N - 1`，**补齐 1:75 / 500 mm 局部尺寸**；终审拦截拆分第三道洞口链 |
| **排水与雨水立管** | 露台（如 `2%`）、阳台/天沟（如 `1%`）、屋面（如 `1:2`）分标高→低坡向；**有 SU 时四类顶视叠加（主屋面/偏屋低屋面/栏顶/下层投影）**；**定案立管连续顺号 `Y1～Yn`** | 清理沟内多余通长线及无依据裸檐箭头；立管跨层对齐 `≤ 20 mm` 且避门窗/柱；全套新增标注纳入同版 PDF 纸面防撞终核 |
| **家具洁厨**（Y09/NC15/NC17） | 完整原件保留原块/嵌套/动态编辑能力；外层归用途层，适用内部成员归 `0` 层及 `ByLayer` | 禁止炸块、转静态或重组；图外共享引用冲突仅按最小依赖隔离；八类构件按空间与几何识别 |
| **填色清理**（NC06） | 仅清理确认的方案表现“平面填色”及无引用专用图层 | 保留墙柱、构造及家具正常填充与图外共享引用 |
| **门窗与资料**（O09/QA11） | **开局先对比天正实测宽高与原编号，主/次入户门识别改 `FMD` 防盗门**；有 SU/门窗表先做 `≤ 2%` 尺度与外立面窗轮廓预检（内墙未切穿仍有效），按**已建模外立面可见洞口**逐樘核，**SKP 未建室内门及整面省略门窗的立面直接沿用原 DWG 布置**；**三维跨层通高窗（无论背后挑空或有楼板）上下层统一填整窗编号，禁止索要窗台/洞顶标高或楼板边作阻断** | 尺寸变更经 `openingUpdates` 改写 `TDbOpening`/`TDbCornerWin` 原生宽高/台高（含 `hostWallHandle`/`minJambMM` 门垛保护，禁只改号不改属性），经确认的整樘增删走 `openingDeletes`/`openingAdds` 并经 `captions` 改号；字边至可见框边净距 120 mm；同步清单与尺寸；门垛只读量核（TL11） |
| **主体/围墙与墙高**（D31/B04/SE02） | 围墙及其门洞从主体包络、主轴网和主外围尺寸排除；围墙长度与门号单列 | 通用引擎内置 `verifyAllWalls`；[PlanDrawingReview.dll](tools/PlanDrawingReview.dll) 与 [wall_height_pipeline.py](native/wall_height_pipeline.py) 直接在正式读回流程中重开读取每面 `TDbWall` 的高度、底标高、左右厚度、基线与矮墙用途，无需额外启动旧版 ARX；缺省按 `3.3 m` 标明默认 |
| **轴网与A28引线**（A26–A32） | 先跨层叠合墙柱建全楼统一逻辑轴表，再分侧排号；旧表达在原生候选验毕后成组退出 | A28 避让仅允许直引或一次转折斜段直连圆周；同位同号独立重开复测 |
| **交付与口径**（P04/P06/G09） | 局部自动修复最多 2 种策略；正式版由同一版 DWG 整套实打一次并核纸面净空 | “任务完成”与“全规则通过”分开记实；未解决项与未核范围必须带同版 SHA-256 进遗留清单 |

## 四、标准执行顺序

1. **一次性体检与预填骨架（1 次只读 CAD）**：运行 `Invoke-PlanIntake.ps1` 输出 `intake-summary.json`、`intake-confirmation.md` 及 `plan-draft.json`、`review-basis-draft.json` 和 `p0-evidence-draft.json`；把全部门窗冲突（含**入户 `FMD` 防盗门**）、空白洞口、标高缺省（含结构降板口径与室外标高）、组合门高差、原图框升幅与独立图签复用、**应设空调房间/起居室或唯一起居厅判定/门廊与餐桌家具送风避让/厨卫 `PD1~PD3`（含 `PD2` 热水器位置与暗卫排放）/楼梯原生天正对象与顶层是否上屋面/室外台阶踏面数及宽深尺寸/露台阳台与 SU 屋面四类叠加及 `Y1~Yn` 雨水管**汇总成 **1 份问题**向用户集中确认。
   厨房逐层核定。独立依据草稿带有 `draft: true`，经核定另存正式文件后，将路径及最终 SHA-256 记入 `review-basis.json` 的 `p0Evidence`。
2. **基于骨架补全 `plan.json` 与 `review-basis.json`**：直接完善 `layerSpecs`/`donors`/`walls`/`captions`/`columnReplacements`、`indoorAC` 与 **`constructionDepth`** 契约字段（`plan.json`/`basis.json` 放于体检同目录或传 `-AcModel` 可直接复用体检 `survey.json`，免额外启动读图 CAD）；严禁遗漏体检检出的 0 层 ACI 250 散线、家具块、柱替换与二维块门；外围尺寸默认启用 `< 600 mm` 短段 `oppositeText` 交替预避让，并在单会话内自动完成 `_TCH_DIM`（宽 `0.7`）与门窗样式/特性字高 `2.5` 校准。
3. **原生写图和逐批改号**。通用 `Invoke-PlanDraw.ps1 -PlanSpec` 先在独立 CAD 进程写入墙高、楼梯、标高、设备、图框与底栏，再依次启动独立进程改门窗号。每批验证模块指纹、进程正常退出、输入与上一步输出的 DWG 指纹一致，随后独立重开核对整图。
4. **快速局部微调与纸面实打闭环（按需 1–2 轮，不重跑逐墙高度核验）**：若初版 PDF 出现少量房名、短尺寸、轴号、`Y1~Yn` 与 `1:2`/`1%`、外机框或 `KD`/`PD` 压字，使用 `tools/Invoke-PlanLocalRepair.ps1 -RepairSpec <project-repair.json> -PlotCheck` 快速原位修图并单会话重打 PDF 确认净空（传 `-Basis` 时同步复核 `indoorAC` 重开与同版实打）。
5. **最终正式发布与全模型残留/逐墙终核（`Invoke-PlanReview.ps1 -Final`）**：纸面 100% 合格后执行终版发布——原图读回、成图读回和同版打印分别在独立进程完成，每步核对输入指纹和正常退出回执；整套终核涵盖：全模型 `0` 层 ACI 250/未登记残留与 `A-COLUMN` 非 `TDbColumn` 扫描、门窗特性样式/字高/120 mm 可见边净距核验、室内空调逐间重开与同版实打（`indoor-ac-check.json` / `indoor-ac-print.json`）、**施工图深度机检（[plan_construction_depth.py](native/plan_construction_depth.py)：模型与布局双可见图框图签及独立底栏（图例/表/说明）、图名与图签同名、`PD1~PD3`、`上/下` 与砖砌踏步等分、`Y1~Yn` 连续顺号跨层对齐及全图纸面防撞 → `construction-depth-check.json` / `construction-depth-print.json`）**、以及由 `PlanDrawingReview.dll` 直接读取并与 `wall_height_pipeline.py` 对账的逐墙高度终核（`storey-wall-height-readback.json`）——合并输出同版 DWG、合并 PDF、核对单与 P06 遗留清单。

## 五、按需懒加载参考文档索引

> **原则**：**仅在当前任务明确涉及对应主题时读取对应文件**，不要一次性全量加载全量文档。

| 触发主题 | 按需读取文件 |
|---|---|
| 施工图深度扩展规则（底栏/留洞/楼梯/排水） | [施工图深度扩展规则](references/construction-plan-depth.md)、[模板契约](assets/annotation-template/construction-depth-template.json) |
| 通用规则正文与条款号查询 | [通用规则汇总](references/rules.md)、[随包规则索引](references/rule-index.md) |
| 规则调度保障与门禁契约 | [规则执行保障](references/rule-execution-assurance.md)、[运行一致性流程](references/runtime-consistency.md) |
| 版本锁定、独立复核与实测终核 | [平面出图版本与实测终核](references/release-and-drawing-checks.md)、[逐层验收清单](references/acceptance.md)、[质量闭合门禁](references/quality-closure.md) |
| 原生命令、模块边界与模板规范 | [原生工具与入口边界](references/native-tools.md)、[模板通用强规则](references/template-standard.md)、[项目参数与边界](references/project-parameters.md) |
| 轴网、柱、外围逐侧与标高 | [通用轴网执行](references/axis-network.md)、[全楼统一轴表](references/building-axis-registry.md)、[主体外围逐侧合同](references/perimeter-side-plan.md)、[原生轴网采用输入](references/native-axis-controls.md)、[柱识别及修复](references/column-recognition-repair.md)、[标高实例与楼面采用](references/elevation-instances.md) |
| 家具洁厨、填色、门窗、空调与楼梯 | [家具识别与独立验收](references/furniture-recognition.md)、[家具内部归0与共享隔离](references/furniture-block-normalization.md)、[家具覆盖状态](references/furniture-coverage.md)、[家具组合识别与边界](references/furniture-topology.md)、[平面填色清理](references/presentation-fill-cleanup.md)、[门窗资料采用](references/design-sources.md)、[室内空调机位与穿墙孔](references/indoor-ac.md)、[楼梯按层高计算与替换](references/stair-design.md) |
| 安装部署与历史单项目回归（仅排障时读） | [换机安装指南](references/portable-install.md)、[轴网回归台账](references/axis-regression-cases.md)、[家具回归台账](references/furniture-regression-cases.md) |

## 六、本机分流路由与版本锁定

- **本地已登记项目分流**由 [local-generation-routes.json](assets/local-generation-routes.json) 与各项目锁定文件 `assets/release-locks/<sourceSHA256>.json` 管理（禁止将单项目句柄、坐标、层高写入通用规则或源码）。
- **随包默认发行锁**与完整清单分别见 `assets/release-locks/default.json`、[package-manifest.json](package-manifest.json) 与 [PACKAGE-INFO.json](PACKAGE-INFO.json)；换机安装规范见 [README.md](README.md)。
