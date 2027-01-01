# -*- coding: utf-8 -*-
"""'태양광' 페이지 (최고관리자 전용, v1.44.0).

메인PC 에서 따로 도는 태양광 통합 모니터링(Downloads\\solar_monitor — HI SMART 3.0 + MRT 를 5분마다 수집, 자체 대시보드는
127.0.0.1:8787 로 메인PC 에서만 열림)이 모아 둔 DB(data\\solar.db)를 읽어 보여 준다. 읽기 전용이다.
- 수집·이상 알림(텔레그램)은 solar_monitor 가 그대로 한다. 여기서는 '지금 수집'을 시키지 않는다.
- 사이트 계정이 든 config.json 은 열지 않는다. 수익 단가는 config.SOLAR_PRICE(원/kWh).
- 표: snapshots(수집할 때마다 발전소별 한 줄), daily(날짜 × 발전소), alerts(이상 이력), fetch_log(수집 기록).
"""
import os, sqlite3, datetime as dt
import pandas as pd
import altair as alt
import streamlit as st

from . import config as C, auth

_FULL = C.st_full()          # 새 Streamlit 은 width="stretch" (v1.60.0)
KIND = {"status": "사이트 보고 이상", "stale": "자료 갱신 멈춤", "underperf": "출력 저조", "zero": "출력 0", "source_down": "사이트 접속 실패"}


def _db():
    return getattr(C, "SOLAR_DB", "")


@st.cache_data(ttl=120, show_spinner=False)
def _q(path, sql, params=()):
    """읽기 전용으로 열어 표로. 2분 동안은 다시 읽지 않는다(수집이 5분마다)."""
    uri = "file:" + path.replace("\\", "/").replace("?", "%3f").replace("#", "%23") + "?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True, timeout=8)
        try:
            return pd.read_sql_query(sql, con, params=params)
        finally:
            con.close()
    except sqlite3.OperationalError:               # 읽기 전용으로 못 여는 경우(WAL 보조 파일 문제 등) — 보통 방식으로 열되 쓰기는 막는다
        con = sqlite3.connect(path, timeout=8)
        try:
            con.execute("PRAGMA query_only = ON")
            return pd.read_sql_query(sql, con, params=params)
        finally:
            con.close()


def _short(name):
    """'[음성] 연우11호 태양광발전소' → '[음성] 연우11호'"""
    return str(name or "").replace(" 태양광발전소", "").replace("태양광발전소", "").replace("태양광", "").strip()


def _won(v):
    return f"{v:,.0f}원"


def render(me):
    st.title("태양광")
    if not auth.is_super(me):                      # 메뉴에도 안 보이지만 한 번 더 막는다
        st.error("최고관리자만 볼 수 있습니다."); return
    path = _db()
    if not path or not os.path.exists(path):
        st.info(f"태양광 모니터링 DB 를 찾지 못했습니다: `{path}` — 메인PC 에서 solar_monitor 가 돌고 있어야 합니다."); return
    price = float(getattr(C, "SOLAR_PRICE", 197))
    try:
        P = _q(path, """SELECT s.* FROM snapshots s
                        JOIN (SELECT plant_id, MAX(id) AS mid FROM snapshots GROUP BY plant_id) m ON m.mid = s.id
                        ORDER BY s.source, s.name""")
        F = _q(path, """SELECT f.* FROM fetch_log f
                        JOIN (SELECT source, MAX(id) AS mid FROM fetch_log GROUP BY source) m ON m.mid = f.id""")
        OPEN = _q(path, "SELECT * FROM alerts WHERE closed_at IS NULL ORDER BY opened_at DESC")
    except Exception as e:
        st.error(f"DB 를 읽지 못했습니다: {type(e).__name__}: {e}"); return
    if P.empty:
        st.info("아직 수집된 자료가 없습니다."); return

    now = dt.datetime.now()
    last = pd.to_datetime(P["ts"]).max()
    # 수집이 끊겨 오래된 발전소(사이트에서 빠진 곳)는 합계에서 뺀다
    P["_old"] = (last - pd.to_datetime(P["ts"])) > pd.Timedelta(hours=6)
    L = P[~P["_old"]].copy()
    gap = (now - last).total_seconds() / 60
    src = " · ".join(f"{'HI SMART' if r.source == 'hs3' else ('MRT' if r.source == 'mrt' else r.source)} "
                     f"{'정상' if r.ok else '실패'}({str(r.ts)[11:16]})" for r in F.itertuples())
    st.caption(f"마지막 수집 {last:%m/%d %H:%M} · {src} · 메인PC 의 태양광 통합 모니터링이 5분마다 모은 자료입니다(이 화면은 읽기만 함, 2분마다 새로 읽음). "
               f"수익은 발전량 × {price:,.0f}원/kWh.")
    if gap > 30:
        st.warning(f"마지막 수집이 {gap:,.0f}분 전입니다. 메인PC 의 solar_monitor 가 꺼졌을 수 있습니다(start_background.vbs 로 다시 시작).")

    cap = L["capacity_kw"].fillna(0).sum()
    power = L["power_kw"].fillna(0).sum()
    daily = L["daily_kwh"].fillna(0).sum()
    k = st.columns(4)
    k[0].metric("현재 출력", f"{power:,.1f} kW", f"가동률 {power / cap:.0%}" if cap else None, delta_color="off")
    k[1].metric("오늘 발전량", f"{daily:,.0f} kWh", f"발전시간 {daily / cap:.2f}h" if cap else None, delta_color="off")
    k[2].metric("오늘 예상 수익", _won(daily * price))
    k[3].metric("해결 안 된 이상", f"{len(OPEN)}건", f"설비 {cap:,.0f} kW · {len(L)}곳", delta_color="off")
    for r in OPEN.itertuples():
        st.error(f"{str(r.opened_at)[5:16].replace('T', ' ')} 부터 — {r.message}")

    T = L.assign(가동률=lambda d: d["power_kw"] / d["capacity_kw"])
    T = pd.DataFrame({"발전소": T["name"].map(_short), "사이트": T["source"].map({"hs3": "HI SMART", "mrt": "MRT"}).fillna(T["source"]),
                      "설비(kW)": T["capacity_kw"], "현재 출력(kW)": T["power_kw"], "가동률": T["가동률"] * 100,
                      "오늘 발전량(kWh)": T["daily_kwh"], "발전시간(h)": T["daily_hours"], "이달(kWh)": T["month_kwh"],
                      "상태": T["status_text"].fillna(T["status"]), "자료 시각": T["data_time"].astype(str).str[5:16]})
    st.dataframe(T, hide_index=True, **_FULL, height=38 + 35 * len(T) + 3,
                 column_config={"가동률": st.column_config.ProgressColumn("가동률", format="%.0f%%", min_value=0, max_value=100),
                                "설비(kW)": st.column_config.NumberColumn(format="%.0f"), "현재 출력(kW)": st.column_config.NumberColumn(format="%.1f"),
                                "오늘 발전량(kWh)": st.column_config.NumberColumn(format="%.0f"), "발전시간(h)": st.column_config.NumberColumn(format="%.2f"),
                                "이달(kWh)": st.column_config.NumberColumn(format="%.0f")})
    if P["_old"].any():
        st.caption("6시간 넘게 자료가 없는 곳(합계에서 뺌): " + ", ".join(P.loc[P["_old"], "name"].map(_short)))

    t1, t2, t3, t4 = st.tabs(["하루 출력", "일별 발전량", "월별", "이상 이력"])

    with t1:
        day = st.date_input("날짜", last.date(), max_value=now.date(), key="sol_day")
        S = _q(path, "SELECT ts, name, power_kw FROM snapshots WHERE ts >= ? AND ts < ? ORDER BY ts",
               (f"{day:%Y-%m-%d}T00:00:00", f"{day + dt.timedelta(days=1):%Y-%m-%d}T00:00:00"))
        if S.empty:
            st.info("이 날짜에는 수집 기록이 없습니다.")
        else:
            S["시각"] = pd.to_datetime(S["ts"])
            S["발전소"] = S["name"].map(_short)
            S = S[(S["시각"].dt.hour >= 5) & (S["시각"].dt.hour < 21)]
            tot = S.groupby("시각", as_index=False)["power_kw"].sum()
            st.caption(f"{day:%m/%d} 최고 출력 {tot['power_kw'].max():,.0f} kW ({tot.loc[tot['power_kw'].idxmax(), '시각']:%H:%M})" if len(tot) else "")
            ch = alt.Chart(S).mark_line().encode(
                x=alt.X("시각:T", title=None, axis=alt.Axis(format="%H:%M")),
                y=alt.Y("power_kw:Q", title="출력 (kW)"),
                color=alt.Color("발전소:N", legend=alt.Legend(orient="bottom", title=None, columns=3)),
                tooltip=[alt.Tooltip("시각:T", format="%H:%M"), "발전소:N", alt.Tooltip("power_kw:Q", title="kW", format=",.1f")]).properties(height=340)
            st.altair_chart(ch, **_FULL)

    with t2:
        n = st.radio("기간", [30, 60, 90], horizontal=True, format_func=lambda d: f"최근 {d}일", key="sol_n")
        Dy = _q(path, "SELECT date, name, capacity_kw, daily_kwh, daily_hours, peak_kw FROM daily WHERE date >= ? ORDER BY date, name",
                (f"{now.date() - dt.timedelta(days=n - 1):%Y-%m-%d}",))
        if Dy.empty:
            st.info("기록이 없습니다.")
        else:
            Dy["발전소"] = Dy["name"].map(_short)
            Dy["날짜"] = pd.to_datetime(Dy["date"])
            ch = alt.Chart(Dy).mark_bar().encode(
                x=alt.X("yearmonthdate(날짜):O", title=None, axis=alt.Axis(format="%m/%d", labelOverlap=True)),
                y=alt.Y("sum(daily_kwh):Q", title="발전량 (kWh)"),
                color=alt.Color("발전소:N", legend=alt.Legend(orient="bottom", title=None, columns=3)),
                tooltip=[alt.Tooltip("날짜:T", format="%m/%d"), "발전소:N", alt.Tooltip("daily_kwh:Q", title="kWh", format=",.0f")]).properties(height=320)
            st.altair_chart(ch, **_FULL)
            G = Dy.groupby("date").agg(발전량=("daily_kwh", "sum"), 설비=("capacity_kw", "sum")).reset_index()
            G["발전시간(h)"] = G["발전량"] / G["설비"]
            G["예상 수익(원)"] = G["발전량"] * price
            full = G[G["date"] < f"{now:%Y-%m-%d}"]                 # 오늘은 아직 진행 중
            c = st.columns(3)
            c[0].metric(f"{len(G)}일 발전량", f"{G['발전량'].sum():,.0f} kWh")
            c[1].metric("예상 수익", _won(G["발전량"].sum() * price))
            c[2].metric("하루 평균 발전시간", f"{full['발전시간(h)'].mean():.2f}h" if len(full) else "—", help="끝난 날만. 발전량 ÷ 설비 용량")
            with st.expander("날짜별 표"):
                W = Dy.pivot_table(index="date", columns="발전소", values="daily_kwh", aggfunc="sum")
                W["합계(kWh)"] = W.sum(axis=1)
                W["발전시간(h)"] = (W["합계(kWh)"] / G.set_index("date")["설비"]).round(2)
                W["예상 수익(원)"] = (W["합계(kWh)"] * price).round(0)
                st.dataframe(W.sort_index(ascending=False).rename_axis("날짜").reset_index(), hide_index=True, **_FULL, height=420)

    with t3:
        Mo = _q(path, "SELECT substr(date,1,7) AS month, name, SUM(daily_kwh) AS kwh, COUNT(*) AS days FROM daily GROUP BY month, name ORDER BY month, name")
        if Mo.empty:
            st.info("기록이 없습니다.")
        else:
            Mo["발전소"] = Mo["name"].map(_short)
            W = Mo.pivot_table(index="month", columns="발전소", values="kwh", aggfunc="sum")
            W["합계(kWh)"] = W.sum(axis=1)
            W["예상 수익(원)"] = (W["합계(kWh)"] * price).round(0)
            W["기록 일수"] = Mo.groupby("month")["days"].max()
            st.dataframe(W.sort_index(ascending=False).rename_axis("월").reset_index(), hide_index=True, **_FULL,
                         column_config={c: st.column_config.NumberColumn(format="%.0f") for c in W.columns})
            first = _q(path, "SELECT MIN(date) AS d FROM daily")["d"].iloc[0]
            st.caption(f"수집을 시작한 {first} 부터의 합계입니다. 첫 달과 이번 달은 한 달이 다 차지 않았습니다(기록 일수 참고).")

    with t4:
        AL = _q(path, "SELECT opened_at, closed_at, name, kind, level, message FROM alerts ORDER BY opened_at DESC LIMIT 200")
        if AL.empty:
            st.success("이상 기록이 없습니다.")
        else:
            hide = st.checkbox("'자료 갱신 멈춤'은 빼고 보기", True, key="sol_hide",
                               help="사이트 자료가 40분 넘게 안 바뀌면 생기는 기록입니다. 대부분 사이트 쪽 지연이라 금방 풀립니다.")
            V = AL[AL["kind"] != "stale"] if hide else AL
            o, c_ = pd.to_datetime(V["opened_at"]), pd.to_datetime(V["closed_at"])
            V = pd.DataFrame({"시작": o, "끝": c_, "걸린 시간(분)": ((c_ - o).dt.total_seconds() / 60).round(0),
                              "발전소": V["name"].map(_short), "종류": V["kind"].map(KIND).fillna(V["kind"]),
                              "내용": V["message"].astype(str).str.replace(r"^[^\w\[]+\s*", "", regex=True)})
            st.dataframe(V, hide_index=True, **_FULL, height=420,
                         column_config={"시작": st.column_config.DatetimeColumn(format="MM-DD HH:mm"), "끝": st.column_config.DatetimeColumn(format="MM-DD HH:mm"),
                                        "내용": st.column_config.TextColumn(width="large")})
            st.caption(f"최근 200건 중 {len(V)}건. '끝'이 빈 줄은 아직 풀리지 않은 것입니다.")

    st.caption(f"발전소끼리 시간대별 효율 비교, '지금 수집' 같은 기능은 원래 대시보드에 있습니다 — 메인PC 에서 {getattr(C, 'SOLAR_URL', '')}")
