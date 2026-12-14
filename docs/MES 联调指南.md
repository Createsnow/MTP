# MES 联调指南

> **相关**：接口契约见 [MES 对接接口文档](MES对接接口文档.md)、[MES 对接说明](MES对接说明.md)　上线准入场景见 [需求文档（PRD）9.2](<SN 防重管控产品需求文档PRD.md>)　上线步骤见 [运维手册第 3 章](运维手册.md#第-3-章-正式环境上线)　[文档导航](README.md)

MES 方还没接入时，用仓库里的三样工具分头验证。**真实 MES 接入后，仍要按 PRD 9.2 和 MES 方一起联调，19 个场景全部通过才能上线**；这里的工具让联调前就把能验证的都验证掉。

| 验证什么 | 工具 | 需要 MES 方吗 |
| --- | --- | --- |
| 本系统按契约推送、取批、回执，异常时的重试、续推、告警、人工处理 | 自动化测试 `uv run pytest`（内置模拟 MES） | 不需要 |
| 在测试环境用页面和接口走一遍真实流程，注入 MES 故障看本系统怎么处理 | **模拟 MES** `devtools/mes_mock.py` | 不需要 |
| MES 方实现的接收推送接口（①）与推送批次的回执（③）是否符合契约 | **契约测试** `devtools/mes_conformance.py`（自带 ③ 接收地址） | 只要 MES 测试环境的接口地址，并把 MES 的回执地址临时指向脚本 |
| MES 方的取批客户端（② → ③）、MES 本侧数据 | 本系统测试环境 + MES 测试环境 | 需要 |

三样工具共用同一份 `process(batch)` 参考实现（`devtools/mes_mock.py` 的 `MesSim`）：自动化测试里的「假 MES」就是它，契约测试先对它跑一遍全部通过，再对 MES 方的实现跑。

---

## 1. 自动化测试

```bash
uv run pytest -q                                  # 全部（集成测试需要 MySQL，见 README）
uv run pytest -q tests/test_delivery.py tests/test_transfers.py tests/test_mes_tools.py
```

测试启动完整应用，连接真实 MySQL、假金蝶和模拟 MES，按组织注入 MES 故障（503、断连、处理后响应丢失、整批退回、不回执、回执或应答的批次号写错、413 等）。用例里模拟 MES 处理完推送来的批次后，由测试用 MES 接口账户逐批调 ③ 回执（`World.push`），与真实 MES 一样回执到了才推下一批。覆盖到哪些 9.2 场景见[第 5 节](#5-prd-92-场景对照表)。

---

## 2. 模拟 MES：本系统单独联调

### 2.1 启动并接入

```bash
# 组织 110 的凭证为 工号:密钥（SN110:key-110）；可重复 --secret 配多个组织
# 处理完推送来的批次后，用组织 110 的 MES 接口账户（「账户」页建，记下密钥）向本系统提交 ③ 回执
uv run python -m devtools.mes_mock serve --port 9001 --secret 110=SN110:key-110 \
  --receipt-base http://127.0.0.1:8000 --receipt-account 110=MES110:<密钥>
# 本系统在别的机器上：--host 0.0.0.0；要 HTTPS：--tls-cert cert.pem --tls-key key.pem
# 要验证 PI 归属校验：--pi 110=000001,000002，交付批次头的 pi 不在其中时整批退回（不给时不校验归属）
```

1. 「生产组织」页，组织 110 的 MES 对接配置：接口地址填 `http://<模拟 MES 所在机器>:9001/mes/110`，认证方式 TOKEN，凭证填 `SN110:key-110`（工号:密钥）。
2. 点 **连接测试**，模拟 MES 的窗口打印 `PING … → 200 OK` 即通过；再开启「对接 MES」。
3. 正常走 生成 → 分配：每次推送在模拟 MES 窗口打印一行（批次号、第几次发送、`200 OK`），随后一行 `③ 回执 … OK → 200`；本系统收到回执才推下一批。「SN 分配」页的推送进度显示「第 i / N 次」，等回执时标「等待回执」；在「SN 查询 → 交付批次」核对本系统一侧（确认方式「MES 回执」）。
4. 不给 `--receipt-base` 时模拟 MES 只应答已收到、不回执（与联调中「MES 没调回执接口」相同）：本系统停在第 1 批等回执，1、5、10、10 分钟各重推一次后停止，页面显示推送中断。

模拟 MES 的数据只在内存里，重启即清空。各组织的 SN 表、批次表、待提交和已提交的 ③ 回执随时可查：`curl http://127.0.0.1:9001/_mock/state`。

### 2.2 注入故障

```bash
# 组织 110 的推送一律返回 503（times = 1 表示只生效一次，之后自动恢复；不填一直生效）
curl -X POST http://127.0.0.1:9001/_mock/fault -H 'Content-Type: application/json' \
  -d '{"org": "110", "mode": "http", "status": 503, "times": 1}'
curl -X DELETE 'http://127.0.0.1:9001/_mock/fault?org=110'     # 清除故障
curl 'http://127.0.0.1:9001/_mock/received?limit=5'             # 最近收到的推送（请求头、首枚号）
curl -X POST http://127.0.0.1:9001/_mock/reset                   # 清空 MES 本侧数据和记录
```

| mode | 模拟 MES 的行为 | 本系统应该 |
| --- | --- | --- |
| `http` | 返回 `status`（默认 503）+ 错误结构，不处理；可带 `code`、`message` | 503 / 429 / 5xx：按 1、5、15 分钟重试，用尽后列入首页「推送中断」；401 / 403 / 404：不重试，配置状态标为异常；413：不重试，可作废后按调小的枚数重新组批 |
| `drop` | 不处理，直接断开连接 | 按断连重试 |
| `drop_after` | **先处理并落库、提交 ③ 回执**，再断开连接 | 按断连重试，收到回执即确认，停止重试 |
| `slow` | 先处理并落库、提交 ③ 回执，延迟 `delay` 秒（默认 70）再应答 | 超过推送超时按超时重试，结果同上 |
| `in_progress` | 返回 409 `BATCH_IN_PROGRESS` | 重试 |
| `reject` | 应答已收到，③ 回执整批退回（`code = NG`，`message` 默认「模拟整批退回」，可改），不登记批次号 | 批次失败、号冻结、推送停止、首页告警（原因取 `message`）；清除故障后「继续推送」原批次成功，或作废后重新组批 |
| `no_receipt` | 正常处理、应答已收到，但不调 ③ | 等回执 1、5、10、10 分钟，每次超时按原批次重推（模拟 MES 不重复处理），共 3 次后停止，首页「推送中断」；清除故障后「继续推送」即成功 |
| `bad_receipt` | 正常处理，但 ③ 回执的 `batchNo` 写错 | 回执被拒（404 `BATCH_NOT_FOUND`），原批次仍等回执，超时按上一行处理 |
| `bad_response` | 不处理，应答已收到但 `batchNo` 写错 | 批次失败（`RESPONSE_MISMATCH`），不重试、不能作废 |

连接测试（`PING`）默认不受故障影响；要连 PING 一起故障，加 `"ping": true`。

测试环境要让重试快一点，可以设 `SN_PUSH_RETRY_INTERVALS_MINUTES=0,0,0`、`SN_PUSH_RECEIPT_WAIT_MINUTES=1,1,1`（见运维手册 2.2.2，正式环境不要改）。

**本侧版本更新**：先预置 MES 本侧「已有」的一枚号，再让本系统推送它。预置的 rev 更大时，MES 跳过该枚、整批仍回执 `OK`（对接说明 3.2 逐枚处理），本系统批次成功、不告警；可在 `/_mock/state` 看到该号仍是预置的 rev。预置同 rev、别的批次时，MES 按同 rev 覆盖（内容相同）。

```bash
curl -X POST http://127.0.0.1:9001/_mock/seed -H 'Content-Type: application/json' \
  -d '{"org": "110", "sn": "HX100000001A", "rev": 5, "lastBatchNo": "PS-OTHER"}'
```

### 2.3 扮演 MES 取批（接口 ②③）

先在「账户」页给组织 110 建 MES 接口账户，记下密钥（之后也可在列表里「查看密钥」）。

```bash
# 取一轮：② 取批 → process → ③ 提交回执，remaining > 0 时继续取，返回 NO_BATCH（没有可给的批次）就停（每次请求带 工号:密钥）
uv run python -m devtools.mes_mock pull --base http://127.0.0.1:8000 --org 110 --emp MES110 --key <密钥>
uv run python -m devtools.mes_mock pull ... --pi 000001 --bill VT2026090001      # 按 PI / 单据 / 两者组合取
uv run python -m devtools.mes_mock pull ... --batch-no PS-110-20261019-000123    # 按批次号取回

# 推送和取批同时开（与真实 MES 一样共用一套本侧数据，每 5 分钟不带范围取一次）
uv run python -m devtools.mes_mock serve --port 9001 --secret 110=SN110:key-110 \
  --pull-base http://127.0.0.1:8000 --pull-org 110 --pull-emp MES110 --pull-key <密钥>
```

每次请求带 `Authorization: Bearer <工号>:<密钥>`，不换令牌；429 按 `Retry-After` 等待，409 `BATCH_VOIDED` 丢弃该批。

要逐个接口手工试（例如构造不符的回执看 422），用 curl 或服务的 `/docs`（`open` 分组）：

```bash
BASE=http://127.0.0.1:8000/api/mes/v1
AUTH="Authorization: Bearer MES110:<密钥>"
curl -s $BASE/batches/next -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"pi":null,"billNo":null,"batchNo":null}' > next.json
# 整批已处理的回执（批次号在请求体）；code 改成 OK / NG 以外的值就能看到 400 INVALID_REQUEST（批次不变），
# 改 batchNo 看到 404 BATCH_NOT_FOUND，改成 NG 即整批退回
jq '{batchNo:.batch.batchNo, code:"OK", message:"已处理", processedAt:"2026-10-26 11:48:20.117"}' next.json > receipt.json
curl -s $BASE/receipts -H "$AUTH" -H 'Content-Type: application/json' --data @receipt.json
curl -s $BASE/sn/delivered -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"pi":"000001","pageSize":1000}'                                # ④
curl -s $BASE/batches/items -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"batchNo":"<batchNo>"}'                                        # ⑤
```

开启「对接 MES」要先通过连接测试，所以只测取批也得先起模拟 MES（或 MES 方的接收接口），做法见 2.4。

### 2.4 MES 对接配置之前：MES 方能做什么

MES 接口账户不要求所绑组织已开启「对接 MES」，可以先建好交给 MES 方开发。账户建好、启用、来源地址在白名单内（未设白名单则不限），②～⑤ 都能调通认证；但该组织还没开启对接、也从没对接过时，没有任何批次和已交付的号：

| 接口 | 返回 |
| --- | --- |
| ② 拉取批次 | `NO_BATCH`「暂无可拉取批次」，`batch` 为 `null`、`remaining` 为 0（未开启对接只给转出批次，从没对接过的组织没有转出批次） |
| ③ 提交回执 | 没有下发过的批次号可回执：批次号不存在时 404 `BATCH_NOT_FOUND`；`code` 不是 `OK` / `NG` 等格式错误 400 `INVALID_REQUEST` |
| ④ 查询已下发 SN | `OK`，`items` 为空 |
| ⑤ 查询批次明细 | 404 `BATCH_NOT_FOUND` |

这一阶段 MES 方可以先完成：

- 认证：每次请求带 `Authorization: Bearer <工号>:<密钥>`；验证密钥错误 401、连续失败锁定 423、白名单拒绝 403、取批过频 429（按 `Retry-After` 等待）；
- 报文：请求体格式、②④⑤ 的 gzip、③ 不支持 gzip，以及 400 / 404 / 409 的处理分支；
- 「取批 → 按批次号去重落库 → 提交回执 → 按 `remaining` 续取」的流程代码（可先用接口文档里的示例报文自测）。

**要拿到真实批次，在测试环境按下面做**（MES 的接收推送接口 ① 还没好也可以）：

1. 本系统测试环境：先在「SN 生成」「SN 分配」给该组织生成并分配一些号。组织未开启对接时，这些号是「已分配」。
2. 起模拟 MES（2.1），在「生产组织」页把该组织的接口地址填成模拟 MES 的地址，**连接测试**通过后开启「对接 MES」。开启时第 1 步的号改为「待推送（未入批）」，**不会自动推送**。
3. MES 方用自己的 MES 接口账户调 ② 取批：系统从这些号建拉取批次（批次号 `PL-` 开头）返回；MES 落库后调 ③ 回执，批次成功，号改为「已推送（拉取）」；再用 ④⑤ 核对。

注意：

- 开启对接**之后**再分配，或在「SN 分配」页点「继续推送」，系统会推送给模拟 MES，号就不会留给 MES 方来取。要让 MES 方取到已推送的批次，可给模拟 MES 注入 `drop` 故障（2.2），让推送重试用尽，批次停在未确认，MES 再来取，拿到的是同一批（PRD 9.2 场景 4）；或不给模拟 MES 配 `--receipt-base`，批次停在等回执，MES 来取同样拿到这一批，用 ③ 回执即确认。
- 等 MES 测试环境的接收接口上线并通过契约测试（第 3 节），再把接口地址改成 MES 测试环境的地址，重新连接测试。
- 正式环境不要接模拟 MES：按运维手册第 3 章，联调全部通过后再开启对接。

---

## 3. 契约测试：验证 MES 方的接收接口

MES 方的接收推送接口（①）在测试环境上线后就能测，不需要本系统。脚本自己造批次，按接口文档的方式发送（默认原始 JSON，加 `--gzip` 时压缩，与「生产组织」页的「gzip 压缩」一致；认证用工号 + 密钥），逐项核对 ① 应答（已收到 `OK`）和随后 MES 提交的 ③ 回执。脚本自带 ③ 接收地址（`--listen`，默认 `0.0.0.0:9100`）：测试期间把 MES 测试环境的「SN 系统地址」临时指向 `http://<运行脚本的机器>:9100`，MES 照常调 `/api/mes/v1/receipts`：

```bash
uv run python -m devtools.mes_conformance --url https://mes-test.example.com/sn/receive --org 110 \
  --pi 000001 --auth TOKEN --secret <工号>:<密钥> --listen 0.0.0.0:9100 --report mes-110-report.md
# 再加 --perf 测 5000 枚一批的处理时间；--receipt-wait 改等回执的秒数（默认 30）
```

脚本只依赖 Python 3.11+ 和 httpx，可以把 `devtools/mes_conformance.py` 单独交给 MES 方自测，失败项和原因写在报告里。

- **只能对 MES 测试环境运行**：会写入一批测试 SN（前缀 `CT` + 本次运行号），其中几枚会被标为「已转走」。每次运行用新的运行号，不会与真实数据或上次运行重复。
- `--pi` 须填 MES 测试环境中该组织**已有的**一张 PI：MES 要校验交付批次头的 `pi` 是本组织的，测试 SN 都挂在这张 PI 下。
- 检查项（共 25 项，TOKEN 方式下其中 1 项跳过）：连接测试（`PING` 应答已收到、不调 ③）与 `orgCode` 校验；凭证错误；首次送达应答已收到、③ 回执 `OK`；同一批再次送达应答已收到、重新提交回执 `OK`；同批次号内容不同报 409；rev 更大覆盖、相同覆盖、更小跳过（整批仍 `OK`）；转出、本地没有时转出并跳过迟到的旧交付、转回；不认识的字段照常处理、四种交付类 `batchType` 都按交付处理、不认识的 `batchType` 整批 `NG`；四种整批退回 `NG`（`orgCode` 不符、批内 SN 重复、缺必填字段，并确认退回后不登记批次号）；无法解析报 400；同一批同时送达两次只处理一次、回执都为 `OK`；5000 枚从送达到回执的时间；批次头 `pi` 不是本组织已有的 PI 整批 `NG`（修正后同一批次号重送能处理）；缺批次头 `pi`、明细 `pi` 与批次头不一致整批 `NG`；`count` 与 `items` 条数不符整批 `NG`（修正后同一批次号重送能处理）；③ 回执没送达（脚本的回执接收地址先返回 503）时 MES 用同一份回执重交。
- 除 C01～C04、C07、C19 只看 ① 应答外，每项都要等到 ③ 回执：MES 只应答已收到、不回执（联调时遇到的情况），或仍在 ① 应答里直接回 `OK` / `NG`（旧约定），这些项全部失败。
- 回执只有整批结果，看不到 MES 的本侧数据，报告末尾列出要在 MES 库或页面上**人工核对**的几项（新增、覆盖、跳过、已转走、清除已转走、退回不落数据）。

契约测试覆盖接口 ① 和推送批次的 ③ 回执。MES 的取批客户端（每次带工号:密钥、`remaining` 续取、`BATCH_VOIDED` 丢弃、回执被拒 422 后修正重交）要让 MES 测试环境连本系统测试环境来验证，见第 4 节。

---

## 4. 联调顺序建议

1. **MES 开发期间**：本系统侧跑通自动化测试；在测试环境用模拟 MES 走通页面流程和第 2.2 节的故障（运维、实施熟悉首页告警和人工处理）。可以先给 MES 方建 MES 接口账户，按 2.4 开发、自测取批与回执。
2. **MES 接收接口上线到测试环境**：跑契约测试，失败项交 MES 方修正，直到全部通过；MES 方书面确认已按接口文档和对接说明实现。
3. **端到端联调**：本系统测试环境的组织配上 MES 测试环境地址，连接测试通过后开启对接（MES 接口账户第 1 步已建的照常用，没建的这时建）。按第 5 节逐项走 PRD 9.2 的 19 个场景，每项在本系统（交付批次、告警、操作痕迹）和 MES 本侧数据两边核对。
4. **出联调报告**（PRD 9.2、Q57）：19 个场景逐项记录结果和依据（批次号、截图），连同契约测试报告存档，全部通过后在正式环境开启对接。

---

## 5. PRD 9.2 场景对照表

「自动化测试」列为本系统一侧已有的用例（`tests/` 下，文件名 :: 用例名）；「契约测试」列为 `mes_conformance` 的检查项；「联调时重点」列为只有接上真实 MES 才能确认的部分。

| # | 场景（PRD 9.2） | 自动化测试 | 契约测试 | 联调时重点 |
| --- | --- | --- | --- | --- |
| 1 | 推送超时后自动重试并续推；期间 MES 取到同一批并回执，系统停止重试；应答已收到但没有回执时按原批次重推，回执迟到照常确认 | `test_delivery::test_retry_then_exhaust_then_resume_with_same_batch`、`test_delivery::test_no_receipt_resends_same_batch_then_exhausts`、`test_delivery::test_late_receipt_after_resend_confirms_and_continues`、`test_mes_tools::test_push_response_lost_but_receipt_confirms`、`test_mes_tools::test_push_response_lost_then_pull_gets_same_receipt` | C06 | MES 落库到回执的时间；重推到达时是否重新回执 |
| 2 | 推送建批、MES 拉取建批并发，同一枚号不进两个批次 | `test_mes_tools::test_push_and_pull_concurrently_never_overlap` | — | MES 按真实频率取批时同时推送 |
| 3 | 推送与拉取同时送达同一批次，MES 只处理一次，两边回执相同 | `test_mes_tools::test_push_response_lost_then_pull_gets_same_receipt` | C06、C20 | MES 的批次号锁在多台服务器上是否生效 |
| 4 | MES 取批后宕机未回执，再取仍是同一批；推送重试用尽的批次取批拿到并回执后推送自动接着推；按 PI、单据、PI + 单据取；无批次时返回空并给出剩余、暂停枚数 | `test_delivery::test_pull_returns_same_unconfirmed_batch_until_receipt`、`test_delivery::test_push_task_resumes_after_exhausted_batch_confirmed_by_pull`、`test_orders::test_reversal_suspends_undelivered_and_resumes`、`test_delivery::test_pull_scope_checks` | — | PI + 单据组合取批（用 `mes_mock pull --pi --bill` 或 MES 客户端）；MES 重启后续取 |
| 5 | MES 整批拒绝（含组织编码不符、本组织没有该 PI）：不登记批次号；取批先返回失败批次、只挡所在 PI，别的 PI 照常拉取；修正后取批或取回补交回执，推送自动接着推；也可续推、作废 | `test_delivery::test_reject_marks_failed_and_resume_after_fix`、`test_delivery::test_rejected_batch_voided_rebatches_and_refuses_voided`、`test_delivery::test_failed_batch_blocks_only_its_pi`、`test_delivery::test_push_task_resumes_after_failed_batch_confirmed_by_pull` | C02、C15～C18 | MES 修好后取批拿到原批次补交回执，之后推送自动接着推 |
| 6 | 转单、转组织后改挂重推、转出推送；转回来源组织后清除「已转走」 | `test_transfers::test_org_transfer_pushes_reassign_to_target_and_transfer_out_to_source`、`test_transfers::test_same_org_bill_transfer_reassigns_pushed` | C08、C11～C13 | MES 本侧挂靠、「已转走」标记、`toOrgCode`；本地没有时转出建档 |
| 7 | 转出后来源 MES 按批次号、按 PI 只读查不到已转出的号；转出批次推送中断时可取回并回执 | `test_transfers::test_org_transfer_pushes_reassign_to_target_and_transfer_out_to_source`、`test_transfers::test_transfer_out_pending_blocks_retransfer` | — | MES 用 ④⑤ 核对 |
| 8 | 转出批次未确认或失败时，这些号不能再转单、转组织 | `test_transfers::test_transfer_out_pending_blocks_retransfer` | — | 只涉及本系统，页面确认提示 |
| 9 | 按批次号取回：未确认、失败的可取回，不建批不改状态；已确认、已作废的被拒绝 | `test_delivery::test_pull_receipt_invalid_rejected_batch_unchanged_then_fixed`、`test_delivery::test_void_returns_items_to_pool_and_rebatches`、`test_delivery::test_rejected_batch_voided_rebatches_and_refuses_voided` | — | MES 收到 409 `BATCH_CONFIRMED` / `BATCH_VOIDED` 后的处理 |
| 10 | 同一 SN 再次推送、拉取后，MES 中只保留一条 | `test_delivery::test_pull_returns_same_unconfirmed_batch_until_receipt` | C06 | MES 库里按 SN 查只有一条 |
| 11 | 单据暂停交付期间推送、拉取都取不到未交付的号，已入批的可续推、可拉取；解除后自动继续推送 | `test_orders::test_reversal_suspends_undelivered_and_resumes`、`test_orders::test_pi_change_freezes_until_confirmed` | — | MES 取批时 `paused` 的显示与处理 |
| 12 | 按 rev 逐枚处理、整批回执：更大或相同覆盖、更小跳过，整批仍 `OK`；应答不是已收到或批次号不符时批次失败 | `test_delivery::test_same_rev_from_other_batch_overwrites_without_alert`、`test_delivery::test_older_rev_skipped_by_mes_without_alert`、`test_delivery::test_response_batch_no_mismatch_fails_batch`、`test_delivery::test_response_not_received_is_invalid` | C05、C08～C10 | MES 本侧 rev 与挂靠 |
| 13 | 连接测试批次：认证、组织编码校验通过即成功，MES 不写数据 | `test_accounts::test_mes_enable_requires_test_and_disable_blocked` | C01～C04 | MES 库里没有 PING 记录 |
| 14 | 应答或回执与批次不符：推送应答不符记失败，取批先返回该批次；③ 回执批次号写错被拒、原批次仍等回执；回执不合法只拒收、批次不变；修正后提交正确回执成功 | `test_delivery::test_response_batch_no_mismatch_fails_batch`、`test_delivery::test_receipt_with_wrong_batch_no_refused_batch_keeps_waiting`、`test_delivery::test_pull_receipt_invalid_rejected_batch_unchanged_then_fixed`、`test_delivery::test_receipt_batch_no_in_body_and_no_gzip` | C05（校验规则相同） | MES 收到 400 后按 `details` 修正重交 |
| 15 | 人工处理：拒收批次作废后重新组批；报文过大作废后按调小的枚数组批；转出批次作废后重建送达；作废批次取回、回执被拒；人工确认后停止重试、等回执中人工确认即推下一批、重试用尽后人工确认自动接着推 | `test_delivery::test_manual_confirm_while_waiting_receipt_continues`、`test_delivery::test_push_task_resumes_after_manual_confirm`、`test_delivery::test_rejected_batch_voided_rebatches_and_refuses_voided`、`test_delivery::test_void_returns_items_to_pool_and_rebatches`、`test_transfers::test_void_transfer_out_rebuilds_and_delivers`、`test_delivery::test_manual_confirm_stops_retry` | — | MES 丢弃作废批次、不用本地缓存处理；书面确认流程 |
| 16 | 交付告警（每日自检问题）核查后填写结论关闭；结论必填，已关闭的不能再处理 | `test_delivery::test_check_alert_closed_with_note` | — | 只涉及本系统 |
| 17 | 同组织改挂待推送的号再转走，来源 MES 收到转出；关闭对接后转走曾推送的号，转出照常送达 | `test_transfers::test_same_org_reassign_then_other_org_still_sends_transfer_out`、`test_transfers::test_transfer_out_after_source_disabled_mes` | — | 关闭对接后 MES 仍保留接收接口 |
| 18 | 跨组织转移后，转入方交付与来源转出不论谁先确认，MES 持有组织都正确；再次转移时转出推给正确的组织 | `test_transfers::test_holder_correct_when_target_confirms_first` | — | 两个组织的 MES 同时在线时的顺序 |
| 19 | 转出批次推送中断后，来源 MES 按转出前的 PI 或单据取批能取到；号已全部转走的 PI 照常可取 | `test_transfers::test_transfer_out_pending_blocks_retransfer` | — | 按单据取转出批次（`mes_mock pull --bill`） |

另有 `test_delivery::test_mes_secret_lock_after_failures`、`test_delivery::test_mes_secret_invalid_after_reset`、`test_query_audit::test_rate_limited_pull_leaves_failure_audit` 覆盖密钥认证失败锁定、重置后旧密钥失效、取批限流，联调时确认 MES 客户端按 `Retry-After` 等待、密钥重置后及时换用新密钥。
