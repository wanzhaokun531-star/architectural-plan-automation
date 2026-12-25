# Codex / Antigravity 双客户端技能发现与安装规范

## 1. 实测发现结论
- **Codex** 自动扫描 `~/.codex/skills/<skill-name>/SKILL.md`（实体目录）。
- **Antigravity** 自动扫描 `~/.agents/skills/<skill-name>/SKILL.md`（及 `~/.gemini/antigravity/skills` / 工作区 `.agents/skills`），实测会**跳过 Windows NTFS Junction 联接点**（同目录下实体目录 `reverse-engineer-anything` 可正常发现，而指向 `~/.codex/skills/architectural-plan-automation` 的 NTFS Junction 未被枚举）。

## 2. 固化跨客户端部署方式（统一真源，禁止手工热改）
1. 所有变更仅在唯一维护仓库 `plan-repository` 提交并运行全量锁校验与回归测试；
2. 打包发行产物后，分别向以下两处以**实体目录同步**（非 NTFS Junction）部署，并在部署后对比 `package-manifest.json` 逐文件 SHA-256 一致：
   - Codex：`%USERPROFILE%\.codex\skills\architectural-plan-automation`
   - Antigravity：`%USERPROFILE%\.agents\skills\architectural-plan-automation`（或通过 Antigravity Plugin 打包安装）
3. 宿主工作缓存（`runs/`、`mcp-jobs/`）默认路由至安装目录外的 `%LOCALAPPDATA%\PlanAutomationCache`（可通过 `PLAN_SKILL_CACHE_DIR` 覆盖），避免污染两端已锁定的技能安装目录。
4. MCP 服务统一使用本仓 `tools/cad_plan_mcp_server.py`（不再硬编码用户名路径或项目默认文件名），通过 `PLAN_SKILL_ROOT` 显式指向当前激活的安装目录。
