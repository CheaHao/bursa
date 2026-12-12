from io import BytesIO

from reportlab.pdfgen import canvas


def financial_pdf(page_count=2, *, rotated=False, image_page=False, cropped=False):
    output = BytesIO()
    pdf = canvas.Canvas(output, pagesize=(612, 792), pageCompression=0)
    for index in range(page_count):
        if rotated and index == page_count-1:
            # ReportLab swaps the MediaBox for /Rotate 90. Keep all drawn
            # portrait-content coordinates inside the resulting MediaBox.
            pdf.setPageSize((792, 612))
            pdf.setPageRotation(90)
        pdf.setFont("Helvetica-Bold", 16)
        pdf.drawString(50, 735, f"28. Other income{' (continued)' if index else ''}")
        pdf.setFont("Helvetica", 11)
        pdf.drawString(50, 710, "Consolidated group accounts. All figures in RM'000.")
        pdf.drawString(50, 690, f"Financial year 2026. Physical page {index+1}.")
        pdf.drawString(50, 670, "Revenue is analysed by operating segment in Note 28.")
        rows = [("Income", "Group 2026", "Group 2025"), ("Rental income", "2,000", "1,500"), ("Interest income", "120", "95"), ("Total other income", "2,120", "1,595")]
        for r, row in enumerate(rows):
            y = 620-r*28
            pdf.line(50, y+18, 560, y+18)
            for x in (50, 250, 400, 560):
                pdf.line(x, y+18, x, y-10)
            for col, value in enumerate(row):
                pdf.drawString((60, 260, 410)[col], y, value)
        pdf.line(50, 526, 560, 526)
        pdf.drawString(50, 480, "Source note: rental received from cinema and other tenants.")
        pdf.showPage()
    if image_page:
        from PIL import Image, ImageDraw
        from reportlab.lib.utils import ImageReader
        pdf.setPageRotation(0)
        pdf.setPageSize((612, 792))
        image = Image.new("RGB", (500, 200), "white")
        ImageDraw.Draw(image).text((20, 20), "Scanned income breakdown: RM 500", fill="black")
        pdf.drawImage(ImageReader(image), 50, 400, width=500, height=200)
        pdf.showPage()
    pdf.save()
    if cropped:
        from pypdfium2 import PdfDocument
        document = PdfDocument(output.getvalue())
        page = document[0]
        page.set_cropbox(30,30,580,760)
        cropped_output = BytesIO()
        document.save(cropped_output)
        page.close()
        document.close()
        return cropped_output.getvalue()
    return output.getvalue()
