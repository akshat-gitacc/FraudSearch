from pypdf import PdfWriter

writer = PdfWriter()

writer.append("data/raw_papers/test_fixtures/digital_page.pdf")
writer.append("data/raw_papers/test_fixtures/scanned.pdf")

output = "data/raw_papers/test_fixtures/mixed.pdf"

with open(output, "wb") as f:
    writer.write(f)

print(f"Created {output}")