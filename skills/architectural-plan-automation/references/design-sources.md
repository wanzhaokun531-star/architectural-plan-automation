# O09 / D31 的实际来源采用与原生洞口改写入口

此入口把已核定的 SKP 模型、门窗表、说明与平面原图依据对应落实为天正原生洞口（`TDbOpening` / `TDbCornerWin`）的宽高、窗台高、定位、增删与自身编号。它不把任意 SU 外包框或表面贴图当真实洞口，不因模型中未建室内门或省略整面而误阻断或误删门窗，也不把三维通高跨层窗与二维分层平面之间的正常表达差异误判为冲突。

---

## 一、SKP 可信度预检与权威核对范围（默认回退规则）

当用户提供 SKP 并要求以 SKP 确定门窗位置、高度与宽度时，按以下前置门禁与分级范围核对：

1. **SKP 尺度与外立面窗轮廓预检**：
   - 先比对 SKP 建筑主体外包络总长/总宽与 DWG 主体尺寸，若整体偏差 `> 2%` 立即判为“SKP 缩放/单位异常”，禁止自动覆写平面门窗；
   - 仅过滤无几何边界的纯图片贴图；**只要 SKP 外墙面具备明确可量取的窗框/窗洞轮廓（即便内侧墙面未切出对应通洞），即视为有效外立面窗依据**；仅在无法量取或比例异常的局部按 P06 登记后退回采用 DWG。
2. **SKP 权威核对范围**：默认覆盖**已建模的外立面 / 外观可见洞口**（外窗、入户门/防盗门、阳台推拉门、楼梯间外窗、挑空外窗、阁楼外窗、转角飘窗等）。
3. **室内门默认沿用 DWG**：对于 SKP 对应位置未建洞、未开孔或不可量取洞边的**室内门**，**不得列为阻断项**，直接默认**沿用原 DWG 平面的位置、门型与宽高**，仅在核对单中备注“SKP 未建此室内门，沿用原 DWG”。
4. **SKP 整面省略门窗的立面默认沿用 DWG**：若方案 SU 模型存在**整面省略未建门窗**的立面（该朝向整体为空白实墙壳体，而非单樘局部修改），**不得据此删除 DWG 已有门窗或判为冲突阻断**，该立面整体**采用原 DWG 平面的门窗布置、位置与宽高**，并在核对单中写明“SKP 该立面整面省略门窗，已沿用原 DWG 布置模式”。
5. **必须修改或进清单的真实差异**：仅当**已建模立面**上的外观可见洞口在 SKP 与 DWG 之间存在实质差异（单樘位置、洞宽、洞高、台高或增删冲突），或原 DWG 自身缺宽高/缺编号时，才进入修改表或确认/遗留清单。

---

## 二、三维跨层洞口 ↔ 二维分层平面映射规则

1. **Z 向跨层映射原则**：SKP 是三维连续模型，二维建筑平面按各楼层标高水平剖切。若 SKP 中存在竖向高度跨越多层的通高洞口（例如楼梯间一侧 `600×4700 mm` 通高窗、主入口两侧对称 `2800×5900 mm` 大通窗或挑空高窗），其在所有被 Z 向高程区间跨越的楼层平面（如一层、二层、阁楼层）同一水平位置（XY）分别设窗洞属于**正确表达**。
2. **对称通窗 / 背后有楼板的统一平面口径**：无论跨层通窗室内侧是挑空还是有楼板（如一侧为客厅挑空、另一侧为卧室楼板，或 SKP 内墙面未切出对应通洞），平面图均按同一通窗表达——**被跨越的上下各层平面同一 XY 位置按实测窗宽落洞，且上下各层统一标注整窗总高编号（如 `LC2859`、`LC0647`）**。**严禁**在平面出图阶段向设计人员索要各层窗台标高、洞顶标高或卧室楼板边位置作为阻断项，也不得因“SKP 为 1 个通高窗、DWG 在多层设窗”判定冲突、删上层窗或要求重建跨层对象。
3. **跨层窗实际核验项**：
   - **XY 水平对齐**：各被跨越楼层平面中对应窗洞中心/端点水平对齐（容差 `≤ 20 mm`）；
   - **各层窗宽一致**：各层平面窗宽与 SKP 实测宽度一致（如 `600 mm`、`2800 mm`）；
   - **整窗编号与计樘口径**：在门窗编号或门窗清单/核对单中明确标注“跨层通高窗（如 `LC2859`、`LC0647`，上下层同号，整楼计一次樘数）”，避免汇总统计重复计樘。

---

## 三、SKP 与 DWG 尺寸冲突的分级处理、特殊构件与硬红线

核实已建模外立面门窗以 SKP 实测**洞口净宽/净高（rough-opening）**为准后，按构件与几何影响分级落图：

1. **普通单洞口（`TDbOpening`）**：
   - **仅洞口高度或窗台高变化（如阁楼后墙 `1800 → 800`）**：不影响平面墙洞长度与外围第三道洞口链，经 `openingUpdates` 改 `height` / `winSill`（或 `doorSill`），并同步 `captions` 编号与门窗清单；
   - **洞口宽度或水平位置变化**：经 `openingUpdates`（按核定 `anchor`：`CENTER` / `START` / `END`）及 `openingMoves` 修改，**传入 `hostWallHandle` 或 `minJambMM`（默认 `100 mm`）防止改宽后洞口越出墙端或吃穿门垛**，并联动更新编号与第三道洞口尺寸链。
2. **转角窗 / 转角飘窗（`TDbCornerWin`）**：
   - 使用 `openingUpdates` 的 `width1`、`width2`、`height`、`winSill`（写入 COM `SillHeight`）、`dist1`、`dist2` 原生改写，并在 `PlanDrawingReview.dll` 中导出 `cornerWidth1` / `cornerWidth2` / `openingHeight` / `openingWinSill` / `cornerDist1` / `cornerDist2` 供重开核验。
3. **组合联排门窗（相邻紧贴 `≤ 50 mm` 的门连窗 / 双联窗）**：
   - 拆分为各自子 `TDbOpening` 句柄并锁定公共拼缝为不动锚点（例如左窗 `anchor: "END"`、右门 `anchor: "START"`），避免改宽时互相挤压或拉裂拼缝。
4. **增删已建模立面整樘洞口（必须经用户首轮集中确认）**：
   - 对已建模立面上明确要求取消的旧洞口，使用 `openingDeletes: ["句柄"]`（原生 `_.ERASE` 删除，天正墙体自动愈合）；
   - 对已建模立面上明确新增的洞口，使用 `openingAdds` 从本图同类型母本 `TDbOpening` 执行 `_.COPY` + 按需 `_.ROTATE` 落到目标墙位置并联动 `openingUpdates` 改宽高、写编号。
5. **硬红线**：严禁“只改图纸编号文字，不改 `TDbOpening`/`TDbCornerWin` 原生宽高属性”。

---

## 四、`SourcePlan.dll` 原生执行入口与独立重开核验

当前统一核心引擎 [SourcePlan.dll](../tools/SourcePlan.dll)（[SourcePlanBuild.cs](../native/source_plan/SourcePlanBuild.cs) + [NativeLocalRepair.cs](../native/source_plan/NativeLocalRepair.cs)）及只读复核引擎 [PlanDrawingReview.dll](../tools/PlanDrawingReview.dll)（[PlanDrawingReview.cs](../native/PlanDrawingReview.cs) + [plan_drawing_scope.py](../native/plan_drawing_scope.py)）执行顺序固定为：`openingDeletes` → `openingAdds` → `openingUpdates` → `openingMoves` → 家具/标注/批量 `captions`：

```json
{
  "openingDeletes": ["待删TDbOpening句柄"],
  "openingAdds": [
    {
      "id": "NEW_W1",
      "donorHandle": "同图同类型TDbOpening母本句柄",
      "point": [12500.0, 3400.0],
      "rotationDeg": 0.0,
      "width": 1200.0,
      "height": 1500.0,
      "winSill": 900.0,
      "label": "C1215",
      "hostWallHandle": "宿主TDbWall句柄",
      "minJambMM": 100.0
    }
  ],
  "openingUpdates": [
    {
      "handle": "实际TDbOpening或TDbCornerWin句柄",
      "width": 1500.0,
      "height": 800.0,
      "winSill": 1100.0,
      "anchor": "CENTER",
      "hostWallHandle": "可选宿主墙句柄",
      "minJambMM": 100.0
    }
  ]
}
```

- **独立重开机检**：在 `review-basis.json` 的 `captions` 条目中可附带 `expectedWidthMM`、`expectedWidth1MM`、`expectedWidth2MM`、`expectedHeightMM`、`expectedWinSillMM`、`expectedDoorSillMM`，由 [plan_drawing_scope.py](../native/plan_drawing_scope.py) 按 `≤ 1.0 mm` 容差拦截 `opening-size`。
- **常规桌面实机回归自测**：换机或更新后，可在正常 Windows `Default` 桌面下执行 [verify_opening_edits_live.py](../tools/verify_opening_edits_live.py) 对样板 DWG 副本做保存重开实测：
  ```powershell
  python -B .\tools\verify_opening_edits_live.py --source "<样板图.dwg>" --test-delete-add
  ```

---

## 五、围墙分离（D31）与能力边界降级口径

1. **围墙与主体分离**：主体三道尺寸、轴网及四框剔除已确认围墙后的实际墙轴范围；围墙长度独立成原生尺寸，围墙门逐樘编自身号。
2. **剩余不支持对象降级**：对异形弧墙洞口、非标准异形组合整框或经 SKP 预检判为劣质/比例错乱的立面，**不得**把室内门、省略立面或跨层窗混入阻断项，而仅将确需人工核对的个别对象（句柄/楼层/原值/SKP 目标值）记入 P06 遗留清单，其余全套图面正常交付与实打验收。
