# 建筑施工图平面自动化 Skill 安装与使用说明

当前版本 `2026.12.04.5` 要求正式终核逐一核实适用的 AC/KD 字框与全套实打图幅，体检输出独立依据草稿。具体准入与缺件查看 `--list-modes`。

自 `2026.12.04.4` 起，程序比选外机平台、背墙和侧墙靠后位置，在成图上量取同层机身外轮廓的最近距离。普通项目最小净距为 300 mm，遇雨水立管或装饰柱时需改选机位。[室外机选位与核验](references/indoor-ac.md)

自 `2026.12.04.3` 起，体检、写图和独立重开逐间核对卫生间围合、隔墙、房名和 PD1。通用生成入口分进程写图和改号，每批核对原生模块、退出状态及 DWG 指纹。

自 `2026.12.04.2` 起，正式终核独立重开原图和成图，核对门窗、厨卫留洞、完成面标高与偏墙定位，并按原图指纹读取待确认事项。[独立质量核验](references/independent-quality.md)

基础版本 `2026.12.03.2` 已完成统一核心引擎收口并正式纳入 [平面标注.dwg](assets/annotation-template/平面标注.dwg) 第一/二部分标准、[native-step-symbols.dwg](assets/native-step-symbols.dwg) 天正原生踏步/引出原型库及五类施工图深度强制规则（[construction-plan-depth.md](references/construction-plan-depth.md) 与 [construction-depth-template.json](assets/annotation-template/construction-depth-template.json)），全面以 **[SourcePlan.dll](tools/SourcePlan.dll)** + **[SourcePlanLevel.arx](tools/SourcePlanLevel.arx)** + **[PlanDrawingReview.dll](tools/PlanDrawingReview.dll)** + **[OwnedHostHelpers.dll](host/controller/OwnedHostHelpers.dll)** 驱动原图体检（`Invoke-PlanIntake.ps1`）、数据驱动整图深化（含模型+布局独立图签与 `fg54455445`/`gf454543` 表格块及图名面积镜像、按第二部分定案的 `J-空调机位` 120 / `J-PM-厨卫` 33 / `A-电气专业设备` 33 纯模板原生块与 `TDbSymbComposing` 居中/右向防倒字留洞引注、柜机靠角 45° 斜放、厨房燃气灶侧墙角热水器与同步 `PD2` 燃气孔、卫生间 `PD1` 统一置外窗居中、转角装饰柱线脚与门廊家具空调避让、门窗 `openingUpdates`/`openingDeletes`/`openingAdds`（含 `TDbCornerWin` 转角窗及墙垛保护）与 SKP 预检/跨层/省略立面回退规则、门窗编号 `2.5 mm` 与经确认非标门垛调整、外围第三道洞口连续整链、室外台阶与门廊柱 `1:75` / `500 mm` 定长界线局部标注、入户 `FMD` 门与逐梯原生天正楼梯核改、天正原生 `TDbSymbArrow`/`TDbSymbMultiLeader` 室外台阶、SU 屋顶正投影四类核对及 `1.0 mm` 纸面净距防撞）、局部微调、室内空调修订、独立重开核验（`Invoke-PlanReview.ps1 -Final` 含待核 CSV 与核对单闭环）及同版实打，已彻底移除冗余旧版 ARX 与历史桥接插件。详细规范见 [SKILL.md](SKILL.md)。

## 安装与环境核对

在 Windows x64 环境安装已初始化的 AutoCAD 2020（R23.1）、兼容天正建筑内核及 Python 3.11 或以上 x64。安装器按 [package-manifest.json](package-manifest.json) 逐个核验随包文件 SHA-256，并检查 `simplex.shx`、`gbcbig.shx`、`tssdeng.shx` 和 `hztxt.shx` 字体。

在技能根目录执行以下命令安装 Python 依赖（`PyMuPDF`、`Pillow`、`fontTools`、`matplotlib`、`ezdxf`、`Shapely >= 2`、`scipy`）并生成隔离 CAD 配置；仅检查环境完整性可加 `-CheckOnly`：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\Install-PlanDraw.ps1 -InstallPythonDependencies
```

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\Install-PlanDraw.ps1 -CheckOnly -FontDirectory .\host\local-fonts
```

## 快速使用入口

先运行只读预检查看可用模式、核心模块指纹与本机分流路由（不启动 CAD）：

```powershell
python -B -X utf8 .\native\runtime_preflight.py --list-modes
```

常用标准化命令：
- **新原图一次性只读体检**：`tools/Invoke-PlanIntake.ps1 -Source "<原图.dwg>" -WorkDirectory "<工作目录>"`
- **通用数据驱动整图生成**：`tools/Invoke-PlanDraw.ps1 -Source "<原图.dwg>" -PlanSpec "<plan.json>" -ReviewBasis "<basis.json>" -Output "<成图.dwg>"`
- **局部标注微调与单会话实打**：`tools/Invoke-PlanLocalRepair.ps1 -Source "<原图.dwg>" -Drawing "<成图.dwg>" -RepairSpec "<project-repair.json>" -Output "<新图.dwg>" -WorkDirectory "<工作目录>" -Basis "<basis.json>" -PlotCheck`
- **室内空调专项修订（`acOnly`）**：`tools/Invoke-PlanIndoorAC.ps1 -Drawing "<成图.dwg>" -Basis "<basis.json>" -Output "<新图.dwg>" -WorkDirectory "<工作目录>"`
- **终版独立重开核验（含全墙高度、空调实打与门窗字高量测）**：`tools/Invoke-PlanReview.ps1 -Source "<原图.dwg>" -Drawing "<成图.dwg>" -Basis "<basis.json>" -WorkDirectory "<工作目录>" -Final`

版本元数据与核心组件校验和见 [PACKAGE-INFO.json](PACKAGE-INFO.json)。已登记历史分流项目如使用外部运行副本，仍由 [local-generation-routes.json](assets/local-generation-routes.json) 与各自隔离锁文件独立管控。
