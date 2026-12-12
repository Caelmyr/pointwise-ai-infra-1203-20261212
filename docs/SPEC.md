# WindMerge 接口规范

## 分片输入

一次计划请求：

```json
{
  "window_id": "north-20261213-0600",
  "generation": "v1",
  "strategy": "scoped",
  "baseline_mw": "100",
  "applied_sites": [],
  "expected_intervals": {
    "alpha": ["2026-12-13T05:00:00Z"]
  },
  "rows": []
}
```

调用者必须给出期望时段。每个站点的有效区间必须与期望集合完全一致，不能以零补齐缺槽。
空 `rows`、空 `expected_intervals` 或没有任何分片落在目标窗口时，接口返回可定位的
`empty_input` / `empty_expected_window` 错误，不会生成看似正常的零修正计划。

请求可携带 `reserve_floor_mw`（默认 `"0"`）；目标承诺低于该备用底线时计划拒绝签发。
请求中的 `applied_sites` 不是可信输入：服务端只从该窗口已落库的电网指令历史推导已应用
站点，调用者多填的站点会出现在响应 `applied_sites.ignored_unverified` 中并被忽略。

## 站点状态

| 状态 | 含义 | 调度动作 |
|---|---|---|
| `defined` | 至少一个有效观测 | 仍需就绪门确认完整时窗 |
| `no_observed_weight` | 全站缺测或零有效权重 | 留置，不生成修正 |
| ready | 时窗完整且无冲突 | 可进入策略计划 |
| held | 缺槽、额外槽、冲突或无修正 | 保持旧承诺 |

## 策略

`scoped` 只签发就绪且尚未应用的站点动作。`atomic` 只有在区域内所有站点就绪时才签发，否则返回 `held_atomic` 且计划不改变承诺。已应用站点由电网指令历史权威推导（不接受调用者声明），迟到分片只形成增量动作。

接入层还会返回非阻断 `notices`：`duplicate_ignored`（等值重送已幂等吸收）与
`timezone_style_mixed`（同站混用 UTC 偏移，已归一到 UTC）。阻断类 `problems` 包括
`invalid_slice`（坏必填行，含站点与字段）、`same_revision_conflict`、`revision_gap`、
`unexpected_window`（窗口外分片，按站点隔离）。

## 计划与下发

计划包含窗口、规则代、策略、基线 MW、目标 MW、站点动作与留置范围。站点动作修正和必须等于目标与基线之差。

下发指令包含：

- 指令 ID、计划 ID、窗口、规则代和策略；
- 基线承诺与目标承诺；
- 创建时是否为新指令或历史重放。

同一规则代的同一计划只能产生一条电网指令。重发返回相同指令 ID 和承诺，不再修改账面承诺。

## 错误状态

| 错误 | 含义 |
|---|---|
| `stale_generation` | 计划规则代不再是活动代 |
| `baseline_mismatch` | 计划基线不等于窗口当前承诺 |
| `not_dispatchable` | 原子等待或无变化计划不能下发 |
| `plan_mismatch` | 提交计划与持久化计划不一致 |
| `missing_record` | 窗口、计划或回执不存在 |
| `empty_input` / `empty_expected_window` | 没有分片或期望时窗为空，无法归约 |
| `unexpected_window` | 分片属于其他窗口，已按站点隔离 |
| `same_revision_conflict` | 同站点同时段同来源同修订异值，站点留置 |

## 持久化

SQLite 保存规则版本、计划、窗口承诺和电网指令。活动规则代由唯一部分索引保证。关闭并重开数据库后，历史回执与当前承诺仍可查询。
