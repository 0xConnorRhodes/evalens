def make_pdf(pages: list[str]) -> bytes:
    objs = []
    content_ids = []
    n = 3
    page_ids = []
    for _ in pages:
        page_ids.append(n)
        content_ids.append(n + 1)
        n += 2
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    kids_b = b" ".join(f"{p} 0 R".encode() for p in page_ids)
    objs.append(
        b"<< /Type /Pages /Kids [" + kids_b + b"] /Count " + str(len(pages)).encode() + b" >>"
    )
    font_id = n
    for i, text in enumerate(pages):
        objs.append(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792]"
                f" /Contents {content_ids[i]} 0 R"
                f" /Resources << /Font << /F1 {font_id} 0 R >> >> >>"
            ).encode()
        )
        lines = [
            line.replace("\\", "").replace("(", "\\(").replace(")", "\\)")
            for line in text.split("\n")
        ]
        ops = " 0 -18 Td ".join(f"({line}) Tj" for line in lines)
        stream = f"BT /F1 12 Tf 72 720 Td {ops} ET".encode()
        objs.append(
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"
        )
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return bytes(out)
