"""Write the general expense report as PDF or CSV. Standard library only.

Labels are in Spanish because the user reads the report.
"""
import csv
import textwrap
from pathlib import Path

# A4 landscape, in points
PAGE_WIDTH, PAGE_HEIGHT, MARGIN = 842, 595, 36
FONT_SIZE, LINE_HEIGHT = 9, 12
# Courier is monospaced, so widths in characters are exact: 142 fit in a line
COLUMNS = [("Fecha", 10), ("Nombre", 30), ("Descripción", 46), ("Medio de pago", 30), ("Total", 18)]
MAX_CELL_LINES = 6
LINES_PER_PAGE = (PAGE_HEIGHT - 2 * MARGIN) // LINE_HEIGHT


def safe_cell(value):
    """Stop spreadsheets from running receipt text as a formula."""
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def payment_label(row) -> str:
    if row["method_name"]:
        return row["method_name"] + (f" ****{row['method_last4']}" if row["method_last4"] else "")
    return row["payment_method"] or ""


def money(value: float, currency: str) -> str:
    """Colombian style: 1.234.567,89 COP."""
    text = f"{value:,.2f}".translate(str.maketrans(",.", ".,"))
    return f"{text} {currency}"


def totals_by_currency(rows) -> dict:
    totals = {}
    for row in rows:
        totals[row["currency"]] = totals.get(row["currency"], 0) + row["total"]
    return totals


def write_csv(rows, path: Path) -> None:
    # "x" never overwrites an existing file
    with path.open("x", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["fecha", "nombre", "descripcion", "medio_de_pago", "total", "moneda"])
        for row in rows:
            writer.writerow([safe_cell(v) for v in (
                row["purchase_date"], row["merchant"], row["description"], payment_label(row),
                row["total"], row["currency"])])


def table_lines(cells: list[str]) -> list[str]:
    """Wrap each cell to its column; return the lines of one table row."""
    wrapped = []
    for text, (title, width) in zip(cells, COLUMNS):
        lines = textwrap.wrap(text or "-", width, max_lines=MAX_CELL_LINES, placeholder="...") or ["-"]
        wrapped.append([line.rjust(width) if title == "Total" else line.ljust(width)
                        for line in lines])
    height = max(len(lines) for lines in wrapped)
    for lines, (_, width) in zip(wrapped, COLUMNS):
        lines.extend([" " * width] * (height - len(lines)))
    return ["  ".join(parts).rstrip() for parts in zip(*wrapped)]


def paginate(rows, title: str) -> list[list[tuple[bool, str]]]:
    """Split the report into pages of (bold, text) lines. A row is never cut in two."""
    header = [(True, title), (False, ""),
              (True, "  ".join(name.ljust(w) if name != "Total" else name.rjust(w)
                               for name, w in COLUMNS)),
              (False, "-" * (sum(w for _, w in COLUMNS) + 2 * (len(COLUMNS) - 1)))]
    blocks = [table_lines([row["purchase_date"], row["merchant"], row["description"],
                           payment_label(row), money(row["total"], row["currency"])])
              for row in rows]
    blocks.append(["", f"Gastos: {len(rows)}"] + [
        f"Total {currency}: {money(total, currency)}"
        for currency, total in totals_by_currency(rows).items()])
    pages = [list(header)]
    for block in blocks:
        if len(pages[-1]) + len(block) > LINES_PER_PAGE - 2:  # room for the page number
            pages.append(list(header))
        pages[-1].extend((False, line) for line in block)
    return pages


def pdf_string(text: str) -> bytes:
    # Characters outside the font's encoding, such as emoji, become "?"
    data = text.encode("cp1252", "replace")
    return data.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def page_stream(lines, number: int, total: int) -> bytes:
    y = PAGE_HEIGHT - MARGIN
    commands = []
    for bold, text in [*lines, (False, ""), (False, f"Página {number} de {total}")]:
        commands.append(b"BT /F%d %d Tf %d %d Td (%s) Tj ET" % (
            2 if bold else 1, FONT_SIZE, MARGIN, y, pdf_string(text)))
        y -= LINE_HEIGHT
    return b"\n".join(commands)


def write_pdf(rows, path: Path, title: str) -> None:
    pages = paginate(rows, title)
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding >>"
    # Objects 1 to 4 are fixed; each page then takes two: the page and its content
    kids = b" ".join(b"%d 0 R" % (5 + 2 * i) for i in range(len(pages)))
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>",
               b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, len(pages)),
               font % b"Courier", font % b"Courier-Bold"]
    for index, lines in enumerate(pages):
        stream = page_stream(lines, index + 1, len(pages))
        objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Resources << /Font"
                       b" << /F1 3 0 R /F2 4 0 R >> >> /Contents %d 0 R >>"
                       % (PAGE_WIDTH, PAGE_HEIGHT, 6 + 2 * index))
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))

    output = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(output))
        output += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    start = len(output)
    output += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    output += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    output += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1, start)
    with path.open("xb") as file:
        file.write(output)
