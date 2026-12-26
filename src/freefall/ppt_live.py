"""Real-time PowerPoint COM presentation builder for Windows.

Constructs slides visibly inside Microsoft PowerPoint slide-by-slide so the
user watches the presentation appear live instead of waiting for a hidden
background export, then saves cleanly to `Results/presentation-*.pptx`.
Falls back cleanly to `project25.slides()` if COM is unavailable.
"""
from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path
from typing import Callable

# PowerPoint COM constants (dimensions in points: 1 inch = 72 pt).
PP_LAYOUT_BLANK = 12
PP_SAVE_AS_PPTX = 24
MSO_SHAPE_RECTANGLE = 1
MSO_FALSE = 0
MSO_TRUE = -1
PT = 72.0


def _rgb_ole(hex_str: str) -> int:
    """Convert '#RRGGBB' or 'RRGGBB' to Windows COLORREF (0x00BBGGRR)."""
    h = hex_str.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return r | (g << 8) | (b << 16)


def _bring_to_front(hwnd: int) -> None:
    if not hwnd:
        return
    try:
        import ctypes
        user = ctypes.windll.user32
        if user.IsIconic(hwnd):
            user.ShowWindow(hwnd, 9)  # SW_RESTORE
        user.SetForegroundWindow(hwnd)
        user.BringWindowToTop(hwnd)
    except Exception:
        pass


def _add_rect(slide, x: float, y: float, w: float, h: float, fill_hex: str, border_hex: str | None = None):
    sh = slide.Shapes.AddShape(MSO_SHAPE_RECTANGLE, x * PT, y * PT, w * PT, h * PT)
    sh.Fill.Solid()
    sh.Fill.ForeColor.RGB = _rgb_ole(fill_hex)
    if border_hex:
        sh.Line.Visible = MSO_TRUE
        sh.Line.ForeColor.RGB = _rgb_ole(border_hex)
        sh.Line.Weight = 1.0
    else:
        sh.Line.Visible = MSO_FALSE
    return sh


def _add_textbox(
    slide,
    x: float,
    y: float,
    w: float,
    h: float,
    text: str,
    size_pt: float,
    color_hex: str,
    *,
    bold: bool = False,
):
    sh = slide.Shapes.AddTextbox(1, x * PT, y * PT, w * PT, h * PT)  # msoTextOrientationHorizontal = 1
    tf = sh.TextFrame
    tf.WordWrap = MSO_TRUE
    tf.MarginLeft = 3.0
    tf.MarginRight = 3.0
    tf.MarginTop = 2.0
    tf.MarginBottom = 2.0
    tr = tf.TextRange
    tr.Text = text
    font = tr.Font
    font.Name = "Segoe UI"
    font.Size = size_pt
    font.Bold = MSO_TRUE if bold else MSO_FALSE
    font.Color.RGB = _rgb_ole(color_hex)
    return sh


def _render_com_slide(slide, row: dict, index: int, total: int, image_path: str | None, style_name: str, *, allow_hero: bool = True) -> None:
    from .design39 import THEMES

    navy, green, pale, light = THEMES[style_name]
    layout = row.get("layout")
    if not layout:
        if allow_hero and index == 0:
            layout = "hero"
        elif total > 2 and index == total - 1:
            layout = "closing"
        elif row.get("cards"):
            layout = "cards"
        elif row.get("bullets"):
            layout = "bullets"
        else:
            layout = "plain"

    dark = layout in ("hero", "closing")
    bg = slide.Background
    slide.FollowMasterBackground = MSO_FALSE
    bg.Fill.Solid()
    bg.Fill.ForeColor.RGB = _rgb_ole(navy if dark else "F7F8FA")
    ink = "FFFFFF" if dark else "0F172A"
    muted = "CBD5E1" if dark else "334155"
    accent = light if dark else green

    # Top accent bar + slide counter + progress bar
    _add_rect(slide, 0, 0, 13.333, 0.08, accent)
    kicker = row.get("kicker") or ""
    tag = f"{index + 1:02}  /  {total:02}" + (f"   ·   {kicker.upper()}" if kicker else "")
    _add_textbox(slide, 0.74, 0.36, 9.8, 0.42, tag, 11.5, accent, bold=True)
    _add_rect(slide, 0.74, 0.90, 11.85 * (index + 1) / max(1, total), 0.04, accent)

    # Hero cover slide
    if layout == "hero":
        has_img = bool(image_path and os.path.isfile(image_path))
        w = 5.95 if has_img else 11.45
        _add_textbox(slide, 0.74, 1.62, w, 2.35, row["title"], 40 if has_img else 46, ink, bold=True)
        _add_rect(slide, 0.74, 4.12, 1.6, 0.07, accent)
        _add_textbox(slide, 0.74, 4.42, w, 1.85, row["text"], 18 if has_img else 21, muted)
        if has_img:
            slide.Shapes.AddPicture(image_path, MSO_FALSE, MSO_TRUE, 7.05 * PT, 1.55 * PT, 5.55 * PT, 4.16 * PT)
        return

    # Cards layout (2-3 equal-width cards)
    cards = row.get("cards") or []
    if layout == "cards" and len(cards) >= 2:
        _add_textbox(slide, 0.74, 1.15, 11.85, 0.92, row["title"], 28, ink, bold=True)
        _add_textbox(slide, 0.74, 2.04, 11.85, 0.68, row["text"], 15, muted)
        n = len(cards)
        gap = 0.35
        cw = (11.85 - gap * (n - 1)) / n
        for ci, card in enumerate(cards):
            cx = 0.74 + ci * (cw + gap)
            _add_rect(slide, cx, 2.92, cw, 3.80, "FFFFFF", "DCE3EE")
            _add_rect(slide, cx, 2.92, cw, 0.08, green if ci % 2 == 0 else navy)
            _add_textbox(slide, cx + 0.24, 3.16, cw - 0.48, 0.78, card["heading"], 17, "0F172A", bold=True)
            _add_textbox(slide, cx + 0.24, 3.96, cw - 0.48, 2.55, card["body"], 13.5, "334155")
        return

    # Bullets / closing cards
    bullets = row.get("bullets") or []
    if bullets:
        _add_textbox(slide, 0.74, 1.15, 11.85, 0.92, row["title"], 28 if not dark else 32, ink, bold=True)
        _add_textbox(slide, 0.74, 2.04, 11.85, 0.68, row["text"], 15, muted)
        top = 2.92
        avail = 3.95
        gap = 0.14
        row_h = min(0.84, (avail - gap * (len(bullets) - 1)) / len(bullets))
        card_fill = "1B2840" if dark else "FFFFFF"
        card_border = "2E4163" if dark else "E2E8F0"
        text_col = "F1F5F9" if dark else "1E293B"
        for bi, item in enumerate(bullets):
            ry = top + bi * (row_h + gap)
            _add_rect(slide, 0.74, ry, 11.85, row_h, card_fill, card_border)
            _add_rect(slide, 0.74, ry, 0.10, row_h, accent)
            _add_textbox(slide, 1.04, ry + 0.08, 11.3, row_h - 0.14, item, 14 if len(bullets) >= 4 else 15.5, text_col)
        return

    # Fallback split / plain layout
    has_img = bool(image_path and os.path.isfile(image_path))
    if has_img:
        _add_textbox(slide, 0.74, 1.45, 6.0, 1.45, row["title"], 28, ink, bold=True)
        _add_rect(slide, 0.74, 2.98, 1.2, 0.06, accent)
        _add_textbox(slide, 0.74, 3.22, 6.0, 3.2, row["text"], 17, muted)
        slide.Shapes.AddPicture(image_path, MSO_FALSE, MSO_TRUE, 7.10 * PT, 1.45 * PT, 5.45 * PT, 4.10 * PT)
    elif not dark and 0 < index < total - 1 and index % 2:
        _add_rect(slide, 0.74, 1.82, 0.09, 3.8, accent)
        _add_textbox(slide, 1.08, 1.72, 4.85, 4.4, row["title"], 30, ink, bold=True)
        _add_textbox(slide, 6.28, 1.82, 6.2, 4.45, row["text"], 20, muted)
    else:
        _add_textbox(slide, 0.74, 1.76, 11.55, 1.85, row["title"], 36, ink, bold=True)
        _add_textbox(slide, 0.74, 3.82, 11.55, 2.65, row["text"], 20, muted)


def _get_or_start_ppt():
    from win32com.client import Dispatch, GetActiveObject

    try:
        app = GetActiveObject("PowerPoint.Application")
    except Exception:
        app = Dispatch("PowerPoint.Application")
    try:
        app.Visible = MSO_TRUE
    except Exception:
        pass
    try:
        _bring_to_front(int(app.HWND))
    except Exception:
        pass
    return app


def build_deck_live(
    rows: list[dict],
    dest: Path,
    cover_png: bytes | None,
    style_name: str,
    *,
    notes: list[str] | None = None,
    step_delay_s: float = 0.12,
    on_progress: Callable[[int, int, str], None] | None = None,
) -> Path:
    """Create a presentation visibly in Microsoft PowerPoint slide-by-slide and save it."""
    import pythoncom

    pythoncom.CoInitialize()
    tmp_img = None
    try:
        if cover_png:
            fd, tmp_img = tempfile.mkstemp(suffix=".png", prefix="ff_cover_")
            with os.fdopen(fd, "wb") as f:
                f.write(cover_png)

        app = _get_or_start_ppt()
        # Reuse an already-open unsaved empty presentation instead of spawning a second blank window.
        pres = None
        try:
            if app.Presentations.Count >= 1:
                cand = app.ActivePresentation
                is_unsaved = not str(cand.Path).strip()
                if is_unsaved and int(cand.Slides.Count) == 1:
                    sl = cand.Slides.Item(1)
                    has_text = False
                    for si in range(1, sl.Shapes.Count + 1):
                        sh = sl.Shapes.Item(si)
                        try:
                            if sh.HasTextFrame and str(sh.TextFrame.TextRange.Text).strip():
                                has_text = True
                                break
                        except Exception:
                            pass
                    if not has_text:
                        pres = cand
                        # Remove empty default placeholders so our custom hero layout is spotless.
                        for si in range(sl.Shapes.Count, 0, -1):
                            try:
                                sl.Shapes.Item(si).Delete()
                            except Exception:
                                pass
        except Exception:
            pres = None
        reused_first = pres is not None
        if pres is None:
            pres = app.Presentations.Add(MSO_TRUE)  # WithWindow = True
        pres.PageSetup.SlideWidth = 13.333 * PT
        pres.PageSetup.SlideHeight = 7.5 * PT
        try:
            _bring_to_front(int(app.HWND))
        except Exception:
            pass

        total = len(rows)
        for i, row in enumerate(rows):
            if i == 0 and reused_first:
                slide = pres.Slides.Item(1)
            else:
                slide = pres.Slides.Add(i + 1, PP_LAYOUT_BLANK)
            try:
                app.ActiveWindow.View.GotoSlide(i + 1)
            except Exception:
                pass
            _render_com_slide(slide, row, i, total, tmp_img if i == 0 else None, style_name, allow_hero=True)
            if notes and i < len(notes):
                try:
                    slide.NotesPage.Shapes.Placeholders(2).TextFrame.TextRange.Text = notes[i]
                except Exception:
                    pass
            if on_progress:
                try:
                    on_progress(i + 1, total, row["title"])
                except Exception:
                    pass
            if step_delay_s > 0 and i + 1 < total:
                time.sleep(step_delay_s)

        dest.parent.mkdir(parents=True, exist_ok=True)
        pres.SaveAs(str(dest.resolve()), PP_SAVE_AS_PPTX)
        try:
            app.ActiveWindow.View.GotoSlide(1)
        except Exception:
            pass
        return dest
    finally:
        if tmp_img and os.path.isfile(tmp_img):
            try:
                os.remove(tmp_img)
            except OSError:
                pass
        pythoncom.CoUninitialize()


def extend_deck_live(
    deck_path: Path,
    new_rows: list[dict],
    style_name: str,
    *,
    step_delay_s: float = 0.12,
) -> tuple[Path, int]:
    """Append slides visibly inside PowerPoint to an existing open or saved PPTX."""
    import pythoncom

    pythoncom.CoInitialize()
    try:
        app = _get_or_start_ppt()
        target = deck_path.resolve()
        pres = None
        for idx in range(1, app.Presentations.Count + 1):
            p = app.Presentations.Item(idx)
            try:
                if Path(str(p.FullName)).resolve() == target:
                    pres = p
                    break
            except Exception:
                continue
        if pres is None:
            pres = app.Presentations.Open(str(target), MSO_FALSE, MSO_FALSE, MSO_TRUE)
        try:
            pres.Windows.Item(1).Activate()
            _bring_to_front(int(app.HWND))
        except Exception:
            pass

        base = int(pres.Slides.Count)
        total = base + len(new_rows)
        for i, row in enumerate(new_rows):
            pos = base + i + 1
            slide = pres.Slides.Add(pos, PP_LAYOUT_BLANK)
            try:
                app.ActiveWindow.View.GotoSlide(pos)
            except Exception:
                pass
            _render_com_slide(slide, row, base + i, total, None, style_name, allow_hero=False)
            if step_delay_s > 0 and i + 1 < len(new_rows):
                time.sleep(step_delay_s)

        pres.Save()
        return target, int(pres.Slides.Count)
    finally:
        pythoncom.CoUninitialize()


def create_blank_live(dest: Path) -> Path:
    """Create a real blank 1-slide PowerPoint presentation visibly and save it."""
    import pythoncom

    pythoncom.CoInitialize()
    try:
        app = _get_or_start_ppt()
        pres = app.Presentations.Add(MSO_TRUE)
        pres.PageSetup.SlideWidth = 13.333 * PT
        pres.PageSetup.SlideHeight = 7.5 * PT
        pres.Slides.Add(1, PP_LAYOUT_BLANK)
        try:
            _bring_to_front(int(app.HWND))
            app.ActiveWindow.View.GotoSlide(1)
        except Exception:
            pass
        dest.parent.mkdir(parents=True, exist_ok=True)
        pres.SaveAs(str(dest.resolve()), PP_SAVE_AS_PPTX)
        return dest
    finally:
        pythoncom.CoUninitialize()


def _detect_style_from_bg(bg_rgb: int) -> tuple[str | None, tuple[str, str, str, str] | None]:
    from .design39 import THEMES

    for name, palette in THEMES.items():
        if _rgb_ole(palette[0]) == bg_rgb:
            return name, palette
    return None, None


def restyle_deck_live(
    deck_path: Path | None = None,
    style_name: str | None = None,
    *,
    last_style: str | None = None,
) -> tuple[Path, str, int]:
    """Visibly recolor the open PowerPoint presentation across all slides in real time."""
    import pythoncom
    from .design39 import THEMES

    pythoncom.CoInitialize()
    try:
        app = _get_or_start_ppt()
        if int(app.Presentations.Count) == 0:
            if deck_path is None or not deck_path.is_file():
                raise RuntimeError("Нет открытой презентации PowerPoint.")
            pres = app.Presentations.Open(str(deck_path.resolve()), MSO_FALSE, MSO_FALSE, MSO_TRUE)
        else:
            pres = app.ActivePresentation
            if deck_path is not None and deck_path.is_file():
                target = deck_path.resolve()
                for idx in range(1, app.Presentations.Count + 1):
                    p = app.Presentations.Item(idx)
                    try:
                        if Path(str(p.FullName)).resolve() == target:
                            pres = p
                            break
                    except Exception:
                        continue
        try:
            pres.Windows.Item(1).Activate()
            _bring_to_front(int(app.HWND))
        except Exception:
            pass

        # Detect current dark palette so we can map every accent/background cleanly.
        detected_name = None
        for idx in range(1, int(pres.Slides.Count) + 1):
            try:
                bg_val = int(pres.Slides.Item(idx).Background.Fill.ForeColor.RGB)
                detected_name, _ = _detect_style_from_bg(bg_val)
                if detected_name:
                    break
            except Exception:
                continue

        names = list(THEMES.keys())
        cur = detected_name or last_style or names[0]
        if style_name and style_name in THEMES:
            target_style = style_name
        else:
            cur_idx = names.index(cur) if cur in names else 0
            target_style = names[(cur_idx + 1) % len(names)]

        new_navy, new_green, new_pale, new_light = THEMES[target_style]
        old_ole_map: dict[int, int] = {}
        for _, (on, og, op, ol) in THEMES.items():
            old_ole_map[_rgb_ole(on)] = _rgb_ole(new_navy)
            old_ole_map[_rgb_ole(og)] = _rgb_ole(new_green)
            old_ole_map[_rgb_ole(op)] = _rgb_ole(new_pale)
            old_ole_map[_rgb_ole(ol)] = _rgb_ole(new_light)

        # Also refresh subtle dark card fill for better visual cohesion on dark slides.
        n_slides = int(pres.Slides.Count)
        for si in range(1, n_slides + 1):
            slide = pres.Slides.Item(si)
            try:
                bg = slide.Background.Fill
                cur_bg = int(bg.ForeColor.RGB)
                if cur_bg in old_ole_map:
                    bg.ForeColor.RGB = old_ole_map[cur_bg]
                elif si == 1:
                    bg.Solid()
                    bg.ForeColor.RGB = _rgb_ole(new_navy)
            except Exception:
                pass
            for ki in range(1, int(slide.Shapes.Count) + 1):
                sh = slide.Shapes.Item(ki)
                try:
                    if sh.Fill.Visible == MSO_TRUE:
                        c = int(sh.Fill.ForeColor.RGB)
                        if c in old_ole_map:
                            sh.Fill.ForeColor.RGB = old_ole_map[c]
                except Exception:
                    pass
                try:
                    if sh.Line.Visible == MSO_TRUE:
                        lc = int(sh.Line.ForeColor.RGB)
                        if lc in old_ole_map:
                            sh.Line.ForeColor.RGB = old_ole_map[lc]
                except Exception:
                    pass
                try:
                    if sh.HasTextFrame:
                        fc = int(sh.TextFrame.TextRange.Font.Color.RGB)
                        if fc in old_ole_map:
                            sh.TextFrame.TextRange.Font.Color.RGB = old_ole_map[fc]
                except Exception:
                    pass
            try:
                app.ActiveWindow.View.GotoSlide(si)
            except Exception:
                pass

        try:
            app.ActiveWindow.View.GotoSlide(1)
        except Exception:
            pass
        if str(pres.Path).strip():
            pres.Save()
            out_path = Path(str(pres.FullName))
        else:
            out_path = deck_path or (Path(__file__).resolve().parents[2] / "Results" / "restyled.pptx")
        return out_path, target_style, n_slides
    finally:
        pythoncom.CoUninitialize()


def restyle_deck_pptx(
    deck_path: Path,
    style_name: str | None = None,
    *,
    last_style: str | None = None,
) -> tuple[Path, str, int]:
    """Pure python-pptx fallback when PowerPoint COM is busy or unavailable."""
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from .design39 import THEMES

    names = list(THEMES.keys())
    raw = deck_path.read_bytes()
    import io
    pres = Presentation(io.BytesIO(raw))

    def _hex_of(rgb_obj) -> str | None:
        try:
            return str(rgb_obj).upper()
        except Exception:
            return None

    detected = None
    for sl in pres.slides:
        try:
            cur = _hex_of(sl.background.fill.fore_color.rgb)
            detected = next((k for k, p in THEMES.items() if p[0].upper() == cur), None)
            if detected:
                break
        except Exception:
            continue

    cur_name = detected or last_style or names[0]
    if style_name and style_name in THEMES:
        target = style_name
    else:
        idx = names.index(cur_name) if cur_name in names else 0
        target = names[(idx + 1) % len(names)]

    nn, ng, npale, nlight = THEMES[target]
    color_map: dict[str, str] = {}
    for _, (on, og, op, ol) in THEMES.items():
        color_map[on.upper()] = nn
        color_map[og.upper()] = ng
        color_map[op.upper()] = npale
        color_map[ol.upper()] = nlight

    for si, sl in enumerate(pres.slides):
        try:
            bg = sl.background.fill
            cur = _hex_of(bg.fore_color.rgb)
            if cur in color_map:
                bg.fore_color.rgb = RGBColor.from_string(color_map[cur])
            elif si == 0:
                bg.solid()
                bg.fore_color.rgb = RGBColor.from_string(nn)
        except Exception:
            pass
        for sh in sl.shapes:
            try:
                c = _hex_of(sh.fill.fore_color.rgb)
                if c in color_map:
                    sh.fill.fore_color.rgb = RGBColor.from_string(color_map[c])
            except Exception:
                pass
            try:
                lc = _hex_of(sh.line.color.rgb)
                if lc in color_map:
                    sh.line.color.rgb = RGBColor.from_string(color_map[lc])
            except Exception:
                pass
            if sh.has_text_frame:
                for p in sh.text_frame.paragraphs:
                    for run in p.runs:
                        try:
                            fc = _hex_of(run.font.color.rgb)
                            if fc in color_map:
                                run.font.color.rgb = RGBColor.from_string(color_map[fc])
                        except Exception:
                            pass
                    try:
                        fc = _hex_of(p.font.color.rgb)
                        if fc in color_map:
                            p.font.color.rgb = RGBColor.from_string(color_map[fc])
                    except Exception:
                        pass

    buf = io.BytesIO()
    pres.save(buf)
    data = buf.getvalue()
    try:
        deck_path.write_bytes(data)
        out = deck_path
    except PermissionError:
        import uuid
        out = deck_path.parent / ("presentation-" + uuid.uuid4().hex[:12] + ".pptx")
        out.write_bytes(data)
    return out, target, len(pres.slides)



