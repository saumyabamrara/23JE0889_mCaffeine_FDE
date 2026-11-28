import io
import re
from datetime import datetime
from decimal import Decimal

import pdfplumber
from pdfminer.pdfexceptions import PDFException

AMOUNT = r"(?:₹|INR\s+|Rs\.?\s*)?\s*[0-9][0-9,]*(?:\.[0-9]{1,2})?"
NUMBER = r"^\s*(?:P\.?\s*O\.?\s*(?:Number|No\.?|#)|(?:Purchase\s+)?Order\s+No\.?)\s*[:#]?\s*([A-Z0-9][A-Z0-9/_-]{1,99})(?=\s|$)"
DATE = r"\b(?:P\.?\s*O\.?\s*Date|Order\s+Date)\s*[:#]?\s*(\d{1,2}[-/.]\d{1,2}[-/.]\d{4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})"
VENDOR = r"^\s*(?:Vendor|Supplier)(?:\s+Name)?\s*:\s*(.+?)(?=\s+(?:Delivery|Payment)\s*:|$)"
TOTAL = rf"^\s*(?:P\.?\s*O\.?\s+Total|Grand\s+Total)\s*[:=]?\s*({AMOUNT})\s*$"
TABLE = re.compile(r"^\s*(?:Sr\.?\s+)?SKU\s+Description\s+(?:Qty|Quantity)\b", re.I)
ROW = re.compile(rf"^(?P<sku>[A-Z0-9][A-Z0-9._/-]*)\s+(?P<description>.+?)\s+"
                 rf"(?P<quantity>[0-9][0-9,]*(?:\.[0-9]{{1,3}})?)\s+"
                 rf"(?P<unit_price>{AMOUNT})\s+(?P<line_total>{AMOUNT})\s*$", re.I)


def money(value):
    return re.sub(r"^(?:₹|INR|Rs\.?)\s*", "", value.strip(), flags=re.I).replace(",", "")


def parse_date(value):
    for layout in ("%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(value, layout).date().isoformat()
        except ValueError:
            continue
    return ""


def extract(content):
    try:
        with pdfplumber.open(io.BytesIO(content)) as pdf:
            if len(pdf.pages) > 30:
                return None, []
            lines = [line.strip() for page in pdf.pages for line in (page.extract_text() or "").splitlines()]
    except (PDFException, OSError, ValueError, TypeError, IndexError):
        return None, []
    joined = "\n".join(lines)
    matches = [re.search(pattern, joined, re.I | re.M) for pattern in (NUMBER, DATE, VENDOR, TOTAL)]
    if not all(matches):
        return None, []
    number, day, vendor, total = (match[1].strip() for match in matches)
    day = parse_date(day)
    if not day or not any(c.isalpha() for c in vendor) or len(vendor) > 200:
        return None, []
    total = money(total)
    if Decimal(total) >= Decimal("10000000000000"):
        return None, []

    rows = []
    in_table = False
    for line in filter(None, lines):
        if TABLE.match(line):
            in_table = True
        elif re.match(TOTAL, line, re.I):
            in_table = False
        elif in_table:
            match = ROW.match(line)
            if match:
                row = match.groupdict()
                for field in ("quantity", "unit_price", "line_total"):
                    row[field] = money(row[field])
                rows.append(row)
            elif rows and not re.search(r"\s[₹]|\sINR\s|\sRs\.\s", line, re.I):
                rows[-1]["description"] += " " + line
            else:
                return (number.upper(), day, vendor, total), []
    return (number.upper(), day, vendor, total), rows if len(rows) <= 100 else []
