# P0 独立质量核验

正式终核从原图 survey 回执和最终 DWG 读回数据核查。项目编制人以原图、实测模型和设计确认建立单独的依据文件。技术人员负责按依据生成图纸。业主或设计人“按默认标准深化”的授权仅限已有明文默认值；来源不明的完成面高差、房间合并或门型选择纳入体检集中确认。

在 review-basis.json 中登记 `sourceSurvey` 和 `p0Evidence`。前者指向已绑定原图 SHA-256 和 survey.json 文件指纹的原生体检数据，后者为包含 `path` 和 `sha256` 的对象。相对路径从原依据文件所在目录解析。旧项目缺体检缓存时，正式入口先读取原图。独立依据文件包含以下字段。

| 字段 | 编制与核验 |
|---|---|
| sourceSHA256 | 原始 DWG 的 SHA-256。 |
| pendingDecisions | 逐项登记设计方尚未定案的 object 和 question。即使临时编号已满足前缀规则，存在待确认决定仍阻止正式出图。 |
| openings | 使用原图墙网和经回执验证的天正 LIST 分类。外窗 LC、室内推拉门 M、外推拉门 LM、防盗门 FMD。`doors` 以源句柄索引，记录具体 type 和可追溯的 source。缺门型的外门进入确认单。新增、删除洞口逐樘登记并与终图两向核对。跨层整窗用 crossStorey 的 handles 和 source 绑定上下层源洞口与独立依据，核对各层自身编号。庭院、平台或未闭合围护关系须有定位证据。 |
| holeRegions | 每个已核定厨卫区给出 id、floor、polygon、sourceHandles、basis、expected，expected 为各 PD 代码的整数数量。最终模型逐个配对孔块和引注，并反查每个区域；多孔须有依据。无湿区项目给出空清单和 noWetAreas.floors、basis。终核比对原图独立房名。另有经确认的排放墙时，用 hostWallsByCode 按孔型列本区域原墙句柄。 |
| datums | 原图原位同值的原生标高直接回查。移位后沿用的同区测点须有 sourceHandle、sourceBoundaryRefs（west/south/east/north 各引用原图对象 handle 和 min/max 几何边）、location、point、value 及 basis=source-dwg。用户确认项另填 basis=user-confirmed、reference、recordFile、recordSHA256 和包含部位及米值的 quote。模型项用 basis=skp-measured、modelFile、modelSHA256、measurementFile、measurementSHA256、faceId、referenceFaceId、referenceDatumHandle、referenceElevationM。测量文件绑定 sourceSHA256、modelSHA256、registrationRef，registeredFaces 按面 ID 登记 location 和 loopsSourceXYModelZMM。外轮廓和内孔使用已配准的原图 XY 与模型毫米高程；分别在实际标高测点和基准原生标高处取样。文件引用相对独立依据文件。对确属屋脊、檐口的标高可用 nonFinishDatums 记录独立用途依据及对应屋面几何，列为建筑高度专项待核。 |
| offsetWallAxes | 按原生墙号登记服务关系、源控制依据和关联轴线、轴号与原生尺寸节点。独立控制轴、无号局部线和不设轴的墙分开登记。共轴组通过 offsetWallAxisGroups 和 offsetAxisStoreys 按各层源控制点先配准。位置检查使用毫米。详见轴网专项。 |

新项目使用 Invoke-PlanReview.ps1 -Final 或带 ReviewBasis 的正式生成入口；问题记录在该次审图目录 p0-independent.json。存在未通过项即停止该候选的发布。历史锁版路线照原入口复现，并标明该次历史复现的检查范围。

已保存的读回可用 `python native/p0_review.py 原图.dwg 终稿.dwg survey.json 终稿读回/model.jsonl 独立依据.json 新报告.json --source-model 原图读回/model.jsonl` 复验。正式入口自动独立重开原图，以对象类型、句柄核对调查是否完整。归档缺原图读回时报告覆盖缺口。退出码 0 表示所列检查通过，2 表示检出问题。归档复验、内存正确对照、真机重开实打分别记录。

已登记项目的待确认项随发行保存于 `assets/project-design-decisions/<原图SHA256>.json`。终核按实际原图指纹自动合并这些待办，重建项目配置后仍然有效。设计人确认后，凭确认记录更新登记及项目依据，再执行终核。P0 使用独立核定的厨卫分区。空间用途待定及空调选位分别按相应专项处理。

## 卫生间围合、房名与排风

先按楼层用天正墙的有限基线、实测接头和宿主洞口求闭合房间。独立的卫生间房名、可识别的便器可作为用途依据。双门通同一围合空间时只设一个房名和一组 PD1。有实际隔墙分开的卫生间分别保留，门高说明、图例文字和家具块的非当前可见状态不参与计数。不能唯一归属的线索在体检报告中列待核。

每个明卫优先用本室外墙上的完整外窗中心。窗洞跨过分隔墙时，只将实际相交的窗段登记给该房。无法单独确定可用窗中心、排风井或排放路径时，须核定该室排风做法。已确认采用外墙实墙孔的，在绑定原图指纹的独立依据中填写 `bathroomExhaust`。逐项用 `doorHandle` 绑定房间，`wall` 指定原墙，`mode` 用 `exterior-wall`，`point` 为毫米模型坐标，`basis` 用 `user-confirmed`，`reference` 指向确认出处。附文件时填写 `recordFile` 与 `recordSHA256`。成图须能在本室对应的实际墙段核回孔位。

写图回执 `p1-room-plan.json` 记录源房间及准备写入的孔位。正式终核的 `p0-independent.json` 中，`bathroomTopology` 按室记录源门、共有隔墙、外窗以及重开的房名、原生 PD1 引注和留洞块。用同一间双门卫生间、实际隔开的相邻卫生间和对成图实施的误合并反例检查计数及位置。

原墙围合和排风依据均已核定的卫生间，其几何分区自动补入厨卫留洞核查。已登记的手工区域保留逐项核对。厨房的 PD2、PD3 仍用独立厨房依据核定；无厨房项目可用 `noKitchens.floors` 和 `noKitchens.basis` 登记经确认的楼层范围及出处。

按有源墙的楼层分别核厨房。每层以厨房孔数分区、有来源的 `noKitchens` 或有来源的 `noWetAreas` 覆盖，房名和可辨识的灶具与本层分区逐项核对。无厨房声明可以只覆盖部分楼层。若附 `recordFile`，同时填写 `recordSHA256`。厂商编码厨具以当前可见构形和房间归属核定；远离实物的插入点不能用作厨具位置，归属不清列待核。

当混合厨卫层的无语义编码块经独立来源确认为洗手盆等其他设备时，可在 `otherKitchenLayerFixtures` 按大写源句柄登记 `use`、`basis`、`recordFile` 和 `recordSHA256`。该登记仅处理用途不明候选，已有燃气灶图形或厨房房名仍须逐区核查。

只读体检另出 `p0-evidence-draft.json`，列原图指纹、来源句柄、楼层及五类待核事项。草稿不登记到审图依据。`draft: true` 或 `status: "draft"` 的文件即使登记了 SHA-256 也会拒收。逐项核定后另存正式文件并冻结路径、SHA-256。旧正式文件可沿用原指纹及格式。
