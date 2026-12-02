# 教学链协会 · 整改保证金会签服务

> 题目核心问题：**押票（整改保证金）的审查人同时给承包商做过工，这份保证金谁能放？**
>
> 本仓库用 Python 3.11 标准库（零第三方依赖）实现了一个可运行、可断言、可起 HTTP 服务的
> 整改会签服务，并把题目给出的模拟案 R 与全部治理工况做成了**可执行验收脚本**和
> **unittest 测试套件**。

## 一、快速运行

```bash
# 1) 全工况中文演示 + 59 项断言（题目每个情节都对应一条 PASS/FAIL 检查）
python3 check.py            # 或 python3 demo.py / python3 -m teaching_chain.cli demo

# 2) 单元 + HTTP 端到端测试（22 个测试）
python3 -m unittest discover -s tests -v

# 3) 启动 JSON HTTP 服务（预置 R 正例与导入案 S）
python3 -m teaching_chain.cli serve --port 8000
```

`check.py` 退出码 `0` 表示全部验收断言通过；CI 可直接使用。

HTTP 示例：

```bash
curl -s http://127.0.0.1:8000/health
curl -s http://127.0.0.1:8000/api/cases/R/owner-view          # 业主凭案号查原因/已实付
curl -s -X POST http://127.0.0.1:8000/api/countersign \
  -H 'Content-Type: application/json' \
  -d '{"case_id":"R","route":"B","idempotency_key":"k1"}'    # 通道B 审计柜直判 -> 放7
curl -s -X POST http://127.0.0.1:8000/api/import \
  -H 'Content-Type: application/json' @fixtures/case_s.json # 导入另一案完整包
```

## 二、业务规则（实现口径）

1. **开案指定三名复核人**（`CaseFile.reviewers`，席位 0/1/2）。
2. **两份独立、有效通过见证才支持放款**：见证是每位复核人各自独立签收的记录
   （不同 `signature_id`、不同 `Witness`）；同一复核人同一批次只计一份。
3. **回避充要条件（合取）**：复核人某段受雇区间与本案**现行官方验收期**闭区间相交，
   **且**该段雇主就是**本案承包商**（`rules.evaluate_reviewer`）。
   - 与验收期相交但雇主不是本案承包商 → **不回避**（R 案甲的记录专门验证此合取规则）。
4. **每份见证必须绑定实际审过的整改批次**（`Witness.batch_id`，且批次必须在案件批次清单内）。
5. **批次证据闭合 + 付款处三要素**：付款处独立持有
   - 第三方仓库交割形成的**实收批次**（`WarehouseReceipt`，区分 received/qualified）；
   - **保证金上限** `deposit_cap`；
   - **实际已冲抵金额** `already_offset`。

   每个整改批需有 ≥2 名未回避复核人的有效通过见证，且该批有合格实收，才计入覆盖量：

   ```
   本次可放 = max(0, min(保证金上限, 被两份见证覆盖批次的合格实收合计)
                    - 付款处已冲抵 - 本会签此前已实付)
   ```

   重复提交由**幂等键**与**台账余额兜底**双重保证不二次付款。
6. **换席公告**（`SeatChange`）只更新当前席位，**不删除、不作废**已生效见证
   （`Witness.state=effective` 保留），已放款项不冲回（工况 D6）。
7. **验收期正式延长**产生新版本 `AcceptanceWindow(version=2)`；决策按
   `issued_at <= 决策时刻` 选择现行版本。延长后发起的**新会签**按新窗口重新评估回避，
   旧轮次已生效见证与已付款保留（工况 D7）。

## 三、两条关系核验通道（题目后半段）

### 通道 A：仲裁席（合法审计席）最少披露会签结论

- `ArbitrationSeat.issue_minimal_conclusion` 核验完整申报后签发 `MinimalConclusion`：
  只含 `{case_id, binding_token, binding_revisions(逐人申报修订号),
  acceptance_window_version, eligibility{rid:{eligible,recused,reason_code}}, seal}`，
  **不含任何受雇对象/区间/其他项目信息**。封签为 HMAC-SHA256（演示级密钥，可换签名体系）。
- **与申报修订号绑定**：关系令牌 `REL-<案号>-<全局修订seq>` 随任何按时送达的修订变化；
  结论还逐人绑定 `revision_id` 与验收期版本。
- **柜端只验相关案件的结论**：`MinimalConclusion.verify` 依次校验案号归属
  （`CONCLUSION_WRONG_CASE`）、封签（`CONCLUSION_BAD_SEAL`）、修订/窗口绑定
  （`CONCLUSION_STALE_BINDING`）。
- **关系变更后须仲裁席复签**：旧结论绑定过期即被拒；仲裁停办时通道 A 返回
  `PENDING_AUDIT + ARBITRATION_SEAT_SUSPENDED`（D4/D5）。

### 通道 B：有审计权的资金柜直接收“本案必要关系见证”

- `build_case_relationship_witness`（申报登记处）按**最小必要范围**生成
  `RelationshipWitnessPackage`：**只交付雇主=本案承包商的受雇区间**（回避合取规则所需
  的全部事实），其他雇主、其他项目记录一律不入包；包带登记处封签。
- 有审计权的 `FundCounter(can_view_relationships=True)` 收到包后，用同一套规则引擎
  **自行重新判定**；更正是否纳入由 `revision_at(served_at <= 决策时刻)` 决定，
  即**按时送达的更正**才参与（迟到更正不改变结论，有单测覆盖）。
- **移交给无权看关系的柜台**（`can_view_relationships=False`）时，直判抛
  `RELATION_ACCESS_DENIED`，`run_handover` 自动改请合法审计席走通道 A 复核；
  若审计席也停办，则登记 `PENDING_AUDIT` 留账（D5 正反两例）。

### 题目指定的特殊工况（D4，本路 = 通道 B 的实际结论）

> 新关系更正先到、仲裁席当班停办但原来柜台仍在。

时序在 `scenarios.scenario_d4_disruption` 中确定性复现：
09:00 仲裁签发 REL-R-3 干净结论 → 09:30 乙的交叠更正 DR-R-YI-002 按时送达
（令牌升 REL-R-4）→ 10:00 仲裁停办 → 14:00 判定：旧结论核验 `STALE_BINDING`、
通道 A 因停办挂起；**原审计柜仍在，通道 B 直接纳入更正重判 → 乙回避、RB-R1 仅甲 1 签
→ 0 份释放、先留账**，业主仍可凭案号查到原因与实付（0）。
另有单测证明：若先到的是**解除冲突**的更正，同一停办工况下通道 B 仍能正常付 7。

### 共同正例：两路都能付（D0）

同一案 R 干净正例分别走 A（无关系权标准柜 + 仲裁结论）与 B（审计柜 + 关系见证包），
均得 `released / 7 份 / PAY-R-001`。

## 四、模拟案 R 的三幕数值验收

| 工况 | 改动（相对初始正例） | 引擎结论 | 断言 |
|---|---|---|---|
| D0 正例 | 甲乙同批 RB-R1 通过，丙未审；无冲突；上限 9；仓库合格实收 7（WR-R1→RB-R1）；已冲抵 0 | **放 7** | 两路各 10 项检查 |
| D1 冲突更正 | 仅把乙归档区间 `2024-05-02~06-20` 照实改为 `2024-04-01~05-15`（与验收期 03-01~04-30 交叠且受雇于 C-R） | 乙回避 → RB-R1 仅甲 1 签 → **held 0，先留账** | 7 项 |
| D2 批次错配 | 恢复初始会签；付款处独立收据换成 WR-R2→RB-R2（合格 7，甲乙未审 RB-R2；RB-R1 无实收） | `BATCH_EVIDENCE_MISMATCH` → **held 0，不得付款** | 6 项 |
| D3 查询/幂等 | 同包重发 + 换请求号重发 | 首次付 7；重发 `duplicate`；第三次台账兜底 `ALREADY_SETTLED/0`；台账仅 1 单、累计 7 | 8 项 |

业主查询视图 `OwnerView` 含：案号/标题/业主/承包商、现行验收期、上限/已冲抵/**已实付**、
付款单列表、留账原因（安全文案）、最新结论批次摘要、具名回避通知、换席/延期时间线。
**视图与任何业主可见材料都不包含受雇对象、服务区间、其他项目名**；D0/D1/D3/D8 均用
唯一标记串（如 `SEC-OTHER-R-44X`、`SEC-OTHER-S-7Q`、`P-OTHER-7`）做自动泄漏扫描。

## 五、导入另一案并走完付款（D8）

`fixtures/case_s.json` 是另一案 **S（恒信职业学院 / 中砺实训装备承建商）** 的完整案件包，
`teaching_chain/importer.py` 支持 `teaching-chain.case-bundle/1` JSON 的导出/导入：

- 三名复核人 **丁/戊/己**（开案指定；己未审）；
- 各人申报修订与**日期**（申报送达、验收期 2024-06-10~07-20、审批/签收日期）；
- 丁、戊绑定同一整改批 `RB-S1` 的**独立整改签收**（不同签名凭证）；
- 付款处：上限 6、已冲抵 1、仓库 WR-S1 实收 6/合格 5（→RB-S1）；
- 丁名下故意保留一条**其他项目 P-OTHER-7** 的受雇记录（与验收期相交但雇主非 S 承包商），
  用于验证合取规则与隐私边界。

导入后通道 B 判定：`min(6,5)=5 − 已冲抵 1 =` **实放 4 份**（`PAY-S-001`）；
重复提交不二次付款；通道 A 对导入包同样付 4；同库再登记 R 后，双方业主视图互不可见
对方项目的受雇细节（7 项检查 + HTTP 导入测试）。

## 六、代码结构

```
/workspace
├── check.py                     # 顶层验收入口：运行 D0–D8 全部断言（退出码即结果）
├── demo.py                      # 演示入口
├── requirements.txt            # 仅说明：零第三方依赖
├── fixtures/
│   └── case_s.json              # 可导入的另一案 S 完整包
├── tests/
│   ├── test_acceptance_scenarios.py   # 59 项工况断言（与 check.py 同源）
│   ├── test_rules.py                  # 区间/回避/金额/延期/两通道细粒度测试
│   └── test_http.py                   # HTTP 接口端到端（临时端口）
└── teaching_chain/
    ├── model.py                 # 领域实体、枚举、原因码
    ├── util.py                  # 日期/JSON/规范化序列化
    ├── messages.py             # 原因码中文文案（审计明细 vs 业主安全文案）
    ├── rules.py                 # 区间相交、时间版本、回避、批次覆盖、放款计算（纯函数）
    ├── ledger.py                # 付款单/留账/按案累计
    ├── privacy.py               # 业主安全视图 + 泄漏扫描
    ├── routes.py                # 通道A 仲裁最少披露结论 / 通道B 关系见证 / 移交编排
    ├── service.py              # CountersignService 应用服务 + 幂等 + 审计轨迹
    ├── importer.py              # 案件包 JSON 导入导出
    ├── scenarios.py             # R/S 工况构造与 D0–D8 验收断言
    ├── http_api.py              # 标准库 HTTP JSON 服务
    └── cli.py                   # demo / check / serve 命令
```

## 七、HTTP 接口一览

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 健康检查 + 案件与实付摘要 |
| GET | `/api/cases` | 案件摘要列表 |
| GET | `/api/cases/<cid>/owner-view` | 业主凭案号查询（原因 + 已实付，已脱敏） |
| GET | `/api/cases/<cid>/audit` | 案件审计轨迹 |
| POST | `/api/import` | 导入案件包 JSON（另一案复核人/日期/签收） |
| POST | `/api/arbitration/conclusion` | 仲裁席签发绑定修订号的最少披露结论 |
| POST | `/api/countersign` | 提交会签；`route` = `direct` / `A` / `B`，可带 `idempotency_key`、`seat_on_duty`、`witness_ids`、`submitted_at` |

## 八、设计说明与边界

- 时间语义全部显式化：验收期版本、申报修订、更正送达都带时间戳，判定时刻取
  “已签发/已送达且不晚于决策时刻”的最新版本，因此“按时送达”“正式延期”“先到更正”
  都可被确定性复现，不依赖系统时钟。
- 封签/签名为教学演示级 HMAC；领域规则与通道编排不依赖具体密码学实现，替换为真实
  仲裁签名/证书即可上线。
- 当前为内存存储（`CountersignService.cases` + `PaymentLedger`），进程内幂等；
  持久化只需把 `CaseFile`/台账落到数据库，`rules.py` 纯函数与 `routes.py` 编排无需改动。
- 所有金额单位为“份”；数量计算只计 `qualified_qty`（不合格实收不计入）。
