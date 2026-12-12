# WindMerge 设计文档

## 1. 项目定位与目标

- 应用领域：AI Infra 与底层算法 - 分布式训练 / 批处理数值对齐
- 工程定位：将多站风电功率预测修正分片归约为区域承诺，并向电网签发可审计调度指令。
- 使用者：区域新能源调度值班员和电网指令接口。

## 2. 模块划分

| 子系统 | 核心职责 | 对外入口 | 核心实现 | 测试 |
|---|---|---|---|---|
| `forecast_intake` | 时区、单位、修订和缺测归一 | `/api/dispatch/plan` | `src/windmerge/forecast_intake/processor.py` | `tests/test_forecast_intake.py` |
| `station_reducer` | 按站点和有效权重归约分片 | CLI `demo` | `src/windmerge/station_reducer/reducer.py` | `tests/test_station_reducer.py` |
| `readiness_gate` | 完整时窗、冲突和部署范围判断 | CLI `demo` | `src/windmerge/readiness_gate/gate.py` | `tests/test_readiness_gate.py` |
| `dispatch_planner` | 局部部署与原子等待策略 | CLI `demo` | `src/windmerge/dispatch_planner/planner.py` | `tests/test_dispatch_planner.py` |
| `dispatch_ledger` | 规则版本、计划、承诺与指令持久化 | HTTP 服务 | `src/windmerge/dispatch_ledger/store.py` | `tests/test_dispatch_ledger.py` |
| `grid_handoff` | 下发资格、幂等提交与历史回执 | `/api/dispatch/{id}/submit` | `src/windmerge/grid_handoff/handoff.py` | `tests/test_grid_handoff.py` |
| `reconcile_audit` | 修正和、承诺差和回执唯一性对账 | CLI `demo` | `src/windmerge/reconcile_audit/auditor.py` | `tests/test_reconcile_audit.py` |
| `batch_replay` | 乱序、重送、批宽和线性基准 | CLI `fuzz` / `bench` | `src/windmerge/batch_replay/replay.py` | `tests/test_batch_replay.py` |
| `acceptance` | A/B/C 端到端验收与单点故障隔离对照 | CLI `accept` | `src/windmerge/acceptance/runner.py` | `tests/test_acceptance.py` |

依赖从接入与归约流向就绪、计划和下发；账本不依赖 HTTP。回放模块只使用各公开门面，不写持久状态。

## 3. 关键边界

| 场景 | 风险 | 设计 |
|---|---|---|
| 某站缺一个 15 分钟时段 | 缺槽被当零值进入承诺 | 有效区间与期望区间双向比较，缺槽留置 |
| 同一修订重送异值 | 后到分片覆盖现场记录 | 等值幂等，异值阻断对应站点 |
| 局部部署后迟到站补齐 | 已部署站被重复扣减 | 已应用站点只从电网指令历史推导，后续计划排除它们，只签发增量 |
| 调用者谎报已应用站点 | 信任请求字段导致漏发或重发 | 服务端以账本历史为准，手填值进入 `ignored_unverified` |
| 同站混用 UTC 偏移 | 时区差异被静默吞掉 | 归一 UTC 对齐并发出站点级 `timezone_style_mixed` 通知 |
| 同一指令网络重发 | 区域承诺被扣两次 | 指令幂等键唯一，重发返回原回执 |
| 规则回拨 | 旧计划继续进入电网 | 下发时要求计划规则代与活动代一致 |

## 4. 一致性规则

- 任意乱序、逐条和不同批宽得到同一站点修正与计划身份。
- 站点修正和等于区域承诺变化。
- 缺失、额外时窗和冲突站点不进入可部署范围。
- 回拨后历史回执仍可读，新指令必须使用当前活动代。
- 所有功率字段使用十进制，输出最小刻度为 0.001 MW。

## 5. 当前范围

- 纯 Python 3.11 标准库，SQLite WAL，单进程内置 HTTP 服务。
- 提供 `scoped` 与 `atomic` 两种策略，不连接真实电网控制通道。
- 跨区域备用市场和预测模型训练不在当前范围。
