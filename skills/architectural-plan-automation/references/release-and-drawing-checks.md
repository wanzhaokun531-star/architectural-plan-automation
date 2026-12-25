# 平面出图版本与实测终核

## 发布已经返修的候选 DWG

返修完成后，把同一张候选、原始方案 DWG 和同一份冻结依据交给一个入口。两端都只读终核传入的候选，核对原图、依据、审核程序、图幅、读回、逐墙记录及同版打印的指纹。正式成果一次进入新的批次目录。候选、作业目录和既有交付目录应分开。

| 入口 | 调用 |
| --- | --- |
| PowerShell | `tools/Invoke-PlanReview.ps1 -Source $source -Drawing $repaired -Basis $basis -BasisDirectory $basisDir -WorkDirectory $work -Final -PublishDirectory $newBatch` |
| MCP | `cad_plan_review_final` 传 `source_dwg`、`drawing_dwg`、`review_basis`、`basis_directory`、`work_directory`、`final: true`、`publish_directory`。其中 `drawing_dwg` 是刚返修的文件，`publish_directory` 是新的交付批次。后台运行时用返回的 `job_id` 调用 `cad_job_status`。 |

只生成候选时用 `Invoke-PlanDraw.ps1 -Stage candidate` 或 MCP 的 `stage: "candidate"`。局部返修用新路径保存 DWG。快检、执行中断、未封存的旧回执、已拒回执以及变更后的候选、依据或审核程序都要重新完成整图终核。以 `published`、`releaseState`、正式目录中的 DWG SHA-256 核对最终结果。单独成功退出的作业、局部 PDF 或 `verified` 字段不能作为发布凭据。

全部通过记为 `all_passed`。允许暂缓的事项仅在 `authorized_pending_delivery` 时随图交付，此时 `allRulesPassed` 为 `false`。阻断问题、授权不符或缺少证据记为 `rejected`，本次不产生正式成果。

需要带遗留项交付时，PowerShell 增加 `-PendingAuthorization $authorizationFile`，MCP 传 `pending_authorization`。授权记录提供 `approver`、`basis`、终版 `drawingSHA256`、签署文件 `recordFile` 与 `recordSHA256`。在 `allowedPendingItems` 逐项列明最终待核清单中的 `floor`、`room` 或 `object`、`code`、`reason`，有句柄时也写入 `handle`。相同类别的不同对象分别授权。终核将每项与签署范围及绑定终图 SHA 的 P06 CSV 对账；仅按类别、通配范围或仅原图 SHA 的旧授权需重新取得逐项确认。

使用本机安装的 `tools/Invoke-PlanDraw.ps1`。入口按原图 SHA256 选择已登记的项目发行，同时核对实际 ARX、检查 DLL、规则、模板、绘图资源、专用参数和 CAD 宿主。项目历史输出只供追溯。切换发行或更换输入后重新验证。

1. 从原 DWG 读回各幅、轴端、尺寸用途及测站、门窗自身编号、柱截面和屋面。新项目通过 [Invoke-PlanIntake.ps1](../tools/Invoke-PlanIntake.ps1)（由 [plan_source_intake.py](../native/plan_source_intake.py) 生成 `review-basis-draft.json` 与 `p0-evidence-draft.json`）从同源构件和外围读回建立依据，再合入本项目已确认的逐幅轴端、原柱线稿、屋面、布局名、逐墙高度及遗留事项（历史草稿脚本 `native/plan_source_scope.py` 为 `[已退役历史接口，禁止调用]`）。各楼层分别取点。尺寸用途由实测业务字段决定。
2. 将冻结的依据传给正式入口的 `-ReviewBasis`。已登记原图按文件指纹自动加载。已有成图可用 `tools/Invoke-PlanReview.ps1 -Source <原图> -Drawing <成图> -Basis <依据> -WorkDirectory <新目录>` 独立读回。按任务加 `-Repair` 执行有几何依据的局部纠正。局部实打使用 `-Layouts`，整套同版实打和逐墙复核使用 `-Final`。
3. 以重开 DWG 的真实尺寸用途和图层、两端轴圈和引线、门窗实际字形和排位、原柱轮廓及双向柱心线、逐个坡面和到达标高验收。保留原方案编号或待定构造时，将项目决定带入同版核对单。
4. 先执行数据读回，局部变化可只打印有关布局。终稿按原图幅清单整套实打，核输出身份及各页内容后发布。作业目录内保留版本记录、原生宿主加载记录、逐项问题、修正后读回及同版凭据。无专项原图依据时按原入口的实际能力报告覆盖范围。

通用整图尺寸用途、测站与外围链核验统一由 `PlanSpec` / `ReviewBasis`（`review-basis.json`）传入 `Invoke-PlanDraw.ps1` 与 `Invoke-PlanReview.ps1`，并由 [plan_outer_dims_deriver.py](../native/plan_outer_dims_deriver.py) 独立核验（历史脚本 `native/measured_plan_manifest.py` 为 `[已退役历史接口，禁止调用]`）。正式发行的可用模式按本机能力登记和已完成的同源实跑核实。
若书面授权将 P06 签发限定在某个验收目录，授权记录填写绝对路径 `publicationRoot`。CLI 与 MCP 发布前均核实际目标目录。
