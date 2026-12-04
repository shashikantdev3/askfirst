"""Build PDFs of the synthetic policies from the Markdown source.

Every page carries "Synthetic demo policy" in the header and footer.

    uv run --extra docs python policies/build_pdfs.py
"""

from __future__ import annotations

import re
import sys
from datetime import UTC, datetime
from pathlib import Path

from fpdf import FPDF

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.policy.corpus import _front_matter  # noqa: E402

SRC = ROOT / "policies"
OUT = SRC / "pdf"
MARK = "Synthetic demo policy - Larkspur Components is a fictional company"


class PolicyPDF(FPDF):
    def __init__(self, title: str, version: str, effective: str):
        super().__init__(format="A4")
        self.policy_title, self.version, self.effective = title, version, effective
        self.set_auto_page_break(auto=True, margin=20)
        self.set_title(f"{title} (synthetic)")
        self.set_author("Larkspur Components (fictional)")
        self.set_creation_date(datetime(2026, 12, 1, tzinfo=UTC))  # reproducible output

    def header(self):
        self.set_font("Helvetica", "B", 8)
        self.set_text_color(170, 30, 30)
        self.cell(0, 6, MARK.upper(), align="C", new_x="LMARGIN", new_y="NEXT")
        self.set_text_color(0, 0, 0)
        self.ln(2)

    def footer(self):
        self.set_y(-14)
        self.set_font("Helvetica", "", 8)
        self.set_text_color(110, 110, 110)
        self.cell(
            0,
            6,
            f"{self.policy_title} v{self.version}, effective {self.effective}. {MARK}. "
            f"Page {self.page_no()}/{{nb}}",
            align="C",
        )


def build(path: Path) -> Path:
    meta, body = _front_matter(path.read_text(encoding="utf-8"))
    pdf = PolicyPDF(meta["title"], meta.get("version", ""), meta.get("effective", ""))
    pdf.alias_nb_pages()
    pdf.add_page()
    for line in body.strip().splitlines():
        line = line.strip()
        if not line:
            pdf.ln(2)
        elif line.startswith("# "):
            pdf.set_font("Helvetica", "B", 16)
            pdf.multi_cell(0, 8, line[2:], new_x="LMARGIN", new_y="NEXT")
            pdf.set_font("Helvetica", "", 9)
            pdf.multi_cell(
                0,
                5,
                f"Version {meta.get('version')}, effective {meta.get('effective')}. "
                f"Owner: {meta.get('owner')}.",
                new_x="LMARGIN",
                new_y="NEXT",
            )
        elif line.startswith("## "):
            pdf.ln(2)
            pdf.set_font("Helvetica", "B", 12)
            pdf.multi_cell(0, 7, line[3:], new_x="LMARGIN", new_y="NEXT")
        else:
            pdf.set_font("Helvetica", "", 10.5)
            text = re.sub(r"\*\*(.+?)\*\*", r"**\1**", line)
            pdf.multi_cell(0, 5.5, text, markdown=True, new_x="LMARGIN", new_y="NEXT")
    OUT.mkdir(exist_ok=True)
    target = OUT / (path.stem + ".pdf")
    pdf.output(str(target))
    return target


if __name__ == "__main__":
    for md in sorted(SRC.glob("*.md")):
        print(build(md).relative_to(ROOT))
