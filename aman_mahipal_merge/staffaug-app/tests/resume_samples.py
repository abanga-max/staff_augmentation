"""Synthetic sample resumes (fictional people) in several formats, for tests."""

A = """PRIYA SHARMA
Senior Software Engineer | Bengaluru, India
priya.sharma.dev@example.com | +91 98450 12345 | linkedin.com/in/priya-sharma-demo | github.com/priyademo

PROFESSIONAL SUMMARY
Backend engineer with 6+ years of experience building payment platforms using Python, Django and AWS.

WORK EXPERIENCE
Senior Software Engineer at Fintrix Technologies Pvt Ltd
Jan 2021 - Present
- Built microservices on AWS with Django REST Framework and PostgreSQL
Software Engineer | CodeNest Solutions | Jul 2018 - Dec 2020
- Developed Flask APIs, Docker, Kubernetes

EDUCATION
B.Tech in Computer Science, VIT University, 2018

TECHNICAL SKILLS
Languages: Python, Java, SQL
Frameworks: Django, Flask, FastAPI
Cloud & Tools: AWS, Docker, Kubernetes, Jenkins, Kafka

Notice Period: 30 days
Current CTC: 24 LPA
Expected CTC: 32 LPA
"""

B = """Curriculum Vitae
Name: Rahul Menon
Email: rahul.menon.demo@example.com
Mobile: 9876543210
Location: Pune

Career Objective
To work as a Workday HCM consultant in a growing organisation.

Experience
Workday Consultant
Infosys Limited, Pune (Aug 2022 – Till Date)
Associate Consultant
Wipro Technologies (06/2020 - 07/2022)

Educational Qualification
MBA (HR), Symbiosis, 2020
B.Com, Pune University, 2018

Key Skills
Workday HCM, Workday Recruiting, Business Process Configuration, EIB, Reporting

Personal Details
Notice: Immediate joiner
"""


def make_docx(path, text, header_name):
    import docx
    d = docx.Document()
    d.sections[0].header.paragraphs[0].text = header_name  # name only in the page header
    for line in text.splitlines():
        d.add_paragraph(line)
    d.save(path)


def make_pdf(path, text):
    # Tiny valid PDF with a text layer (Helvetica), no extra libraries needed.
    lines = text.splitlines()
    content = ["BT", "/F1 10 Tf", "40 800 Td", "12 TL"]
    for line in lines:
        safe = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)").encode("latin-1", "replace").decode("latin-1")
        content.append(f"({safe}) Tj T*")
    content.append("ET")
    stream = "\n".join(content).encode("latin-1")
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    pdf, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(pdf)
    pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    pdf += b"".join(b"%010d 00000 n \n" % off for off in offsets)
    pdf += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, xref)
    open(path, "wb").write(pdf)


def make_rtf(path, text):
    body = text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", "\\par\n")
    open(path, "w", encoding="utf-8").write("{\\rtf1\\ansi\\deff0 {\\fonttbl {\\f0 Arial;}}\\f0 " + body + "}")




def build_all(out):
    import os
    os.makedirs(out, exist_ok=True)
    make_pdf(os.path.join(out, "priya_sharma.pdf"), A)
    make_docx(os.path.join(out, "rahul_menon.docx"), B.replace("Name: Rahul Menon\n", ""), "Rahul Menon")
    make_rtf(os.path.join(out, "priya_sharma.rtf"), A)
    with open(os.path.join(out, "rahul_menon.txt"), "w", encoding="utf-8") as f:
        f.write(B)
    return out
