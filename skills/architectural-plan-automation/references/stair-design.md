# 天正楼梯按层高计算与原位替换

适用 SE01、SE03、SE07、SE14、SE23。新建、深化及涉及楼梯的修订逐层执行。室外台阶仍按 SE22。按每层实际楼梯及其到达面建立应有实例，包括通地下室、局部错层和通屋面的梯段。原图用于定位梯间、出入口、行进方向及平台。旧踏步线的数量、间距、句柄和单跑级数都不参与求解。

1. 从采用的上下端建筑完成面或已明确的层高求本段实际高差。平台间有指定标高时分段约束，不能平均覆盖指定标高。源资料冲突或有效高差不明时，登记楼层和梯位。项目采用的踏高、踏宽、每跑级数及平台和梯宽限值按实际用途选取，写明来源。
2. 从净梯间扣除平台和不能占用的空间，取得各跑的有效水平进深。弧段沿经核定的行走线量取，另核内侧踏宽。枚举整数踢面总级数和每跑分配，按全高除以总级数计算统一踏高。在同一跑终点为平台时，水平踏面数取该跑踢面数减一。联合核踏宽、占用长度、梯井、落点及平台。指定中间标高、错层、分支路线、扇形或不同做法须按真实走行路径分别计算。缺少匹配适配的项目逐梯登记具体原因。
3. 在工作副本直接调用当前天正“楼梯其他”的对应公开功能。一般折返双跑用“双跑楼梯”建立完整可编辑对象，多跑用“多跑楼梯”；独立直梯段、圆弧梯段选相应功能。首、中、顶层分别设置楼层表达、剖断、插入点及行进方向。将计算数据写入天正业务参数。已有原生对象须用相同口径复核，明确要求替换的仍执行替换。
4. 首次保存、关闭并独立重开，逐梯核类型、插入方向、每跑级数、踏高踏宽、层高、梯宽、梯井、平台、底标高、剖断及各跑可编辑性。确认候选后仅清理已被替换的旧对象；保留有效构造线与相邻对象。清理后再次保存、独立重开并核同版实打，按应有清单逐梯验收。缺跑、重复旧线、全高不闭合、业务字段读不出或只有二维踏步表达，均记录为未通过。

## 脚本

在本技能根目录运行 Python 3.11 或更新版本。项目输入格式见 [计算输入示例](../assets/stair-design-example.json)。所有长度和标高输入为毫米。示例数值只用于检验算法；实际高差、可用净尺寸和适用限值均取本项目依据。每个图面实例的 id 唯一。顶层图面可引用其下方实际相邻层对。平台净深与每跑可用进深分别输入。

```powershell
python -B -X utf8 native/stair_design.py prepare --source 原方案.dwg --spec 项目楼梯.json
python -B -X utf8 native/stair_design.py verify --source 原方案.dwg --spec 项目楼梯.json --drawing 清理后最终.dwg --readback 最终楼梯读回.json
```

prepare 输出每跑踢面数、踏高、踏宽、实际占用进深和对应天正命令。verify 从原图和冻结输入重算，逐对象与独立重开的实际读回核对，失败返回非零。项目的上下端完成面、楼层表达和整梯起点须与原生图幅坐标对应。计算结果不能作为实际读回。质量验收时将冻结输入的绝对路径和 SHA256 记入源清点的 stairDesignSpec，将实际读回的路径和 SHA256 记入终核的 stairDesignReadback，路径引用格式为 {"path":"…","sha256":"…"}。读回合同 plan.stair-design-readback.v1 包含 sourceSHA256、outputSHA256、designSHA256、savedReopened 和 stairs。每梯提供计算结果对应的实际业务属性、真实句柄、DXF 类名和天正命令，另附 nativeEditVerified、eachFlightEditable、routeAndLandingVerified、cutVerified、oldGraphicsAbsent 的实际核验结果。verify 逐项核对，原生命令运行及数据提取分别记录。

### 双跑的原生操作

在 AutoCAD 2020＋天正 T20 V8 的毫米模型、世界坐标系中使用。hand 取“左”或“右”，对应天正面板的“上楼位置”。运行以下命令生成参数任务，并用本机 AutoCAD 2020 托管库编译命令。NETLOAD 加载生成的 DLL，打开指定工作副本后运行 PLANSTAIRPLACE，选择该任务 JSON。每次调用只放置指定实例，返回实际句柄；用源范围对照后才清理旧图元。

```powershell
python -B -X utf8 native/stair_design.py native-job --source 原方案.dwg --spec 项目楼梯.json --working-copy 工作副本.dwg --id F1-S1 --out 双跑任务.json
./tools/Build-StoreyStair.ps1 -AutoCADDirectory 'D:/CAD2020/AutoCAD 2020' -Output 'D:/工作目录/StoreyStair.dll'
```

其它已登记可解算的梯型可用 cad-script，参数同 native-job，输出扩展名改为 .scr。在工作副本使用 SCRIPT 执行，脚本显示本梯参数并直接调用对应天正功能，在该类型的业务面板填写并核对。异形和分支楼梯须专项处理。

最终工作图关闭后独立重开，双跑用 LIST 按真实句柄采集公开字段，记录原日志路径及 SHA256。几何定位、方向、剖断、通行和对象编辑检查另行取证。将源清点的 stairMembers 设为“实例 id → 该梯源对象标识列表”。采用 collect 可从 LIST 日志提取踏高、踏宽、级数等原生数据，并进行验证。楼梯读回能显示的小数位与未取整的全高计算分别校核。

```powershell
python -B -X utf8 native/stair_design.py collect --source 原方案.dwg --spec 项目楼梯.json --drawing 最终.dwg --review 重开现场核对.json --out 最终.stair-readback.json
```

现场核对文件采用 plan.stair-reopen-review.v1，包括实际 outputSHA256、savedReopened 和 stairs。每个实例填 id、floor、command、handle、listEvidence（path 与 sha256）、实测 originMM、rotationDeg 和上述五项核验结果。完整作业入口从原方案同目录读取“原方案.stair-design.json”；最终候选读回同目录同名，后缀为 .stair-readback.json。输入变化后重新准备，最终候选缺少对应读回时须完成楼梯专项后再验收。

完整生成若已有原图楼梯清点，在各实例 geometry 同级的 inventoryKeys 数组中登记该梯对应的清点项标识，只作应有范围对账。计算器不使用这些标识计算步数。排除室外台阶及仅有楼梯字样的普通说明。示例脚本按上端接平台的踏面接法计算，复杂梯型采用相应天正菜单及专项解算；未经该型实测的原生适配逐件登记。

圆弧梯段按已采用的用途、两端建筑完成面和实测圆心角解算。geometry 填 innerRadiusMM、outerRadiusMM、railCentreRadiusMM、checkOffsetMM、sweepDeg 及 originMM。量距半径取扶手中心半径加采用偏距，按相邻踏步端点的弦长校核。末级接上层平台时，水平等分数为踢面数减一。上下层表示同一部楼梯时，共用物理高差和设计参数，逐层调用 TAStair，保存后分别读回原生级数、全高、朝向、圆心和踏面夹角。若扶手中心位置为设计采用值，在项目凭据中注明。
