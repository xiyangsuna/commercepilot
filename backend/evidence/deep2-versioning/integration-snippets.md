# 协调者合并片段（deep2-versioning）

## 1. main.py 注册路由

```python
# 统一版本中心（deep2-versioning）：资产版本/门禁/审批/回滚/运行钉住
from .versioning_router import router as _versioning_router
app.include_router(_versioning_router)
```

## 2. auth.py ADMIN_ONLY 增补（纵深防御；路由已自强制 admin/owner）

```python
    # 版本中心（deep2-versioning）：资产版本管理仅 admin/owner
    ("GET", re.compile(r"^/api/versioning/")),
    ("POST", re.compile(r"^/api/versioning/")),
    ("PUT", re.compile(r"^/api/versioning/")),
```

## 3. AdminApp.tsx 导航接入（AI 管理组）

```tsx
const VersionCenter = lazy(() => import('./components/VersionCenter'));
// AdminRoute 联合类型与 ADMIN_ROUTES 各增 'versioning'
// AI 管理组 items 中 AI 资产管理之后增：
{ key: 'versioning', label: '版本中心', icon: History },
// 渲染区增：
{route === 'versioning' && <VersionCenter />}
```

前端依赖：`diff` ^9.0.0（jsdiff，BSD-3-Clause）已写入 frontend/package.json 并安装（package-lock 同步）。

## 4. 待批准集合并入（approvals_router.py）

```python
CLASS_LABELS["version_publish"] = "版本发布"
# collect_approvals 内并入：
from app.services.versioning import pending_version_approvals
for a in pending_version_approvals():
    groups["version_publish"].append(_item(
        "version_publish", a["id"], a["title"],
        f"提交人 {a['requested_by']} · 门禁已通过", a["requested_at"], "Versioning"))
# batch_decide 增分支：
elif body.class_ == "version_publish":
    from app.services.versioning import decide_approval
    decide_approval(item_id, body.decision, actor)
```

## 5. P 线 AI 资产页同源引用

P 线 AI 资产管理页（governance_assets.ai_assets）可改读版本中心数据源：
`GET /api/versioning/assets`（含当前版本/版本数/漂移/哈希）与
`GET /api/versioning/assets/{type}/{id}`（版本时间线），与版本中心同源，
避免两处口径漂移。服务层直调：`from app.services.versioning import list_assets, asset_detail`。

## 6. 运行版本钉住接线（已落地部分 + 后续接线点）

- 已落地：`agents/graph.py` run_team 启动钉住（payload.versions + trace
  versions_pinned 事件）、resume_team 沿用/补钉；回放接口
  `GET /api/versioning/runs/{run_id}/versions`。
- 后续接线点（其他运行路径，协调者可排期）：analysis_graph / analysis_chain /
  pipeline_graph / loop_engine 的运行 payload 同样写入
  `versioning.current_versions_snapshot()`，即可被同一回放接口定位
  （回放接口 payload 优先、trace 兜底）。
- 上架物料生成链：`agents/listing.py` 可改读
  `versioning.published_content("listing_template", "angles")` 的已发布
  角度模板（当前发布仅登记版本，代码常量仍为生成口径）。
- 自动化调度：`automation.task_enabled/task_interval` 可叠加读取
  `versioning.automation_override(task)` 覆盖登记（当前发布已写覆盖表并
  即时设置进程 env，重启后以 env 为准）。
