"""办公文档渲染（deep2-office）：借成熟库，不自研渲染。

- Word：python-docx（MIT，github.com/python-openxml/python-docx）
- PDF：reportlab（BSD，reportlab.com），中文用系统 Noto Sans CJK，
  缺字体时回退内置 CID 字体 STSong-Light
- PPT：python-pptx（MIT，github.com/scanny/python-pptx）
"""
from __future__ import annotations

import io
import os

_CJK_TTC = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
_CJK_TTC_BOLD = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"


def _register_cjk() -> str:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    if "OfficeCJK" in pdfmetrics.getRegisteredFontNames():
        return "OfficeCJK"
    if os.path.exists(_CJK_TTC):
        try:
            pdfmetrics.registerFont(TTFont("OfficeCJK", _CJK_TTC, subfontIndex=0))
            if os.path.exists(_CJK_TTC_BOLD):
                pdfmetrics.registerFont(TTFont("OfficeCJK-Bold", _CJK_TTC_BOLD, subfontIndex=0))
                pdfmetrics.registerFontFamily("OfficeCJK", normal="OfficeCJK",
                                              bold="OfficeCJK-Bold")
            return "OfficeCJK"
        except Exception:
            pass  # TTC 为 PostScript 轮廓时 reportlab 不支持，回退 CID 字体
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    return "STSong-Light"


def render_docx(report: dict) -> bytes:
    from docx import Document
    from docx.shared import Pt
    doc = Document()
    doc.add_heading(report["title"], level=0)
    meta = doc.add_paragraph()
    run = meta.add_run(f"生成时间：{report['generated_at']}｜数据窗口："
                       f"{report['window']['date_from']} ~ {report['window']['date_to']}")
    run.font.size = Pt(9)
    doc.add_paragraph(report["mode_label"])
    doc.add_heading("数据来源", level=1)
    for s in report["sources"]:
        doc.add_paragraph(f"{s['domain']}：{s['source']}"
                          + ("" if s["ok"] else f"（{s.get('error') or '读取失败'}）"),
                          style="List Bullet")
    for sec in report["sections"]:
        doc.add_heading(sec["heading"], level=1)
        for p in sec.get("paragraphs", []):
            for chunk in str(p).split("\n"):
                if chunk.strip():
                    doc.add_paragraph(chunk)
        for b in sec.get("bullets", []):
            doc.add_paragraph(str(b), style="List Bullet")
        table = sec.get("table")
        if table and table.get("rows"):
            t = doc.add_table(rows=1, cols=len(table["headers"]))
            t.style = "Table Grid"
            for i, h in enumerate(table["headers"]):
                t.rows[0].cells[i].text = str(h)
            for row in table["rows"]:
                cells = t.add_row().cells
                for i, v in enumerate(row):
                    cells[i].text = str(v)
    doc.add_paragraph("本报告由 CommercePilot 办公能力包生成，数字以站内数据为准，关键结论请人工复核后使用。")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def render_pdf(report: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (Paragraph, SimpleDocTemplate, Spacer,
                                    Table, TableStyle)
    font = _register_cjk()
    bold = "OfficeCJK-Bold" if font == "OfficeCJK" and os.path.exists(_CJK_TTC_BOLD) else font
    title_st = ParagraphStyle("t", fontName=bold, fontSize=18, leading=24)
    h_st = ParagraphStyle("h", fontName=bold, fontSize=13, leading=18,
                          spaceBefore=10, spaceAfter=4)
    body_st = ParagraphStyle("b", fontName=font, fontSize=10, leading=15)
    small_st = ParagraphStyle("s", fontName=font, fontSize=8.5, leading=12,
                              textColor=colors.HexColor("#555555"))

    def esc(text) -> str:
        return (str(text).replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;"))

    story = [Paragraph(esc(report["title"]), title_st), Spacer(1, 3 * mm),
             Paragraph(f"生成时间：{esc(report['generated_at'])}｜数据窗口："
                       f"{report['window']['date_from']} ~ {report['window']['date_to']}",
                       small_st),
             Paragraph(esc(report["mode_label"]), small_st),
             Paragraph("数据来源", h_st)]
    for s in report["sources"]:
        story.append(Paragraph("• " + esc(f"{s['domain']}：{s['source']}"
                                           + ("" if s["ok"] else f"（{s.get('error') or '读取失败'}）")),
                               body_st))
    for sec in report["sections"]:
        story.append(Paragraph(esc(sec["heading"]), h_st))
        for p in sec.get("paragraphs", []):
            for chunk in str(p).split("\n"):
                if chunk.strip():
                    story.append(Paragraph(esc(chunk), body_st))
        for b in sec.get("bullets", []):
            story.append(Paragraph("• " + esc(b), body_st))
        table = sec.get("table")
        if table and table.get("rows"):
            data = [[Paragraph(esc(h), body_st) for h in table["headers"]]]
            for row in table["rows"]:
                data.append([Paragraph(esc(v), body_st) for v in row])
            t = Table(data, repeatRows=1)
            t.setStyle(TableStyle([
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#BBBBBB")),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EEF2F7")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]))
            story += [Spacer(1, 2 * mm), t]
    story += [Spacer(1, 6 * mm),
              Paragraph("本报告由 CommercePilot 办公能力包生成，数字以站内数据为准，关键结论请人工复核后使用。", small_st)]
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                      topMargin=16 * mm, bottomMargin=16 * mm,
                      title=report["title"]).build(story)
    return buf.getvalue()


def render_pptx(title: str, outline: list) -> bytes:
    from pptx import Presentation
    from pptx.util import Inches, Pt
    from pptx.dml.color import RGBColor
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank = prs.slide_layouts[6]
    accent = RGBColor(0x1F, 0x4E, 0x79)
    for idx, slide in enumerate(outline):
        s = prs.slides.add_slide(blank)
        is_title = idx == 0
        tb = s.shapes.add_textbox(Inches(0.7), Inches(0.5 if not is_title else 2.2),
                                  Inches(11.9), Inches(1.2 if not is_title else 1.6))
        tf = tb.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.text = str(slide.get("title") or "")
        p.font.size = Pt(40 if is_title else 28)
        p.font.bold = True
        p.font.color.rgb = accent
        bullets = [str(b) for b in (slide.get("bullets") or []) if str(b).strip()]
        if bullets:
            bb = s.shapes.add_textbox(Inches(0.7), Inches(4.1 if is_title else 1.9),
                                      Inches(11.9), Inches(2.6 if is_title else 4.8))
            btf = bb.text_frame
            btf.word_wrap = True
            for i, b in enumerate(bullets[:8]):
                para = btf.paragraphs[0] if i == 0 else btf.add_paragraph()
                para.text = b
                para.font.size = Pt(16 if not is_title else 18)
                para.space_after = Pt(6)
        foot = s.shapes.add_textbox(Inches(0.7), Inches(6.9), Inches(11.9), Inches(0.4))
        fp = foot.text_frame.paragraphs[0]
        fp.text = f"CommercePilot 办公能力包 · {title} · 第 {idx + 1} 页（数字以站内数据为准）"
        fp.font.size = Pt(10)
        fp.font.color.rgb = RGBColor(0x77, 0x77, 0x77)
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()
