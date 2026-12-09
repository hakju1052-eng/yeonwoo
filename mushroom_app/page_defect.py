# -*- coding: utf-8 -*-
"""'균긁기·권지 이력' 페이지 (v1.47.0) — 팽이 균긁기 불량과 권지 LOSS 를 달력으로 본다.

자료: analysis.defect_rows / defect_daily — 배양소관리(배양센터)와 팽이재배일보(재배 관리자)를 날짜별로 견주어 더 온전한 쪽.
  균긁기: 불량률 = 불량 ÷ 배양출고(작업수량)      기준 RULES['scrape_bad_paengi'] (%)
  권지  : LOSS율 = LOSS ÷ 작업수량(입상량)          기준 RULES['kwonji_bad'] (%)
달력 칸 색: 기준 이하 = 초록, 기준 넘음 = 노랑, 기준의 2배 넘음 = 빨강, 5% 넘음 = 진한 빨강.
"""
import calendar, html, datetime as dt
import pandas as pd
import altair as alt
import streamlit as st

from . import config as C, analysis as A

KINDS = ["균긁기", "권지", "둘 다"]
WD = "일월화수목금토"
try:
    import re as _re
    _FULL = {"width": "stretch"} if tuple(int(x) for x in _re.findall(r"\d+", st.__version__)[:2]) >= (1, 47) else {"use_container_width": True}
except Exception:
    _FULL = {"use_container_width": True}

CSS = """<style>
table.dfc{width:100%;border-collapse:separate;border-spacing:4px;table-layout:fixed}
table.dfc th{font-weight:600;font-size:.85rem;padding:.15rem 0;opacity:.7;text-align:center}
table.dfc th.sun{color:#d92d20}table.dfc th.sat{color:#2a78d6}
table.dfc td{vertical-align:top;height:104px;border:1px solid rgba(128,128,128,.25);border-radius:8px;padding:.25rem .4rem .3rem;overflow:hidden}
table.dfc td.out{border:none}table.dfc td.off{opacity:.45}
table.dfc td.today{outline:2px solid #2a78d6;outline-offset:-2px}
.dfc-d{font-size:.8rem;opacity:.65}.dfc-d.sun{color:#d92d20;opacity:.9}
.dfc-r{font-size:1.15rem;font-weight:700;line-height:1.25}.dfc-r small{font-size:.7rem;font-weight:500;opacity:.7;margin-right:.25rem}
.dfc-s{font-size:.72rem;line-height:1.3;opacity:.8;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.dfc-b{border-radius:5px;padding:0 .25rem;margin:.1rem -.15rem}
.lv0{background:rgba(46,160,67,.13)}.lv1{background:rgba(240,180,40,.30)}.lv2{background:rgba(217,45,32,.28)}.lv3{background:rgba(217,45,32,.55)}
.dfc-leg span{display:inline-block;border-radius:4px;padding:0 .45rem;margin-right:.4rem;font-size:.8rem}
@media (max-width:900px){table.dfc td{height:84px}.dfc-r{font-size:.95rem}.dfc-s.x{display:none}}
</style>"""


def _th(kind):
    return float(C.RULES.get("scrape_bad_paengi" if kind == "균긁기" else "kwonji_bad", 1.0))


def _level(rate, th):
    if pd.isna(rate):
        return None
    return 3 if rate > 5 else (2 if rate > 2 * th else (1 if rate > th else 0))


@st.cache_data(max_entries=4, show_spinner="균긁기·권지 기록 읽는 중…")
def _load(ver, kind):
    return A.defect_rows(kind), A.defect_daily(kind)


def _step(key, opts, delta):
    cur = st.session_state.get(key)
    i = opts.index(cur) if cur in opts else 0
    st.session_state[key] = opts[min(max(i + delta, 0), len(opts) - 1)]


def _cell_block(r, kind, th, tag=None, slim=False):
    """달력 한 칸 안의 한 덩어리(균긁기 또는 권지)."""
    lv = _level(r["불량률%"], th)
    lab = f"<small>{tag}</small>" if tag else ""
    h = f'<div class="dfc-b lv{lv}"><div class="dfc-r">{lab}{r["불량률%"]:.2f}%</div>'
    h += f'<div class="dfc-s">{r["불량"]:,.0f} / {r["처리"]:,.0f}병</div>'
    if not slim:
        h += f'<div class="dfc-s x">{html.escape(str(r["방"]))}</div>'
        extra = " · ".join(x for x in ((f"접종 {r['접종일']}" if r["접종일"] else ""), (f"탱크 {r['탱크']}" if r.get("탱크") else "")) if x)
        if extra:
            h += f'<div class="dfc-s x">{html.escape(extra)}</div>'
    return h + "</div>"


def _calendar_html(month, parts, today):
    """month = 'YYYY-MM', parts = [(kind, 날짜별 표(index=날짜), 기준, 꼬리표)]"""
    y, m = int(month[:4]), int(month[5:])
    cal = calendar.Calendar(firstweekday=6)             # 일요일부터
    h = '<table class="dfc"><tr>' + "".join(f'<th class="{"sun" if i == 0 else ("sat" if i == 6 else "")}">{w}</th>' for i, w in enumerate(WD)) + "</tr>"
    for week in cal.monthdatescalendar(y, m):
        h += "<tr>"
        for i, d in enumerate(week):
            if d.month != m:
                h += '<td class="out"></td>'; continue
            ts = pd.Timestamp(d)
            blocks = "".join(_cell_block(D.loc[ts], k, th, tag, slim=len(parts) > 1) for k, D, th, tag in parts if ts in D.index)
            cls = " ".join(c for c in (("today" if d == today else ""), ("" if blocks else "off")) if c)
            h += f'<td class="{cls}"><div class="dfc-d{" sun" if i == 0 else ""}">{d.day}</div>{blocks}</td>'
        h += "</tr>"
    return h + "</table>"


def _month_kpis(D, month, th, label):
    X = D[D["날짜"].dt.strftime("%Y-%m") == month]
    prev = (pd.Period(month, "M") - 1).strftime("%Y-%m")
    Pm = D[D["날짜"].dt.strftime("%Y-%m") == prev]
    rate = 100 * X["불량"].sum() / X["처리"].sum() if X["처리"].sum() else float("nan")
    prate = 100 * Pm["불량"].sum() / Pm["처리"].sum() if len(Pm) and Pm["처리"].sum() else None
    k = st.columns(5)
    k[0].metric(f"{label} 불량률", "—" if pd.isna(rate) else f"{rate:.2f}%",
                None if prate is None or pd.isna(rate) else f"{rate - prate:+.2f}%p (전월 {prate:.2f}%)", delta_color="inverse")
    k[1].metric("불량 병수", f"{X['불량'].sum():,.0f}병")
    k[2].metric("처리 병수", f"{X['처리'].sum():,.0f}병", f"작업 {len(X)}일", delta_color="off")
    over = X[X["불량률%"] > th]
    k[3].metric(f"기준({th:g}%) 넘은 날", f"{len(over)}일", f"그중 2배 넘음 {int((X['불량률%'] > 2 * th).sum())}일" if len(over) else "없음", delta_color="off")
    if len(X):
        w = X.loc[X["불량률%"].idxmax()]
        k[4].metric("가장 높았던 날", f"{w['날짜']:%m/%d} {w['불량률%']:.2f}%", f"{w['불량']:,.0f}병 · {w['방']}"[:40], delta_color="off")
    else:
        k[4].metric("가장 높았던 날", "—")


def _detail(T, D, kind, month, key):
    X = D[D["날짜"].dt.strftime("%Y-%m") == month].sort_values("날짜", ascending=False)
    if X.empty:
        return
    opts = list(X["날짜"])
    worst = X.loc[X["불량률%"].idxmax(), "날짜"]
    pick = st.selectbox(f"{kind} — 날짜를 고르면 그날 줄이 나옵니다", opts, index=opts.index(worst), key=key,
                        format_func=lambda d: f"{d:%m/%d} ({WD[(d.weekday() + 1) % 7]}) · {X.set_index('날짜').at[d, '불량률%']:.2f}% · {X.set_index('날짜').at[d, '불량']:,.0f}병")
    R = T[T["날짜"] == pick].copy()
    R["배양·재배일수"] = (R["날짜"] - (R["접종일"] if kind == "균긁기" else R["균긁기일"])).dt.days
    V = pd.DataFrame({"방": R["방"], "접종일": R["접종일"].dt.strftime("%m/%d")})
    if kind == "균긁기":
        V["배양일수"] = R["배양·재배일수"]; V["배양출고(병)"] = R["처리"]; V["불량(병)"] = R["불량"]; V["균긁기(병)"] = R["작업량"]
        V["불량률%"] = R["불량률%"].round(2); V["탱크"] = R["탱크"]
    else:
        V["균긁기일"] = R["균긁기일"].dt.strftime("%m/%d"); V["재배일수"] = R["배양·재배일수"]; V["작업수량(병)"] = R["처리"]; V["LOSS(병)"] = R["불량"]
        V["권지수량(병)"] = R["작업량"]; V["LOSS율%"] = R["불량률%"].round(2)
    V["비고"] = R["비고"]; V["출처"] = R["출처"]
    st.dataframe(V, hide_index=True, **_FULL)


def _year_heat(D, kind, th, months):
    """달 × 일 격자 — 한 해를 한눈에."""
    X = D[D["날짜"].dt.strftime("%Y-%m").isin(months)].copy()
    if X.empty:
        st.info("자료가 없습니다."); return
    X["달"] = X["날짜"].dt.strftime("%Y-%m"); X["일"] = X["날짜"].dt.day
    X["단계"] = X["불량률%"].map(lambda v: ["기준 이하", "기준 넘음", "기준 2배 넘음", "5% 넘음"][_level(v, th)])
    dom = ["기준 이하", "기준 넘음", "기준 2배 넘음", "5% 넘음"]
    ch = alt.Chart(X).mark_rect(stroke="white", strokeWidth=1).encode(
        x=alt.X("일:O", title="일", axis=alt.Axis(labelAngle=0)), y=alt.Y("달:O", title=None, sort="descending"),
        color=alt.Color("단계:N", scale=alt.Scale(domain=dom, range=["#a6dbb0", "#f2cf6b", "#ee8a80", "#c0392b"]), legend=alt.Legend(orient="top", title=None)),
        tooltip=[alt.Tooltip("날짜:T", format="%Y-%m-%d"), alt.Tooltip("불량률%:Q", format=".2f"), alt.Tooltip("불량:Q", format=",.0f", title="불량(병)"),
                 alt.Tooltip("처리:Q", format=",.0f", title="처리(병)"), "방:N", "접종일:N"]).properties(height=28 * len(months) + 60)
    st.altair_chart(ch, **_FULL)
    Mo = X.groupby("달").agg(처리=("처리", "sum"), 불량=("불량", "sum"), 작업일=("날짜", "size"), 기준넘은날=("불량률%", lambda s: int((s > th).sum()))).reset_index()
    Mo["불량률%"] = (100 * Mo["불량"] / Mo["처리"]).round(2)
    bar = alt.Chart(Mo).mark_bar().encode(
        x=alt.X("달:O", title=None), y=alt.Y("불량률%:Q", title=f"{kind} 월 불량률(%)"),
        color=alt.condition(alt.datum["불량률%"] > th, alt.value("#ee8a80"), alt.value("#8a8f84")),
        tooltip=["달", alt.Tooltip("불량률%:Q", format=".2f"), alt.Tooltip("불량:Q", format=",.0f"), alt.Tooltip("처리:Q", format=",.0f"), "작업일:Q", "기준넘은날:Q"])
    rule = alt.Chart(pd.DataFrame({"y": [th]})).mark_rule(strokeDash=[5, 4], color="#d92d20").encode(y="y:Q")
    st.altair_chart((bar + rule).properties(height=220), **_FULL)
    st.dataframe(Mo.sort_values("달", ascending=False).rename(columns={"처리": "처리(병)", "불량": "불량(병)", "기준넘은날": "기준 넘은 날"}), hide_index=True, **_FULL)


def render(ver=None):
    st.title("균긁기·권지 이력")
    st.caption("팽이 균긁기 불량(배양이 끝난 병을 긁을 때 버린 병)과 권지 LOSS(권지 씌울 때 버린 병)를 날짜별로 봅니다. "
               "자료는 배양소관리와 팽이재배일보 — 날짜마다 더 온전하게 적힌 쪽을 씁니다. 일지는 하루 두 번(09:00·15:00) 갱신 때 반영됩니다.")
    data = {k: _load(ver, k) for k in ("균긁기", "권지")}
    if all(d[1].empty for d in data.values()):
        st.info("균긁기·권지 기록을 아직 읽지 않았습니다. 데이터 관리 → '일지 다시 읽기'."); return
    st.markdown(CSS, unsafe_allow_html=True)
    months = sorted({m for d in data.values() for m in d[1]["날짜"].dt.strftime("%Y-%m")}, reverse=True)
    if st.session_state.get("df_month") not in months:
        st.session_state["df_month"] = months[0]
    c1, c2, c3, c4 = st.columns([2.2, .6, 1.6, .6])
    kind = c1.radio("보기", KINDS, index=KINDS.index("둘 다"), horizontal=True, key="df_kind")      # 처음에는 둘 다 (2026-12-09)
    c2.write(""); c2.button("◀ 이전 달", key="df_prev", on_click=_step, args=("df_month", months, +1), disabled=st.session_state["df_month"] == months[-1])
    month = c3.selectbox("달", months, key="df_month", format_func=lambda m: f"{m[:4]}년 {int(m[5:])}월")
    c4.write(""); c4.button("다음 달 ▶", key="df_next", on_click=_step, args=("df_month", months, -1), disabled=month == months[0])

    tab1, tab2 = st.tabs(["📅 달력", "🗓️ 한 해 한눈에"])
    kinds = ["균긁기", "권지"] if kind == "둘 다" else [kind]
    with tab1:
        for k in kinds:
            _month_kpis(data[k][1], month, _th(k), k)
        parts = [(k, data[k][1].set_index("날짜"), _th(k), ("긁" if k == "균긁기" else "권") if len(kinds) > 1 else None) for k in kinds]
        st.markdown(_calendar_html(month, parts, dt.date.today()), unsafe_allow_html=True)
        st.markdown('<div class="dfc-leg" style="margin:.3rem 0 .8rem">'
                    + "".join(f'<span class="lv{i}">{t}</span>' for i, t in enumerate(["기준 이하", "기준 넘음", "기준의 2배 넘음", "5% 넘음"]))
                    + " ".join(f"{k} 기준 {_th(k):g}%" for k in kinds)
                    + (" · 칸: 불량률 / 불량 ÷ 처리 병수 / 방 / 접종일·탱크" if len(kinds) == 1 else " · 긁 = 균긁기, 권 = 권지") + "</div>", unsafe_allow_html=True)
        for k in kinds:
            _detail(data[k][0], data[k][1], k, month, f"df_day_{k}")
        with st.expander("이 달 전체 줄 · 내려받기"):
            for k in kinds:
                T = data[k][0]
                X = T[T["날짜"].dt.strftime("%Y-%m") == month].copy()
                if X.empty:
                    continue
                for c in ("날짜", "접종일", "균긁기일"):
                    X[c] = pd.to_datetime(X[c]).dt.strftime("%Y-%m-%d")
                X["불량률%"] = X["불량률%"].round(2)
                X = X.drop(columns=["균긁기일"] if k == "균긁기" else ["탱크"])
                st.markdown(f"**{k}** {len(X)}줄")
                st.dataframe(X, hide_index=True, **_FULL, height=min(420, 38 + 35 * len(X)))
                st.download_button(f"⬇ {k} {month} CSV", X.to_csv(index=False).encode("utf-8-sig"), file_name=f"{k}_{month}.csv", mime="text/csv", key=f"df_dl_{k}")
    with tab2:
        n = st.radio("기간", ["최근 12개월", "최근 24개월", "전체"], horizontal=True, key="df_span")
        ms = months if n == "전체" else months[:12 if n == "최근 12개월" else 24]
        for k in kinds:
            st.subheader(k)
            _year_heat(data[k][1], k, _th(k), ms)
    st.caption("균긁기 불량률 = 불량 ÷ 배양출고, 권지 LOSS율 = LOSS ÷ 작업수량. 12월부터 '재배사 3-5'처럼 적힌 줄은 새송이 재배사로 들어간 팽이입니다. "
               "두 문서의 숫자가 1~2병 다른 날이 있습니다(예: 12/5 균긁기 92병·94병). 기준은 이상 감시의 주간 기준과 같습니다(config.RULES).")
