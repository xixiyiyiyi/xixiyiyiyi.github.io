"use strict";

const DATA = window.WAYBILL;
const $ = (selector) => document.querySelector(selector);
const STATUS = {CREATE:"新增", UPDATE:"增量更新", NO_CHANGE:"保持原值", PENDING_REVIEW:"待复核"};
const FEATURED = {inbox:"费用更正", drift:"金额差异", scan:"扫描件", credit:"贷项通知", duplicate:"重复收单", vendor:"识别误报"};
const FIELDS = {
  charge_item:"费用",amount:"金额",currency:"币种",payment_term:"付款方式",quantity:"数量",unit_price:"单价",line_no:"行号",
  change:"变更指令",document_type:"单据类型",reference_no:"单据号",document_date:"账单日期",issuer:"签发方",recipient:"接收方",
  payer:"付款方",payee:"收款方",bl_no:"提单号",booking_no:"订舱号",container_no:"箱号",credit_reference:"原单据号",
  subtotal:"小计",tax:"税额",total:"合计"
};
const REASONS = {
  UNAUTHORIZED_FIELD_DRIFT:"材料里的新值缺少可定位的更正指令。",
  NO_VERIFIED_CHARGE_ROWS:"原文中找不到可支持入账的费用行。",
  DOCUMENT_TOTAL_MISMATCH:"明细合计与原文控制值不一致。",
  OCR_VENDOR_ONLY_EVIDENCE:"仅有供应商的结构化推断，缺少原文证据。",
  OCR_LOW_CONFIDENCE:"OCR 置信度低于复核阈值。",
  OCR_WITHOUT_NUMERIC_CONTROL:"OCR 金额缺少独立交叉校验。",
  OCR_DERIVED_WITHOUT_RAW:"接口未提供可回指的 OCR 原文。",
  CONFLICTING_BATCH_EVIDENCE:"同一费用在本批内有互相冲突的证据。",
  MIXED_OR_UNKNOWN_CURRENCY_CONTROLS:"合计与行币种未能一一对应。",
  ENTITY_NOT_A_PARTY:"当前记账主体不在交易双方中。",
  REPEATED_FEE_IN_DOCUMENT:"同一单据内费用重复，无法用行号区分。",
  INVALID_OR_AMBIGUOUS_CURRENCY:"币种未通过 ISO 4217 或符号有歧义。",
  CREDIT_REQUIRES_ORIGINAL_CHECK:"缺少匹配的原始账单或可用贷项额度。",
  CREDIT_BALANCE_EXCEEDED:"本批贷项与历史贷项合计将超过原始金额。",
  CHANGE_WITHOUT_UNIQUE_MATCH:"更正指令没有可唯一定位的旧账。",
  CURRENCY_MINOR_UNIT_VIOLATION:"金额超出该币种允许的小数精度。"
};
const safe = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => (
  {"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[char]
));
const state = {caseId:"inbox", row:0, source:0, field:null};
const current = () => DATA.cases.find((item) => item.id === state.caseId);
const selectedRecord = () => current().records[state.row];
const fileName = (name) => name.split("!").at(-1);
const badge = (action) => `<span class="status ${safe(action)}">${safe(STATUS[action])}</span>`;
const fieldName = (key) => FIELDS[key.split(".").at(-1)] || key;
const fieldId = (key) => key.split(".").at(-1);

const MATCH = {
  "reference+charge":"单据号 + 费用",
  "BL+charge+currency":"提单号 + 费用 + 币种",
  "booking+charge+currency":"订舱号 + 费用 + 币种",
  "container+parties+date+amount":"箱号 + 双方 + 日期 + 金额"
};

const COLS = {
  charge_item:["charge","fee","charge item","description","description of charges","费用","费用名称"],
  amount:["amount","line amount","extended value","debit(+)","credit(-)","金额"],
  payment_term:["term","payment term","freight term","p/c","付款方式"],
  currency:["currency","ccy","币种"],
  line_no:["line","line no","line id","行号"],
  quantity:["quantity","qty","数量"],
  unit_price:["unit price","unit rate","rate","单价"]
};

const money = (amount, currency) => {
  if (amount === null || amount === undefined) return "—";
  return Number(amount).toLocaleString("en-US", {
    minimumFractionDigits:currency === "JPY" ? 0 : 2, maximumFractionDigits:6
  });
};

function quote(text, value) {
  const at = value ? text.indexOf(value) : -1;
  if (at < 0) return safe(text);
  return safe(text.slice(0, at)) + "<mark>" + safe(value) + "</mark>" + safe(text.slice(at + value.length));
}

function evidenceFor(record) {
  const evidence = record.audit_trail.evidence;
  const patch = record.audit_trail.patch[0];
  const patchedField = patch ? `line.${patch.path.split("/").at(-1)}` : null;
  const field = [state.field, patchedField, "line.amount", "line.change", "line.charge_item", Object.keys(evidence)[0]]
    .find((key) => key && Object.hasOwn(evidence, key));
  return {field, claim:evidence[field]};
}

function showMainSource() {
  const name = selectedRecord().audit_trail.source;
  const index = current().sources.findIndex((source) => source.name === name);
  state.source = Math.max(0, index);
}

function asWindow(blocks, id, limit) {
  if (blocks.length <= limit) return blocks;
  const where = blocks.findIndex((block) => block.id === id);
  const start = Math.min(Math.max(0, where - Math.floor(limit / 2)), blocks.length - limit);
  return blocks.slice(start, start + limit);
}

function blockLine(block, claim, fallback) {
  const selected = claim?.block_id === block.id;
  const explicitLine = block.location.match(/(?:line|row) (\d+)/i)?.[1];
  const label = explicitLine ? explicitLine.padStart(2,"0") : String(fallback).padStart(2,"0");
  return `<div class="paper-line${selected ? " active" : ""}"${selected ? ' id="active-line"' : ""}>
    <span class="line-no" aria-hidden="true">${safe(label)}</span>
    <span class="line-text">${quote(block.text, selected ? claim.raw_value : null)}</span>
  </div>`;
}

function mailView(source, claim) {
  const header = (key) => source.blocks.find((block) => block.location === `Header: ${key}`)?.text.split(": ").slice(1).join(": ");
  const body = source.blocks.filter((block) => block.location.startsWith("Body"));
  const envelope = ["From","To"].map((key) => {
    const value = header(key);
    return value ? `<dt>${key}</dt><dd>${safe(value)}</dd>` : "";
  }).join("");
  return `<div class="paper-head"><p class="paper-kind">.EML / 邮件正文</p><h4>${safe(header("Subject") || fileName(source.name))}</h4></div>
    ${envelope ? `<dl class="envelope">${envelope}</dl>` : ""}
    <div class="paper-body">${asWindow(body, claim?.block_id, 6).map((block, i) => blockLine(block, claim, i + 1)).join("")}</div>`;
}

function sheetView(source, field, claim) {
  const chosen = source.blocks.find((block) => block.id === claim?.block_id) || source.blocks[0];
  const sheet = chosen.location.split(" / row")[0];
  const inSheet = source.blocks.filter((block) => block.location.split(" / row")[0] === sheet);
  const header = inSheet.find((block) => block.cells.some((cell) => COLS.charge_item.includes(cell.trim().toLowerCase())));
  const rows = asWindow(inSheet, chosen.id, 6);
  const width = Math.min(8, Math.max(1, ...rows.map((row) => row.cells.length)));
  const labels = COLS[fieldId(field || "")] || [];
  const table = rows.map((row, index) => {
    const rowNo = row.location.match(/row (\d+)/i)?.[1] || index + 1;
    const active = row.id === claim?.block_id;
    const named = header?.cells.findIndex((value) => labels.includes(value.trim().toLowerCase())) ?? -1;
    const match = active ? row.cells.findIndex((value) => value === claim.raw_value) : -1;
    const highlight = named >= 0 && row.cells[named] === claim?.raw_value ? named : match;
    const cells = Array.from({length:width}, (_, column) => {
      const value = row.cells[column] || "";
      return `<td>${quote(value, active && highlight === column ? claim.raw_value : null)}</td>`;
    }).join("");
    return `<tr${active ? ' class="active" id="active-line"' : ""}><td class="gutter">${safe(rowNo)}</td>${cells}</tr>`;
  }).join("");
  const letters = Array.from({length:width}, (_, i) => `<th scope="col">${String.fromCharCode(65+i)}</th>`).join("");
  return `<div class="paper-head"><p class="paper-kind">${safe(source.kind.toUpperCase())} / 工作表</p><h4>${safe(sheet.replace(/^Sheet /i,""))}</h4></div>
    <div class="sheet-view" tabindex="0" aria-label="工作表原始单元格"><table class="sheet">
      <thead><tr><th scope="col" class="gutter">行</th>${letters}</tr></thead><tbody>${table}</tbody>
    </table></div>`;
}

function transcriptView(source, claim) {
  const textLayer = source.blocks.filter((block) => block.origin === "pdf-text");
  const derived = source.blocks.filter((block) => block.origin === "ocr-derived");
  if (!claim && textLayer.length && derived.length) {
    const section = (title, blocks) => `<section class="source-excerpt"><h5>${safe(title)}${blocks.length > 6 ? " · 节选" : ""}</h5>
      <div class="paper-body">${blocks.slice(0,6).map((block, i) => blockLine(block, null, i+1)).join("")}</div></section>`;
    const original = current().id === "vendor" ? `<a class="original-pdf" href="https://www.w3.org/WAI/ER/tests/xhtml/testfiles/resources/pdf/dummy.pdf">查看 W3C 原始 PDF ↗</a>` : "";
    return `<div class="paper-head"><p class="paper-kind">PDF / 识别对照</p><h4>${safe(fileName(source.name))}</h4></div>
      ${section("PDF 正文", textLayer)}${section("识别接口返回的字段", derived)}${original}`;
  }
  const picked = source.blocks.find((block) => block.id === claim?.block_id);
  const blocks = picked ? source.blocks.filter((block) => block.origin === picked.origin) : source.blocks;
  const origin = picked?.origin || (blocks.some((block) => block.origin === "pdf-text") ? "pdf-text" : blocks[0]?.origin);
  const realm = {"pdf-text":"PDF 文本层", ocr:"OCR 原文", "ocr-derived":"识别接口派生字段", native:"文档正文"}[origin] || "来源文件";
  const shown = origin === "pdf-text" ? blocks.filter((block) => block.origin === origin) : blocks;
  const body = asWindow(shown, claim?.block_id, 6);
  return `<div class="paper-head"><p class="paper-kind">${safe(source.kind.toUpperCase())} / ${safe(realm)}</p><h4>${safe(fileName(source.name))}</h4></div>
    ${body.length ? `<div class="paper-body">${body.map((block, i) => blockLine(block, claim, i+1)).join("")}</div>`
      : '<p class="paper-empty">这份材料没有可显示的文本块。</p>'}`;
}

function renderDocument() {
  const scenario = current(), record = selectedRecord();
  const source = scenario.sources[state.source];
  if (!source) {
    $("#document-view").innerHTML = '<div class="paper"><p class="paper-empty">没有可定位的来源文件。</p></div>';
    return;
  }
  $("#source-switcher").innerHTML = scenario.sources.map((entry, index) =>
    `<button class="source-file" data-source="${index}" aria-pressed="${index === state.source}" title="${safe(entry.name)}">
      <small>${safe(entry.kind)}</small><span>${safe(fileName(entry.name))}</span></button>`
  ).join("");
  const rail = $("#source-switcher");
  const activeFile = rail.querySelector('[aria-pressed="true"]');
  if (activeFile) {
    const overflow = activeFile.offsetLeft + activeFile.offsetWidth - rail.clientWidth;
    if (overflow > 0) rail.scrollLeft = overflow + 4;
  }
  const evidence = source.name === record.audit_trail.source ? evidenceFor(record) : {};
  const {field, claim} = evidence;
  const paper = source.kind === "eml" ? mailView(source, claim) :
    ["xls","xlsx"].includes(source.kind) && source.blocks.length ? sheetView(source, field, claim) : transcriptView(source, claim);
  const locator = claim?.location || (source.name === record.audit_trail.source ? "材料预览" : "来源链路");
  const path = source.name.split("!").join(" › ");
  $("#document-view").innerHTML = `<div class="paper">
      ${paper}
      <div class="paper-foot"><span>${safe(path)}</span><span class="source-line">${safe(locator)}</span></div>
    </div>`;
}

function figures(before, after, labels, code = false) {
  const style = code ? " code" : "";
  return `<div class="figures">
    ${before !== null ? `<div class="figure before${style}"><strong>${safe(before)}</strong><small>${safe(labels[0])}</small></div>
      <span class="figure-arrow" aria-hidden="true">→</span>` : ""}
    <div class="figure after${style}"><strong>${safe(after)}</strong><small>${safe(labels[1])}</small></div>
  </div>`;
}

function renderDecision() {
  const record = selectedRecord(), audit = record.audit_trail;
  const charge = record.charge_details, fin = record.financial_attributes;
  const patch = audit.patch[0];
  const changed = patch?.path.endsWith("/amount") || /\/(quantity|unit_price)$/.test(patch?.path || "");
  const {claim} = evidenceFor(record);
  let amount, subtitle, lower;
  if (patch) {
    const label = fieldName(patch.path.replaceAll("/","."));
    const inCurrency = /\/(amount|unit_price)$/.test(patch.path) ? charge.currency : null;
    const previous = changed ? money(patch.before, inCurrency) : patch.before ?? "—";
    const next = changed ? money(patch.after, inCurrency) : patch.after ?? "—";
    amount = figures(previous, next, ["账本旧值","提案新值"], !changed);
    subtitle = [charge.charge_item, label, inCurrency].filter(Boolean).join(" / ");
    const inherited = [
      !patch.path.endsWith("/currency") && charge.currency,
      !patch.path.endsWith("/payment_term") && charge.payment_term,
      fin.posting_type === "AP" ? "应付 AP" : fin.posting_type === "AR" ? "应收 AR" : null
    ].filter(Boolean);
    lower = `<p class="decision-path"><span>变更路径</span><code>${safe(patch.path)}</code>
      ${inherited.length ? `<span class="inherited">沿用 ${safe(inherited.join(" · "))}</span>` : ""}</p>`;
  } else {
    const isPending = record.operation === "PENDING_REVIEW";
    const displayed = charge.amount == null ? "—" : money(charge.amount, charge.currency);
    const label = isPending ? "待确认值" : record.operation === "NO_CHANGE" ? "账面金额" : "提案金额";
    const ocrRepair = audit.ai_reasoning.some((note) => note.startsWith("OCR_DIGIT_REPAIR:"));
    const observedAmount = audit.evidence["line.amount"]?.raw_value;
    if (isPending && audit.reasons.includes("NO_VERIFIED_CHARGE_ROWS")) {
      amount = '<p class="empty-result">暂缓入账</p>';
    } else if (ocrRepair && observedAmount) {
      amount = figures(observedAmount, displayed, ["OCR 原读", "校验后"]);
    } else {
      amount = figures(null, displayed, ["", label]);
    }
    subtitle = [charge.charge_item || "待核对材料", charge.currency].filter(Boolean).join(" / ");
    const facts = [
      fin.posting_type === "AP" ? "应付 AP" : fin.posting_type === "AR" ? "应收 AR" : null,
      fin.balance_effect === "DECREASE" ? "冲减余额" : null, charge.payment_term
    ].filter(Boolean).join(" · ");
    lower = facts ? `<p class="decision-path"><span>财务属性</span>${safe(facts)}</p>` : "";
  }
  const notes = audit.ai_reasoning.filter((note) => /OCR_DIGIT_REPAIR|DUPLICATE_SUPPRESSED|CREDIT_LINKED|TOTAL_RECONCILED/.test(note));
  if (state.caseId === "inbox-conflict" && audit.reasons.includes("CONFLICTING_BATCH_EVIDENCE")) {
    subtitle = "操作费 / 两封更正邮件 / " + charge.currency;
    amount = '<div class="competing">' + current().records.map((item, index) => {
      if (item.audit_trail.matched_id !== audit.matched_id || !item.audit_trail.reasons.includes("CONFLICTING_BATCH_EVIDENCE")) return "";
      const label = item.audit_trail.source === "rate-confirmation.eml" ? "第二封邮件" : "第一封邮件";
      return `<button type="button" data-compare-row="${index}" aria-pressed="${index === state.row}">
        <small>${label}</small><b>${safe(money(item.charge_details.amount,charge.currency))}</b></button>`;
    }).join("") + '</div>';
  }
  const sentence = notes.find((note) => /OCR_DIGIT_REPAIR|DUPLICATE_SUPPRESSED|CREDIT_LINKED/.test(note))
    || notes[0] || (audit.match_tier ? `匹配依据 · ${MATCH[audit.match_tier] || audit.match_tier}` : "");
  const detail = sentence.replace("OCR_DIGIT_REPAIR: ", "OCR 校验 · ")
    .replace("; independently reconciled", "，与控制金额一致")
    .replace("DUPLICATE_SUPPRESSED: ", "已找到等价账单 · ")
    .replace("CREDIT_LINKED_TO_ORIGINAL: ", "冲减原账单 · ")
    .replace("DOCUMENT_TOTAL_RECONCILED", "明细与单据合计一致");
  const risk = [...new Set(audit.reasons.map((reason) => REASONS[reason.split(":")[0]] || reason))];
  const sourceLink = claim ? `<button class="locate" id="locate-origin">
    <span>定位原文</span><code>${safe(claim.location)}</code><span aria-hidden="true">↖</span></button>` : "";
  $("#decision-view").innerHTML = `<div class="decision-main">
    <div class="decision-cap"><h3>账单决策</h3>${badge(record.operation)}</div>
    <p class="amount-caption">${safe(subtitle)}</p>${amount}
    ${risk.length ? `<ul class="risk-list">${risk.map((reason) => `<li>${safe(reason)}</li>`).join("")}</ul>` : detail ? `<p class="figure-detail">${safe(detail)}</p>` : ""}
    ${lower}${sourceLink}
  </div>`;
}

function renderFields() {
  const record = selectedRecord(), {field:selected} = evidenceFor(record);
  const keepOpen = $("#field-view details")?.open;
  const evidence = record.audit_trail.evidence;
  const fields = Object.keys(evidence);
  const primary = [...new Set(["line.amount", "line.change", "line.charge_item", "line.payment_term", "header.reference_no", ...fields])]
    .filter((key) => Object.hasOwn(evidence,key)).slice(0,3);
  const secondary = fields.filter((key) => !primary.includes(key));
  const control = (key, showValue) => `<button class="field" data-field="${safe(key)}"
    aria-label="${safe(fieldName(key))}" aria-pressed="${selected === key}">
    <span>${safe(fieldName(key))}</span>${showValue ? `<b>${safe(evidence[key].raw_value)}</b>` : ""}</button>`;
  $("#field-view").innerHTML = fields.length ? `<div class="field-zone">
    <div class="field-head"><h4>字段证据</h4><span>${fields.length} 项</span></div>
    <div class="primary-fields">${primary.map((key) => control(key,true)).join("")}</div>
    ${secondary.length ? `<details${keepOpen ? " open" : ""}>
      <summary>查看其余字段</summary>
      <div class="fields">${secondary.map((key) => control(key,false)).join("")}</div>
    </details>` : ""}
  </div>` : "";
}

function updateRegister() {
  const scenario = current();
  $("#case-count").textContent = `${scenario.records.length} 条`;
  $("#proposal-list").innerHTML = scenario.records.map((record, index) => {
    const charge = record.charge_details, audit = record.audit_trail;
    const patch = audit.patch.find((entry) => entry.path.endsWith("/amount"));
    const amount = patch ? `${money(patch.before,charge.currency)} → ${money(patch.after,charge.currency)}`
      : money(charge.amount,charge.currency);
    const meta = [record.document_info.reference_no, fileName(audit.source)].filter(Boolean).join(" / ");
    return `<button class="proposal" data-row="${index}" aria-pressed="${state.row === index}">
      <span class="line-label"><b>${safe(charge.charge_item || "待核对材料")}</b><small>${safe(meta)}</small></span>
      ${badge(record.operation)}<span class="row-amount">${safe(charge.currency ? `${charge.currency} ${amount}` : amount)}</span>
    </button>`;
  }).join("");
}

function selectRecord(index) {
  state.row = index;
  state.field = null;
  showMainSource();
  document.querySelectorAll("[data-row]").forEach((row) => row.setAttribute("aria-pressed", String(Number(row.dataset.row) === index)));
  renderDocument();
  renderDecision();
  renderFields();
}

function chooseCase(id, updateAddress = true) {
  state.caseId = id;
  state.row = 0;
  $("#case-title").textContent = current().title;
  $("#case-description").textContent = id === "vendor"
    ? "2026 年 11 月 29 日，OCR 接口给 W3C 的占位文档填了收货方。下方用同样的正文和精简响应重放这次误报。"
    : current().story;
  $("#case-select").value = id;
  if (updateAddress && (location.protocol === "https:" || location.protocol === "http:")) {
    const url = new URL(location.href);
    url.searchParams.set("case", id);
    history.replaceState(null, "", url);
  }
  document.querySelectorAll("#featured button").forEach((button) => {
    button.setAttribute("aria-pressed", String(button.dataset.case === (id === "inbox-conflict" ? "inbox" : id)));
  });
  const snapshot = current().snapshot;
  $("#mail-trial").hidden = !snapshot;
  if (snapshot) {
    const combined = id === "inbox-conflict";
    $("#toggle-mail").textContent = combined ? "移除第二封更正邮件" : "加入第二封更正邮件";
    $("#toggle-mail").dataset.combined = String(combined);
    $("#trial-balance").innerHTML = `模拟账本 · 操作费 <strong>${safe(snapshot.currency)} ${safe(money(snapshot.after,snapshot.currency))}</strong>`;
  }
  updateRegister();
  const focusRow = id === "inbox-conflict" ? current().records.findIndex((row) => row.audit_trail.source === "rate-confirmation.eml") : 0;
  selectRecord(Math.max(0,focusRow));
}

if (DATA) {
  if (location.hostname === "xixiyiyiyi.github.io" && location.pathname.startsWith("/waybill-ledger/")) {
    for (const link of document.querySelectorAll("[data-doc]")) {
      link.href = `https://github.com/xixiyiyiyi/xixiyiyiyi.github.io/blob/main/waybill-ledger/${link.dataset.doc}`;
    }
  }
  $("#metric-suite").textContent = `${DATA.summary.cases_passed}/${DATA.summary.cases} 个合成场景通过`;
  $("#featured").innerHTML = Object.entries(FEATURED).map(([id,label]) =>
    `<button data-case="${safe(id)}" aria-pressed="false">${safe(label)}</button>`
  ).join("");
  $("#case-select").innerHTML = `<optgroup label="全部 ${DATA.cases.length} 个样例">${DATA.cases.map((scenario) =>
    `<option value="${safe(scenario.id)}">${safe(scenario.title)}${scenario.id === "inbox-conflict" ? "（两封邮件）" : ""}</option>`
  ).join("")}</optgroup>`;

  $("#featured").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-case]");
    if (button) chooseCase(button.dataset.case);
  });
  $("#case-select").addEventListener("change", (event) => chooseCase(event.target.value));
  $("#toggle-mail").addEventListener("click", () => chooseCase(state.caseId === "inbox" ? "inbox-conflict" : "inbox"));
  $("#source-switcher").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-source]");
    if (!button) return;
    state.source = Number(button.dataset.source);
    renderDocument();
    document.querySelector(`[data-source="${state.source}"]`)?.focus({preventScroll:true});
  });
  $("#proposal-list").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-row]");
    if (!button) return;
    selectRecord(Number(button.dataset.row));
    if (window.matchMedia("(max-width: 620px)").matches) {
      $("#decision-view").scrollIntoView({block:"start",behavior:"auto"});
    }
  });
  $("#decision-view").addEventListener("click", (event) => {
    const compared = event.target.closest("[data-compare-row]");
    if (compared) {
      selectRecord(Number(compared.dataset.compareRow));
      document.querySelector(`[data-compare-row="${state.row}"]`)?.focus({preventScroll:true});
      return;
    }
    if (!event.target.closest("#locate-origin")) return;
    showMainSource();
    renderDocument();
    const line = $("#active-line");
    if (line) {
      line.tabIndex = -1;
      line.focus({preventScroll:true});
      line.scrollIntoView({block:"nearest",behavior:"auto"});
    }
  });
  $("#field-view").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-field]");
    if (!button) return;
    state.field = button.dataset.field;
    showMainSource();
    renderDocument();
    renderDecision();
    renderFields();
    document.querySelector(`[data-field="${CSS.escape(state.field)}"]`)?.focus({preventScroll:true});
  });
  $("#open-json").addEventListener("click", () => {
    $("#json-code").textContent = JSON.stringify(selectedRecord(), null, 2);
    $("#json-dialog").showModal();
  });
  $("#download").addEventListener("click", () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(current().records, null, 2) + "\n"], {type:"application/json"}));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `waybill-${state.caseId}.json`;
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  const requested = new URLSearchParams(location.search).get("case");
  chooseCase(DATA.cases.some((item) => item.id === requested) ? requested : state.caseId, false);
} else {
  $("#case-title").textContent = "缺少本地回放数据";
  $("#case-description").textContent = "按运行说明重新生成 demo/data.js。";
  $("#download").disabled = true;
  $("#open-json").disabled = true;
}
