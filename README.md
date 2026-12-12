# WindMerge 多站功率修正调度台

## 本机纯 Python 快速验证

要求 Python 3.11，无第三方运行时依赖。在本目录执行：

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -p "test_*.py" -v
PYTHONPATH=src python3 -m windmerge demo
PYTHONPATH=src python3 -m windmerge bench --items 2000
PYTHONPATH=src python3 -m windmerge fuzz --iterations 40
```

持久化运行可把 `--db var/windmerge.sqlite3` 加到 `demo` 或 `serve`。HTTP 服务默认监听 `127.0.0.1:24420`：

```bash
PYTHONPATH=src python3 -m windmerge serve --db var/windmerge.sqlite3 --port 24420
curl http://127.0.0.1:24420/healthz
curl http://127.0.0.1:24420/routes
```

## 业务定位

区域调度中心把多个风电场的 15 分钟功率预测修正合并为一条区域承诺。每个站可以独立提交、重送或修订分片。系统检查站点是否覆盖完整目标窗口，再按两种策略生成实际调度指令：

- `scoped`：已有完整证据的站点先部署，缺证站点保持原承诺。
- `atomic`：只要区域还有站点未就绪，本轮不改变电网承诺；全站就绪后一次签发完整计划。

默认样例 `north-20261213-0600` 的当前承诺为 100 MW。`alpha`、`beta`、`gamma` 修正分别为 -2、-4、-6 MW；`delta` 缺最后一个时段。局部策略立即下发 88 MW，原子策略保持 100 MW。delta 补齐为 -3 MW 后，局部策略追加一条增量到 85 MW，原子策略则从 100 MW 一次签发到 85 MW。

## 输入字段

每条分片字段：

| 字段 | 含义 | 约束 |
|---|---|---|
| `site_id` | 风电场标识 | 非空 |
| `window_id` | 目标调度窗口 | 同次归约只能有一个 |
| `interval_start` | 时段起点 | 带时区 ISO 8601 |
| `interval_end` | 时段终点 | 晚于起点 |
| `forecast_mw` | 预测功率 | 非负，可带 `MW` |
| `observed_mw` | 实测功率 | 非负或缺失 |
| `weight_minutes` | 时段权重 | 正整数 |
| `revision` | 分片修订 | 正整数 |
| `source` | 来源标识 | 同一站点的幂等键之一 |

缺测观测不会当成零。等值重送幂等；同键同修订异值会阻断对应站点；合法递增修订可替换旧分片。

## 主要接口

| 方法 | 路径 | 动作 |
|---|---|---|
| `GET` | `/healthz` | 健康检查 |
| `GET` | `/routes` | 路由清单 |
| `GET` | `/api/state?window_id=...` | 当前承诺与历史指令 |
| `POST` | `/api/versions` | 登记修正规则版本 |
| `POST` | `/api/versions/{id}/activate` | 切换或回拨规则版本 |
| `POST` | `/api/dispatch/plan` | 导入分片并生成计划 |
| `POST` | `/api/dispatch/{id}/submit` | 向电网提交幂等指令 |
| `GET` | `/api/instructions/{id}` | 读取历史响应 |

`examples/scenario.json` 提供完整请求体，可用：

```bash
curl -X POST http://127.0.0.1:24420/api/dispatch/plan \
  -H 'Content-Type: application/json' \
  --data @examples/scenario.json
```

## 交付规则

- 同一目标窗口的站点修正与规则版本共同确定计划身份。
- 站点动作修正之和必须等于区域承诺变化。
- 缺少任一时段、未来窗口、同修订冲突或全空站点都不能进入可部署范围。
- 同一计划重复提交返回原回执，不再次扣减承诺。
- 回拨后未下发的旧版本计划拒绝提交；已经下发的回执仍可查询。
- SQLite 关闭并重开后可读回承诺、计划和电网回执。

## 项目结构

`forecast_intake` 负责分片接入，`station_reducer` 完成站点归约，`readiness_gate` 判断时窗与冲突范围，`dispatch_planner` 执行两种策略，`dispatch_ledger` 保存版本与指令，`grid_handoff` 处理真实下发，`reconcile_audit` 核对守恒和回执，`batch_replay` 提供乱序、切批与线性基准。

## 可选容器部署

项目使用单个 `app` 服务，不需要外部数据库或中间件。

```bash
docker compose up --build
docker compose exec -T app env PYTHONPATH=/app/src python3 -m unittest discover -s tests -p "test_*.py" -v
docker compose down --remove-orphans
```
