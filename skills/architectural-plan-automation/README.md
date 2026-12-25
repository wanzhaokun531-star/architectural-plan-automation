# 建筑施工图平面自动化 Skill 安装与使用说明

版本 `2026.12.25.52` 延续 .51-RC.2bb37d00 的执行代码和规则。夹点集合在坐标读回后及时释放，符合条件的两批改号与后处理共用一个写图进程。独立重开及异常退出拦截保留。排气孔试排保留待核状态。楼梯按已授权的实际入口试排，复核上下层衔接和方向文字。实打检查区分裁剪区外的填充与可见笔画。软件版本与项目签发分别验收。

版本 `2026.12.24.43` 整合平面日常版 `.41-daily.8`。按实测净宽和到达面复核原生楼梯，检查改宽后门洞两侧净垛、挑空栏杆定位轴、主卧和复合书房的空调机位及跨层对齐。尺寸优先保留天正默认字位，按同版实打检查邻近门号和文字。详见 [平面执行说明](SKILL.md) 和 [原生深化参数](references/daily-details.md)。

人工委托和网站订单均先使用本单资料，缺项随成果列明。核对稿和正式签发分别判定，签发仍须核对授权、原图、成图与实打凭据。

版本 `2026.12.19.7` 核对 MCP 任务内的签发结果、恢复回执中的合订 PDF 和 Windows 长短路径。

版本 `2026.12.19.6` 核对本版签发回执与实际 DWG、合订 PDF，复读原草案和保存依据。

版本 `2026.12.19.5` 网站只登记本版对应的实打预览，区分候选回执与正式签发。

版本 `2026.12.19.4` 网站单交预览时核对历史 DWG 来源，登记前核对接单器可取的文件名。

版本 `2026.12.19.3` 合并平面执行步骤，按本轮实际资料体检，明确候选生成、局修和同版终核参数。

版本 `2026.12.19.2` 按本单保存记录登记主图和同源黑白合订预览。

版本 `2026.12.16.3` 网站订单按原图、终图和逐项授权复核，发布时保留外围尺寸核验和同版证据。

版本 `2026.12.16.2` 复核外围尺寸纸面起笔、嵌套柱和热水器位置，同时保留异常尺寸读回、门号换侧及阳台多段证据检查。

版本 `2026.12.13.3` 从终图独立读回嵌套柱和装饰轮廓。外围尺寸按图层和测站核对，旧 `stations` 格式须匹配唯一重开原生链。热水器逐台核对 PD2 实物、墙柱净空、外框和正向 R 字的实打墨迹。

版本 `2026.12.12.1` 新增外围主尺寸纸面 18 mm 起笔逐站核对，终核记录见 `witness-starts.json`。成套图幅须提供独立图框、布局和模型插入点。组合柱与装饰件按子轮廓避让，厨房热水器按 PD2 宿主墙与相邻墙内角定位，重开核对外框和 R 标记。沿用主线原图绑定和 A2 打印前置检查。

版本 `2026.12.10.10` 收口 Codex `gpt-6.2-sol (high)` 第六轮终验全部 9 项意见（2 P1 + 7 P2）：1) `p0_datums.py` 复用 `evidence['_wallFloorMap']` 冻结墙楼层映射并按楼层墙框定位无标签标高，同时将 `noDatumsBasis` 绑定当前 `sourceSHA256` 并拦截 `尚未批准`/`未通过`/`暂未` 等未决表述；2) `plan_spec_completeness.py` 禁止未解析标高顶替缺失楼层、全图层按 `rooms[].h` 去重替换句柄防 `PUB_TEXT` 露台重复计数、逐层核对厨房 `PD3`（`PD2` 不可替代 `PD3`）及 `waterHeaters` 对应 `PD2` 数量；3) `plan_depth_titles.py` 与 `plan_construction_depth.py` 新增 `_unmatched_slope_zones()` 顺序无关二分图坡度文字匹配、纳入仅源图露台坡向核查，并确保天沟不可被自由排水屋面檐口豁免。

版本 `2026.12.10.9` 收口 Codex `gpt-6.2-sol (high)` 第五轮复审全部 11 项意见（2 P1 + 9 P2）：1) `p0_datums.py` 拦截确认记录中的疑问句（`?`/`？`/`是否`）及后续撤回/改标高条款，并在无楼层标签时采用 1500 mm 紧聚类 + 单一最近楼层区域归属杜绝一枚标高跨层复用；2) `plan_depth_titles.py` 新增 `_nonblank_str()`（拒绝布尔 `true` 绕过 `no*Basis`）与 `_norm_floor_id()`（统一归一化 `"2F"` 与 `"2"`），并收紧自由排水屋面判定为仅当全部屋面区均自由排水时免雨水管；3) `plan_construction_depth.py` 合并源图与成图屋面依据统一触发坡向校验、实现多露台独立坡度文字 `1:1` 消费、将 `PUB_TEXT`/`TEXT` 露台阳台纳入识别并排除 `门厅上空` 室外台阶误报；4) `plan_spec_completeness.py` 去重 `plan.datums`/`p0_evidence.datums` 并结合冻结墙框解析无楼层标签标高、逐厨房校验 `PD3` 与热水器 `PD2`。

版本 `2026.12.10.8` 收口 Codex `gpt-6.2-sol (high)` 第四轮复审全部 9 项意见（2 P1 + 7 P2）：1) `plan_depth_titles.py` 补齐 `extract_titleblock_fields` 导入消除纸空间图签块 `NameError`、将 `_balcony_terrace_missing_zones()` 升级为顺序无关二分图最大匹配，并严格限定 `freeDrainage` 豁免仅对屋面/檐口生效且与雨水管校验联动；2) `plan_spec_assembler.py` 识别 `rooms[].h` 原生替换句柄防重复计数、纳入房名层动态块（`AcDbBlockReference`）文本、支持自由排水纯屋面免雨水管，并在多楼层场景逐层校验完成面标高覆盖；3) `p0_datums.py` 支持相对证据目录解析 `noDatumsBasis.recordFile`、要求明确肯定授权并拦截否定句（如 `不同意免标高`），并在多楼层终核逐层核实完成面标高。

版本 `2026.12.10.7` 收口 Codex `gpt-6.2-sol (high)` 第三轮复审全部 9 项边界问题（1 P1 + 6 P2 + 2 P3）：1) `p0_datums.py` `valid_no_datums_basis()` 强制实读 `recordFile` 核验 SHA-256 指纹与完整确认句（含 `specialtyScope` 与明确免标高授权），并在全量退役原图标高时按有效在审原图标高触发豁免分支；2) `plan_depth_titles.py` 新增 `_has_roof_drainage_zone()` 使屋面排水校验独立于阳台/露台区、为带框坡向区补齐 `1:1` 独占防串用，并将纸空间屋顶识别严格限定于布局名、`TDbDrawingName` 与图签 `图纸名称`（不再误认普通说明）；3) `plan_spec_assembler.py` 优先读取 `rooms[].center`、改按句柄替换而非距离合并阳台/露台、过滤保留原图标高内部隐藏子文字并纳入 `TDbSymbArrow` 原生雨水立管识别。

版本 `2026.12.10.6` 收口 Codex `gpt-6.2-sol (high)` 第二轮复审全部 7 项边界问题（1 P1 + 5 P2 + 1 P3）：1) `plan_depth_titles.py` 新增 `_balcony_terrace_missing_zones()` 与 `_sheets_or_paper_has_roof()`，要求每个实际阳台/露台必须匹配非豁免坡向区（屋面 `freeDrainage` 不再能绕过阳台/露台检查），并同时从配置图名与纸空间图名识别屋顶图幅；2) `_iter_model_texts(..., visible_only=True)` 与 `plan_spec_assembler.py` 过滤 `visibleForPlot is False` 的关闭/冻结/禁打层注释，杜绝隐藏残留文字误触发；3) `p0_datums.py` 新增 `_visible_markers()` 与 `valid_no_datums_basis()`，零完成面标高门禁排除禁打层标高，并将 `noDatumsBasis` 收紧为经核验的结构化专项图声明（禁止布尔 `true` 或无依据字符串绕检）；4) `plan_spec_assembler.py` 要求厨房留洞使用已识别代号 `PD2`/`PD3`，并在已提供 `noStairsBasis` 且无保留楼梯时不再误求 `topFloorStairToRoof`。

版本 `2026.12.10.5` 收口 Codex `gpt-6.2-sol (high)` 对 `v2026.12.10.4` 全深度门禁的全部 7 项审查意见（1 P1 + 5 P2 + 1 P3）：1) `plan_construction_depth.py` 与 `plan_spec_assembler.py` 将 `titleAndArea.sheets[].isRoof` 显式纳入屋顶排水与雨水立管必查依据（补齐 `PUB_TITLE` 等图名层场景）；2) `noDrainageBasis` 改为 `.strip()` 强校验且仅适用于屋面自由排水豁免，严禁豁免实际阳台/露台坡向；3) 房名排水识别统一走 `classify_wet_or_drainage_room()` 并排除 `上空`/`挑空`，杜绝 `阳台上空` 误判；4) `p0_datums.py` 零完成面标高门禁排除 `nonFinishDatums`（`excluded`）与空读数标高；5) `plan_spec_assembler.py` 认可原图保留且未退役/非 `nonFinishDatums` 的可读原生完成面标高、先经 `p1_room_writer.normalize()` 校验自动派生卫生间 `PD1`（厨房仍要求显式 `PD2`/`PD3`），并同步识别原图原生 `Y1~Yn` 雨水立管引注对象。

版本 `2026.12.10.4` 内置「默认全深度防缩水硬门禁」（无需每次出图附加长提示词）：1) `SKILL.md` 将全套 7 域施工图深度与 `references/construction-plan-depth.md` 升级为整图深化默认必读与零缩水交付红线（严禁把 `Invoke-PlanDraw.ps1` 中间产物直接改名当正式版交付）；2) `native/p0_datums.py` 闭合原图 0 标高时终图也 0 标高被静默放行的缺口（无 `noDatumsBasis` 时强制拦截全图零标高）；3) `native/plan_construction_depth.py` 在 `strict=True` 下联合扫描原图与成图模型，将门厅/街檐室外台阶、屋顶/屋面排水坡度与雨水立管纳入强拦截；4) `native/plan_spec_assembler.py` 在 `strict=True` 装配校验阶段即拦截零标高、缺失底栏/图名表/厨卫/楼梯/台阶/排水/雨水立管/室内外空调的简配规格书。

版本 `2026.12.10.3` 完成 PR #99/#100 审查全部意见收口与 P06 遗留清单核验一致性硬化：1) `native/owned_plan_host.py` `sync_worker_plotter_dirs()` 改为两阶段遍历分号多路径候选并对可选候选目录探测加 `_safe_is_dir()`/`OSError` 保护（先优先选中已完整包含随包指纹一致资源的候选目录，跳过不可访问的可选目录并保留标准目录回退，最终选中目录的安装与指纹验收仍严格报错）；2) `native/plan_release_admission.py` 保持对缺少明确对象标识（`object`/`room`/`handle`）的遗留项（含未指定对象的字符串 `pendingItems`）在正式 P06 签发时明确拒签并提示补填对象（绝不用原因文本替代对象、绝不放宽逐对象授权红线），同时将 `_verify_pending_csv_binding()` 与 `native/plan_job_review.py` 的 CSV 列回退口径完全对齐。

版本 `2026.12.10.2` 完成隔离 Profile 打印目录自愈与次生异常修复（含 PR #99 审查全项收口）：1) `native/owned_plan_host.py` 新增 `sync_worker_plotter_dirs()` 并在 `trusted_only_worker_profile()` 中强制调用，按序核查分号多路径中所有候选目录，先校验/安装随包打印资源再原子提交 `PrinterConfigDir`/`PrinterStyleSheetDir`（中途失败自动回滚，发现污染或缺失资源时自动回正至标准目录，绝不修改其他 Profile 或结构 `FY-S_施工图.ctb`）；2) 升级 `install_template_plotters()` 支持分号多路径、`%RoamableRootFolder%` 展开、`session=None`、异常自动清理临时文件，以及对已核验同指纹的只读共享打印资源免写 `.plan-template-managed.json` 直接复用；3) 修复 `native/plan_construction_depth.py` 对字符串、单字典对象与 `None` 型 `pendingItems` 的兼容与类型校验。

版本 `2026.12.10.1` 完成跨机完整自含交付升级：1) 在 `assets/fonts/` 随包内置并 SHA-256 锁定 4 个基线 SHX 字体（`simplex.shx`、`gbcbig.shx`、`hztxt.shx`、`tssdeng.shx`），彻底消除异机缺少天正/CAD 字体的部署阻碍；2) 升级 `tools/Install-PlanDraw.ps1` 优先使用随包 `assets/fonts/` 并部署至 `host/local-fonts/`（同步写入 `host/machine.json`）、支持 `-CheckOnly` 无外置字体目录开箱通过，并在检测到 Antigravity（`~/.gemini`）或指定 `-RegisterMcp` 时自动安全合并注册 `cad-plan-automation` MCP 配置（可通过 `-SkipMcpRegistration` 跳过）；3) 增补技能根目录 `.gitignore` 忽略本机生成的 `host/machine.json`、`host/local-fonts/` 与 `host/runs/`。

版本 `2026.12.09.3` 完成 `v2026.12.09.2` 复审发现的 3 项回归与 3 项收口热修并重编 `tools/SourcePlan.dll`：1) `NativeConstructionDepth.cs` 新增 `SetFirstSupportedNativeText()` 与 `ClearNativeTextIfSupported()`（仅忽略 `DISP_E_UNKNOWNNAME` `0x80020006` / `MissingMemberException`，真实 COM 写错仍重抛），彻底消除雨水立管/克隆箭头连调 `UpText`/`DownText`/`Text` 崩溃同时保持 `DownText = ""` 有效清空；2) `SourcePlanSurvey.cs` `Part()` 复用传入事务 `tx` 读取 `d.Dimtxsty`，恢复内存炸开 `TDbDimension2` 子项的 `dimensionFont` 且杜绝侧库 `eWrongDatabase`；3) `plan_spec_assembler.py` 修正 `with_native_kinds(survey_rows, survey_path)` 路径传参、多楼层显式墙句柄按最近邻 `wall_bbox`（`<=2500 mm`）归属非墙对象、`strict=True` 强制校验 `receipt.json` 且先校验通过再原子落盘 `p0-evidence.json`；4) `drawing_review_host.py` 与 `plan_runtime_identity.py` 全部对齐 `300s` 互斥等待；5) `plan_release_admission.py` 强制核对最终读回目录 `result.json` 的 `sourceSHA256`、`model.jsonl` 指纹及 `walls.sourceSHA256`（fail-closed）；6) `p0_evidence_verifier.py` 对 `retiredDatums` 强制 `require_handle_mention`。

版本 `2026.12.09.2` 完成全量 100% 源码审查 13 项 P0 阻断及核心 P1 缺陷闭环并重编原生二进制：1) 安全与 MCP/宿主加固：`cad_plan_indoor_ac` 纳入 `_run_ps1` 白名单与 preflight、`plan_mcp_jobs.py` 强制 hex `job_id` 防路径穿越 + 64 位句柄 `WaitForSingleObject` 存活性探测 + 崩窗恢复核验 `verified` 与单段文件名、`plan_mcp_transport.py` 增设 loopback `Host`/`Origin` 与 `Content-Type`/`Content-Length` 校验、`Invoke-PlanLocalRepair.ps1` 支持逗号拆分多布局、`plan_cad_mutex.py` 自动回收损坏锁文件、`owned_plan_host.py` 统一 300s 默认等待并清理 `PLAN_SKILL_CACHE_DIR`、`source_plan_host.py` 与 `drawing_review_host.py` 强制核验 `level-load.txt`/`SourcePlanLevel.arx`/`tch_kerncmd.arx` 并收集 `openings-added.json`；2) 装配器与终核门禁：`plan_spec_assembler.py` 修正 1-based 整数 `view`、`indoorAC` 防误删、显式墙句柄保非墙对象、`with_native_kinds` 与 `receipt.json` 核验并移除假对称壁厚回退，`plan_outer_dims_profile.py` `add_vert` 补齐 `visibleExtensionStartMM`，`plan_release_admission.py`/`plan_review_equivalence.py` 绑定修复后终读回与完整隔离红线，`p0_evidence_verifier.py` 纳入 `retiredDatums` 审计，`p0_skp_guard.py` 纳入 `A-屋顶` 与 `abs()` 偏差，`p0_axes.py`/`ac_room_coverage.py`/`plan_local_repair.py`/`plan_pdf_ink.py` 闭合对称墙删项、WC 识别、键冲突与 NumPy 负索引切片；3) C#/C++ 原生引擎硬化并重编 `SourcePlan.dll`、`SourcePlanLevel.arx`、`OwnedHostHelpers.dll`：`SourcePlanSurvey.cs` 导出完整 `TDbWall` COM 属性并修侧库 `eWrongDatabase`、`SourcePlanLevel.cpp` 改 4 参数 `acedGetString` 消除栈溢出/132 字符截断并修 `AcString`/RAII/`±`、`NativeMultiStair.cs` 重抛异常禁存缺梯残图、`SourcePlanBuild.cs` 启用默认门垛保护/180° 旋转/删洞清 `PICKSTYLE`、`NativeConstructionDepth.cs` 修复 `TrySetNativeText("")` 清空 `DownText` 与打印失败抛错、`Build-SourcePlan.ps1` 加 `/codepage:65001`、`IsolatedCadHostNative.cs` 支持无窗挂死宿主精准终止。

版本 `2026.12.09.1` 完成外围三道尺寸链与施工深度实战修复闭环：1) 外围尺寸与轴网推导（`native/plan_outer_dims_profile.py`、`native/plan_outer_dims_deriver.py`）纳入 `TDbColumn` 参与楼层外轮廓与轴线提取、过滤 `<180 mm` 内隔墙噪声、输出 `visibleExtensionStartMM`，支持逐面板 `axisRoles.panels` 与 `envelope`/`openingSpan`/`omitOpenings` 派生、测站容差 `10.0 mm` 及 `Y07` 四向完整 `Defpoints` 边界框核验；2) 门窗与标高控制（`native/p0_openings.py`、`native/p0_datums.py`）支持 `compositeSuppressed` 组合入户门子母扇单号表达及 `retiredDatums` 多余标高退役清理；3) 原生引擎与宿主加固（`SourcePlanBuild.cs`、`NativeConstructionDepth.cs`、`plan_depth_writer.py`、`plan_cad_mutex.py` 并重编 `tools/SourcePlan.dll`）：A3 回退图框及文字显式归 `0` 层、横排底栏 `1648` 右侧弹性拉伸对齐并支持 `bottomStripExtraNote`、CAD 互斥默认等待提升至 `300.0 s`。

版本 `2026.12.08.5` 完成真机部署前运行时修复与提速闭环：修复 `host/controller/启动隔离桌面宿主.ps1` `Get-IsolatedRun` 仅认 `host/runs` 导致的 `%LOCALAPPDATA%\PlanAutomationCache\runs` 阻断；扩展 `source_bound_draw._resolve_ac_model` 优先读取 `review-basis.json` `sourceSurvey` 避免重复启动原图 CAD 读回；使 `Compare-TimingBaselines.py` 直接兼容实测 `plan.review-telemetry.v1` 计时结构并由 `Deploy-PlanSkill.py` 强制检查千行单体门禁。

版本 `2026.12.08.4` 完成 Batch 4 治理与模块化收口：实现 MCP/CLI 能力对等（`cad_plan_draw_and_publish` 的 `ac_model` 改为可选、新增 `cad_plan_assemble_spec` 与 `cad_plan_indoor_ac`、同步更新 `SKILL.md` 与预检引导）；区分历史分流包完整性（`packageVerified`）与本机可执行性（`hostRunnable`）；将全部 5 个超过 1,000 行的 Python 单体拆分为 ≤1,000 行内聚子模块并纳入 CI 门禁（`monolithFilesOver1000 = []`）；新增离线 AI 遵循度评测 `tools/Eval-AISkillCompliance.py` 与等价耗时对比 `tools/Compare-TimingBaselines.py`。

版本 `2026.12.08.3` 完成 P1+P2 工程演进：新增决定表装配器 `native/plan_spec_assembler.py`（从精简 `project-decisions.json` 确定性派生全楼 `walls`/`wallHeights`、四侧三道外围尺寸与 SHA 绑定 `p0-evidence.json`）；实现 `intake`/`draw`/`local-repair`/`review` 全阶段 `timing-breakdown.json` 覆盖；将全部 54 个测试迁移至外置统一 CI（包内 `test_*.py = 0`），移除 `assets/plan-policy/` 下 7 份重复规则 Markdown（重复文档 `= 0`），并新增 `tools/Deploy-PlanSkill.py` 双端事务部署与一键回退工具。

版本 `2026.12.08.2` 收口第二批 P0 门禁与契约闭环：按原图与项目依据核对每侧外围三道链角色（总长/轴间/洞口）及首末测站、按连续楼层对绑定跨层雨水立管转折依据并补全 5 域同步删项反事实，新增 MCP `request_id` 幂等索引与崩溃窗口已封存交付恢复，对齐 `SKILL.md` / 参考文档 / PowerShell 参数契约与宿主二进制缓存指纹校验。

版本 `2026.12.08.1` 使用同版候选签发入口，门窗自身编号采用纸面 2.5 mm、宽度因子 0.65。逐房复核沿用同一份经核实的门窗侧别和排风依据。

基线版本 `2026.12.04.6` 要求正式终核逐一核实适用的 AC/KD 字框与全套实打图幅，体检输出独立依据草稿。具体准入与缺件查看 `--list-modes`。

自 `2026.12.04.4` 起，程序比选外机平台、背墙和侧墙靠后位置，在成图上量取同层机身外轮廓的最近距离。普通项目最小净距为 300 mm，遇雨水立管或装饰柱时需改选机位。[室外机选位与核验](references/indoor-ac.md)

自 `2026.12.04.3` 起，体检、写图和独立重开逐间核对卫生间围合、隔墙、房名和 PD1。通用生成入口分进程写图和改号，每批核对原生模块、退出状态及 DWG 指纹。

自 `2026.12.04.2` 起，正式终核独立重开原图和成图，核对门窗、厨卫留洞、完成面标高与偏墙定位，并按原图指纹读取待确认事项。[独立质量核验](references/independent-quality.md)

基础版本 `2026.12.03.2` 已完成统一核心引擎收口并正式纳入 [平面标注.dwg](assets/annotation-template/平面标注.dwg) 第一/二部分标准、[native-step-symbols.dwg](assets/native-step-symbols.dwg) 天正原生踏步/引出原型库及五类施工图深度强制规则（[construction-plan-depth.md](references/construction-plan-depth.md) 与 [construction-depth-template.json](assets/annotation-template/construction-depth-template.json)），全面以 **[SourcePlan.dll](tools/SourcePlan.dll)** + **[SourcePlanLevel.arx](tools/SourcePlanLevel.arx)** + **[PlanDrawingReview.dll](tools/PlanDrawingReview.dll)** + **[OwnedHostHelpers.dll](host/controller/OwnedHostHelpers.dll)** 驱动原图体检（`Invoke-PlanIntake.ps1`）、数据驱动整图深化（含模型+布局独立图签与 `fg54455445`/`gf454543` 表格块及图名面积镜像、按第二部分定案的 `J-空调机位` 120 / `J-PM-厨卫` 33 / `A-电气专业设备` 33 纯模板原生块与 `TDbSymbComposing` 居中/右向防倒字留洞引注、柜机靠角 45° 斜放、厨房燃气灶侧墙角热水器与同步 `PD2` 燃气孔、卫生间 `PD1` 统一置外窗居中、转角装饰柱线脚与门廊家具空调避让、门窗 `openingUpdates`/`openingDeletes`/`openingAdds`（含 `TDbCornerWin` 转角窗及墙垛保护）与 SKP 预检/跨层/省略立面回退规则、门窗编号 `2.5 mm` 与经确认非标门垛调整、外围第三道洞口连续整链、室外台阶与门廊柱 `1:75` / `500 mm` 定长界线局部标注、入户 `FMD` 门与逐梯原生天正楼梯核改、天正原生 `TDbSymbArrow`/`TDbSymbMultiLeader` 室外台阶、SU 屋顶正投影四类核对及 `1.0 mm` 纸面净距防撞）、局部微调、室内空调修订、独立重开核验（`Invoke-PlanReview.ps1 -Final` 含待核 CSV 与核对单闭环）及同版实打，已彻底移除冗余旧版 ARX 与历史桥接插件。详细规范见 [SKILL.md](SKILL.md)。

## 安装与环境核对

在 Windows x64 环境安装已初始化的 AutoCAD 2020（R23.1）、兼容天正建筑内核及 Python 3.11 或以上 x64。安装器按 [package-manifest.json](package-manifest.json) 逐个核验随包文件 SHA-256，默认从随包 `assets/fonts/` 部署 `simplex.shx`、`gbcbig.shx`、`tssdeng.shx` 和 `hztxt.shx` 至 `host/local-fonts/`，并在检测到 Antigravity（`~/.gemini`）或传入 `-RegisterMcp` 时自动合并注册 `cad-plan-automation` MCP 服务。

在技能根目录以管理员权限执行一次以下命令安装 Python 依赖（`PyMuPDF`、`Pillow`、`numpy`、`fontTools`、`matplotlib`、`ezdxf`、`Shapely >= 2`、`scipy`）、生成隔离 CAD 配置并注册 MCP；仅检查环境完整性可加 `-CheckOnly`：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\Install-PlanDraw.ps1 -InstallPythonDependencies
```

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\Install-PlanDraw.ps1 -CheckOnly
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
