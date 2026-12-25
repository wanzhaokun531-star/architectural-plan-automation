# 明确质量修复范围的发布门禁

正式出图与候选阶段解耦：生成候选阶段使用 `tools/Invoke-PlanDraw.ps1 -Stage candidate`（或 MCP `cad_plan_draw_and_publish` 传 `stage: "candidate"`）；纸面局修与单会话实打使用 `tools/Invoke-PlanLocalRepair.ps1 -PlotCheck`（或 MCP `cad_plan_local_repair`）；正式终核签发使用 `tools/Invoke-PlanReview.ps1 -Final -PublishDirectory <新批次>`（或 MCP `cad_plan_review_final`）。（注：历史参数 `-RequireQualityClosure`、`-QualityClosureReport` 及 `native/controlled_plan.py` 为 `[已退役历史接口，禁止调用]`，禁止向 `Invoke-PlanDraw.ps1` 传入。）内部候选可供检查，正式 `publish` 由三态门禁重新核证后原子推广。

项目要求对照原图实际几何时，在准备任务中用 `source_geometry_proof` 冻结写入前的独立原图读回。质量门禁对照该哈希和最终实际读回，逐幅逐跑核楼梯、逐幅逐框核原图框及图签关联。适用项目的空清单或缺失原生替代保持待处理。

质量报告包含源图、最终DWG和实际新ARX的SHA256，expectedFloors、savedReopened、plotDrawingSHA256、plottedFloors及逐层家具、门窗、柱、标高、房名应有/实测数量，源清单对账、家具待核数、碰撞审查及剩余碰撞数。全部采用范围对象逐项通过且无碰撞后才能闭合。报告不代替全258条规则验收，其他规则仍据真实覆盖记状态。

proofs 必须恰有 source-review、independent-readback、printed-review、native-module 四类，各自绑定实际路径和SHA256：

- source-review 为 plan.quality.source-review.v1，绑定原源图，逐层 objects 按 furniture/opening/column/datum/roomName 保存独立审定的源ID数组。不能从识别成功或最终对象反推应有集合；确无对象的空集合须有源图核查依据。
- independent-readback 为 plan.quality.independent-readback.v1，绑定源图、模块和最终DWG，savedReopened 为真；逐层同名 objects 数组保存 source 和 verified，必须与独立应有ID一一相同。实际样式、有效颜色、内部成员、真实轮廓、原生参数和文字净空的专项原生证据另附，不能只填数量。
- printed-review 为 plan.quality.printed-review.v1，绑定源图、模块和最终DWG，每层 pages 项含 floor、实际PDF路径file、sha256、status=verified；须实际逐层看图，不能由打印退出码自动写 verified。
- native-module 指向本次实际ARX，哈希须与冻结任务一致。源码重编译后重新实跑，不沿用旧模块通过指纹。

通用项目在写图前冻结 `source_geometry_proof`，其中 `drawingSHA256` 是原 DWG 指纹，`entities[].id` 是实际读出的对象标识。`qualityFloors[]` 每行含 `floor`、对应源图名的 `sourceViewId`、`objects` 以及空类的 `notApplicable`。五类对象均须列明，分组采用与实际清点匹配的实例 ID。每个空类须注明逐层核查的依据。将文件绝对路径和大写 SHA256 写入 `source-review.geometryProof` 的 `path`、`sha256`，逐层源表沿用相同图幅 ID。

独立重开记录逐项写 `source`、`target` 和 `verified`。终核从作业自己的图幅覆盖、正式布局打印、视口和实际对象报告核回目标的位置。原生标注或嵌套对象另用 `independent-readback.geometryProof` 绑定同版只读清点，其 `drawingSHA256`、`readOnly`、`entities[].id/visible/bounds` 应来自实际重开。实打单页 PDF 对应一个图幅。合订 PDF 的正式打印回执和逐层审阅均填写从 1 起算的 `pageNumber`，每幅唯一对应一个实际页。

通用逐层清点还包括楼梯（`stairs`）、图框（`titleFrames`）和待清旧件（`sourceCleanup`）。每一类保存源图确认的对象标识。某层确无该类动作时，在该层 `notApplicable` 内记录原图依据。独立重开时，楼梯记录对应原生构件和几何对照，图框记录比例和所属视口，清理记录旧件退出及相邻保留对象。采用详细源几何核验的项目按同一原图逐件校核踏步、图框成员和旧件的去向。

项目例外采用另行记录源指纹、对象、规则、采用值和明确依据。门窗 CAPTIONEXCEPTION 只能经明确项目采用后用于单樘室内门的沿洞口方向位移；仍核实际边到字边120 mm垂直净距、字高、方向、原生关联及所有真实障碍物。不能写进通用阈值，不能把项目例外称严格居中规则通过。

最终字体恢复后重新核编号实际墨迹；不能沿用改字体前的文字夹点作为120 mm边到字边净距证明。门窗物理夹点和原生类型另与改字前冻结值逐樘核对。门号换侧只按现行碰撞例外，不改门扇或洞口。楼面标高须分别核实际值、尖点归属和字形与文字、轴线、墙柱及家具的净空。房名在这些后段改动之后仍须重新核原房间归属及净空。

门窗号由随包 [caption_clearance_audit.py](../native/caption_clearance_audit.py) 与 [plan_pdf_ink.py](../native/plan_pdf_ink.py) 从同版 PDF 对应实际 SHX 字符轮廓与字形笔宽核完整字符数、唯一位置、120 mm 可见边净距及全部图幅（历史独立脚本 `tools/verify_plan_caption_ink.py` 为 `[已退役历史接口，禁止调用]`）；原生文字包围框可能小于实际绘制范围，不能单独作为纸面无接触依据。对应失败或纸面净空失败均进入终核未决项，不自动改变原生门号的居中规则。

纸面比例、图名和图框文字从 standard.json 的 textProfiles 按用途独立核对；三套强制文字样式仍以 finalTypographyPolicy 为准。受控终核将专用用途失败纳入P04未决，不能只记录到本地计算变量。保持比例，备用版式也先试A3横向再按实际范围升级；选纸成功不代表逐幅实打净空通过。

家具 PLANFURNITURE2 成组输入保存完整成员和真实形状指纹；独立 furnitureReview 另作覆盖分母。柱的 COLUMN 行仍使用真实闭合截面。经独立审阅的重复正常填充可用 `DUPLICATEFILL "主源" "填充源" "依据"` 附在主COLUMN之后：实测真实角点须在0.1mm内，保留原HATCH及持久关联，只建一个真柱，核退出现有完整描边。不能凭近似包围盒合并相邻独立柱。

保留门窗时，逐樘记录原洞口两端、中心、开启直线与弧线，以及门扇五金等附属线的原件归属。一并核对整组在世界坐标中的四边范围。即使门宽字段相同，门体相对五金移动也会改变成图。

按原可见踏步做二维原生替换时，以每跑全部原踏步为分母。分别记录完整梯宽的原线、剖断线和切后可见踏步。保存后在实际文档读原生类型、二维显示、构件身份和全部可见笔画，逐端点核对并查多画和漏画。局部投影构件的边缘夹点只说明该段的可见范围。呈报实际采用的原生单元数、源成员数、保留数和二维验证范围。若项目要求全部原生，仍有原踏步待换时该项保持未完成。

源图框及图名已有独立采用时，可在项目清单成对绑定 `sourceTitleFrameReview` 和 `sourceFrameFit`。受控候选生成先冻结采用，再凭同次已保存准备图的源件映射定位图签与图名，从首次模板写入使用该采用。复核各图幅视口内实际可见的框、真实打印笔宽及图幅范围。CTB 图核对颜色相关样式，STB 图核对命名打印样式。更新任一实际写入模块时，子合同记录该模块及父准备图的原模块。
