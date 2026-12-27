"""Text of PDF and Word files. The file is untrusted, so it is read in a separate process with limits on time and memory."""
import io
import subprocess
import sys

LIMIT = 500_000


def read(name: str, data: bytes) -> tuple[str, str]:
    """Return (text, problem)."""
    kind = name.lower().rsplit(".", 1)[-1]
    try:
        r = subprocess.run([sys.executable, "-I", __file__, kind], input=data, capture_output=True, timeout=30)
    except subprocess.TimeoutExpired:
        return "", "Reading this file took too long"
    if r.returncode:
        return "", "This file is damaged or protected, so its text cannot be read"
    text = r.stdout.decode("utf-8", "replace").replace("\x00", "")[:LIMIT]
    return (text, "") if text.strip() else ("", "This file has no readable text. A scanned page is only a picture; type its content instead")


def _pdf(data: bytes) -> str:
    from pypdf import PdfReader
    r, out, size = PdfReader(io.BytesIO(data)), [], 0
    if r.is_encrypted and not r.decrypt(""):
        raise ValueError
    for p in r.pages[:300]:
        out.append(p.extract_text() or "")
        size += len(out[-1])
        if size > LIMIT:
            break
    return "\n".join(out)


def _docx(data: bytes) -> str:
    import zipfile

    from defusedxml.ElementTree import fromstring
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        i = z.getinfo("word/document.xml")
        if i.file_size > 50_000_000:
            raise ValueError
        root = fromstring(z.read(i))
    lines = []
    for p in root.iter(f"{w}p"):
        lines.append("".join(t.text or "" if t.tag == f"{w}t" else " " for t in p.iter() if t.tag in (f"{w}t", f"{w}tab", f"{w}br")))
    return "\n".join(lines)


if __name__ == "__main__":
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (1_500_000_000, 1_500_000_000))
    resource.setrlimit(resource.RLIMIT_CPU, (25, 25))
    try:
        sys.stdout.buffer.write({"pdf": _pdf, "docx": _docx}[sys.argv[1]](sys.stdin.buffer.read()).encode("utf-8", "replace"))
    except Exception:
        sys.exit(1)
