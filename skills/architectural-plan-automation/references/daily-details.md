# 日常版原生深化

先使用体检结果 lineStairCandidates，在原图投影范围核对每组踏步，按使用层确定到达面和上、下行。在独立工作副本执行。缺乏依据的事项记录于 pendingDecisions，与核对稿同版交付。

通过严格装配入口的项目决定 nativeDetails 登记以下数据。毫米为单位。

- flights 每层一条表达，含 key、floor、kind、members、origin、bounds、rise、direction。成员仅允许已归类的原梯线，保留洞口和栏杆。TAStair 另填 inner、outer、startAngle、sweep、hand、count、cut。TRStair 填 first、second、going、well、width、landing、level、hand。按本层实测方向设置 directionAt，原生自带方向时避免重复。核层高、平台、级高、扶手及净空，无法核实的承重及净空随图列项。
- partNames 按原生句柄绑定需保留的单多行文字及目标中心。普通房间标签自动转原生。核图名、比例及下划线与面积分开。
- TL11 默认自动移门，逐樘复测，不要求逐樘确认。jambs 可指定 side（小坐标端为 0）、reference、maxShift 和薄墙的 thinWallTarget。冲突及未能归整的门列项。
- 使用实打结果及独立重开的 dailyDetails 和 TL11 复核。历史图纸保留原依据，已有逐件保护的作业执行原保护及回退检查。
