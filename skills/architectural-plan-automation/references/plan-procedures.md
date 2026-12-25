# 平面操作与核对表

## 网站单会话无人值守

所有生图任务中，将一次性确认清单作为待核记录，原线程继续所有有依据、可独立完成的工作，不询问客户或等待补件。缺少依据的参数不得推定。保留 P04/P06 终核、独立重开与同版实打。接单器复核须调用 `native/plan_release_admission.py` 的 `evaluate_publish_gate` 并显式传入受信任的 `gateway_context`，由其调用 `classify_gateway_review`，授权只取站端或网关已核真的本单、本轮、策略版本、原图及终图逐项书面记录，禁用模型自填的签署人、授权文件或放行结论。Rule 1 与 Rule 3 不可豁免。带遗留时逐项核对绑定终图的 CSV，保留 `allRulesPassed=false`。缺签、资料冲突与专业硬错如实区分。人工委托也按不询问流程执行。

仅适用于接单器明确指派的网站单。清单只供逐项对照，不能代表设计师意图。AI 只记录实际生成的成果、委托明列而未生成的项目、工具报错和未核事项，不推算应有总数、完整率，不评判设计质量或完整性。发现清单与实物不符时核对本轮来源，补登记清单外的本单成果。照常执行专业检查和可行的修复，不以清单命中、AI 自评或签发作为订单本人取件条件。效果问题留给开发人员跟进。

### 2. 新原图一次只读体检

通过 [Invoke-PlanIntake.ps1](../tools/Invoke-PlanIntake.ps1) 或 `cad_plan_intake` 体检一次，先看 `intake-summary.json`、`intake-confirmation.md` 和 `intake-run-receipt.json`。读取 `plan-draft.json`、`review-basis-draft.json` 和 `p0-evidence-draft.json` 作为草稿，不为试探缺项先画一套废稿。

- 网站单先按本轮来源索引核对实际文件。有与本轮相符的 `job.json` 才用 `-JobManifest` / `--job-manifest` / `job_manifest`。它要求非空 `files`，各项有作业目录内的 `localPath` 或 `inputs/` 下的 `filename`。只有 `sourceIndex` 或 `workName/path` 时不要直接当旧总账传入。原图传 `-Source`，逐项传本轮实际附件、审阅依据和未读范围，参数见第二节。不可伪造总账或省略附件。
- 按 `input-snapshots/` 的冻结快照区分 `reviewed_full`、`reviewed_partial`、`unreviewed`、`unreadable`。前两态必须带匹配的 `snapshotSHA256` 和 `reviewEvidence`。缺失或损坏的总账保留 `roundInputCoverageStatus=unverified_no_manifest`，漏附件保留 `incomplete_missing_manifest_files`，有摘要不代表已审阅。
- 合看 `toConfirm` 五域和 `confirmationChecklist` 的 11 类内容。逐层核门窗空号、原号与天正实测宽高冲突、组合门高差、层高与完成面缺省（含降板和室外地坪），原图框升幅、图签复用与底栏。逐间核起居室或唯一起居厅、应设空调房间、门廊与餐桌送风避让、厨卫 `PD1~PD3`、热水器及暗卫排放。再核楼梯对象与顶层上屋面、室外踏步数与宽深、露台阳台与 SU 屋面四类叠加和 `Y1~Yn`，以及 0 层 ACI 250 散线、家具块、非原生柱与墙缺口二维块门。
- 人工委托和无人值守生产全程不提问、不等待补件。自行读取本单资料并测量，资料冲突、缺失及不能确认的结论随成果逐项列明。不得代填签署或跳过验收。

## 二、任务路由决策表（MCP 与 CLI 双端合同）

| 任务场景 | MCP 工具与关键差异参数 | CLI 等效入口与关键参数 |
|---|---|---|
| **宿主桌面与环境预检** | `cad_host_preflight`（检查 WindowStation/Desktop 与脚本可读性） | `python -B -X utf8 "$planSkill/native/runtime_preflight.py" --list-modes --source <原图>` |
| **新原图一次性只读体检（`intake`）** | `cad_plan_intake`（必传 `source_dwg`、`work_directory`；可选 `job_manifest`、`extra_inputs`、`review_records`、`unread_scope`、`retry_failed`、`request_id`；每次独立落入 `work_directory/intake-<runId>` 并返回 `intake-run-receipt.json`） | `tools/Invoke-PlanIntake.ps1 -Source <原图> -WorkDirectory <新目录> [-InputsManifest <manifest.json>] [-JobManifest <job.json>] [-ExtraInputs <文件列表>] [-UnreadScope <未读边界>]` |
| **决定表装配写图套件（`assemble`）** | `cad_plan_assemble_spec`（必传 `source_dwg`、`intake_dir`、`decisions`、`output_dir`；同步无 CAD 进程，可选 `strict`、`request_id`） | `python -B -X utf8 "$planSkill/native/plan_spec_assembler.py" --source <原图> --intake-dir <体检目录> --decisions <project-decisions.json> --output-dir <装配目录>` |
| **整图深化或生成候选（`generate` 主线）** | `cad_plan_draw_and_publish`（必传 `project_root`、`source_dwg`、`plan_spec`、`review_basis`；`ac_model` 可选；`stage: "candidate" \| "publish"`；返回 `effectiveReviewBasis`；支持 `pending_authorization`、`request_id`） | `tools/Invoke-PlanDraw.ps1 -Source <原图> -Mode generate -PlanSpec <plan.json> -ReviewBasis <basis.json> -Output <新DWG> [-AcModel <survey.json>] [-Stage candidate\|publish]` |
| **已有成图局部标注微调（`local-repair`）** | `cad_plan_local_repair`（必传 `source_dwg`、`drawing_dwg`、`repair_spec`、`output_dwg`、`work_directory`；可选 `review_basis`、`layouts`、`plot_check`、`request_id`；`releaseState: candidate_unreviewed`） | `tools/Invoke-PlanLocalRepair.ps1 -Source <原图> -Drawing <成图> -RepairSpec <project-repair.json> -Output <新DWG> -WorkDirectory <新目录> [-Basis <依据> -Layouts <列表> -PlotCheck]` |
| **已有成图独立终核与返修后直接签发（`review`）** | `cad_plan_review_final`（必传 `source_dwg`、`drawing_dwg`、`review_basis`、`work_directory`；传入 `final: true` + `publish_directory` 直接终核签发；支持 `pending_authorization`、`request_id`） | `tools/Invoke-PlanReview.ps1 -Source <原图> -Drawing <成图> -Basis <依据.json> -WorkDirectory <新目录> [-BasisDirectory <dir>] [-Repair] [-Final] [-PublishDirectory <新批次>] [-PendingAuthorization <auth.json>]` |
| **异步作业状态查询与恢复** | `cad_job_status`（传 `job_id`、`wait_seconds`；区分 `jobStatus` 与 `releaseState`，支持崩溃窗口已封存交付恢复） | —（CLI 同步阻塞返回） |
| **已有成图室内空调专项修订（`indoor-ac`）** | `cad_plan_indoor_ac`（必传 `drawing_dwg`、`review_basis`、`output_dwg`、`work_directory`；支持 `request_id`） | `tools/Invoke-PlanIndoorAC.ps1 -Drawing <成图> -Basis <依据.json> -Output <新DWG> -WorkDirectory <新目录>` |
| **已登记项目分流复跑** | —（需按具体 `PlanSpec` 走 MCP 或走 CLI 分流） | `tools/Invoke-PlanDraw.ps1 -Source <原图> -Output <新DWG> -Mode generate`（自动绑定 [local-generation-routes.json](../assets/local-generation-routes.json)） |
| **普通 CAD 线稿分层清点（`linework-inspect`）** | —（走 CLI 只读清点） | `tools/Invoke-PlanDraw.ps1 -InspectFramedLinework -Source <原图> -Output <清点.json>` |
| **归档图纸面空调专项检查** | —（走 CLI） | `tools/Invoke-PlanReview.ps1 -Source <原图> -Drawing <成图> -Basis <依据.json> -WorkDirectory <新目录> -AcPlotCheck` |
| **楼梯按层高计算与原生命令构建** | — | `tools/Build-StoreyStair.ps1 -AutoCADDirectory <ACAD目录> -Output <dll>`（详见[楼梯设计](../references/stair-design.md)） |

已返修候选的签发口径、逐对象 `pending_authorization` 字段要求与跨平台状态核验详见[同版候选签发](../references/release-and-drawing-checks.md#发布已经返修的候选-dwg)。

## 三、核心硬约束速查（重开 + 同版实打为准）

| 约束域 | 核心标准（现行强制参数） | 关键验收规则 |
|---|---|---|
| **三套强制文字**（N06/L08/Y10） | `FY_HZ`：`tssdeng.shx+hztxt.shx`，纸面 `4.0`，宽 `0.7`<br>`_TCH_WINDOW`：`simplex.shx+gbcbig.shx`，纸面 `2.5`，宽 `0.65`，固定高及天正对象特性文字高度均为 `2.5`，同版 PDF 逐樘量取纸面字高 `2.5 mm`<br>`_TCH_DIM`：`simplex.shx+gbcbig.shx`，纸面 `2.8`，宽 `0.7` | 来源锁定于 `assets/annotation-template/standard.json` 与 `typography.tsv`；禁止覆盖或回退旧值；同时核样式定义、渲染叶字宽及有效字高 |
| **禁留与面积**（D23/S01/S06） | **取消全部室内尺寸与房间面积**；图名下建筑面积采用 FY_HZ 纸面 4.0 mm、宽 0.7 + 上标 `㎡` | 仅保留房名及门窗号（屋顶只标图名/比例）；**图面图名与右图签「图纸名称」须字面 100% 一致** |
| **四道辅助框与换框**（Y07/Y08） | 每幅模型保留 **4 道 `Defpoints` 实体辅助框**；原框装不下时不缩 `1:100` 比例，优先升大标准图幅（如 A3→A2）并复用原图签 | 辅助框 ACI 8 虚线不打印；换框时清理旧偏小框，保持原图签样式/字段等比独立落位 |
| **模板底栏**（图例/表/说明） | 完整复用 [平面标注.dwg](../assets/annotation-template/平面标注.dwg) 横排 `fg54455445`（`1648`）或竖排 `gf454543`（`17E3`）母本；`ACI 25` 尺寸锁死、`ACI 6` 洋红区随图幅伸缩；图例不改、标高表仅改结构标高、说明**仅改绿色（ACI 3）门垛与外墙厚** | **模型与布局均可见，图框图签（可替换）与底栏图例必须各自独立可选（严禁打包成总块）**；下排或右排置入且不侵入 4 道辅助框；表格线归 `A-表格`（ACI 50） |
| **室内空调**（各项目强制） | **图层按第二部分定案归 `J-空调机位`（ACI 120）**，克隆 `空调柜机`/`空调挂机`/`低位空调机`/`高位空调机`/`FGGG` 及留洞 `1AB8`+`KD1~KD3`；**客厅/餐厅 `KD2`（Φ120/200，柜机靠墙角 45° 斜放），卧室等 `KD1`（Φ80/2600）或 `KD3`（距板底 100）；起居室默认不设** | 执行[通用规则与输入说明](../references/indoor-ac.md)与[ac_room_coverage.py](../native/ac_room_coverage.py)；**外机禁入入户门廊 (`porchForbiddenZones`)、斜放柜机避开家具碰撞、卧室挂机禁直吹床头 (`noBlow`)**，强制校模板原生符号与图层 |
| **厨卫留洞**（PD1~PD3） | **图层按第二部分定案归 `J-PM-厨卫`（ACI 33）**，克隆留洞 `A$C17957AA0`（`1ABA`）与 `TDbSymbComposing` `PD1`（`1ABC`）/`PD2`（`1ABD`）/`PD3`（`1ACC`）；**厨房靠燃气灶侧墙角布置热水器（`1AD6` 矩形 + `1AD5` `"R"`，`A-电气专业设备` ACI 33）并同步补充 `PD2` 燃气孔**，`PD3` 对应燃气灶中心；**卫生间 `PD1` 核对本室可用外窗中心，有来源的特殊孔位逐室复核** | 强制校验 `TDbSymbComposing`/`TDbSymbMultiLeader` 及 `J-PM-厨卫` 归层；有热水器必同步落位非待核 `PD2`，同墙 `PD2`/`PD3` 分孔分引注；暗卫无外墙时进待核 CSV 与核对单 |
| **楼梯、室外台阶与局部标注** | **室内楼梯必用可编辑天正楼梯 (`TDbRectStair`/`TDbMultiStair`/`TDbArcStair`)**；按本层去向标 `上`/`下`（**顶层不上屋面禁标 `上`**）；室外台阶方向箭头（`上`）与 `N ≥ 2` 引注 **“砖砌踏步，×等分高”** 必须使用**天正原生 `TDbSymbArrow` 与 `TDbSymbMultiLeader`**（`DIM_SYMB` ACI 3）；**室外台阶与门廊柱局部尺寸统一改用 `1:75` 比例、定长尺寸界线 `500 mm`**；**室外标高（如 `-0.450`）置于无文字尺寸的留白处以美观为主**；**外围第三道按 D24 在有效共用轴处分段，保持同一原生整链** | 拒绝普通踏步线及普通直线/文字踏步替身；室外踏步依 `C03` 核平台外踏面 `N - 1`，**补齐 1:75 / 500 mm 局部尺寸**；终审拦截拆分第三道洞口链 |
| **排水与雨水立管** | 露台（如 `2%`）、阳台/天沟（如 `1%`）、屋面（如 `1:2`）分标高→低坡向；**有 SU 时四类顶视叠加（主屋面/偏屋低屋面/栏顶/下层投影）**；**定案立管连续顺号 `Y1～Yn`** | 清理沟内多余通长线及无依据裸檐箭头；立管跨层对齐 `≤ 20 mm` 且避门窗/柱；全套新增标注纳入同版 PDF 纸面防撞终核 |
| **家具洁厨**（Y09/NC15/NC17） | 完整原件保留原块/嵌套/动态编辑能力；外层归用途层，适用内部成员归 `0` 层及 `ByLayer` | 禁止炸块、转静态或重组；图外共享引用冲突仅按最小依赖隔离；八类构件按空间与几何识别 |
| **填色清理**（NC06） | 仅清理确认的方案表现“平面填色”及无引用专用图层 | 保留墙柱、构造及家具正常填充与图外共享引用 |
| **门窗与资料**（O09/QA11） | **开局先对比天正实测宽高与原编号，主/次入户门识别改 `FMD` 防盗门**；有 SU/门窗表先做 `≤ 2%` 尺度与外立面窗轮廓预检（内墙未切穿仍有效），按**已建模外立面可见洞口**逐樘核，**SKP 未建室内门及整面省略门窗的立面直接沿用原 DWG 布置**；**三维跨层通高窗（无论背后挑空或有楼板）上下层统一填整窗编号，禁止索要窗台/洞顶标高或楼板边作阻断** | 尺寸变更经 `openingUpdates` 改写 `TDbOpening`/`TDbCornerWin` 原生宽高/台高（含 `hostWallHandle`/`minJambMM` 门垛保护，禁只改号不改属性），经确认的整樘增删走 `openingDeletes`/`openingAdds` 并经 `captions` 改号；字边至可见框边净距 120 mm；同步清单与尺寸；门垛按 TL11 自动移门，重开只读复测两侧净垛 |
| **主体/围墙与墙高**（D31/B04/SE02） | 围墙及其门洞从主体包络、主轴网和主外围尺寸排除；围墙长度与门号单列 | 通用引擎内置 `verifyAllWalls`；[PlanDrawingReview.dll](../tools/PlanDrawingReview.dll) 与 [wall_height_pipeline.py](../native/wall_height_pipeline.py) 直接在正式读回流程中重开读取每面 `TDbWall` 的高度、底标高、左右厚度、基线与矮墙用途，无需额外启动旧版 ARX；缺省按 `3.3 m` 标明默认 |
| **轴网与A28引线**（A26–A32） | 先跨层叠合墙柱建全楼统一逻辑轴表，再分侧排号；旧表达在原生候选验毕后成组退出 | A28 避让仅允许直引或一次转折斜段直连圆周；同位同号独立重开复测 |
| **交付与口径**（P04/P06/G09） | 按对象记录已试方法和可行路径，局部受阻继续其余项目；正式版由同一版 DWG 整套实打一次并核纸面净空 | “任务完成”与“全规则通过”分开记实；未解决项与未核范围必须带同版 SHA-256 进遗留清单 |

历史回放沿用所绑定的发行口径。

### 平面实物定位与同版复核

- 1:75 定长 500 mm 仅作为局部尺寸候选条件。绘前按柱截面或台阶参数核测站，重开时比对局部用途、原生夹点、基线和实际构件。不能证明归属的外侧链继续参加外围核验。原图调查与重开同时读圆半径、圆弧方向及多段线凸度。未闭合的弧线、不可展开的曲线需核定后重审。
- 灶具闭合外轮廓与装饰构件共用曲线展开。家具层的匿名灶具按同层 PD3 测站复核，孔号忽略大小写及首尾空白，数字楼层、1F 和 1层按同一楼层识别。
- 绘前检查同层拟放外框，重开和实打核对同层实装外框。允许边缘相接和不同楼层投影重叠。普通复核与局修先核全模型设备清单，再按所选视口核实纸面外框和 R 字连通性。正式终核须核全套布局。
- PD2 确认文件在引用章节内逐行登记，格式为 `PD2|楼层|分区|X|Y|状态`，例如 `PD2|1F|K1|0|980|reserved`。仅 `reserved` 可作为预留依据，`install` 表示安装，`revoked` 表示撤回。填写 pd2Reservations 的 point、basis=user-confirmed、recordFile、recordSHA256、section 和整行 quote。同孔冲突或无法判明时重新确认。旧确认句只在能唯一识别楼层、分区、孔位时采用。
- 原图和终图的嵌套柱按同组内实际位置和截面一对一核销。柱位重合、截面变化或缺件须核定后重审。混合构件同时提取闭合多段线与直线围合区域。
- 以确认厨房边界核实热水器整机安装侧，从终图反查多余的设备外框与 R 字组合。预留决定须有完整 SHA-256，章节内同一决定已撤销或存在冲突时停止采用。
- 局修快速实打按所选视口检查设备，未提供深度依据时在 heaterScope 标记 unverified-no-basis，仅出候选。完整终核按全部设备查验，关闭相关 PDF 图层对照测站墨迹，核实共享界线和近重印。

- 所有外围主尺寸按本侧有效结构墙柱轴与原图洞口取站。保留柱墙偏心及有效段，嵌套门廊柱逐个取原生截面中心。柱组缺件、截面空读或曲线无法可靠展开时须列明并停止放行。按纸面 18 mm 起笔、26/34/42 mm 基线，逐链写 visibleExtensionStartMM，由原图逐侧定范围，按重开句柄、角色和测站逐链核对审核依据，再核 PDF 合成墨迹的连续性。同一位置重印的界线不重复计站。旧 `stations` 须与重开后唯一的原生尺寸链匹配。1:75 台阶和柱局部尺寸单独核。封存、复用及发布均核对 outer-dims-independent.json 与 witness-starts.json 指纹和链站对应关系。
- 成套新图每幅先绑定可用图框文件、图签字段、模型插入点和布局，模型与布局分别插入独立图框及说明栏。不得以说明栏或散线代替图框。未提供单位及签章时使用不带署名的核对框，项目编号待核。
- 已确认装饰件将整组句柄登记在 indoorAC.decorativeHandles，柱组登记在 columnGroupHandles。其余项目按实际图层、子块和用户说明判定，不将粉色跨项目等同结构柱。提供原图 survey，终核从本次重开模型递归读取子轮廓，外机、室内机与穿孔避让。不得用组总包围框代替轮廓。
- 热水器置于灶具侧外墙内角。长边沿 PD2 宿主墙，短边贴相邻墙内面，角柱凸出时取实际柱内角。waterHeaters 记录 wallHandle、cornerWallHandle，有组合柱时绑定 cornerProfileHandle，非标准块给出 boxSizeMM。R 字保持正向并避开孔符号，每台设备按楼层、厨房和宿主墙唯一匹配 PD2 实物及引注，核对同版 PDF 可见外框与 R 字。绘前、重开按核定分区 holeRegions.expected.PD2、实物引注及设备逐台核销。仅预留孔位时在对应分区 pd2Reservations 逐项提供 point、basis=user-confirmed、recordFile、recordSHA256、section、quote，引用完整确认句，如“K1 确认 PD2 仅预留孔位，不安装热水器。”，同区多个 PD2 须逐点注明坐标，如“K1 PD2(0,330) 仅预留”。检查同层设备占位及与灶具的冲突。重开核两边实际接触、朝向和孔位，仅顶点接触无效。按同版实打沿外框实际轮廓检查连续墨迹，核对 R 字各部位，位置数值容差 0.05 mm。缺有效内角或与柱、灶具冲突须列待核，不得在墙段中间随意落位。

## 四、网站单交付与异常记录

- 生成前逐幅核对 titleSourceHandle 的同项目原生来源，缺失时记录 missing_native_source，继续其他有依据项目。普通文字仅供核查。指定句柄也须由原生写入与重开核实对象和比例。
- 相邻普通门编号实打冲突时，按门对联合试排。把修复记录中的 side、collision（原实打冲突的 check、object、view）、sourceDrawingSHA256、reason 和 collisionReview 一并传入 openings.captions，写入与重开共用依据。collisionReview.path 填本单修复前审图目录的 review.json 绝对路径，sha256 为该回执摘要，原 DWG 移动时另填 drawing 绝对路径。保留同目录实打回执、plots 读回和对应单页。局修时同步提供含同一证据的 ReviewBasis。无原碰撞证据不换侧。位置通过仍须在同版实打核对所有开启弧、门扇和文字，不用 DK 错位例外。

本轮出了哪些图就交哪些图。按正常组图流程把本单本版实际生成的客户图幅全部合入一份主 DWG，只有三张就合三张，单张直接使用。由该 DWG 实打黑白合订 PDF。合图、回读或打印报错时在本单副本修复重试，继续交付已有成果。仍有图无法合入时保全原件，逐项说明哪些已入图、哪些受通道限制未传及原因，不随意选一张代替其余图，不用占位图、旧版或他单文件补数。

**网站收尾只登记本单本轮的主图。** 从本轮终图的保存或重开记录取 `drawingSHA256`，保留 P04/P06 和逐项授权。改图后须重新保存、回读和实打。同版有多份图时按最终保存记录指定，不按文件名、修改时间或 AI 评分挑选。分图照常先合。单张委托、无标准回执或合图后又保存过，用本轮实际保存的最终 DWG 作依据。

使用平面 MCP 时，把本次完整任务回执保留在草案的 `professionalReview` 中。检查 `result.published` 及本版图纸摘要。任务执行成功或终核通过都不能代替发布。中断恢复后核对同批合订 PDF。旧恢复回执缺 PDF 摘要时，用原批次 `review.json` 作 `--saved` 依据，不能只凭 DWG 摘要认定 PDF 已签发。缺原始依据时记录未核范围，保留本人取件。

1. 将未签发实物放在 `outputs/owner/vN/`，已签发实物放在 `outputs` 根目录。工作区另建清单草案，沿用本单专业字段、实际 `formalIssued`、`summary`、`deliveryCompleteness`、`residualIssues`。`latestVersion` 按实物递增（`v1`、`v2` 等）。`ownerFiles` 只列本版已出文件，逐件写 `file`（相对 outputs 的正斜杠路径）、用途、版本与限制。
2. 主图用 `role=dwg`，工具会从本轮保存依据核对并写入 `sha256`。同版黑白合订件用 `role=bw_preview_pdf`，从实打记录写 `sha256`、`sourceDwgSha256` 和已有的 `pageCount`。打印失败就只列主图并记录原因。只交预览时保留实打来源摘要。若与旧版 DWG 同源，接单器会排除该预览。先核对本轮保存记录，有本版主图就按实登记两件。确实只有预览时保留文件和回执，记录未能取件的原因。不要挪走旧图、改摘要或冒用旧版凑齐。
3. 保留原始回执和工作区草案。网站 `prints` 只放本版已选预览的成功实打记录。绝对路径、相对订单或 `outputs` 的路径及 Windows 短名都可能指向同一文件。记录冲突先查回执，不能删掉失败标记继续用该 PDF。
4. 只按本版真实签发依据填写 `formalIssued`。候选未审用 `false`，工具将专业状态保留在 `professionalReview.releaseState`。网站顶层 `releaseState` 只在确实拒签时填 `rejected`，其余未签发情况省略。回执须对应实际主图和合订件，改图后不得沿用旧图的签发依据。随主图正式交接的 PDF 也须有一致的签发状态。未签发的文件保留本人取件途径，不能混入正式批次。
5. 在本单内用本技能 Python 运行[登记工具](../tools/website_drawing.py)。先 `python -B -X utf8 tools/website_drawing.py build <本单outputs> <草案.json> <工作区新清单.json> --saved <本轮保存记录.json或最终DWG>`。接单器读取前在工作区核对新清单，保留旧版与回执，再把新清单放到 `outputs/delivery.json`，执行 `python -B -X utf8 tools/website_drawing.py check <本单outputs> --draft <同一原草案.json> --saved <同一保存记录.json或最终DWG>`。只交预览时两步均省略 `--saved`。缺原草案时只核现有清单和实物，注明无法追查已被过滤的记录。遇到冲突先核实来源，再重新登记。不借用其他订单的图，没有回执不声称已回传。若接单器已读过错误清单，核对实际取件与回执，记录差异。换清单不能撤回已选文件，不手改接单记录。同版遗留清单随本单证据留存，在委托允许的说明字段列出遗留事项。

保留实际页号与分幅打印证据。局部异常不终止无关工作，原图回读异常保留逐对象错误，未经完整验证不得宣称通过。

## 纸面碰撞定向建议及适用范围

使用配置的 Python 在技能根执行 `python -B native/plan_paper_repair.py --source 原图 --drawing 候选图 --basis 复核依据 --audit 同版审图目录 --out 新目录`。审图目录需含 read-0、plots、construction-depth-print.json。只适用于单正向矩形视口的 1∶100 图幅，受保护工程按原签认路径处理。逐项核对 placement-report.json，存在可行候选才输出 repair.json。复用 Invoke-PlanLocalRepair.ps1 并加 -PlotCheck。区分字框碰撞、实际笔画干扰和同一位置的多条报告。实打数字避让仍可能触发原始字框警报，不能因此豁免原检查或签发。


## 按入口试排及发布复核

- 按楼层实测入口、墙内净面、转角门扇及平台确定楼梯方向字的预留区。仅在获准的试排范围内变更梯向。keepSourceSpan 将可用进深约束在原梯体实测范围。保留天正整梯与上下行字、原入口和原方案。逐层重开查方向、起点、各跑、上下层同端、门前空间及实打。首层错层通行和楼面洞口须另核。
- 有可用完整外窗时按本室外窗定位 PD1。跨室窗不能代替本室外窗。已登记单孔需求、单门房间与来源范围一致且仅有一段合格外墙实段时，可在核对稿按中点试排。未锁定且只有系统自动缺位原因时方可替代旧缺位记录。重开复算原墙、孔、引注、门洞和房间归属。试排定位通过仍须核设计，不据此签发。
- 按同版单幅 PDF 的嵌套裁切范围排除完全不可见的填充。部分可见、描边或范围不明的图元仍核实打。记录绘制序号和图幅。
- 规则按执行与核查状态交叉记录。逐一列出差异、待核、项目设计决定和实测的试排孔。未知或部分验证不算通过。软件验收须单独审查运行故障、功能回退、未解释的图面差异和误报，项目待核继续保留在签发清单。软件通过不授予项目签发。
