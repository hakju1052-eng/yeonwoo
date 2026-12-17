# -*- coding: utf-8 -*-
"""'균긁기·권지 이력' 페이지 (v1.47.0) — 팽이 균긁기 불량과 권지 LOSS 를 달력으로 본다.

자료: analysis.defect_rows / defect_daily — 배양소관리(배양센터)와 팽이재배일보(재배 관리자)를 날짜별로 견주어 더 온전한 쪽.
  균긁기: 불량률 = 불량 ÷ 배양출고(작업수량)      기준 RULES['scrape_bad_paengi'] (%)
  권지  : LOSS율 = LOSS ÷ 작업수량(입상량)          기준 RULES['kwonji_bad'] (%)
달력 칸 색: 기준 이하 = 초록, 기준 넘음 = 노랑, 기준의 2배 넘음 = 빨강, 5% 넘음 = 진한 빨강.
달력은 altair 그림 — 날짜 칸을 누르면(on_select) 그날 줄이 아래에 나온다 (2026-12-09).
"""
import calendar, datetime as dt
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
.dfc-leg span{display:inline-block;border-radius:4px;padding:0 .45rem;margin-right:.4rem;font-size:.8rem}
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


LV_NAMES = ["기준 이하", "기준 넘음", "기준의 2배 넘음", "5% 넘음"]
LV_COLORS = ["#cdebd3", "#f7dc8c", "#f3b1aa", "#e2776c"]          # 달력 칸 색(밝은·어두운 화면 모두 검은 글씨가 읽히는 색)
SEL = "df_day"                                                    # 달력에서 날짜를 누르는 선택 이름


def _calendar_chart(month, parts, today, picked=None):
    """달력(누를 수 있는 그림). month = 'YYYY-MM', parts = [(kind, 날짜별 표(index=날짜), 기준, 꼬리표)].
    칸을 누르면 그 날짜가 선택된다(st.altair_chart on_select) — 맨 위에 투명한 칸을 한 겹 덮어 글자 위를 눌러도 잡히게 했다."""
    y, m = int(month[:4]), int(month[5:])
    weeks = calendar.Calendar(firstweekday=6).monthdatescalendar(y, m)          # 일요일부터
    both = len(parts) > 1
    cells, blocks, texts = [], [], []
    for w, week in enumerate(weeks):
        for i, d in enumerate(week):
            if d.month != m:
                continue
            ts = pd.Timestamp(d)
            tip = {}
            for n, (k, D, th, tag) in enumerate(parts):
                if ts not in D.index:
                    tip[k] = "기록 없음"; continue
                r = D.loc[ts]
                lv = _level(r["불량률%"], th)
                y0, y1 = (w + .24, w + .96) if not both else ((w + .24, w + .59) if n == 0 else (w + .61, w + .96))
                blocks.append({"x": i + .04, "x2": i + .96, "y": y0, "y2": y1, "단계": LV_NAMES[lv]})
                rate = (f"{tag} " if tag else "") + f"{r['불량률%']:.2f}%"
                cnt = f"{r['불량']:,.0f} / {r['처리']:,.0f}병"
                texts.append({"x": i + .1, "y": y0 + (.14 if both else .18), "t": rate, "kind": "rate"})
                texts.append({"x": i + .1, "y": y0 + (.28 if both else .36), "t": cnt, "kind": "sub"})
                if not both:
                    texts.append({"x": i + .1, "y": y0 + .50, "t": str(r["방"]), "kind": "sub"})
                    extra = " · ".join(x for x in ((f"접종 {r['접종일']}" if r["접종일"] else ""), (f"탱크 {r['탱크']}" if r.get("탱크") else "")) if x)
                    if extra:
                        texts.append({"x": i + .1, "y": y0 + .64, "t": extra, "kind": "sub"})
                tip[k] = f"{r['불량률%']:.2f}% ({cnt}) · {r['방']}"
            cells.append({"iso": d.isoformat(), "x": i, "x2": i + 1, "y": w, "y2": w + 1, "day": str(d.day), "dx": i + .08, "dy": w + .13,
                          "요일": "일" if i == 0 else ("토" if i == 6 else "평일"), "오늘": d == today, "고름": d.isoformat() == picked,
                          "날짜": f"{d:%m/%d} ({WD[i]})", **{k: tip.get(k, "") for k, *_ in parts}})
    Cc, Bb, Tt = pd.DataFrame(cells), pd.DataFrame(blocks, columns=["x", "x2", "y", "y2", "단계"]), pd.DataFrame(texts, columns=["x", "y", "t", "kind"])
    H = pd.DataFrame({"x": [i + .5 for i in range(7)], "y": [-.22] * 7, "t": list(WD), "요일": ["일"] + ["평일"] * 5 + ["토"]})
    X = lambda f="x": alt.X(f"{f}:Q", scale=alt.Scale(domain=[0, 7], nice=False), axis=None)
    Y = lambda f="y": alt.Y(f"{f}:Q", scale=alt.Scale(domain=[-.45, len(weeks)], nice=False, reverse=True), axis=None)
    wd_color = alt.Color("요일:N", scale=alt.Scale(domain=["일", "토", "평일"], range=["#d92d20", "#2a78d6", "#8a8f98"]), legend=None)
    grid = alt.Chart(Cc).mark_rect(fill="#888888", fillOpacity=.04, stroke="#888888", strokeOpacity=.45, strokeWidth=1, cornerRadius=6).encode(x=X(), x2="x2:Q", y=Y(), y2="y2:Q")
    block = alt.Chart(Bb).mark_rect(cornerRadius=4).encode(
        x=X(), x2="x2:Q", y=Y(), y2="y2:Q", color=alt.Color("단계:N", scale=alt.Scale(domain=LV_NAMES, range=LV_COLORS), legend=None))
    head = alt.Chart(H).mark_text(fontSize=13, fontWeight=600).encode(x=X(), y=Y(), text="t:N", color=wd_color)
    dayn = alt.Chart(Cc).mark_text(align="left", fontSize=12).encode(x=X("dx"), y=Y("dy"), text="day:N", color=wd_color)
    rate = alt.Chart(Tt[Tt["kind"] == "rate"]).mark_text(align="left", fontSize=15, fontWeight=700, color="#1f2328").encode(x=X(), y=Y(), text="t:N")
    sub = alt.Chart(Tt[Tt["kind"] == "sub"]).mark_text(align="left", fontSize=11, color="#30363d").encode(x=X(), y=Y(), text="t:N")
    mark = alt.Chart(Cc[Cc["오늘"] | Cc["고름"]]).mark_rect(filled=False, strokeWidth=2.5, cornerRadius=6).encode(
        x=X(), x2="x2:Q", y=Y(), y2="y2:Q",
        stroke=alt.condition(alt.datum["고름"], alt.value("#eb6834"), alt.value("#2a78d6")), strokeDash=alt.condition(alt.datum["고름"], alt.value([1, 0]), alt.value([4, 3])))
    pick = alt.selection_point(name=SEL, fields=["iso"], on="click", empty=False)
    top = alt.Chart(Cc).mark_rect(fill="#ffffff", fillOpacity=.001, cursor="pointer").encode(
        x=X(), x2="x2:Q", y=Y(), y2="y2:Q",
        tooltip=[alt.Tooltip("날짜:N")] + [alt.Tooltip(f"{k}:N") for k, *_ in parts]).add_params(pick)
    return (alt.layer(grid, block, head, dayn, rate, sub, mark, top).resolve_scale(color="independent", stroke="independent", strokeDash="independent")
            .properties(height=40 + 112 * len(weeks)).configure_view(strokeWidth=0))


def _picked_from(event):
    """st.altair_chart(on_select=…) 이 돌려준 것에서 누른 날짜(YYYY-MM-DD) — 없으면 None."""
    try:
        sel = event.selection if hasattr(event, "selection") else event.get("selection", {})
        pts = sel.get(SEL) if isinstance(sel, dict) else getattr(sel, SEL, None)
        if pts:
            v = pts[0].get("iso") if isinstance(pts, list) else None
            return str(v)[:10] if v else None
    except Exception:
        pass
    return None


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


def _detail(T, D, kind, day):
    """고른 날짜의 줄(방별)."""
    ts = pd.Timestamp(day)
    R = T[T["날짜"] == ts].copy()
    if R.empty:
        st.caption(f"{kind}: {ts:%m/%d} 기록 없음"); return
    d = D.set_index("날짜").loc[ts]
    st.markdown(f"**{kind}** · {d['불량률%']:.2f}% · 불량 {d['불량']:,.0f}병 / 처리 {d['처리']:,.0f}병")
    R["배양·재배일수"] = (R["날짜"] - (R["접종일"] if kind == "균긁기" else R["균긁기일"])).dt.days
    V = pd.DataFrame({"방": R["방"], "접종일": R["접종일"].dt.strftime("%m/%d")})
    if kind == "균긁기":
        V["배양일수"] = R["배양·재배일수"]; V["배양출고(병)"] = R["처리"]; V["불량(병)"] = R["불량"]; V["균긁기(병)"] = R["작업량"]
        V["불량률%"] = R["불량률%"].round(2); V["탱크"] = R["탱크"]
    else:
        V["균긁기일"] = R["균긁기일"].dt.strftime("%m/%d"); V["발이실"] = R["발이실"]
        V["균긁기 불량률%"] = R["긁기불량률%"].round(2); V["균긁기 불량(병)"] = R["긁기불량"]
        V["재배일수"] = R["배양·재배일수"]; V["작업수량(병)"] = R["처리"]; V["LOSS(병)"] = R["불량"]
        V["권지수량(병)"] = R["작업량"]; V["LOSS율%"] = R["불량률%"].round(2)
        loose = sorted({str(x) for x in R["긁기기준"].dropna() if x != "방"})
        note = "균긁기 불량률 = 그 병을 균긁기한 날(균긁기일)·같은 발이실의 불량률." + (
            f" 이 날 일부 줄은 균긁기 기록과 방이 바로 맞지 않아 다음 기준으로 넣었습니다: {' / '.join(loose)}." if loose else "")
    V["비고"] = R["비고"]; V["출처"] = R["출처"]
    st.dataframe(V, hide_index=True, **_FULL)
    if kind != "균긁기":
        st.caption(note)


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
    c2.write(""); c2.button("◀ 이전", key="df_prev", on_click=_step, args=("df_month", months, +1), disabled=st.session_state["df_month"] == months[-1])
    month = c3.selectbox("달", months, key="df_month", format_func=lambda m: f"{m[:4]}년 {int(m[5:])}월")
    c4.write(""); c4.button("다음 ▶", key="df_next", on_click=_step, args=("df_month", months, -1), disabled=month == months[0])

    tab1, tab2 = st.tabs(["📅 달력", "🗓️ 한 해 한눈에"])
    kinds = ["균긁기", "권지"] if kind == "둘 다" else [kind]
    with tab1:
        for k in kinds:
            _month_kpis(data[k][1], month, _th(k), k)
        parts = [(k, data[k][1].set_index("날짜"), _th(k), ("긁" if k == "균긁기" else "권") if len(kinds) > 1 else None) for k in kinds]
        # 고른 날짜: 달력에서 누른 날 > 아래 선택 상자 > (처음) 그 달에서 기록이 있는 가장 최근 날
        days = sorted({d for k in kinds for d in data[k][1].loc[data[k][1]["날짜"].dt.strftime("%Y-%m") == month, "날짜"]}, reverse=True)
        opts = [d.strftime("%Y-%m-%d") for d in days]
        if opts and st.session_state.get("df_pick") not in opts:
            st.session_state["df_pick"] = opts[0]
        ck = f"df_cal_{month}_{kind}_{st.session_state.get('df_pick')}"      # 고른 날이 바뀌면 그림을 새로 만든다(같은 날을 다시 눌러도 잡히게)
        chart = _calendar_chart(month, parts, dt.date.today(), st.session_state.get("df_pick"))
        try:
            ev = st.altair_chart(chart, on_select="rerun", selection_mode=SEL, key=ck, **_FULL)
        except TypeError:                                   # 아주 예전 streamlit — 누르기 없이 그림만
            ev = None
            st.altair_chart(chart, **_FULL)
        clicked = _picked_from(ev) if ev is not None else None
        if clicked and clicked in opts and clicked != st.session_state.get("df_pick"):
            st.session_state["df_pick"] = clicked
            st.rerun()                                      # 고른 날 테두리를 달력에 바로 그린다
        elif clicked and clicked not in opts:
            st.caption(f"{clicked[5:].replace('-', '/')} 은 기록이 없는 날입니다.")
        st.markdown('<div class="dfc-leg" style="margin:.1rem 0 .6rem">'
                    + "".join(f'<span style="background:{c};color:#1f2328">{t}</span>' for c, t in zip(LV_COLORS, LV_NAMES))
                    + " · ".join(f"{k} 기준 {_th(k):g}%" for k in kinds)
                    + (" · 긁 = 균긁기, 권 = 권지" if len(kinds) > 1 else "") + " · <b>날짜 칸을 누르면 그날 내역이 아래에 나옵니다</b></div>", unsafe_allow_html=True)
        if opts:
            rate_of = lambda k, d: data[k][1].set_index("날짜")["불량률%"].get(pd.Timestamp(d))
            def fmt(d):
                x = pd.Timestamp(d)
                return f"{x:%m/%d} ({WD[(x.weekday() + 1) % 7]}) · " + " · ".join(f"{k} {rate_of(k, d):.2f}%" for k in kinds if pd.notna(rate_of(k, d)))
            day = st.selectbox("날짜별 내역 — 달력에서 누르거나 여기서 고르세요", opts, key="df_pick", format_func=fmt)
            for k in kinds:
                _detail(data[k][0], data[k][1], k, day)
        else:
            st.info("이 달에는 기록이 없습니다.")
        with st.expander("이 달 전체 줄 · 내려받기"):
            for k in kinds:
                T = data[k][0]
                X = T[T["날짜"].dt.strftime("%Y-%m") == month].copy()
                if X.empty:
                    continue
                for c in ("날짜", "접종일", "균긁기일"):
                    X[c] = pd.to_datetime(X[c]).dt.strftime("%Y-%m-%d")
                X["불량률%"] = X["불량률%"].round(2)
                X = X.drop(columns=["균긁기일", "발이실", "긁기불량률%", "긁기불량", "긁기기준"] if k == "균긁기" else ["탱크"])
                if k != "균긁기":
                    X["긁기불량률%"] = X["긁기불량률%"].round(2)
                st.markdown(f"**{k}** {len(X)}줄")
                st.dataframe(X, hide_index=True, **_FULL, height=min(420, 38 + 35 * len(X)))
                st.download_button(f"⬇ {k} {month} CSV", X.to_csv(index=False).encode("utf-8-sig"), file_name=f"{k}_{month}.csv", mime="text/csv", key=f"df_dl_{k}")
    with tab2:
        n = st.radio("기간", ["최근 12개월", "최근 24개월", "전체"], horizontal=True, key="df_span")
        ms = months if n == "전체" else months[:12 if n == "최근 12개월" else 24]
        for k in kinds:
            st.subheader(k)
            _year_heat(data[k][1], k, _th(k), ms)
    st.caption("균긁기 불량률 = 불량 ÷ 배양출고, 권지 LOSS율 = LOSS ÷ 작업수량. 12월부터 '재배사 3-5'처럼 적힌 줄은 제2농장(연우 재배사)에 들어간 팽이입니다. "
               "두 문서의 숫자가 1~2병 다른 날이 있습니다(예: 12/5 균긁기 92병·94병). 기준은 이상 감시의 주간 기준과 같습니다(config.RULES).")
