# Waybill Ledger｜航运账单审单台

**从原始货代单据生成可复核的账单提案。** 打开任意一笔费用即可核对邮件或附件原文，并在同一界面查看增量变更。系统也能把通过校验的提案应用到一份新的账本快照。

[在线复核台](https://xixiyiyiyi.github.io/waybill-ledger/demo/) · [离线页面](demo/index.html) · [Harness 与业务取舍](docs/harness.md) · [回归结果](docs/evaluation.json) · [输出约定](docs/proposals.schema.json)

![决策回放将邮件原文的 40.00 与右侧增量提案并排展示，下方为从转发附件中提取的两条新增费用](docs/review-desk.png)

**接口实测。** W3C 的测试 PDF 整页只有 `Dummy PDF file`。OCR 接口返回成功，还填了单据类型和收货方。对照接口返回的字段和 PDF 正文，可以看到文件里连一项费用都没有。页面用原文和精简响应回放，命令行支持实际调用。[查看误报对照](https://xixiyiyiyi.github.io/waybill-ledger/demo/?case=vendor#review) · [W3C 原文件](https://www.w3.org/WAI/ER/tests/xhtml/testfiles/resources/pdf/dummy.pdf)

## DN-9007 操作费更正

邮件写的是 `Please change the amount for H/D Fee to 40.00 USD.`。系统用单据编号与标准费用名称找到账本中的 35.00 美元，生成一条字段级变更。

| 字段 | 旧账 | 提案 |
| --- | --- | --- |
| `/charge_details/amount` | 35.00 | 40.00 |
| 币种、付款方式、记账方向 | USD、PP、AP | 继承 |
| 成本中心、账本自定义字段 | 来自已有账本 | 继承 |

点「加入第二封更正邮件」。另一封把同一笔操作费写成 70 美元。两封都没有撤回对方的金额，模拟账本保留了原来的 35 美元。点 40 或 70 可以核对各自的邮件原话。转发工作表里的两笔费用属于另一张发票，两次运行都正常生成新增提案。

## 两分钟复现

Python 3.11+。解压后在此目录执行。

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'

python -m waybill_ledger examples/quickstart/freight-inbox.eml \
  --existing examples/quickstart/existing.json \
  --entity 'North Quay Logistics' \
  --output run/proposals.json \
  --audit-out run/evidence.json \
  --ledger-out run/ledger-after.json
```

`proposals.json` 是符合题目结构的 JSON 数组，`evidence.json` 保存邮件头、正文、附件行和源文件指纹，`ledger-after.json` 是模拟应用后的新快照。输出路径需为新文件。快照会复验更新所依据的旧账哈希，差量中的旧值也必须一致。

用同一个旧账本加入第二封邮件，可以复现页面中保留 35 美元的结果。

```bash
python -m waybill_ledger examples/quickstart/freight-inbox.eml examples/quickstart/rate-confirmation.eml \
  --existing examples/quickstart/existing.json --entity 'North Quay Logistics' \
  --output run/conflict-proposals.json --ledger-out run/conflict-ledger.json
```

审单回放可以直接打开 `demo/index.html`，也可以在本目录运行 `python -m http.server 8000`，随后打开 `http://127.0.0.1:8000/demo/`。回放使用已生成的本地数据。首屏并排显示来源文件与对应账单决策。点击费用行切换到对应附件，点击字段回到同一文件的原文位置。部署到 GitHub Pages 时，发布整个目录或至少保留 `demo/` 与对应文档。

## 接入 OCR 与 LangChain

OCR 接口接收服务可访问的 HTTPS 文件地址。为 PDF 或图片准备短期签名下载链接，然后按下表添加参数。EML 附件以完整链路映射，也支持用内容 SHA-256 作键。

```json
{
  "freight-inbox.eml!forwarded.eml!scan.pdf": "https://files.example.test/signed/scan.pdf"
}
```

| 接线点 | 命令和约定 |
| --- | --- |
| OCR | `--ocr-endpoint "$WAYBILL_OCR_ENDPOINT" --ocr-url-map urls.local.json --ocr-host files.example.test` |
| LangChain | 导出 `WAYBILL_MODEL`、`WAYBILL_API_KEY`，兼容供应商可设置 `WAYBILL_BASE_URL`。运行时加 `--mode assist`。 |
| 模型对照 | `--mode model` 对每个非空文档调用模型，适合小批量比较规则与语言模型。 |
| 公司别名 | `--party-aliases names.local.json`，内容为原始名称到规范主体的映射。 |
| 二进制 Word | macOS 使用系统 `textutil`，其他平台可装 LibreOffice。缺少转换器时，旧 DOC 会给出可追踪的复核原因。 |

OCR 适配器发送 `file`、`task=orderChange`、`callBack=""`、`taskType=""`。原始页文字、表格、供应商派生字段分别保留来源标记。若响应只给业务字段，可用同一 PDF 的可提取文本层提供原文证据。扫描件缺原文时，系统保留候选并交给人工。

LangChain 使用结构化候选 schema 输出逐字段引文，模型接收文件内文本且只产生候选，没有改账工具。超过上下文预算时用可验证的规则结果。模型结果可用时，系统按每字段字面值、出处和费用行顺序与独立解析对照。没得到独立绑定的模型候选仍可看、可查，进入复核。

## 账务决策

| 决策 | 规则 |
| --- | --- |
| 费用行与币种 | 每费用一条，费目同时保存原名与标准名。金额按十进制校验，用 JSON 数字输出。币种来自带版本的 ISO 4217 维护机构快照。 |
| 分层查找 | 单据编号与费用 → 提单号与费用及币种 → 订舱号与费用及币种 → 箱号与双方、日期、金额及币种。冲突和重名候选进入复核。 |
| 增量更正 | 费用金额、数量、单价或 PP/CC 必须有明确指令。币种重分类和主数据调整保留给审核。未明确授权的字段沿用旧值。 |
| AR/AP | 从指定记账主体、交易双方和付款角色判断。贷项必须联系原应收或应付，使用 `balance_effect=DECREASE` 表达冲减。 |
| 重复及冲突 | 相同身份和金额语义的重复传输后续返回 `NO_CHANGE`。无行号的同单同名费保留复核，以免吞掉真实明细。 |
| 输出 | `CREATE`、`UPDATE`、`NO_CHANGE`、`PENDING_REVIEW`。审计包含来源哈希、字段证据、匹配层级、旧值及变更依据。 |

## 验证

```bash
ruff check .
pytest -q
python -m examples.bench --check
python -m examples.bench --check --write .
```

规则回归覆盖 **27 个合成场景、40 条结果**。23 条预期复核行都被拦下，其中 22 条含有可解析的金额。这组回归没有调用大模型。真实 OCR 接口和 LangChain 模型的两次独立探测各自记录在 Harness 文档中。

项目中的演示账单、姓名和公司均为合成数据。外部模型和 OCR 仅在显式配置后调用。上线前需要补齐实际样本、来源授权、费用别名以及 ERP 并发控制的验证。

## 演示字体

前端的拉丁字符使用 Instrument Sans 和 IBM Plex Mono。字体随演示加载，授权文本见 [Instrument Sans OFL](demo/fonts/instrument-sans-OFL.txt) 和 [IBM Plex Mono OFL](demo/fonts/ibm-plex-mono-OFL.txt)。

## 代码入口

- [运行、CLI 与工作流](waybill_ledger/run.py) · [文件解析](waybill_ledger/parsers.py) · [OCR 适配](waybill_ledger/ocr.py)
- [LangChain 候选与基准提取](waybill_ledger/extract.py) · [账务与差量](waybill_ledger/ledger.py)
- [基准语料及预期标签](examples/fixtures.py) · [自动化测试](tests/)
