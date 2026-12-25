---
name: architectural-plan-automation
description: "Use when 用户需要把定稿方案 DWG 生成建筑施工图平面、修订已有平面、增补室内空调或只读复核成图，涉及 AutoCAD 2020、天正原生对象、轴网、尺寸链、门窗编号、房名、标高、室内空调与通用 SourcePlan 数据驱动深化。适用范围为建筑平面。"
---

# 建筑施工图平面自动化

华筑平面 2026.12.25.52 正式版，整合日常版 .41-daily.8。从原 DWG 开始执行体检、声明式项目装配、原生生成、独立重开及同版实打。常规生成使用本版受管入口。历史项目保留原登记分流。

日常版按 P04、B04、L06 从原图和实打独立复算。匿名洁具由源图可见几何判明后绑定 nativeDetails.fixtureAnchors，记原图指纹、句柄、块名、包围框、用途及依据。生产中自行获取资料，不询问，证据不足随成果列清单。核对稿和正式签发分开判定。

- 原图推导采用 sourcePolicy。历史项目复跑仍重新体检，项目输入可复用图框原件、用户确认和已核定的布置依据。禁止用旧的制图脚本、旧成果或旧装配计划代替重新生成。
- 可选 sourcePolicy.captionBatchSize 为 5 至 40 的整数。显式项目值优先，分开写图与编号宿主。未指定时保持原有自动分批策略。
- 经确认的外门、完成面和既有布局分别核对书面依据及实测对象。layoutAdoption 仅适用于已核定的三层平面核对稿，须重验来源、上轮审核记录和本轮实际对象。它不提供签发授权。


终核与实打共用只读图时，写图宿主退出后由独立复核宿主只开一次同版副本，先枚举再逐幅实打。日常完整终核需楼梯业务读数时在同一未回存副本内执行精确 LIST，逐梯核对文件指纹、参数和实际退出码。同次回执按一个进程记账。局部返修未指定布局且没有装配依据时先独立查明图幅，退出后再由新进程实打并另计次数。收到命令回执后即使 Python 校验失败也先正常退出。崩溃、命令无响应及自有宿主兜底强停分列，保留异常时间、身份和回执，异常产物不发布。不得重试掩盖失败或停止用户进程。

装配完成后按有限轴线及字框检查局部尺寸，含偏心、平行轴、交叉轴及点划线空段，不能只看轴圈或文字中心。默认字位无冲突则保留。有冲突优先移动原生文字夹点，避开界线、墙柱及邻字，不改量点、数值、字号、基线和轴线。独立重开逐段用实际字框核全图，缺证、残余相交列待修，同版实打再核。不得断轴、遮挡或补普通文字。

遇连续短段时，优先保留原生默认字位。按字宽、界线和相邻道共同检查，必要时只动冲突段文字夹点，再按同版实打复核。近距双轴分别移动天正轴号自身圆心夹点，原轴端不动，禁止旋转后补普通线。分侧复核有效站，偏心有服务对象必须保留。三轴及以上簇逐组复核。
重建双跑梯前在 nativeDetails.flights 登记实际墙内 bounds 和 envelope 的 minimumFlight、sidePassage、clearApproach。下方有门洞时登记 belowTop 和 reservedDepth。核两跑踏步投影、楼层出口、夹点、剖面和到达层。缺结构或屋面实测时不得据平面余量签发。薄墙、洁具或墙端改动须按原件指纹和逐件实测绑定，独立复核门扇与洁具。书房机位优先实墙并核窗帘和家具。
日常版 .8 先量墙内净宽、落步边界和真实通路，再定梯体和箭头，文字在剩余位置排布。禁止为层间说明空出虚假侧廊。重建双跑梯先核 envelope，侧向通道须给 sideAccessEvidence.route 和 destination。宽梯井核栏杆、防护、结构及下部入口。各层平台对窗、门头、梁板和上阁楼到达面逐层叠合，不以层高相加代替剖面。
分体机先对比同轴相邻层机位，内机、孔、短管与外机成组，逐间登记 indoorAC.fullHeightCabinets 及 nativeDetails.spaceChecks.fullHeightCabinets。跨柜淘汰，短墙缺实测支承不能照搬。高位安装支承投影仅用于核对，登记 overheadBacking，未核设备和承载时禁止签发。设 nativeDetails.spaceChecks.access 核前室路径及墙体，分隔厕位用可见洁具和各自的门核定。共享窗不替代独立排气定位。trialSolidSegment 只允许核对图试排，不能作为确认依据。
局部尺寸以柱、踏步、引线、界线和实际字框共同校核。三连窗和门号保留天正原生属性，先沿墙小幅移字，门窗自身号字高 2.5、宽因子 0.65。薄墙净垛与门套固定分别验。面积按真实边界分项复算，静态旧图数字有差异时禁止反推修改外轮廓。
保留原生退出守卫。新项目检查楼层视口、逐间排风和同版实打，候选检查与项目签发分别记录。

室内普通单扇平开门按 TL11 自动调整靠墙净垛，不要求逐樘确认。先核改宽后两侧实墙面、铰链和开启范围，自动同步洞口与编号。保留原开启方式、设备避让、项目锁定及特殊门。重开后核两端和移门量。居中布置或依据不足的门不得强推至墙角。

## 复跑与排版复核

- 天正双跑梯先验算两位小数步高乘总级数的累计偏差。不能闭合时优先试算能准确闭合的级数组合，在源踏宽、梯宽及净距约束下调整平台，对照上下层到达边。不得通过放宽读回公差消除高度不符。
- 局部整体链逐段避让轴线，保留真测点、次序及相邻数字。机位、房名、坡向和实体标高整组在同一图幅排版，实打检查文字、三角及引线。空调按图幅登记核查，禁止把层号直接当作页码。

- 正交短尺寸先比较尺寸线、界线和轴线围成的可用净宽。偏心轴旁能容纳完整字框时居中，优先保留原生文字间距。数字与尺寸线之间不得夹入平行轴线。装配时优先成组移基线与文字并复核界线，实打查柱面、短段、引线及相邻图名，单看相交数不足以验收。
- 四层或多层分别量取梯井和层间高差。以本层楼面坐标叠合到达边，级数变化时复算投影、平台和落步区。对转向梯按实际平台一端查窗台、洞顶及支承。局部高差保留原线，使用 nativeDetails.levelChanges 单独登记等距踏步和方向线，逐线校验，不并入通层主梯。成对开口侧边的入口踏步核踏面、柱边收口和门所在墙，不能沿用其他项目级数。
- 开敞空间空调先识别实际墙面、门洞和功能区。原生隔墙遮挡或成对短墙围成的通口可用于区分邻室，还要核本室活动区、风向、柜体和洞口。只有相邻、确有室外名称、接触外围并能容纳全外机的阳台或露台可作外机试排。对每间房独立核实图块、套管、管线与引注。紧凑机、低层高孔、阳台机位均须复核产品及现场，未核通风、承载、防护和检修不得签发。
- 全流程从原始 DWG 只读快照重新体检，分幅后另验。按同一进程的创建身份及会话回执去重计数，记录正常退出、异常、重试、等待和复核。已有记录或缺失的空调报告不能代替同版原生读回。

## 日常版生成与独立复核

P01　图名采用天正原生 TDbDrawingName，图层 DIM_SYMB，标注样式为国标。图名与比例样式均为 -宋体，实际字体为宋体（SimSun），常规字形、宽度因子 1，纸面名义字高分别为 5.0 mm 和 3.5 mm，间距系数 0.60，文字白色，显示比例。按楼层核名称及比例，优先在下方居中，空间不足时图名、比例、下划线及面积整组侧放，优先检查右侧空白，再检查左侧或下移。按实际边界避开尺寸、轴号、边框和图签，保留原生下划线。模型与布局独立重开，核属性、实际字形及同版实打。下方建筑面积单独按 P05 执行。

P06　人工委托和无人值守生产全程不提问、不等待补件。自行读取本单资料并测量，资料冲突、缺失及不能确认的结论随成果逐项列明。不得代填签署或跳过验收。

N06　无源房名的新建名称和原有单、多行部位文字均纳入应有清单，按用途转换为可编辑 TDbText，独立重开逐项核查名称、位置、字形和重复残留。

SE01　即使没有房名，也要用同心圆弧及放射踏步、双排等距踏步识别散线梯。逐层登记并以 TAStair 圆弧梯段、TRStair 双跑楼梯原位替换。检查梯型、位置、几何、上下行、业务参数和旧线退出。缺参随图列项，不得以无楼梯说明代替。

L06　相邻三樘门号联合试排，中心限制在各自洞口范围，保持开启方向和可见边净距。三号之间按纸面至少 1 mm 核实，逐对复查，不能仅按文字未相交放行。

TL11　受限短墙若净墙长扣门洞仅余 100 至不足 120 mm，可在指定侧留 100 mm。墙长足够的 240 mm 墙仍留 120 mm。须复测两侧实际墙面，禁止按最近一侧单独推门。薄墙不推定通用值，逐门记录本项目采用。

通过 nativeDetails 登记原生梯段、部位名称和逐门调整，见 [日常版原生深化](references/daily-details.md)。专项要求优先于旧说明的集中询问。

## 多层空调机位自动对齐

所有新项目自动执行[室外机跨层对齐](references/indoor-ac.md)。从已核实楼层共同原点、相邻楼层实墙及直穿候选识别对应机位，自动优先同位，不要求填写房间配对、机位坐标或调用项目专用脚本。已有平面修订按委托范围保护已确认机位。有变更依据时重新比选，复核时读回实际机框，逐对给出偏差和未能同位的原因。原点缺失、退台或无法配对时明示范围，不根据图纸排列猜测。

## 同版实打逐处核对

执行 [L06 碰撞分级和逐处复核](references/acceptance.md#所有项目的纸面碰撞分级l06)及[纸面定位工具](references/plan-procedures.md#纸面碰撞定向建议及适用范围)。逐处区分必须修正、建议优化和允许保留，保留报警和纸面依据。无同版实打列待核。

## 适用范围与本单资料

将定稿方案与已确认的项目参数转换为可编辑、可逐项重开核验的建筑施工图平面。严格遵守**独立执行红线**：禁止调用、导入或转交给 `tianzheng-linework`，禁止借用其转换件或回执作为本次成果；用户最新明确要求优先，立面、剖面与结构计算按对应任务处理。

网站委托另读[网站单会话无人值守](references/plan-procedures.md#网站单会话无人值守)和[网站单交付与异常记录](references/plan-procedures.md#四网站单交付与异常记录)。所有入口继续按 P06 逐项记录，无授权不得签发。

## 一、从收件到终核

### 1. 确定入口

- **串行运行 CAD**。同一 Windows 登录会话内，写图、审图、线稿导出和从本版发起的历史写图共用一把锁。一次只运行一个 CAD 作业。遇到“平面 CAD 会话正忙”，等前一作业正常退出、恢复默认配置后再用新输出路径重试。不得换配置、换目录或直调旧程序绕行。旧版独立入口和用户自己的 CAD 不受本锁控制。保留版本校验、请求去重和同目录发布保护。
- **宿主路径**。按所选工作区的 `host/machine.json` 定位字体。相对路径从该文件所在目录计算，保留安装器写入的绝对路径。预检缺项时核对所选工作区，不回退到旧开发目录。

在技能根目录（`$planSkill`）按[操作表](references/plan-procedures.md)的预检入口核 `sourceRoute` 和 `sourcePlanEngine`。有原图必传 `--source`，指定 `-PlanSpec` 时同时加 `--direct`，即使原图已登记也核本次默认发行。仅当 `sourceRoute.matched == true` 且 `admittedModes` 含 `generate` 时才可走已登记复跑。已有成图的局修、专项和只读任务按操作表选对应入口。

只用受控隔离宿主与新路径，禁止接管用户 CAD。通用引擎使用 [SourcePlan.dll](tools/SourcePlan.dll)、[SourcePlanLevel.arx](tools/SourcePlanLevel.arx)、[PlanDrawingReview.dll](tools/PlanDrawingReview.dll) 和 [OwnedHostHelpers.dll](host/controller/OwnedHostHelpers.dll)。常规新户型通过 [source_bound_draw.py](native/source_bound_draw.py) 读数据，不克隆发行包或现场编译。炸碎纯线墙、旋转镜像多栋或未覆盖异形对象记录边界，交开发维护。

### 2. 新原图一次只读体检

每次先核对[体检、附件和逐层清单](references/plan-procedures.md#2-新原图一次只读体检)。常规原图使用 Invoke-PlanIntake.ps1。已核定分幅且有正确源图指纹时用 [floor_packing.intake_partitioned](native/floor_packing.py)，在新目录中顺序体检原图、在独立副本整组分幅、重开另验。同一宿主逐步留据，正常退出并取得 packing-check.json 后才采用 start 目录。隔离启动、旧注索引及局部排字按[通用复核](references/runtime-consistency.md#第四阶段隔离与局部净空)执行。分区、柜体组和原图摘要限本项目使用。

### 3. 核定本单参数并装配

> **默认全深度施工图红线（无需用户每次重复叮嘱）**：只要用户要求把方案图生成或深化为「建筑施工图平面」（哪怕只发一句简短指令），**必须默认交付完整施工图深度**，编制 `project-decisions.json` / `plan.json` 前**必读** [施工图深度扩展规则](references/construction-plan-depth.md) 与 [模板契约](assets/annotation-template/construction-depth-template.json)，严禁以“原图未标/先跑通一版”为由将下列 7 项留空跳过：
> 1. **完成面标高（`TDbSymbElevation`）**：首层 `±0.000`、门厅/室外地坪、各上层完成面、露台降板及屋顶标高齐全，**禁止全图零标高**；
> 2. **外门窗施工图定型改号**：入户防盗门 `FMD`、阳台/露台推拉门 `LM`、外窗 `LC`，**禁止保留方案 `M`/`C` 裸号**；
> 3. **全屋空调成对配齐（`J-空调机位`）**：卧/书 `KD1`、客/餐 `KD2`，每台室内机必须配齐室外机、穿墙套管与 `KD` 引注，**严禁只画内机不画外机/空调孔**；
> 4. **厨卫留洞与热水器（`J-PM-厨卫` / `A-电气专业设备`）**：全屋 `PD1~PD3` 与厨房燃气热水器 `R` 完整覆写；
> 5. **室外台阶与 1:75 局部尺寸**：原生 `TDbSymbArrow` 绿线箭头 + `TDbSymbMultiLeader` 踏步等分说明 + `1:75`（`500 mm` 界线）台阶与门廊柱截面局部标注；
> 6. **露台/屋顶排水与雨水立管**：坡度箭头与百分比、屋顶标高、连续顺号雨水立管 `Y1~Yn`；
> 7. **柱体转换与杂物清理**：闭合柱轮廓转原生 `TDbColumn`，清理 `参考-原图框` 与方案草稿文字。

正式平面终核执行 [P0 独立质量核验](references/independent-quality.md)。体检独立枚举内外门窗及偏墙，出图前集中列明缺乏来源的门类、空间用途与完成面高差。原图事实、设计决定及生成配置须可分别回查。核定的外窗用 LC，室内推拉门用 M，外推拉门用 LM。

卫生间按[原图围合、房名与排风](references/independent-quality.md#卫生间围合房名与排风)逐间深化。入户数和便器数均不能替代房间数。逐间核原生墙、门洞、所属外窗及成图房名、PD1 实物与引注。

空调外机先核既有可用机位，再按背立面、侧立面靠后位置、正立面有依据的凹口逐间比选。重开按同层两台机身外轮廓核最短净距，300 mm 合格；同时核雨水立管与装饰柱。卧室单候选缺后侧墙段比对时列入核对单。[空调选位规则](references/indoor-ac.md)

按[操作表](references/plan-procedures.md)的 `assemble` 命令用 `project-decisions.json` 装配 `plan.json`、`review-basis.json` 和 `p0-evidence.json`。逐层填层高、外门依据、厨卫 `holeRegions` / `bathroomExhaust`、施工图深度及 `indoorAC`，处理体检发现的散线、家具、柱替换与二维块门。沿用体检 `survey.json`（写图时传 `-AcModel` / `ac_model`），检查派生的墙高、四侧外围三道尺寸和 `assembly-receipt.json`。`draft: true` 的独立依据须核定后另存，核对 `review-basis.json` 中 `p0Evidence` 的最终路径与 SHA-256，不用空预期清单绕检。

按实际范围填写洞口改、删、加、移（`openingUpdates` / `openingDeletes` / `openingAdds` / `openingMoves`）、窗台高与门垛保护、`columnReplacements`、多跑楼梯和踏步。特别核对动态块及非 `DBText` 房名、柜机 45° 与 `MIRRTEXT=0`、`1AD6+1AD5` 热水器与 PD2、PD1 所属外窗中心或实墙。尺寸沿用天正默认排布，短段按 D17 整链同侧排位，指定字位也须重开实测。单跑示意梯须逐层确认重建参数。挑空须核栏杆中心定位线。复合书房与各层主卧逐间核机位，改宽门洞先复算两侧净垛。

### 4. 生成、局修与独立终核

1. 新原图整图深化用 `-Mode generate -PlanSpec <plan.json> -ReviewBasis <依据.json>`。**后续要局修时明确传 `-Stage candidate` 或 MCP `stage: "candidate"`。两端省略阶段均默认 `publish`。** 保存候选 DWG 和派生的 `effectiveReviewBasis`（含楼梯句柄），不改冻结基线。独立写入墙高、楼梯、标高、设备、图框和底栏，逐批改门窗号，核模块指纹、前后 DWG 指纹衔接、退出记录及独立重开。
2. 若初版 PDF 出现少量房名、短尺寸、轴号、`Y1~Yn` 与 `1:2`/`1%`、外机框或 `KD`/`PD` 压字，使用 `tools/Invoke-PlanLocalRepair.ps1 -RepairSpec <project-repair.json> -PlotCheck` 快速原位修图并单会话重打 PDF 确认净空（传 `-Basis` 时同步复核 `indoorAC` 重开与同版实打）。
3. 对同一返修候选及其有效依据执行 `Invoke-PlanReview.ps1 -Final`，签发时加 `-PublishDirectory <新批次>`，或 MCP `cad_plan_review_final` 传 `final: true` 与 `publish_directory`。不重生成覆盖局修，不将中间输出改名交付。先处理纸面净空与 2.8/2.5 mm 字高问题，不反复整套重跑。按 P06 合并受管生成，退出后另起独立终核。原图单独读取，成图在终核进程一次开图完成枚举与同版打印，每步核对输入指纹和正常退出回执；整套终核涵盖全模型 `0` 层 ACI 250/未登记残留与 `A-COLUMN` 非 `TDbColumn` 扫描、门窗特性样式/字高/120 mm 可见边净距核验、室内空调逐间重开与同版实打（`indoor-ac-check.json` / `indoor-ac-print.json`）、**施工图深度机检（[plan_construction_depth.py](native/plan_construction_depth.py)：模型与布局双可见图框图签及独立底栏（图例/表/说明）、图名与图签同名、`PD1~PD3`、`上/下` 与砖砌踏步等分、`Y1~Yn` 连续顺号跨层对齐及全图纸面防撞 → `construction-depth-check.json` / `construction-depth-print.json`）**、以及由 `PlanDrawingReview.dll` 直接读取并与 `wall_height_pipeline.py` 对账的逐墙高度终核（`storey-wall-height-readback.json`）。留存同版 DWG、合订 PDF、`review.json`、核对单及适用的 P06 遗留清单。
4. 长期作业优先传 `request_id`，重试前查 `published` 与 `releaseState`。退出码 0 或 `jobStatus=="succeeded"` 不能证明签发。逐项授权、残留和未能完成的检查如实记录。

## 操作与复核入口

按[任务路由决策表](references/plan-procedures.md#二任务路由决策表mcp-与-cli-双端合同)选 MCP 或 CLI。装配前和终核时必读[核心硬约束与实物定位](references/plan-procedures.md#三核心硬约束速查重开--同版实打为准)。主表中的模板、逐墙、设备、尺寸、门窗、原生对象与逐幅验收条件适用于相同范围的局修。

写图、编号、转柱、标高调整每步核对前一版指纹和模块，禁止以旧候选覆盖后续结果。终核和生成分进程。无修图的全幅日常终核可在一个独立只读进程中先读原图，关闭该文档后再开另一份成图副本枚举和实打。分文件验证原图与成图，保留既有原图独立读回验证、楼梯业务读回和历史项目隔离策略。

## 五、参考文档索引

> **原则**：**整图深化任务必读 [施工图深度扩展规则](references/construction-plan-depth.md) 与 [模板契约](assets/annotation-template/construction-depth-template.json)**；其余专题文档按当前任务涉及的主题按需读取，不要一次性盲读全量文档。

| 触发主题 | 对应参考文件 |
|---|---|
| **施工图深度扩展规则（整图深化必读）** | [施工图深度扩展规则](references/construction-plan-depth.md)、[模板契约](assets/annotation-template/construction-depth-template.json) |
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

## 本地 43 修订版复发检查

先用原生体检资料严格装配。模型按图幅实际纸张和比例查相交。需要排开时用 floor_packing.packing 核全部原对象的唯一归属，仅在副本整组平移，重新体检并用 compare 对账；不得只移空框。说明表和附注用 sourceNoteViews 登记逐幅源句柄、纸面中心和必要的整组位移。保留原件和文字内容。主视口预留 sourceNotesMarginMM。核对图名组、说明表和两侧净空。
TL11 核改宽后的双侧真实净垛。按规则自动移动有明确宿主、开向、标准墙厚、目标和净空的普通室内平开门，不逐樘询问。逐樘记录净垛、移量、开启弧和联动复核。锁定门、特殊门、依据不明或有冲突的门保留并列项。短墙例外仅在总余量为 100 至不足 120 毫米且指定侧时适用。薄墙单列。
双跑楼梯按原点、梯间和实际踏步方向核整梯包络。连续多梯禁止在同一宿主建梯后再改号。分幅连续写图满足末步建梯条件时先改号，末步转柱并建梯。其他多梯仍隔离改号，默认至多两批、共不超过 80 樘且有多个后处理步骤时复用一个全新的受管宿主。逐步复核身份及成图指纹，故障拒收。独立重开、楼梯业务读回、实打仍须执行。显式分批和超限走分段程序。
散线柜体需闭合轮廓及成对交叉分格。经确认的其他散线按 semanticObjects 的 furniture 或 fixtures 逐件登记，不以零层颜色推定用途。未获完整组块授权继续保留散线。检查机身、管路、内外机与孔位，终核以原生引注实际线段判交。不得以通过启动前检查代替签发。
