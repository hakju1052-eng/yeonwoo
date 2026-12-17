# -*- coding: utf-8 -*-
"""월간 보고서 — 진단형 (v1.51.0). 진단(report_diag.diagnose) 결과를 PDF·엑셀로 그린다.
쪽 구성(회의용): 1 종합 진단 · 2 다음 달 과제와 12개월 추이 · 3 팽이 생산·수율 · 4 균긁기(배양 오염) · 5 권지 LOSS
               · 6 새송이·팽이 전환 · 7 배양실·종균 · 8 살균 · 9 이상 감시·환경 기록 · 10 설비 수리 · 부록(배치·탱크) · 판정 기준
경영용(관리자)은 그 뒤에 수익성 ①단가·매출 ②원가·마진 ③재고 대사를 붙인다.
각 분석 쪽은 맨 위에 '진단'(자료에서 뽑은 문장), 그 아래 근거 그림·표 순서.
"""
import io
import datetime as dt
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.dates
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
from . import config as C
from . import report_diag as RD
from .report_diag import fmt, sg, md, num, GOOD, WARN, BAD, INFO, NA

BLUE, ORANGE, GREEN, GOLD, GRAY, RED = "#2a78d6", "#eb6834", "#1baf7a", "#d6a12a", "#6b7160", "#d9534f"
ST_COLOR = {GOOD: "#cdebd3", WARN: "#f7dc8c", BAD: "#f3b1aa", INFO: "#e6e9e3"}
KIND_COLOR = {"bad": RED, "risk": GOLD, "good": GREEN}
A4 = (8.27, 11.69)
PW = A4[0] * 72          # 쪽 너비(pt)


# ───────────────────────── 글자·표 도구 ─────────────────────────
def _tw(s):
    w = 0.0
    for ch in s:
        o = ord(ch)
        w += 1.0 if o >= 0x2E80 or ch in "—℃₂①②③④⑤▣" else 0.3 if ch == " " else 0.36 if ch in "·.,:;'|()" else 0.58
    return w


def _wrap(text, cap):
    out, line = [], ""
    for word in str(text).split(" "):
        cand = (line + " " + word) if line else word
        if _tw(cand) <= cap:
            line = cand; continue
        if line:
            out.append(line); line = ""
        while _tw(word) > cap:                      # 한 낱말이 한 줄보다 길면 글자 단위로
            k = len(word)
            while k > 1 and _tw(word[:k]) > cap:
                k -= 1
            out.append(word[:k]); word = word[k:]
        line = word
    if line:
        out.append(line)
    return out or [""]


def _cap(w, fs):
    return w * PW / fs * 0.94


def _lh(fs):
    return fs * 1.5 / 72 / A4[1]


def _bullets(fig, x, y, w, items, fs=8.3, y_min=0.05, gap=0.004):
    """items = [(색, 글)] — 색 점 + 줄바꿈한 글. 들어가는 만큼만 그리고 (끝 y, 그린 개수)를 돌려준다."""
    lh, n = _lh(fs), 0
    for color, text in items:
        lines = _wrap(text, _cap(w - 0.018, fs))
        if y - lh * len(lines) < y_min:
            break
        fig.text(x, y - lh * 0.5, "●", fontsize=fs * 0.8, color=color, va="center")
        for ln in lines:
            fig.text(x + 0.018, y - lh * 0.5, ln, fontsize=fs, va="center", color="#1c1f1a")
            y -= lh
        y -= gap; n += 1
    return y, n


def _box(fig, y, title, items, color="#f5f7f4", fs=8.3, y_min=0.05, x=0.05, w=0.90, max_items=None, empty="해당 없음"):
    """제목 띠 + 점 목록 상자. 끝 y 를 돌려준다."""
    if max_items:
        items = items[:max_items]
    lh = _lh(fs)
    if not items:
        fig.patches.append(plt.Rectangle((x, y - 0.034), w, 0.034, transform=fig.transFigure, facecolor=color, edgecolor="#d7dbd3", lw=0.6))
        fig.text(x + 0.012, y - 0.017, title, fontsize=9.2, weight="bold", va="center")
        fig.text(x + 0.16, y - 0.017, empty, fontsize=fs, color=GRAY, va="center")
        return y - 0.034 - 0.010
    h, fit = 0.026, []
    for it in items:
        k = len(_wrap(it[1], _cap(w - 0.024 - 0.018, fs)))
        if y - (h + lh * k + 0.004) - 0.008 < y_min:
            break
        h += lh * k + 0.004; fit.append(it)
    h += 0.006
    fig.patches.append(plt.Rectangle((x, y - h), w, h, transform=fig.transFigure, facecolor=color, edgecolor="#d7dbd3", lw=0.6))
    fig.text(x + 0.012, y - 0.013, title + (f"  (전체 {len(items)}건 중 {len(fit)}건)" if len(fit) < len(items) else ""), fontsize=9.2, weight="bold", va="center")
    _bullets(fig, x + 0.012, y - 0.026, w - 0.024, fit, fs=fs, y_min=0)
    return y - h - 0.010


def _fm(df, spec=None, default=1):
    """표시용 문자열 표. spec = {열: 소수 자리 | 함수}."""
    spec = spec or {}
    out = pd.DataFrame(index=df.index)
    for c in df.columns:
        f = spec.get(c, default)
        def one(v, f=f):
            if v is None or (isinstance(v, float) and np.isnan(v)) or v is pd.NaT:
                return ""
            if callable(f):
                return f(v)
            if isinstance(v, (pd.Timestamp, dt.date, dt.datetime)):
                return md(v)
            if isinstance(v, (int, np.integer)):
                return f"{v:,}"
            if isinstance(v, (float, np.floating)):
                return f"{v:,.{f}f}"
            return str(v)
        out[c] = df[c].map(one)
    return out


def _tbl(ax, df, col_w=None, font=7.6, max_rows=28, colors=None, left=(), hdr="#eef1ee"):
    """문자열 표. colors = {(행 번호, 열 이름): 색}, left = 왼쪽 정렬할 열 이름."""
    ax.axis("off")
    if df is None or len(df) == 0:
        ax.text(0.5, 0.5, "자료 없음", ha="center", va="center", color=GRAY, fontsize=8)
        return
    df = df.head(max_rows)
    cols = list(df.columns)
    t = ax.table(cellText=df.astype(str).values, colLabels=cols, loc="upper center", cellLoc="center", colWidths=col_w)
    t.auto_set_font_size(False); t.set_fontsize(font)
    cs = list(t.get_celld().values())
    h = min(max(c.get_height() for c in cs) * 1.25, 1.0 / (len(df) + 1))
    for (r, c), cell in t.get_celld().items():
        cell.set_height(h); cell.set_edgecolor("#d7dbd3"); cell.set_linewidth(0.5)
        if r == 0:
            cell.set_facecolor(hdr); cell.set_text_props(weight="bold")
        else:
            if colors and (r - 1, cols[c]) in colors:
                cell.set_facecolor(colors[(r - 1, cols[c])])
            if cols[c] in left:
                cell.set_text_props(ha="left"); cell._loc = "left"; cell.PAD = 0.02


def _rows(fig, y, cols, header, rows, fs=8.0, y_min=0.05):
    """칸 안에서 줄바꿈하는 표(과제 목록용). cols = [(x, w)] 그림 좌표."""
    lh = _lh(fs)
    x0, x1 = cols[0][0] - 0.006, cols[-1][0] + cols[-1][1] + 0.006
    fig.patches.append(plt.Rectangle((x0, y - 0.022), x1 - x0, 0.022, transform=fig.transFigure, facecolor="#eef1ee", edgecolor="#d7dbd3", lw=0.6))
    for (x, w), hname in zip(cols, header):
        fig.text(x, y - 0.011, hname, fontsize=fs, weight="bold", va="center")
    y -= 0.022
    for row in rows:
        cells = [_wrap(v, _cap(w, fs)) for (x, w), v in zip(cols, row)]
        h = max(len(c) for c in cells) * lh + 0.010
        if y - h < y_min:
            break
        for (x, w), lines in zip(cols, cells):
            yy = y - 0.005 - lh * 0.5
            for ln in lines:
                fig.text(x, yy, ln, fontsize=fs, va="center"); yy -= lh
        y -= h
        fig.lines.append(plt.Line2D([x0, x1], [y, y], transform=fig.transFigure, color="#d7dbd3", lw=0.6))
    return y


def _style(ax, title=None, ylabel=None):
    if title:
        ax.set_title(title, fontsize=9.5, loc="left", weight="bold")
    if ylabel:
        ax.set_ylabel(ylabel, fontsize=7.5)
    ax.tick_params(axis="both", labelsize=7)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)


def _nodata(ax, msg="자료 없음"):
    ax.axis("off"); ax.text(0.5, 0.5, msg, ha="center", va="center", color=GRAY, fontsize=8, transform=ax.transAxes)


def _bars(ax, x, y, title, colors=BLUE, fmt_="{:,.0f}", ylabel="", rot=45, fs=6.3):
    _style(ax, title, ylabel)
    x = [str(v) for v in x]; y = [np.nan if v is None else float(v) for v in y]
    pos = np.arange(len(x))                                   # 같은 이름표가 두 번 나와도 막대가 합쳐지지 않게 자리 번호로 그린다
    ax.bar(pos, y, color=colors, width=0.7)
    for i, v in enumerate(y):
        if not np.isnan(v):
            ax.text(i, v, fmt_.format(v), ha="center", va="bottom", fontsize=fs)
    ax.set_xticks(pos); ax.set_xticklabels(x, rotation=rot, ha="right" if rot else "center")
    ax.set_xlim(-0.7, len(x) - 0.3)


def _waterfall(ax, labels, start, deltas, end, title, div=1.0, fmt_="{:,.1f}", ylabel=""):
    _style(ax, title, ylabel)
    vals = [start / div]; bottoms = [0.0]; cols = [BLUE]; cum = start / div
    for d in deltas:
        d = d / div
        bottoms.append(cum if d >= 0 else cum + d); vals.append(abs(d)); cols.append(GREEN if d >= 0 else ORANGE); cum += d
    vals.append(end / div); bottoms.append(0.0); cols.append(BLUE)
    ax.bar(labels, vals, bottom=bottoms, color=cols, width=0.6)
    tx = [start / div] + [d / div for d in deltas] + [end / div]
    for i, (b, v, t) in enumerate(zip(bottoms, vals, tx)):
        ax.text(i, b + v, (fmt_.format(t) if i in (0, len(tx) - 1) else ("+" if t >= 0 else "") + fmt_.format(t)), ha="center", va="bottom", fontsize=7)
    lo = min(start, end) / div
    ax.set_ylim(lo * 0.80, max(start, end, max(b + v for b, v in zip(bottoms, vals)) * div) / div * 1.06)


def _lvl_colors(vals, thr, hi):
    return ["#8fd3a0" if (v is None or np.isnan(v) or v <= thr) else "#f0c75e" if v <= hi else "#e2776c" for v in vals]


# ───────────────────────── 본체 ─────────────────────────
def build(month, pm, sm, cm, cost, K, B, an, env, tank, cycles=None, tanks=None, stock=None, edition="회의용", extra=None, today=None):
    from . import report as RP0
    RP0._font()
    money = edition == "경영용"
    if not C.SHOW_SS:                                    # 새송이 숨김 (v1.55.0) — 새송이 자료를 미리 걷어 낸다(제2농장 팽이는 그대로)
        def _no_ss(df, col=None):
            if df is None or not len(df):
                return df
            if col and col in df:
                return df[df[col] != "새송이"]
            txt = df.select_dtypes(include="object").astype(str).agg(" ".join, axis=1)
            return df[~txt.str.contains("새송이", na=False)]
        cost = _no_ss(cost, "작물"); an = _no_ss(an)
        cm = cm[~cm["항목"].astype(str).str.contains("새송이")] if cm is not None and len(cm) and "항목" in cm else cm
        B = B.iloc[0:0] if B is not None else B
        sm = sm.iloc[0:0] if sm is not None else sm
        stock = {k: v for k, v in (stock or {}).items() if k != "새송이"}
    X = dict(extra) if extra is not None else RD.gather_extra(money=money)
    D = RD.diagnose(month, pm, sm, cm, cost, K, B, an, env, tank, cycles=cycles, tanks=tanks, stock=stock, extra=X, money=money, today=today)
    sec = D["sec"]
    prev, py = D["prev"], D["py"]
    last12 = [RD.prev_month(month, i) for i in range(11, -1, -1)]
    ym = f"{month[:4]}년 {int(month[5:])}월"
    title = f"{C.APP_NAME} 월간 보고서 — {ym}"
    made = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    foot = f"{C.APP_NAME} 월간 보고서 · {ym} · {edition}" + (" (대표·관리자 전용)" if money else "")
    pdf_buf = io.BytesIO()
    st = {"n": 0, "png1": None}

    def items_of(areas, kinds=("bad", "risk", "good")):
        return [(KIND_COLOR[f["kind"]], f["text"]) for f in D["find"] if (areas is None or f["area"] in areas) and f["kind"] in kinds]

    def new(title_, sub=None):
        fig = plt.figure(figsize=A4)
        fig.text(0.05, 0.957, title_, fontsize=14, weight="bold", va="center")
        if sub:
            fig.text(0.05, 0.936, sub, fontsize=7.8, color=GRAY, va="center")
        return fig

    def done(pdf, fig):
        st["n"] += 1
        fig.text(0.5, 0.022, str(st["n"]), ha="center", fontsize=8, color=GRAY)
        fig.text(0.05, 0.022, foot, fontsize=6.8, color=GRAY)
        if st["n"] == 1:
            b = io.BytesIO(); fig.savefig(b, format="png", dpi=110); st["png1"] = b.getvalue()
        pdf.savefig(fig); plt.close(fig)

    def area_of(y_top, y_bot=0.05, x0=0.05, w=0.90):
        """진단 상자 아래 남은 영역을 0~1 좌표로 쓰게 해 준다."""
        H = y_top - y_bot
        return lambda x, y, ww, h: [x0 + x * w, y_bot + y * H, ww * w, h * H]

    def diag_box(fig, areas, y=0.925, n=5):
        its = items_of(areas)
        return _box(fig, y, "진단", its, max_items=n, y_min=0.60, empty="이달 특이 사항 없음")

    with PdfPages(pdf_buf) as pdf:
        # ══ 1. 종합 진단
        fig = plt.figure(figsize=A4)
        fig.text(0.05, 0.958, title, fontsize=17, weight="bold", va="center")
        fig.text(0.95, 0.958, edition, fontsize=10, weight="bold", ha="right", va="center", color="white",
                 bbox=dict(boxstyle="round,pad=0.35", facecolor=RED if money else BLUE, edgecolor="none"))
        sub = f"작성 {made} · 자료: 유니팜 환경 로그, 작업일지, 재배일보, 배양소관리, 살균솥 기록, 업무일지 (앱 v{C.VERSION})"
        if D["partial"]:
            sub += f" · 이달은 집계 중({md(D['asof'])}까지)"
        fig.text(0.05, 0.935, sub, fontsize=7.6, color=GRAY, va="center")
        fig.text(0.05, 0.912, "종합 판정", fontsize=11, weight="bold", va="center")
        fig.text(0.17, 0.912, D["headline"], fontsize=9, va="center")
        rows, colors = [], {}
        for i, s in enumerate(D["score"]):
            d_ = None if s["cur"] is None or s["prev"] is None else s["cur"] - s["prev"]
            thr = "" if s["thr"] is None else f"{s['thr']}{s['unit'].strip()} 이하"
            rows.append({"지표": s["지표"], "이달": fmt(s["cur"], s["nd"], s["unit"]), "전월": fmt(s["prev"], s["nd"]), "증감": sg(d_, s["nd"]) if d_ is not None else NA,
                         "전년 같은 달": fmt(s["yoy"], s["nd"]), "12개월 평균": fmt(s["avg"], s["nd"]), "기준": thr, "판정": s["판정"], "비고": s["note"]})
            if s["판정"] in ST_COLOR:
                colors[(i, "판정")] = ST_COLOR[s["판정"]]
        T = pd.DataFrame(rows)
        th = min(0.40, 0.0182 * (len(T) + 1))
        _tbl(fig.add_axes([0.05, 0.895 - th, 0.90, th]), T, col_w=[0.20, 0.115, 0.095, 0.085, 0.105, 0.105, 0.095, 0.065, 0.135], font=7.6, max_rows=20, colors=colors, left=("지표",))
        y = 0.895 - th - 0.014
        bad, risk, good = items_of(None, ("bad",)), items_of(None, ("risk",)), items_of(None, ("good",))
        room = y - 0.05
        y = _box(fig, y, "문제점", bad, color="#fdf1ef", max_items=5, y_min=0.05 + room * 0.45, empty="이달 기준을 벗어난 큰 문제 없음")
        y = _box(fig, y, "잘된 점", good, color="#eef8f0", max_items=3, y_min=0.05 + room * 0.25, empty="—")
        y = _box(fig, y, "위험·주의", risk, color="#fdf8e7", max_items=7, y_min=0.05, empty="—")
        done(pdf, fig)

        # ══ 2. 다음 달 과제 + 12개월 추이
        fig = new("다음 달 과제 — 우선순위순", "진단에서 나온 조치 항목. 근거 수치는 뒤쪽 해당 쪽에 있습니다. 담당은 부서 기준 제안이며 회의에서 확정합니다.")
        acts = D["act"][:10]
        y = _rows(fig, 0.915, [(0.06, 0.035), (0.10, 0.40), (0.52, 0.22), (0.76, 0.11), (0.885, 0.06)], ["순위", "과제", "근거", "담당", "기한"],
                  [[str(i + 1), a["과제"], a["근거"], a["담당"], a["기한"]] for i, a in enumerate(acts)] or [["", "이달 자료에서 나온 조치 항목 없음", "", "", ""]], y_min=0.47)
        R_ = area_of(min(y - 0.035, 0.50))
        fig.text(0.05, min(y - 0.012, 0.515), "주요 지표 12개월 추이", fontsize=10.5, weight="bold", va="center")
        pm12 = pm[pm["월"].isin(last12)] if pm is not None and len(pm) else pd.DataFrame()
        sm12 = sm[sm["월"].isin(last12)] if sm is not None and len(sm) else pd.DataFrame()
        hl = lambda xs: [ORANGE if v == month else BLUE for v in xs]
        ax = fig.add_axes(R_(0.04, 0.60, 0.42, 0.30))
        _bars(ax, pm12["월"], pm12["생산kg"] / 1000, "팽이 월 생산량 (톤)", colors=hl(pm12["월"]), fmt_="{:,.0f}") if len(pm12) else _nodata(ax)
        ax = fig.add_axes(R_(0.56, 0.60, 0.42, 0.30))
        if len(pm12):
            _bars(ax, pm12["월"], pm12["병당중량"], "팽이 병당중량 (g) · 점선 = 전년 같은 달", colors=[ORANGE if v == month else GREEN for v in pm12["월"]], fmt_="{:.0f}")
            yy = [num(RD._row(pm, RD.prev_month(m_, 12)).get("병당중량")) for m_ in pm12["월"]]
            ax.plot(range(len(yy)), [np.nan if v is None else v for v in yy], color=GRAY, ls="--", marker="o", ms=2.5, lw=1)
            lo = np.nanmin([v for v in list(pm12["병당중량"]) + [v for v in yy if v is not None]]); ax.set_ylim(lo * 0.93, None)
        else:
            _nodata(ax)
        ax = fig.add_axes(R_(0.04, 0.10, 0.42, 0.30))
        if cm is not None and len(cm):
            pv = cm[cm.m.isin(last12)].pivot(index="m", columns="항목", values="비율%")
            for col, color in zip([c for c in ("균긁기불량(팽이)", "권지불량(팽이)") + (("균긁기불량(새송이)",) if C.SHOW_SS else ()) if c in pv], [BLUE, ORANGE, GREEN]):
                ax.plot(pv.index, pv[col], marker="o", ms=3, label=col.replace("불량", " 불량"), color=color)
            ax.axhline(C.RULES.get("scrape_bad_paengi", 0.8), color=BLUE, ls=":", lw=0.8); ax.axhline(C.RULES.get("kwonji_bad", 1.0), color=ORANGE, ls=":", lw=0.8)
            ax.legend(fontsize=6.5, frameon=False); _style(ax, "불량률 (%) · 점선 = 기준", None); ax.tick_params(axis="x", labelrotation=45)
        else:
            _nodata(ax)
        ax = fig.add_axes(R_(0.56, 0.10, 0.42, 0.30))
        if C.SHOW_SS:
            _bars(ax, sm12["월"], sm12["생산kg"] / 1000, "새송이 월 생산량 (톤)", colors=hl(sm12["월"]), fmt_="{:,.0f}") if len(sm12) else _nodata(ax)
        elif len(pm12) and "제2농장kg" in pm12 and pd.to_numeric(pm12["제2농장kg"], errors="coerce").fillna(0).sum() > 0:
            _bars(ax, pm12["월"], pd.to_numeric(pm12["제2농장kg"], errors="coerce").fillna(0) / 1000, "팽이 제2농장(연우) 월 생산량 (톤)", colors=hl(pm12["월"]), fmt_="{:,.1f}")
        else:
            _nodata(ax, "제2농장 팽이 생산 기록 없음")
        done(pdf, fig)

        # ══ 3. 팽이 생산·수율
        fig = new("팽이 — 생산·수율 진단", "병당중량은 작업일지 일별 값의 월 평균, 방별 값은 이달 수확을 시작한 배치(권지일→생육실) 기준")
        y = diag_box(fig, ("팽이 생산", "팽이 수율", "팽이 품질", "팽이 재배"))
        R_ = area_of(y)
        sp = sec.get("p", {})
        ax = fig.add_axes(R_(0.04, 0.66, 0.42, 0.27))
        dec = sp.get("dec")
        if dec:
            _waterfall(ax, ["전월", "수확 병수", "병당 수확량", "이달"], dec["prev"], [dec["vol"], dec["yld"]], dec["cur"], "생산량 증감 분해 (톤)", div=1000.0)
        elif len(pm12):
            d_ = pm12["생산kg"] / pm12["생산일"].replace(0, np.nan)
            _bars(ax, pm12["월"], d_, "팽이 일평균 생산량 (kg/일)", colors=hl(pm12["월"]))
        else:
            _nodata(ax)
        ax = fig.add_axes(R_(0.56, 0.66, 0.42, 0.27))
        qcol = sp.get("qcol")
        if len(pm12) and qcol in pm12 and pm12[qcol].notna().any():
            _bars(ax, pm12["월"], pm12[qcol], "팽이 QC 평균 (점)", colors=[ORANGE if v == month else GOLD for v in pm12["월"]], fmt_="{:.1f}")
            ax.set_ylim(np.nanmin(pm12[qcol]) * 0.9, None)
        else:
            _nodata(ax)
        g = sp.get("rooms")
        ax = fig.add_axes(R_(0.04, 0.33, 0.94, 0.25))
        if g is not None and len(g):
            g2 = g.sort_values("생육실")
            xs = [f"{int(v)}번" for v in g2["생육실"]]
            _bars(ax, xs, g2["병당중량"], f"생육실별 병당중량 (g) — 이달 수확 배치 {int(g2['배치'].sum())}개 · 주황 = 평균보다 6g 넘게 낮음 · 숫자 아래는 QC", colors=[ORANGE if v <= sp["cut"] else GREEN for v in g2["병당중량"]], fmt_="{:.0f}", rot=0, fs=7)
            ax.axhline(sp["mu"], color=GRAY, ls="--", lw=0.9); ax.set_ylim(g2["병당중량"].min() * 0.93, g2["병당중량"].max() * 1.03)
            for i, q in enumerate(g2["QC"]):
                if pd.notna(q):
                    ax.text(i, g2["병당중량"].min() * 0.935, f"QC {q:.0f}", ha="center", va="bottom", fontsize=6.5, color="#333")
        else:
            _nodata(ax, "이달 수확을 시작한 완결 배치가 4개 미만")
        km = sp.get("km")
        ax = fig.add_axes(R_(0.0, 0.0, 1.0, 0.27))
        if km is not None and len(km):
            fig.text(0.05, R_(0, 0.285, 1, 0)[1], "병당중량 하위 배치 (이달 수확 시작)", fontsize=9.5, weight="bold", va="center")
            t = km.sort_values("병당중량_표시").head(8)[["bid", "입상일", "권지일", "생육실", "수확시작", "총일수", "병당중량_표시", "QC", "긁기불량률%", "권지불량률%"]].copy()
            t["생육실"] = t["생육실"].map(lambda v: f"{int(v)}번" if pd.notna(v) else "")
            _tbl(ax, _fm(t.rename(columns={"bid": "배치", "병당중량_표시": "병당중량(g)", "긁기불량률%": "균긁기 불량%", "권지불량률%": "권지 LOSS%"}), {"총일수": 0, "균긁기 불량%": 2, "권지 LOSS%": 2}), font=7.4, max_rows=8)
        else:
            _nodata(ax)
        done(pdf, fig)

        # ══ 4. 균긁기
        sc = sec.get("scr")
        fig = new("팽이 — 균긁기 불량(배양 단계 오염) 원인 분석", f"기준 {C.RULES.get('scrape_bad_paengi', 0.8)}% · 재배일보·배양소관리 균긁기 기록 · 탱크 칸에 두 개가 적힌 날은 두 탱크 모두에 넣어 셈(참여 기준)")
        y = diag_box(fig, ("배양 오염", "종균·액탱크"))
        R_ = area_of(y)
        if sc:
            day = sc["day"]
            ax = fig.add_axes(R_(0.04, 0.62, 0.94, 0.31))
            xs = [md(d) for d in day["날짜"]]
            _bars(ax, xs, day["불량률%"], "날짜별 균긁기 불량률 (%) — 초록 기준 이내 · 노랑 기준 초과 · 빨강 기준의 2.5배 초과", colors=_lvl_colors(day["불량률%"].tolist(), sc["thr"], sc["hi_cut"]), fmt_="{:.1f}", rot=60)
            ax.axhline(sc["thr"], color=GRAY, ls="--", lw=0.9)
            T = sc["tanks"]
            fig.text(0.05, R_(0, 0.555, 1, 0)[1], "탱크별 불량률 (참여 기준)", fontsize=9.5, weight="bold", va="center")
            ax = fig.add_axes(R_(0.0, 0.0, 0.44, 0.53))
            if len(T):
                tcol = {(i, "불량률%"): ST_COLOR[BAD if v > sc["thr"] * 2 else WARN] for i, v in enumerate(T["불량률%"].head(14)) if pd.notna(v) and v > sc["thr"]}
                _tbl(ax, _fm(T[["탱크", "일수", "처리", "불량", "불량률%", "단독일수", "단독불량률%"]].rename(columns={"단독일수": "단독 일수", "단독불량률%": "단독 %"}), {"일수": 0, "처리": 0, "불량": 0, "불량률%": 2, "단독 일수": 0, "단독 %": 2}),
                     font=7.2, max_rows=14, colors=tcol)
            else:
                _nodata(ax, "탱크 번호가 적힌 줄 없음")
            fig.text(0.05 + 0.90 * 0.48, R_(0, 0.555, 1, 0)[1], "불량률 높은 작업 (위에서 10개)", fontsize=9.5, weight="bold", va="center")
            S = sc["rows"].sort_values("불량률%", ascending=False).head(10)[["날짜", "방", "접종일", "탱크", "처리", "불량", "불량률%"]].copy()
            S["탱크"] = S["탱크"].map(lambda v: "" if str(v) in ("None", "nan") else str(v))
            _tbl(fig.add_axes(R_(0.48, 0.0, 0.52, 0.53)), _fm(S, {"처리": 0, "불량": 0, "불량률%": 2}), col_w=[0.11, 0.30, 0.11, 0.11, 0.14, 0.10, 0.13], font=7.2, max_rows=10)
        else:
            fig.text(0.5, 0.5, "이달 균긁기 기록 없음", ha="center", color=GRAY)
        done(pdf, fig)

        # ══ 5. 권지
        kw = sec.get("kwj")
        fig = new("팽이 — 권지 LOSS 원인 분석", f"기준 {C.RULES.get('kwonji_bad', 1.0)}% · 재배일보 권지 시트 · 같은 배치의 균긁기 불량률을 함께 봄")
        y = diag_box(fig, ("권지 LOSS",))
        R_ = area_of(y)
        if kw:
            Q = kw["rows"].sort_values("날짜")
            ax = fig.add_axes(R_(0.04, 0.60, 0.94, 0.33))
            xs = [f"{md(d)}\n{str(r_).replace('생육실 ', '').replace('재배사 ', '')}" for d, r_ in zip(Q["날짜"], Q["방"])]
            _bars(ax, xs, Q["불량률%"], "작업별 권지 LOSS율 (%) — 아래는 날짜·방", colors=_lvl_colors(Q["불량률%"].tolist(), kw["thr"], kw["thr"] * 2.5), fmt_="{:.1f}", rot=0, fs=5.6)
            ax.tick_params(axis="x", labelsize=5.2); ax.axhline(kw["thr"], color=GRAY, ls="--", lw=0.9)
            fig.text(0.05, R_(0, 0.535, 1, 0)[1], "방별 LOSS", fontsize=9.5, weight="bold", va="center")
            g = kw["rooms"].copy()
            gcol = {(i, "LOSS율%"): ST_COLOR[BAD if v > kw["thr"] * 2 else WARN] for i, v in enumerate(g["LOSS율%"].head(16)) if pd.notna(v) and v > kw["thr"]}
            _tbl(fig.add_axes(R_(0.0, 0.0, 0.46, 0.51)), _fm(g, {"횟수": 0, "처리": 0, "불량": 0, "LOSS율%": 2}), font=7.2, max_rows=16, colors=gcol)
            ax = fig.add_axes(R_(0.56, 0.06, 0.42, 0.42))
            xy = Q[["긁기불량률%", "불량률%"]].apply(pd.to_numeric, errors="coerce").dropna() if "긁기불량률%" in Q else pd.DataFrame()
            if len(xy) >= 4:
                ax.scatter(xy["긁기불량률%"], xy["불량률%"], s=18, color=BLUE, alpha=0.8)
                ax.axhline(kw["thr"], color=GRAY, ls="--", lw=0.8); ax.axvline(kw["sthr"], color=GRAY, ls=":", lw=0.8)
                _style(ax, "같은 배치의 균긁기 불량률 → 권지 LOSS율" + (f" (상관 {kw['corr']:.2f})" if kw.get("corr") is not None else ""), "권지 LOSS율 (%)")
                ax.set_xlabel("균긁기 불량률 (%)", fontsize=7.5)
            else:
                _nodata(ax, "균긁기 불량률을 이은 배치가 적음")
        else:
            fig.text(0.5, 0.5, "이달 권지 기록 없음", ha="center", color=GRAY)
        done(pdf, fig)

        # ══ 6. 새송이·전환 (새송이를 숨기면 제2농장 전환 방만 — v1.55.0)
        ss = sec.get("ss", {})
        if C.SHOW_SS:
            fig = new("새송이 · 팽이 전환 현황", "새송이는 작업일지 월 합계, 전환 방은 새송이 재배사에 팽이를 입상한 방(재배일보·작업일지)")
            y = diag_box(fig, ("새송이", "작물 전환"))
            R_ = area_of(y)
            ax = fig.add_axes(R_(0.04, 0.66, 0.42, 0.27))
            _bars(ax, sm12["월"], sm12["병당g"], "새송이 병당 수율 (g/병)", colors=[ORANGE if v == month else GREEN for v in sm12["월"]], fmt_="{:.0f}") if len(sm12) and sm12["병당g"].notna().any() else _nodata(ax)
            ax = fig.add_axes(R_(0.56, 0.66, 0.42, 0.27))
            if len(sm12):
                for col, color in zip(("미니%", "파지%", "깎기%"), (BLUE, ORANGE, GOLD)):
                    if col in sm12:
                        ax.plot(sm12["월"], sm12[col], marker="o", ms=3, color=color, label=col.replace("%", " 비중"))
                ax.legend(fontsize=6.5, frameon=False, ncol=3, loc="upper center", bbox_to_anchor=(0.5, -0.22)); _style(ax, "새송이 등급 구성 (%)"); ax.tick_params(axis="x", labelrotation=45)
            else:
                _nodata(ax)
        else:
            fig = new("제2농장(연우 재배사) 팽이", "옛 새송이 재배사에 팽이를 입상한 방 — 재배일보·작업일지")
            y = diag_box(fig, ("작물 전환",))
            R_ = area_of(y)
        P = ss.get("rooms")
        h_ = 0.56 if C.SHOW_SS else 0.90
        fig.text(0.05, R_(0, h_ + 0.025, 1, 0)[1], "팽이 전환 방 — 입상 이력과 균긁기 불량률", fontsize=9.5, weight="bold", va="center")
        ax = fig.add_axes(R_(0.0, 0.0, 1.0, h_))
        if P is not None and len(P):
            t = P.sort_values("입상일", ascending=False)[["방", "입상일", "병수", "접종일", "긁기불량", "불량률%", "출처"]].head(24 if C.SHOW_SS else 40)
            if not C.SHOW_SS:
                t = t.assign(출처=t["출처"].astype(str).str.replace("새송이 일지", "작업일지"))
            thr = C.RULES.get("scrape_bad_paengi", 0.8)
            pc = {(i, "불량률%"): ST_COLOR[BAD if v > thr * 2 else WARN] for i, v in enumerate(pd.to_numeric(t["불량률%"], errors="coerce")) if pd.notna(v) and v > thr}
            _tbl(ax, _fm(t, {"병수": 0, "긁기불량": 0, "불량률%": 2}).rename(columns={"긁기불량": "균긁기 불량(병)"}), col_w=[0.08, 0.10, 0.12, 0.10, 0.14, 0.10, 0.36], font=7.2, max_rows=24 if C.SHOW_SS else 40, colors=pc)
        else:
            _nodata(ax, "전환 방 없음")
        done(pdf, fig)

        # ══ 7. 배양실·종균
        fig = new("배양실 · 종균·액탱크", f"손실·불량률은 배양소관리 월 합계 · 탱크 기준: 살균 뒤 {getattr(C, 'TANK_WAIT_WARN_DAYS', 4)}일 이상 대기, 팽이 탱크 pH {getattr(C, 'TANK_PH_LOW', 6.15)} 이하")
        y = diag_box(fig, ("종균·액탱크", "배양실", "접종"))
        R_ = area_of(y)
        if cm is not None and len(cm):
            pv = cm[cm.m.isin(last12)].pivot(index="m", columns="항목", values="비율%")
            ax = fig.add_axes(R_(0.04, 0.70, 0.94, 0.23))
            for col, color in zip(pv.columns, [BLUE, ORANGE, GREEN, GOLD, GRAY, "#9c5fd6"]):
                ax.plot(pv.index, pv[col], marker="o", ms=3, label=col, color=color)
            ax.legend(fontsize=6.5, ncol=5, frameon=False); _style(ax, "월별 손실·불량률 (%)"); ax.tick_params(axis="x", labelrotation=30)
            _tbl(fig.add_axes(R_(0.0, 0.47, 1.0, 0.17)), _fm(pv.sort_index(ascending=False).head(6).reset_index().rename(columns={"m": "월"}), default=2), font=7.4, max_rows=6)
        tks = sec.get("tank")
        if tks:
            tk = tks["tk"]
            fig.text(0.05, R_(0, 0.435, 1, 0)[1], f"이달 제조 탱크 {len(tk)}개 요약", fontsize=9.5, weight="bold", va="center")
            g = tk.groupby("품종").agg(탱크=("코드", "size"), pH평균=("pH", "mean"), pH최저=("pH", "min"), 살균후대기=("살균후대기일", "mean"), 대기최장=("살균후대기일", "max"), 액배양일=("액배양일", "mean"), F0평균=("살균F0", "mean")).reset_index()
            _tbl(fig.add_axes(R_(0.0, 0.30, 0.56, 0.12)), _fm(g, {"탱크": 0, "pH평균": 2, "pH최저": 2, "대기최장": 0}).rename(columns={"pH평균": "pH 평균", "pH최저": "pH 최저", "살균후대기": "대기 평균(일)", "대기최장": "대기 최장", "액배양일": "액배양(일)", "F0평균": "살균 F0"}),
                 col_w=[0.11, 0.10, 0.13, 0.13, 0.17, 0.13, 0.13, 0.12], font=7.2)
            dev = pd.concat([tks["late"].assign(사유=f"대기 {tks['wd']}일 이상"), tks["lowph"].assign(사유=f"pH {tks['phl']} 이하")])
            fig.text(0.05, R_(0, 0.265, 1, 0)[1], f"공정 기준 이탈 탱크 {len(dev)}개 (원인 확정이 아니라 오염 조사 때 볼 항목)", fontsize=9.5, weight="bold", va="center")
            if len(dev):
                t = dev[["일시", "품종", "탱크NO", "pH", "살균후대기일", "긁기불량률%", "사유"]].rename(columns={"일시": "제조", "탱크NO": "탱크", "살균후대기일": "대기(일)", "긁기불량률%": "균긁기 불량%"})
                _tbl(fig.add_axes(R_(0.0, 0.0, 0.56, 0.24)), _fm(t, {"pH": 2, "대기(일)": 0, "균긁기 불량%": 2, "탱크": 0}), col_w=[0.11, 0.11, 0.10, 0.11, 0.13, 0.18, 0.26], font=7.2, max_rows=9)
        if tank is not None and len(tank):
            fig.text(0.05 + 0.90 * 0.60, R_(0, 0.435, 1, 0)[1], "팽이 탱크별 불량률 (누적 순위)", fontsize=9.5, weight="bold", va="center")
            t = tank.reset_index().rename(columns={"index": "탱크"})
            t["탱크"] = t["탱크"].map(lambda v: f"{int(v)}" if pd.notna(v) else ""); t["배치"] = t["배치"].astype(int)
            _tbl(fig.add_axes(R_(0.60, 0.0, 0.40, 0.42)), _fm(t[["탱크", "배치", "불량률%", "최근90일%", "월평균대비pp"]].rename(columns={"최근90일%": "최근 90일%", "월평균대비pp": "평균 대비(p)"}), default=2), font=7.2, max_rows=12)
        done(pdf, fig)

        # ══ 8. 살균
        rt = sec.get("ret")
        fig = new("살균 공정", "확인 필요 = 곡선 이상·중단·배지 2차 유지 55분 미만·최고온도 116℃ 미만 · F0 = 121℃ 환산 살균 시간(분)")
        y = diag_box(fig, ("살균",))
        R_ = area_of(y)
        if rt:
            cy = rt["cy"]
            g = cy.groupby(["unit", "구분"]).agg(횟수=("start", "size"), 유지평균=("2차유지분", "mean"), 유지최소=("2차유지분", "min"), 최고온도=("최고온도", "mean"), 총가동=("총가동분", "mean"),
                                               F0평균=("F0", "mean"), F0표준편차=("F0", "std"), F0최소=("F0", "min"), 중단=("중단횟수", "sum")).reset_index()
            g = g.rename(columns={"unit": "솥", "유지평균": "2차유지 평균(분)", "유지최소": "최소", "최고온도": "최고온도(℃)", "총가동": "총가동(분)", "F0평균": "F0 평균", "F0표준편차": "F0 편차", "F0최소": "F0 최소"})
            _tbl(fig.add_axes(R_(0.0, 0.74, 1.0, 0.20)), _fm(g, {"횟수": 0, "최소": 0, "중단": 0, "총가동(분)": 0}), font=7.2, max_rows=9)
            ax = fig.add_axes(R_(0.04, 0.40, 0.94, 0.27))
            for (u, gg), color in zip(cy[(cy["구분"] != "액탱크") & cy["F0"].notna()].sort_values("start").groupby("unit"), [BLUE, ORANGE, GREEN, GOLD]):
                ax.plot(gg["start"], gg["F0"], marker="o", ms=3, lw=0.8, label=u, color=color)
            for s_ in rt["shifts"]:
                ax.axvline(s_["from"], color=RED, ls=":", lw=0.9)
            if rt.get("prog"):
                ax.axvline(rt["prog"]["from"], color=GOLD, ls="--", lw=1.0)
            ax.legend(fontsize=7, frameon=False, ncol=4); _style(ax, "살균 F0 추이 (사이클별, 액탱크 제외) — 빨간 점선 = 평균이 낮아진 때 · 노란 점선 = 곡선이 달라진 때")
            ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%m/%d"))
            fl = rt["flag"]
            fig.text(0.05, R_(0, 0.345, 1, 0)[1], f"확인 필요 사이클 {len(fl)}건 (전체 {rt['n']}회)", fontsize=9.5, weight="bold", va="center")
            if len(fl):
                t = fl.sort_values("start")[["unit", "구분", "start", "end", "1차유지분", "2차유지분", "최고온도", "총가동분", "F0", "중단횟수"]].copy()
                t["start"] = pd.to_datetime(t["start"]).dt.strftime("%m/%d %H:%M"); t["end"] = pd.to_datetime(t["end"]).dt.strftime("%m/%d %H:%M")
                _tbl(fig.add_axes(R_(0.0, 0.0, 1.0, 0.32)), _fm(t.rename(columns={"unit": "솥", "start": "시작", "end": "냉각 완료", "1차유지분": "1차유지(분)", "2차유지분": "2차유지(분)", "총가동분": "총가동(분)", "중단횟수": "중단"}),
                                                                {"1차유지(분)": 0, "2차유지(분)": 0, "총가동(분)": 0, "중단": 0}), font=7.2, max_rows=14)
        else:
            fig.text(0.5, 0.5, "이달 살균 기록 없음", ha="center", color=GRAY)
        done(pdf, fig)

        # ══ 9. 이상 감시·환경 기록
        sa = sec.get("an")
        fig = new("이상 감시 · 환경 기록", "유니팜 환경 로그와 작업 기록에서 규칙으로 뽑은 항목(이상 감시 메뉴와 같은 기준)")
        y = diag_box(fig, ("환경 기록", "설비 이상"))
        R_ = area_of(y)
        if sa and len(sa["am"]):
            fig.text(0.05, R_(0, 0.965, 1, 0)[1], "분류별 건수", fontsize=9.5, weight="bold", va="center")
            _tbl(fig.add_axes(R_(0.0, 0.62, 0.46, 0.32)), _fm(sa["cnt"], default=0), font=7.3, max_rows=13, left=("분류",))
            fig.text(0.05 + 0.90 * 0.52, R_(0, 0.965, 1, 0)[1], "높음·중간 항목이 많은 방", fontsize=9.5, weight="bold", va="center")
            rr = sa["rooms"].head(10).reset_index(); rr.columns = ["방", "건수"]
            _tbl(fig.add_axes(R_(0.52, 0.62, 0.30, 0.32)), _fm(rr, default=0), font=7.3, max_rows=10)
            am = sa["am"]
            top = am[am["심각도"].isin(["높음", "중간"])].sort_values(["심각도", "날짜"], ascending=[True, False])[["날짜", "심각도", "분류", "방", "내용"]].head(18).copy()
            top["내용"] = top["내용"].astype(str).str.slice(0, 50)
            fig.text(0.05, R_(0, 0.575, 1, 0)[1], f"주요 항목 (높음·중간 {int(am['심각도'].isin(['높음', '중간']).sum())}건 중 {len(top)}건)", fontsize=9.5, weight="bold", va="center")
            _tbl(fig.add_axes(R_(0.0, 0.17, 1.0, 0.385)), _fm(top), col_w=[0.07, 0.07, 0.14, 0.10, 0.62], font=6.9, max_rows=18, left=("내용",))
        else:
            fig.text(0.07, y - 0.03, "이달 이상 항목 없음", fontsize=9, color=GRAY)
        if env is not None and len(env):
            e = env[(env.date.dt.strftime("%Y-%m") == month) & (env.run > 0.5)]
            if len(e):
                if not C.SHOW_SS and "crop" in e:
                    e = e[e["crop"] != "새송이"]
                g = e.groupby("crop").agg(방수=("room", "nunique"), 평균온도=("temp", "mean"), 평균습도=("hum", "mean"), 평균CO2=("co2", "mean"), 냉방가동률=("cool", "mean"), 추종오차=("track_err", "mean")).reset_index().rename(columns={"crop": "작물"})
                g["냉방가동률"] = g["냉방가동률"] * 100
                fig.text(0.05, R_(0, 0.135, 1, 0)[1], "운전 중인 방의 이달 평균 환경", fontsize=9.5, weight="bold", va="center")
                _tbl(fig.add_axes(R_(0.0, 0.0, 0.70, 0.115)), _fm(g, {"방수": 0, "평균CO2": 0, "냉방가동률": 0, "추종오차": 2}).rename(columns={"냉방가동률": "냉방 가동률(%)", "추종오차": "설정 대비 오차(℃)"}), font=7.3)
        done(pdf, fig)

        # ══ 10. 설비 수리
        rp = sec.get("rep")
        fig = new("설비 수리·조치", "가습기 수리내역·수리 기록과 업무일지의 수리·고장 줄을 합친 것(반가공 제외)")
        y = diag_box(fig, ("설비 수리",))
        R_ = area_of(y)
        if rp and len(rp["rm"]):
            ax = fig.add_axes(R_(0.04, 0.70, 0.42, 0.24))
            a = rp["area"].head(8)
            _bars(ax, a.index, a.values, f"구역별 건수 (이달 {len(rp['rm'])}건 · 전월 {rp['nprev']}건)", rot=30, fs=7)
            ax = fig.add_axes(R_(0.56, 0.70, 0.42, 0.24))
            k = rp["kind"].head(8)
            _bars(ax, k.index, k.values, "분류별 건수", colors=GOLD, rot=30, fs=7)
            t = rp["rm"].sort_values("date", ascending=False)[["date", "구역", "장소", "분류", "내용"]].head(24).copy()
            t["장소"] = t["장소"].astype(str).str.slice(0, 16); t["내용"] = t["내용"].astype(str).str.slice(0, 46)
            fig.text(0.05, R_(0, 0.625, 1, 0)[1], f"수리·조치 목록 (최근 {len(t)}건)", fontsize=9.5, weight="bold", va="center")
            _tbl(fig.add_axes(R_(0.0, 0.0, 1.0, 0.60)), _fm(t.rename(columns={"date": "날짜"})), col_w=[0.07, 0.12, 0.17, 0.11, 0.53], font=6.9, max_rows=24, left=("내용", "장소"))
        else:
            fig.text(0.5, 0.5, "이달 수리 기록 없음", ha="center", color=GRAY)
        done(pdf, fig)

        # ══ 부록 A. 이달 수확 배치
        fig = new("부록 A. 이달 수확 배치", "팽이: 권지일→생육실 배치, 병당중량은 단일방 값이 없으면 같은 날 합산 평균")
        if K is not None and len(K) and "수확시작" in K:
            km = K[K["완결"] & (pd.to_datetime(K["수확시작"]).dt.strftime("%Y-%m") == month)].copy()
            if len(km):
                km["생육실"] = km["생육실"].map(lambda v: int(v) if pd.notna(v) else ""); km["발이실"] = km["발이실"].map(lambda v: int(v) if pd.notna(v) else "")
                t = km.sort_values("수확시작")[["bid", "입상일", "발이실", "권지일", "생육실", "수확시작", "총일수", "병당중량_표시", "중량기준", "QC", "긁기불량률%", "권지불량률%"]]
                _tbl(fig.add_axes([0.05, 0.42, 0.90, 0.50]), _fm(t.rename(columns={"bid": "배치", "병당중량_표시": "병당중량", "긁기불량률%": "긁기불량%", "권지불량률%": "권지불량%"}), {"총일수": 0, "긁기불량%": 2, "권지불량%": 2}), font=6.8, max_rows=32)
            else:
                fig.text(0.07, 0.90, "이달 수확을 시작한 팽이 배치 없음", fontsize=9, color=GRAY)
        if B is not None and len(B):
            bm = B[B["완결"] & (pd.to_datetime(B["입상일"]).dt.strftime("%Y-%m") == month)]
            if len(bm):
                fig.text(0.05, 0.385, f"새송이 이달 입상 배치 {len(bm)}개 — 뒤집기/솎기/수확 일차 평균 {fmt(bm['뒤집기_d'].mean())} / {fmt(bm['솎기_d'].mean())} / {fmt(bm['수확시작_d'].mean())}일, 재입상 간격 {fmt(bm['재입상_d'].mean())}일, 방당 {fmt(bm['bottles'].mean(), 0)}병", fontsize=8.3)
                g = bm.groupby("block").agg(배치=("bid", "count"), 입상병수=("bottles", "mean"), 수확시작일차=("수확시작_d", "mean"), 수확일수=("수확일수", "mean"), 재입상일차=("재입상_d", "mean")).reset_index().rename(columns={"block": "동"})
                _tbl(fig.add_axes([0.05, 0.22, 0.90, 0.15]), _fm(g, {"배치": 0, "입상병수": 0}), font=7.4)
        done(pdf, fig)

        # ══ 부록 B. 이달 제조 탱크
        if tanks is not None and len(tanks):
            tk = tanks[pd.to_datetime(tanks["일시"]).dt.strftime("%Y-%m") == month]
            if len(tk):
                fig = new("부록 B. 이달 제조 탱크", f"탱크 {len(tk)}개" + (f" (팽이 {(tk['품종'] == '팽이').sum()} · 새송이 {(tk['품종'] == '새송이').sum()})" if C.SHOW_SS else "") + f" · pH 평균 {fmt(tk['pH'].mean(), 2)} · 액배양 {fmt(tk['액배양일'].mean())}일")
                t = tk.sort_values("일시")[["일시", "품종", "탱크NO", "코드", "세대", "pH", "접종일", "액배양일", "살균후대기일", "살균F0", "긁기불량률%", "병당중량"]]
                _tbl(fig.add_axes([0.05, 0.06, 0.90, 0.86]), _fm(t.rename(columns={"일시": "제조", "탱크NO": "탱크", "살균F0": "F0", "살균후대기일": "대기(일)", "긁기불량률%": "긁기불량%"}),
                                                              {"pH": 2, "탱크": 0, "세대": 0, "액배양일": 0, "대기(일)": 0, "긁기불량%": 2}), font=6.8, max_rows=40)
                done(pdf, fig)

        # ══ 경영용: 수익성
        if money:
            M = sec.get("money", {})
            fig = new("수익성 ① — 단가·매출", "장부(상세일지·매출분석) 기준 월 값, 시장별 단가는 팩스 판독(판매원표·정산서) 기준 · 관리자 전용")
            y = diag_box(fig, ("수익성",), n=6)
            R_ = area_of(y)
            mp = M.get("팽이", {})
            tb = mp.get("tb")
            ax = fig.add_axes(R_(0.04, 0.66, 0.42, 0.27))
            _bars(ax, tb["월"], tb["단가박스"], "팽이 평균 박스 단가 (원)", colors=hl(tb["월"]), fmt_="{:,.0f}", fs=5.8) if tb is not None and len(tb) else _nodata(ax)
            ax = fig.add_axes(R_(0.56, 0.66, 0.42, 0.27))
            dec = mp.get("dec")
            _waterfall(ax, ["전월", "물량", "단가", "이달"], dec["prev"], [dec["vol"], dec["prc"]], dec["cur"], "팽이 매출 증감 분해 (억 원)", div=1e8, fmt_="{:,.2f}") if dec else _nodata(ax)
            fx = M.get("fax")
            if fx:
                fig.text(0.05, R_(0, 0.585, 1, 0)[1], "팽이 시장별 경락 단가 (팩스 판독)", fontsize=9.5, weight="bold", va="center")
                mk = fx["mk"].copy()
                if "전월단가" in mk:
                    mk["증감"] = mk["단가"] - mk["전월단가"]
                cols_ = [c for c in ("시장", "일수", "박스", "금액", "단가", "전월박스", "전월단가", "증감") if c in mk]
                cw = {"시장": 0.20, "일수": 0.08, "박스": 0.11, "금액": 0.17, "단가": 0.12, "전월박스": 0.11, "전월단가": 0.11, "증감": 0.10}
                _tbl(fig.add_axes(R_(0.0, 0.0, 0.56, 0.56)), _fm(mk[cols_], {c: 0 for c in cols_} | {"증감": lambda v: f"{v:+,.0f}"}).rename(columns={"박스": "박스 수", "단가": "평균 단가"}), col_w=[cw[c] for c in cols_], font=7.0, max_rows=14)
                ax = fig.add_axes(R_(0.62, 0.08, 0.36, 0.44))
                for side_, color in (("서울 쪽", BLUE), ("대전 쪽", ORANGE)):
                    d_ = fx["day"][fx["day"]["쪽"] == side_]
                    ax.plot(d_["날짜"], d_["단가"], marker="o", ms=2.5, lw=1, color=color, label=side_)
                ax.legend(fontsize=7, frameon=False); _style(ax, "일별 평균 단가 (원/박스)"); ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%m/%d")); ax.tick_params(axis="x", labelrotation=45)
            done(pdf, fig)

            fig = new("수익성 ② — 병당 원가·마진", "병당 원가 = 원재료 + 연료 + 전기(배양·생육)만. 인건비·감가·포장재·수수료는 들어 있지 않음 · 관리자 전용")
            if cost is not None and len(cost):
                c12 = cost[cost["월"].isin(last12)].dropna(subset=["합계"])
                ax = fig.add_axes([0.08, 0.655, 0.86, 0.225])
                comp = ["원재료비", "연료비", "배양전기", "생육전기"]; colors_ = [BLUE, ORANGE, GOLD, GREEN]
                xs = sorted(c12["월"].unique()); w = 0.38
                for ci, crop in enumerate(C.CROPS):
                    sub_ = c12[c12["작물"] == crop].set_index("월").reindex(xs)
                    bottom = np.zeros(len(xs))
                    for k_, col in zip(comp, colors_):
                        vals = sub_[k_].fillna(0).values
                        ax.bar(np.arange(len(xs)) + (ci - 0.5) * w, vals, w, bottom=bottom, color=col, alpha=1 if ci == 0 else 0.55, label=k_ if ci == 0 else None)
                        bottom += vals
                    for i, v in enumerate(bottom):
                        if v > 0:
                            ax.text(i + (ci - 0.5) * w, v, f"{v:.0f}", ha="center", va="bottom", fontsize=6)
                ax.set_xticks(np.arange(len(xs))); ax.set_xticklabels(xs, rotation=45, fontsize=7)
                ax.legend(fontsize=7, ncol=4, loc="upper left", frameon=False)
                _style(ax, "작물별 병당 원가 구성 (진한 색 팽이, 연한 색 새송이)" if C.SHOW_SS else "팽이 병당 원가 구성", "원/병")
                tbm = mp.get("tb")
                ax = fig.add_axes([0.08, 0.415, 0.86, 0.175])
                if tbm is not None and len(tbm) and tbm["병당매출"].notna().any():
                    ax.plot(tbm["월"], tbm["병당매출"], marker="o", ms=3, color=BLUE, label="병당 매출")
                    ax.plot(tbm["월"], tbm["병당원가"], marker="o", ms=3, color=ORANGE, label="병당 원가(재료·연료·전기)")
                    ax.fill_between(range(len(tbm)), tbm["병당원가"].astype(float), tbm["병당매출"].astype(float), color=GREEN, alpha=0.12)
                    ax.legend(fontsize=7, frameon=False, ncol=2); _style(ax, "팽이 병당 매출과 원가 (원/병)"); ax.tick_params(axis="x", labelrotation=45)
                else:
                    _nodata(ax)
                if M.get("cost_miss"):
                    fig.text(0.05, 0.917, f"※ {ym} 원가는 {'·'.join(M['cost_miss'])} 자료가 아직 없어 합계 미확정 — 그림에는 확정된 달까지만 나옴.", fontsize=8, color=RED, va="center")
                tb2 = cost[cost["월"].isin(last12)].sort_values(["월", "작물"], ascending=[False, True])[["월", "작물", "입병수", "원재료비", "연료비", "배양전기", "생육전기", "합계"]].head(16)
                _tbl(fig.add_axes([0.05, 0.05, 0.90, 0.31]), _fm(tb2, {"입병수": 0}), font=7.3, max_rows=16)
            else:
                fig.text(0.5, 0.5, "원가 자료 없음", ha="center", color=GRAY)
            done(pdf, fig)

            if stock:
                fig = new("수익성 ③ — 재고 대사", "월초조정 = 다음 달 기초재고 − 이달 계산 기말(기초+입고−출고). 양(+)이면 장부보다 실재고가 많았던 것 · 관리자 전용")
                y = 0.90
                for crop, R2 in stock.items():
                    if R2 is None or R2.empty:
                        continue
                    r12 = R2[R2["월"].isin(last12 + [month])].sort_values("월", ascending=False)[["월", "기초재고", "입고", "출고", "계산기말", "다음달기초", "월초조정", "조정률%", "기말재고일수"]]
                    fig.text(0.05, y, f"{crop} (kg)", fontsize=10, weight="bold")
                    _tbl(fig.add_axes([0.05, y - 0.40, 0.90, 0.38]), _fm(r12), font=7.2, max_rows=13)
                    y -= 0.44
                done(pdf, fig)

        # ══ 판정 기준
        fig = new("판정 기준과 계산 방법", "이 보고서의 판정·문장은 아래 규칙으로 자료에서 자동으로 만든 것입니다. 현장 확인이 필요한 항목은 '확인'·'가능성'으로 적었습니다.")
        Rl = C.RULES
        basis = [
            (GRAY, "판정 — 기준이 있는 지표(불량률·손실률): 기준 이내 = 양호, 기준의 2배 이내 = 주의, 그 밖 = 경고."),
            (GRAY, "판정 — 기준이 없는 지표(생산량·중량·QC·등급 비중): 직전 12개월 평균에서 나쁜 쪽으로 표준편차의 1.5배 넘게 벗어나면 주의, 2배 넘게 벗어나면 경고. 계절을 타는 지표는 전년 같은 달보다 5% 넘게 낮으면 주의."),
            (GRAY, f"기준값 — 팽이 균긁기 불량률 {Rl.get('scrape_bad_paengi', 0.8)}%, " + (f"새송이 균긁기 불량률 {Rl.get('scrape_bad_ss', 0.4)}%, " if C.SHOW_SS else "") + f"권지 LOSS율 {Rl.get('kwonji_bad', 1.0)}%, 접종 손실률 {Rl.get('inoc_loss', 0.2)}% (이상 감시 메뉴와 같은 값)."),
            (GRAY, "팽이 일평균 생산량 = 월 생산량 ÷ 생산일. 생산량 증감 분해 = (수확 병수 변화 × 전월 병당 수확량) + (이달 병수 × 병당 수확량 변화), 병당 수확량 = 생산량 ÷ 입상 병수."),
            (GRAY, f"균긁기 '높은 작업' = 불량률이 기준의 {Rl.get('scrape_high_mult', 2.5)}배 초과. 탱크별 불량률은 탱크 칸에 적힌 번호 기준이며, 두 탱크를 함께 쓴 날은 두 탱크 모두에 넣어 셈(단독 = 한 탱크만 쓴 날)."),
            (GRAY, "권지 LOSS의 '배양 단계 오염 배치' = 같은 배치의 균긁기 불량률이 기준의 2.5배를 넘고 권지 LOSS율도 기준을 넘은 배치."),
            (GRAY, "살균 '확인 필요' = 곡선 이상, 중단 1회 이상, 배지 2차 유지 55분 미만, 최고온도 116℃ 미만. F0 변화 = 그 달 마지막 5회 평균이 그전 평균보다 2 이상 낮을 때."),
            (GRAY, f"종균·액탱크 — 살균 뒤 {getattr(C, 'TANK_WAIT_WARN_DAYS', 4)}일 이상 지나 접종, 팽이 탱크 pH {getattr(C, 'TANK_PH_LOW', 6.15)} 이하를 '공정 기준 이탈'로 표시(원인 확정이 아님)."),
            (GRAY, "이상 감시 — 유니팜 환경 로그의 로그 중단·장비 에러·온도 추종오차·센서 이상과 작업 기록의 불량률·입상 병수·살균 지연 등. 판정: 높음 0건이고 중간 5건 이하 = 양호, 높음 5건 이하 = 주의, 그 밖 = 경고."),
            (GRAY, "다음 달 과제의 순서는 문제의 크기(기준 초과 정도·영향 병수)와 시급성으로 매긴 점수 순. 담당과 기한은 제안이며 회의에서 정함."),
            (GRAY, "한계 — 유니팜 센서는 모니터링용이라 절대값보다 변화·방 사이 차이를 보는 용도. 기록이 끊긴 방·날은 분석에서 빠짐. 원인 문장은 자료에서 보이는 관계이지 확정된 원인이 아님."),
        ]
        if money:
            basis.insert(-1, (GRAY, "수익성 — 박스 단가·매출은 장부(상세일지·매출분석) 기준, 시장별 단가는 팩스 판독 기준이라 서로 조금 다를 수 있음. 병당 원가는 원재료·연료·전기만 포함."))
        y, _n = _bullets(fig, 0.06, 0.915, 0.88, basis, fs=8.4, gap=0.008)
        fig.text(0.06, y - 0.02, "색 점: ", fontsize=8.4, va="center")
        for i, (lab, col) in enumerate((("문제", RED), ("위험·주의", GOLD), ("잘된 점", GREEN))):
            fig.text(0.11 + i * 0.13, y - 0.02, "●", fontsize=8, color=col, va="center"); fig.text(0.125 + i * 0.13, y - 0.02, lab, fontsize=8.4, va="center")
        done(pdf, fig)

    # ── 엑셀
    xbuf = io.BytesIO()
    with pd.ExcelWriter(xbuf, engine="openpyxl") as xw:
        pd.DataFrame({"항목": ["보고서", "대상 월", "용도", "작성", "앱 버전", "종합 판정"], "값": [title, month, edition, made, C.VERSION, D["headline"]]}).to_excel(xw, sheet_name="표지", index=False)
        pd.DataFrame([{"지표": s["지표"], "이달": s["cur"], "전월": s["prev"], "전년 같은 달": s["yoy"], "12개월 평균": s["avg"], "단위": s["unit"].strip(), "기준": s["thr"], "판정": s["판정"], "비고": s["note"]} for s in D["score"]]).to_excel(xw, sheet_name="종합 판정", index=False)
        pd.DataFrame([{"구분": {"bad": "문제", "risk": "위험·주의", "good": "잘된 점"}[f["kind"]], "분야": f["area"], "내용": f["text"]} for f in D["find"]]).to_excel(xw, sheet_name="진단", index=False)
        pd.DataFrame([{"순위": i + 1, "과제": a["과제"], "근거": a["근거"], "담당": a["담당"], "기한": a["기한"]} for i, a in enumerate(D["act"])]).to_excel(xw, sheet_name="다음 달 과제", index=False)
        an_m = an[pd.to_datetime(an["날짜"]).dt.strftime("%Y-%m") == month] if an is not None and len(an) else None
        sheets = [("팽이 월별", pm), ("새송이 월별", sm if C.SHOW_SS else None), ("배양 손실률", cm), ("균긁기 이달", (sec.get("scr") or {}).get("rows")), ("균긁기 탱크별", (sec.get("scr") or {}).get("tanks")),
                  ("권지 이달", (sec.get("kwj") or {}).get("rows")), ("전환 방", (sec.get("ss") or {}).get("rooms")), ("탱크 순위", tank.reset_index() if tank is not None and len(tank) else None),
                  ("이상 항목", an_m), ("수리 이달", (sec.get("rep") or {}).get("rm")), ("팽이 배치", K[K["완결"]] if K is not None and len(K) else None), ("새송이 배치", B[B["완결"]] if C.SHOW_SS and B is not None and len(B) else None),
                  ("살균 사이클", cycles), ("액탱크", tanks)]
        if money:
            sheets += [("원가", cost), ("매출 팽이", (sec.get("money", {}).get("팽이") or {}).get("tb")), ("시장별 단가", (sec.get("money", {}).get("fax") or {}).get("mk")),
                       ("재고 팽이", (stock or {}).get("팽이")), ("재고 새송이", (stock or {}).get("새송이") if C.SHOW_SS else None)]
        for name, df in sheets:
            if df is None or len(df) == 0:
                continue
            d2 = df.copy()
            for c in d2.columns:
                if str(d2[c].dtype).startswith("datetime"):
                    d2[c] = d2[c].dt.strftime("%Y-%m-%d")
            d2 = d2.drop(columns=[c for c in d2.columns if str(c).startswith("_")], errors="ignore")
            d2.to_excel(xw, sheet_name=name[:31], index=False)
    return {"pdf": pdf_buf.getvalue(), "xlsx": xbuf.getvalue(), "title": title, "png1": st["png1"], "diag": D, "edition": edition, "pages": st["n"]}
