from email.message import EmailMessage
from email.policy import SMTP
from pathlib import Path
import shutil

from docx import Document
from openpyxl import Workbook
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A5
from reportlab.pdfgen import canvas
import xlwt

from waybill_ledger.types import json_text

ENTITY = "North Quay Logistics"
VENDOR = "Tidewater Agency"
CLIENT = "Orchard Imports"
COLUMNS = ("Line", "Charge", "Amount", "Currency", "Payment Term")
CAPTIONS = ("Document Type", "Reference No", "Document Date", "Issuer", "Recipient")


def billing(reference, *, kind="Invoice", issuer=VENDOR, recipient=ENTITY, rows=None, extras=(), totals=()):
    return [
        *zip(CAPTIONS, (kind, reference, "2026-11-12", issuer, recipient), strict=True),
        *extras, COLUMNS,
        *(rows or [("1", "H/D Fee", "40.00", "USD", "PP")]),
        *totals,
    ]


def lines(items):
    return [
        " | ".join(map(str, row)) if len(row) > 2 else f"{row[0]}: {row[1]}"
        for row in items
    ]


def mail(path, content, attachments=(), *, html=None, subject=None):
    msg = EmailMessage(policy=SMTP)
    msg["Subject"] = subject or f"Freight documents / {path.stem}"
    msg["From"] = "Operations <ops@example.test>"
    msg["To"] = "Finance <finance@example.test>"
    msg["Date"] = "Thu, 12 Nov 2026 09:00:00 +0000"
    msg["Message-ID"] = f"<{path.stem}@example.test>"
    if html is not None:
        msg.set_content(html, subtype="html")
    else:
        msg.set_content(content)
    for part in attachments:
        if part.suffix == ".eml":
            from email.parser import BytesParser
            msg.add_attachment(BytesParser(policy=SMTP).parsebytes(part.read_bytes()), filename=part.name)
        else:
            msg.add_attachment(part.read_bytes(), maintype="application", subtype="octet-stream", filename=part.name)
    path.write_bytes(msg.as_bytes())
    return path


def spreadsheet(path, rows):
    if path.suffix == ".xls":
        book = xlwt.Workbook()
        sheet = book.add_sheet("Freight detail")
        for ri, row in enumerate(rows):
            for ci, value in enumerate(row):
                sheet.write(ri, ci, value)
        book.save(str(path))
    else:
        book = Workbook()
        sheet = book.active
        sheet.title = "Freight detail"
        for row in rows:
            sheet.append(row)
        book.save(path)
    return path


def word(path, rows):
    document = Document()
    pending = []
    for row in rows + [()]:
        if len(row) > 2:
            pending.append(row)
            continue
        if pending:
            table = document.add_table(rows=0, cols=len(pending[0]))
            for values in pending:
                cells = table.add_row().cells
                for cell, value in zip(cells, values, strict=True):
                    cell.text = str(value)
            pending.clear()
        if row:
            document.add_paragraph(f"{row[0]}: {row[1]}")
    document.save(path)
    return path


def pdf(path, items, *, scan=False):
    pdf_doc = canvas.Canvas(str(path), pagesize=A5, invariant=True)
    if scan:
        pdf_doc.drawImage(str(items), 28, 85, width=360, height=390, preserveAspectRatio=True)
    else:
        txt = pdf_doc.beginText(36, 530)
        txt.setFont("Courier", 9)
        for line in items:
            txt.textLine(line)
        pdf_doc.drawText(txt)
    pdf_doc.save()
    return path


def image(path, items):
    document = Image.new("RGB", (930, 1000), "#fdfdf9")
    draw = ImageDraw.Draw(document)
    serif = ImageFont.load_default(size=38)
    mono = ImageFont.load_default(size=24)
    draw.text((70, 55), "TIDEWATER AGENCY", font=serif, fill="#0c3c37")
    draw.line((70, 125, 860, 125), fill="#0c3c37", width=3)
    for n, line in enumerate(items):
        draw.text((70, 175 + n * 43), line, font=mono, fill="#142320")
    draw.text((70, 910), "SYNTHETIC ACCEPTANCE FIXTURE", font=mono, fill="#55695d")
    document.save(path)
    return path


def existing():
    return [
        {
            "record_id": "existing-dn-9007",
            "document_info": {"document_type": "Debit Note", "reference_no": "DN-9007",
                              "document_date": "2026-11-12", "bl_no": "BL-NA-701", "booking_no": "BK-9301",
                              "container_no": "NWQU1234567"},
            "transaction_party": {"issuer": VENDOR, "recipient": ENTITY},
            "charge_details": {"charge_item": "Handling Charge", "raw_charge_item": "Handling Fee",
                               "amount": 35, "currency": "USD", "payment_term": "PP", "line_no": "1",
                               "internal_cost_center": "OCEAN-OPS"},
            "financial_attributes": {"accounting_entity": ENTITY, "posting_type": "AP"},
            "erp_metadata": {"version": 8, "sample": True},
        },
        {
            "record_id": "existing-ar-440",
            "document_info": {"document_type": "Invoice", "reference_no": "AR-440", "document_date": "2026-11-12"},
            "transaction_party": {"issuer": ENTITY, "recipient": CLIENT},
            "charge_details": {"charge_item": "Documentation Fee", "amount": 30, "currency": "USD", "payment_term": "CC"},
            "financial_attributes": {"accounting_entity": ENTITY, "posting_type": "AR"},
        },
    ]


def packet(root):
    root.mkdir(parents=True, exist_ok=True)
    book = spreadsheet(root / "terminal-charges.xlsx", billing("INV-T18", rows=[
        ("1", "THC", "120.00", "USD", "CC"), ("2", "Doc Fee", "25.00", "USD", "CC"),
    ], totals=[("Subtotal", "USD 145.00"), ("Tax", "USD 5.00"), ("Total", "USD 150.00")]))
    forwarded = mail(root / "forwarded.eml", "Attached is the terminal invoice.", [book],
                     subject="INV-T18 | Terminal charges")
    correction = mail(root / "freight-inbox.eml",
                      "Reference No: DN-9007\nPlease change the amount for H/D Fee to 40.00 USD.\nI have also forwarded the terminal invoice.",
                      [forwarded], subject="DN-9007 | Handling charge correction")
    (root / "existing.json").write_text(json_text(existing(), pretty=True) + "\n", encoding="utf-8")
    return correction


def ocr_pages(items, confidence=.98):
    return {"success": True, "data": {"pages": [{"page": 1, "confidence": confidence, "text": "\n".join(lines(items))}]}}


def cases(root):
    root.mkdir(parents=True, exist_ok=True)
    quickstart = Path(__file__).parent / "quickstart"
    packet_path = root / "freight-inbox.eml"
    followup = root / "rate-confirmation.eml"
    for sample in (packet_path, followup):
        shutil.copyfile(quickstart / sample.name, sample)
    shutil.copyfile(quickstart / "existing.json", root / "existing.json")
    drift = word(root / "unmarked-revision.docx", billing("DN-9007", kind="Debit Note", rows=[
        ("1", "Handling Fee", "80.00", "USD", "PP"),
    ]))
    duplicate_rows = billing("INV-REPLAY", totals=[("Total", "USD 40.00")])
    first = spreadsheet(root / "first-copy.xls", duplicate_rows)
    replay = spreadsheet(root / "second-copy.xlsx", duplicate_rows)
    good_scan = billing("DN-SCAN-40", kind="Debit Note", totals=[("Subtotal", "USD 40.00"),
                                                               ("Tax", "USD 4.00"), ("Total", "USD 44.00")])
    misread = [tuple("4O.00" if item == "40.00" else item for item in row) for row in good_scan]
    photo = image(root / "handling-scan.png", lines(good_scan))
    image(root / "handling-photo.jpg", lines(good_scan))
    image(root / "handling-multipage.tiff", lines(good_scan))
    uncertain = pdf(root / "unverified-scan.pdf", photo, scan=True)
    dummy = pdf(root / "dummy-document.pdf", ["Dummy PDF file"])
    credit = word(root / "linked-credit.docx", billing(
        "CN-441", kind="Credit Note", issuer=ENTITY, recipient=CLIENT,
        rows=[("1", "Doc Fee", "-16.00", "USD", "CC")],
        extras=[("Credits Invoice", "AR-440")], totals=[("Total", "USD -16.00")],
    ))
    wrong_total = spreadsheet(root / "imbalanced.xlsx", billing("INV-BAD-TOTAL", rows=[
        ("1", "Trucking Fee", "50.00", "USD", "CC"), ("2", "Storage Fee", "25.00", "USD", "PP"),
    ], totals=[("Total", "USD 95.00")]))
    mixed = spreadsheet(root / "mixed-currency.xls", billing("INV-FX", rows=[
        ("1", "THC", "40.00", "USD", "CC"), ("2", "Doc Fee", "25.00", "EUR", "PP"),
    ], totals=[("Total", "65.00")]))
    booking = mail(root / "booking-only.eml", "Booking No: BK-9301\nPlease change the payment term for Handling Fee to CC USD.")
    versions = [mail(root / f"{name}.eml", f"Reference No: DN-9007\nCorrection: Handling Fee | amount | {amount} | USD")
                for name, amount in [("first-amendment", "40.00"), ("second-amendment", "70.00")]]
    low_ocr = image(root / "low-confidence.tiff", lines(good_scan))
    context = mail(root / "entity-outside.eml", "\n".join(lines(billing("INV-THIRD", recipient=CLIENT))))
    html_mail = mail(root / "formatted-mail.eml", "", html=(
        "<!doctype html><html><head><script>ignore();</script></head><body>"
        "<p>Document Type: Invoice</p><p>Reference No: INV-HTML</p>"
        f"<p>Issuer: {ENTITY}</p><p>Recipient: {CLIENT}</p>"
        "<table><tr><th>Charge</th><th>Amount</th><th>Currency</th></tr>"
        "<tr><td>Storage Fee</td><td>25.00</td><td>USD</td></tr></table><p>Total: USD 25.00</p></body></html>"
    ))
    jpeg = root / "handling-photo.jpg"
    pdf_text = pdf(root / "native-ledger.pdf", lines(billing("INV-PDF", totals=[("Total", "USD 40.00")])))
    repeated = spreadsheet(root / "unscoped-repeated-line.xlsx", billing("INV-REPEAT", rows=[
        ("", "H/D Fee", "40.00", "USD", "PP"), ("", "Handling Fee", "40.00", "USD", "PP"),
    ], totals=[("Total", "USD 80.00")]))
    format_error = mail(root / "unrecognized-currency.eml", "\n".join(lines(
        billing("INV-FAKE", rows=[("1", "Doc Fee", "40.00", "XYZ", "CC")])
    )))
    open_credit = word(root / "orphan-credit.docx", billing("CN-ORPHAN", kind="Credit Note", issuer=ENTITY,
                       recipient=CLIENT, rows=[("1", "Doc Fee", "-8.00", "USD", "CC")]))
    double_credit = word(root / "second-credit.docx", billing("CN-442", kind="Credit Note", issuer=ENTITY,
                         recipient=CLIENT, rows=[("1", "Doc Fee", "-20.00", "USD", "CC")],
                         extras=[("Credits Invoice", "AR-440")]))
    incomplete = mail(root / "missing-target.eml", "Reference No: DN-NOT-FOUND\nCorrection: H/D Fee | amount | 42.00 | USD")
    precision = mail(root / "yen-fraction.eml", "\n".join(lines(
        billing("INV-JPY", rows=[("1", "Doc Fee", "40.25", "JPY", "PP")])
    )))
    repeat_original = mail(root / "original-replay.eml", "\n".join(lines(billing(
        "DN-9007", kind="Debit Note", rows=[("1", "H/D Fee", "35.00", "USD", "PP")],
    ))))
    bill_lading = mail(root / "bill-of-lading-amendment.eml", "B/L No: BL-NA-701\nCorrection: H/D Fee | amount | 40.00 | USD")
    container = mail(root / "container-match.eml", "\n".join(lines(billing(
        "", kind="Debit Note", rows=[("1", "Handling Fee", "35.00", "USD", "PP")],
        extras=[("Container No", "NWQU1234567")],
    ))))

    vendor = {"success": True, "data": {"list": [{"fileType": "PAI-COLOADER-NOTICE",
              "consignee": "CONSIGNEE", "chargeList": [], "page_index": [0, 1]}]}}
    ocr = {
        photo.name: ocr_pages(misread),
        jpeg.name: ocr_pages(good_scan),
        low_ocr.name: ocr_pages(good_scan, .55),
        uncertain.name: ocr_pages(billing("INV-UNCONTROLLED")),
        dummy.name: vendor,
        pdf_text.name: vendor,
    }
    layout_rows = [
        ("D/C No.", "DN-LAYOUT"),
        ("D/C Date", "10-24-2026"),
        ("Document Type", "Debit Note"),
        ("Issuer", VENDOR),
        ("Recipient", ENTITY),
        ("Currency", "USD"),
        ("DESCRIPTION", "UNIT", "RATE", "QTY", "P/C", "DEBIT(+)", "CREDIT(-)"),
        ("Handling Charge", "-", "61.00", "1.00", "C", "61.00", ""),
        ("Detention Free Time Extension", "-", "390.00", "1.00", "C", "390.00", ""),
        ("Handling Charge", "-", "31.00", "1.00", "C", "31.00", ""),
        ("Total Amount", "USD 482.00"),
    ]
    debit_credit = spreadsheet(root / "carrier-layout.xlsx", layout_rows)
    # Expected outcomes are the authored acceptance labels, independent of program output.
    cases = [
        ("inbox", "DN-9007 操作费更正", "递归邮件", "邮件要求将操作费改为 40 美元，账本原值是 35 美元。",
         [packet_path], ["UPDATE", "CREATE", "CREATE"], None),
        ("inbox-conflict", "DN-9007 操作费更正", "两封邮件", "同一笔操作费，第一封邮件写 40 美元，另一封写 70 美元。两封都没有说明哪封作废。",
         [packet_path, followup], ["PENDING_REVIEW", "CREATE", "CREATE", "PENDING_REVIEW"], "CONFLICTING_BATCH_EVIDENCE"),
        ("drift", "DN-9007 金额差异", "变更权限", "Word 写了 80 美元，账本是 35 美元。文件里没有更正指令。",
         [drift], ["PENDING_REVIEW"], "UNAUTHORIZED_FIELD_DRIFT:charge_details.amount"),
        ("duplicate", "INV-REPLAY 重复收单", "重复传输", "XLS 和 XLSX 是同一张发票的两个副本。",
         [first, replay], ["CREATE", "NO_CHANGE"], None),
        ("scan", "DN-SCAN-40 扫描金额校验", "OCR 校验", "扫描识别把金额读成 4O.00，小计和总额均支持 40.00 美元。",
         [photo], ["CREATE"], None),
        ("credit", "CN-441 贷项冲减", "AR / AP", "贷项关联 AR-440，冲减应收 16 美元。",
         [credit], ["CREATE"], None),
        ("vendor", "测试 PDF 识别误报", "OCR 误报", "接口返回了单据类型和收货方，原文只有占位文字。",
         [dummy], ["PENDING_REVIEW"], "NO_VERIFIED_CHARGE_ROWS"),
        ("totals", "INV-BAD-TOTAL 合计差异", "算术校验", "两笔明细合计 75 美元，文件写的是 95 美元。",
         [wrong_total], ["PENDING_REVIEW", "PENDING_REVIEW"], "DOCUMENT_TOTAL_MISMATCH"),
        ("booking", "BK-9301 付款条款更正", "分层匹配", "按订舱号、费目和币种找到旧账，付款条款由预付改为到付。",
         [booking], ["UPDATE"], None),
        ("bl", "BL-NA-701 操作费更正", "分层匹配", "邮件未写单据号，可用提单号、费目和币种定位旧账。",
         [bill_lading], ["UPDATE"], None),
        ("container", "NWQU1234567 费用重传", "分层匹配", "按箱号、交易双方、日期和金额找到已有费用。",
         [container], ["NO_CHANGE"], None),
        ("conflict", "DN-9007 更正指令冲突", "批次冲突", "两封邮件都要求更改操作费，一封写 40 美元，另一封写 70 美元。",
         versions, ["PENDING_REVIEW", "PENDING_REVIEW"], "CONFLICTING_BATCH_EVIDENCE"),
        ("mixed", "INV-FX 多币种合计", "币种分桶", "文档混有美元和欧元，合计一栏未标币种。",
         [mixed], ["PENDING_REVIEW", "PENDING_REVIEW"], "MIXED_OR_UNKNOWN_CURRENCY_CONTROLS"),
        ("low", "扫描件置信度不足", "OCR 校验", "明细与合计相符，整页识别置信度过低。",
         [low_ocr], ["PENDING_REVIEW"], "OCR_LOW_CONFIDENCE"),
        ("unverified", "扫描件缺少对账依据", "OCR 校验", "原文缺少小计、合计或数量与单价。",
         [uncertain], ["PENDING_REVIEW"], "OCR_WITHOUT_NUMERIC_CONTROL"),
        ("entity", "INV-THIRD 记账主体不符", "记账主体", "账单交易双方均非 North Quay Logistics。",
         [context], ["PENDING_REVIEW"], "ENTITY_NOT_A_PARTY"),
        ("html", "INV-HTML 邮件正文费用表", "邮件兼容", "费用表位于 HTML 正文中。",
         [html_mail], ["CREATE"], None),
        ("jpeg", "JPG 扫描件费用识别", "图片兼容", "按单据小计和总额核对扫描结果。",
         [jpeg], ["CREATE"], None),
        ("pdf", "INV-PDF 文本层复核", "PDF 兼容", "OCR 接口未返回原文，费用从 PDF 文本层核对。",
         [pdf_text], ["CREATE"], None),
        ("repeat", "INV-REPEAT 同名费用", "费用去重", "两条操作费名称和金额相同，均未注明行号。",
         [repeated], ["PENDING_REVIEW", "PENDING_REVIEW"], "REPEATED_FEE_IN_DOCUMENT"),
        ("currency", "INV-FAKE 币种无效", "币种校验", "账单所填的 XYZ 未收录于现行币种表。",
         [format_error], ["PENDING_REVIEW"], "INVALID_OR_AMBIGUOUS_CURRENCY"),
        ("orphan", "CN-ORPHAN 未关联原账", "AR / AP", "贷项通知没有原单据号。",
         [open_credit], ["PENDING_REVIEW"], "CREDIT_REQUIRES_ORIGINAL_CHECK"),
        ("double-credit", "AR-440 贷项超额", "贷项限额", "原应收为 30 美元，本批两张贷项合计 36 美元。",
         [credit, double_credit], ["PENDING_REVIEW", "PENDING_REVIEW"], "CREDIT_BALANCE_EXCEEDED"),
        ("missing", "DN-NOT-FOUND 未匹配旧账", "变更权限", "更正邮件所指的费用未在账本中找到。",
         [incomplete], ["PENDING_REVIEW"], "CHANGE_WITHOUT_UNIQUE_MATCH"),
        ("precision", "INV-JPY 金额精度不符", "金额精度", "账单金额为 40.25 日元，包含日元不支持的小数位。",
         [precision], ["PENDING_REVIEW"], "CURRENCY_MINOR_UNIT_VIOLATION"),
        ("identical", "DN-9007 原单重传", "幂等", "重传单据的操作费仍为 35 美元。",
         [repeat_original], ["NO_CHANGE"], None),
        ("carrier-layout", "DN-LAYOUT 借项明细复核", "实务版式", "单据含两条无行号的操作费，分别为 61 和 31 美元。",
         [debit_credit], ["PENDING_REVIEW", "CREATE", "PENDING_REVIEW"], "REPEATED_FEE_IN_DOCUMENT"),
    ]
    return cases, ocr
