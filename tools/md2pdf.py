"""Markdown（含 mermaid 圖）轉 PDF：用 Chrome 無頭模式列印。需要網路載入 marked 與 mermaid。

用法：python3 tools/md2pdf.py 進度報告_2026-11-24.md [輸出.pdf]
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

TEMPLATE = """<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<style>
@page { size: A4; margin: 16mm 15mm; }
body { font-family: "PingFang TC", "Noto Sans TC", sans-serif; font-size: 10.5pt; line-height: 1.6; color: #222; }
h1 { font-size: 19pt; border-bottom: 2px solid #333; padding-bottom: 4px; }
h2 { font-size: 14pt; border-bottom: 1px solid #bbb; padding-bottom: 2px; margin-top: 1.4em; break-after: avoid; }
h3 { font-size: 12pt; break-after: avoid; }
table { border-collapse: collapse; width: 100%; margin: .6em 0; font-size: 9.5pt; }
th, td { border: 1px solid #bbb; padding: 4px 6px; vertical-align: top; text-align: left; }
th { background: #f0f0f0; }
tr { break-inside: avoid; }
code { font-family: Menlo, monospace; font-size: 8.8pt; background: #f4f4f4; padding: 0 3px; border-radius: 3px; }
pre { background: #f4f4f4; padding: 8px; overflow-wrap: anywhere; white-space: pre-wrap; }
pre code { background: none; padding: 0; }
.mermaid { text-align: center; break-inside: avoid; margin: .8em 0; }
hr { border: 0; border-top: 1px solid #ddd; margin: 1.2em 0; }
p, li { orphans: 2; widows: 2; }
</style></head><body><div id="doc"></div>
<script src="https://cdn.jsdelivr.net/npm/marked@12.0.2/marked.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/mermaid@10.9.1/dist/mermaid.min.js"></script>
<script>
const md = __MD__;
const r = new marked.Renderer();
const code = r.code.bind(r);
r.code = (src, lang, esc) => lang === "mermaid" ? `<div class="mermaid">${src}</div>` : code(src, lang, esc);
document.getElementById("doc").innerHTML = marked.parse(md, { renderer: r });
mermaid.initialize({ startOnLoad: false, theme: "neutral", fontFamily: "PingFang TC" });
mermaid.run();
</script></body></html>"""


def main() -> None:
    src = Path(sys.argv[1]).resolve()
    out = Path(sys.argv[2]).resolve() if len(sys.argv) > 2 else src.with_suffix(".pdf")
    html = TEMPLATE.replace("__MD__", json.dumps(src.read_text(encoding="utf-8")))
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "doc.html"
        page.write_text(html, encoding="utf-8")
        subprocess.run([CHROME, "--headless", "--disable-gpu", "--no-pdf-header-footer",
                        "--virtual-time-budget=20000", f"--print-to-pdf={out}", page.as_uri()],
                       check=True, capture_output=True)
    print(out)


if __name__ == "__main__":
    main()
